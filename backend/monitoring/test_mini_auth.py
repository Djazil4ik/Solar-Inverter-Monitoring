import hmac
import json
import os
import time
from unittest.mock import patch
from urllib.parse import urlencode

from channels.layers import get_channel_layer
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework.test import APITransactionTestCase

from .models import Inverter, TelegramSubscription
from .routing import websocket_urlpatterns


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class MiniAppTests(APITransactionTestCase):
    def setUp(self):
        env = patch.dict(os.environ, TELEGRAM_BOT_TOKEN='123:test')
        env.start()
        self.addCleanup(env.stop)
        self.owner = User.objects.create_user('owner')
        self.inv = Inverter.objects.create(user=self.owner, ip_address='127.0.0.1',
                                           name='Deye', serial_number='01')
        self.sub = TelegramSubscription.objects.create(user=self.owner, telegram_id=12345678901)

    def signed(self, age=0, ident=None):
        data = dict(auth_date=str(int(time.time()) - age), query_id='a+/=',
                    user=json.dumps({'id': ident or self.sub.telegram_id, 'first_name': 'А & Б'},
                                    ensure_ascii=False), signature='sig')
        key = hmac.digest(b'WebAppData', b'123:test', 'sha256')
        check = '\n'.join(f'{k}={data[k]}' for k in sorted(data))
        return urlencode(dict(data, hash=hmac.digest(key, check.encode(), 'sha256').hex()))

    def login(self, value):
        return self.client.post('/api/telegram/auth/', {'initData': value}, format='json')

    def test_signed_launch_permissions_and_unlink(self):
        result = self.login(self.signed())
        self.assertEqual(result.status_code, 200)
        self.assertNotIn('refresh', result.data)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + result.data['access'])
        self.assertEqual(self.client.get('/api/inverters/').status_code, 200)
        self.assertEqual(self.client.post('/api/inverters/', {}).status_code, 403)
        self.assertEqual(self.client.post('/api/telegram/').status_code, 403)
        self.sub.delete()
        self.assertEqual(self.client.get('/api/inverters/').status_code, 401)

    def test_unlinked_inactive_invalid_and_stale(self):
        data = self.signed()
        for raw in ('', 'invalid', self.signed(301), self.signed(-120),
                    data.replace('12345678901', '12345678902'), data + '&user=1'):
            self.assertEqual(self.login(raw).status_code, 401)
        self.assertEqual(self.login(self.signed(ident=55)).status_code, 403)
        self.owner.is_active = False
        self.owner.save()
        self.assertEqual(self.login(data).status_code, 403)

    async def test_unlink_closes_open_socket(self):
        from asgiref.sync import sync_to_async
        import asyncio
        result = await sync_to_async(self.login)(self.signed())
        ws = WebsocketCommunicator(URLRouter(websocket_urlpatterns), f'/ws/inverter/{self.inv.pk}/')
        try:
            await ws.connect()
            await ws.send_json_to({'type': 'auth', 'token': result.data['access']})
            layer = get_channel_layer()
            group = f'inverter_{self.inv.pk}'
            for _ in range(100):
                if layer.groups.get(group):
                    break
                await asyncio.sleep(.01)
            await layer.group_send(group, {'type': 'inverter_data', 'data': {'test': 1}})
            self.assertEqual(await ws.receive_json_from(), {'data': {'test': 1}})
            await self.sub.adelete()
            await layer.group_send(group, {'type': 'inverter_data', 'data': {'test': 2}})
            self.assertEqual((await ws.receive_output())['code'], 4401)
        finally:
            await ws.disconnect()
