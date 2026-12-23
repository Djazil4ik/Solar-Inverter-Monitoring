import re
import hashlib
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Inverter, TelegramLink, TelegramSubscription
from .telemetry import client


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@transaction.atomic
def redeem(value, telegram_id):
    link = TelegramLink.objects.select_for_update().filter(
        digest=digest(value), user__is_active=True,
    ).first()
    if not link or link.expires_at <= timezone.now():
        return False
    subscription, _ = TelegramSubscription.objects.get_or_create(
        telegram_id=telegram_id, defaults={'user_id': link.user_id},
    )
    link.delete()
    return subscription.user_id == link.user_id


def devices(telegram_id):
    owner = TelegramSubscription.objects.filter(
        telegram_id=telegram_id, user__is_active=True,
    ).values_list('user_id', flat=True).first()
    if owner is None:
        return None
    return list(Inverter.objects.filter(user_id=owner, is_active=True)
                .order_by('id').values_list('pk', 'name', 'config_name'))


class TelegramLinks(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        rows = TelegramSubscription.objects.filter(user=request.user).values('id', 'telegram_id')
        return Response(list(rows), headers={'Cache-Control': 'no-store'})

    def post(self, request):
        from redis.exceptions import RedisError

        try:
            username = client().get('solar:telegram:username')
        except RedisError:
            username = None
        if not username or not re.fullmatch(rb"[a-zA-Z0-9_]{5,32}", username):
            return Response({'detail': 'Бот временно недоступен'}, status=503)
        value = secrets.token_urlsafe(32)
        TelegramLink.objects.update_or_create(user=request.user, defaults={
            'digest': digest(value), 'expires_at': timezone.now() + timedelta(minutes=5),
        })
        return Response({'url': f'https://t.me/{username.decode()}?start={value}'},
                        headers={'Cache-Control': 'no-store'})


class TelegramDisconnect(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        deleted, _ = TelegramSubscription.objects.filter(user=request.user, pk=pk).delete()
        return Response(status=204 if deleted else 404)


class MiniAppLogin(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request):
        from rest_framework_simplejwt.tokens import AccessToken
        from .mini_auth import verified_id

        raw = request.data.get('initData') if isinstance(request.data, dict) else None
        ident = verified_id(raw)
        if not ident:
            return Response({'detail': 'Откройте приложение заново из Telegram.'}, status=401)
        sub = TelegramSubscription.objects.select_related('user').filter(
            telegram_id=ident, user__is_active=True,
        ).first()
        if not sub:
            return Response({'detail': 'Подключите Telegram в личном кабинете на сайте.'}, status=403)
        token = AccessToken.for_user(sub.user)
        token['telegram_subscription'] = sub.pk
        return Response({'access': str(token)}, headers={'Cache-Control': 'no-store'})
