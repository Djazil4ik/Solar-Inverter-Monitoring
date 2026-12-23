# monitoring/consumers.py
import asyncio
import time
import logging

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import AccessToken

from monitoring.models import Inverter
from monitoring.mini_auth import linked

logger = logging.getLogger(__name__)

AUTH_TIMEOUT = 5  # seconds a new client has to send its token

# Close codes (4000-4999 are free for applications)
# missing / invalid / expired token, or no auth message in time
CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403      # valid user, but this inverter is not theirs


class InverterConsumer(AsyncJsonWebsocketConsumer):
    """
    Live telemetry of ONE inverter.

    Protocol:
      1. client connects to /ws/inverter/<id>/
      2. client's first message must be {"type": "auth", "token": "<JWT access token>"}
      3. server checks the token and that the inverter belongs to that user,
         only then subscribes the socket to the telemetry group.
    Anything else closes the socket. The token travels in a message, not in the
    URL, so it does not end up in access logs or browser history.
    """

    authenticated = False
    room_group_name = None
    _auth_timeout_task = None

    async def connect(self):
        try:
            self.inverter_id = int(
                self.scope['url_route']['kwargs']['inverter_id'])
        except (KeyError, ValueError):
            await self.close()  # before accept() -> handshake rejected
            return

        self.room_group_name = f'inverter_{self.inverter_id}'
        await self.accept()
        self._auth_timeout_task = asyncio.create_task(
            self._close_if_unauthenticated())

    async def _close_if_unauthenticated(self):
        await asyncio.sleep(AUTH_TIMEOUT)
        if not self.authenticated:
            await self.close(code=CLOSE_UNAUTHORIZED)

    async def receive_json(self, content, **kwargs):
        if self.authenticated:
            return  # the client has nothing else to say; ignore

        if not isinstance(content, dict) or content.get('type') != 'auth':
            await self.close(code=CLOSE_UNAUTHORIZED)
            return

        token = self._access_token(content.get('token'))
        user_id = token.get(api_settings.USER_ID_CLAIM) if token else None
        self.binding = token.get('telegram_subscription') if token else None
        self.owner = user_id
        self.expires = token['exp'] if token else 0
        if user_id is None or not await self._valid_binding():
            await self.close(code=CLOSE_UNAUTHORIZED)
            return

        if not await self._owns_inverter(user_id, self.inverter_id):
            logger.warning("WS: user %s tried to subscribe to foreign inverter %s",
                           user_id, self.inverter_id)
            await self.close(code=CLOSE_FORBIDDEN)
            return

        self.authenticated = True
        if self._auth_timeout_task:
            self._auth_timeout_task.cancel()
        await self.channel_layer.group_add(self.room_group_name, self.channel_name)

    async def disconnect(self, code):
        if self._auth_timeout_task:
            self._auth_timeout_task.cancel()
        if self.authenticated and self.room_group_name:
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def inverter_data(self, event):
        """Called by run_polling via channel_layer.group_send(..., {"type": "inverter_data", ...})."""
        if not await self._valid_binding():
            await self.close(code=CLOSE_UNAUTHORIZED)
            return
        await self.send_json({'data': event['data']})

    # ------------------------------------------------------------------ #

    async def _valid_binding(self):
        if self.binding is None:
            return True
        return self.expires > time.time() and await database_sync_to_async(linked)(self.binding, self.owner)

    @staticmethod
    def _access_token(raw_token):
        if not raw_token or not isinstance(raw_token, str):
            return None
        try:
            # checks signature, expiry and token type
            token = AccessToken(raw_token)
        except TokenError:
            return None
        return token

    @database_sync_to_async
    def _owns_inverter(self, user_id, inverter_id):
        return Inverter.objects.filter(
            id=inverter_id, user_id=user_id, user__is_active=True
        ).exists()
