"""Validate Telegram launch data and scope Mini App access to a live binding."""
import hashlib
import hmac
import json
import os
import time
from urllib.parse import parse_qsl

from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import TelegramSubscription


def verified_id(raw):
    token = os.getenv('TELEGRAM_BOT_TOKEN')
    if not token or not isinstance(raw, str) or not 0 < len(raw) <= 16384:
        return None
    try:
        pairs = parse_qsl(raw, strict_parsing=True, keep_blank_values=True,
                          max_num_fields=40, errors='strict')
        fields = dict(pairs)
        if len(fields) != len(pairs) or any('\n' in k + v or '\r' in k + v for k, v in pairs):
            return None
        supplied = fields.pop('hash')
        check = '\n'.join(f'{key}={fields[key]}' for key in sorted(fields))
        key = hmac.digest(b'WebAppData', token.encode(), hashlib.sha256)
        expected = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, supplied):
            return None
        if not -30 <= time.time() - int(fields['auth_date']) <= 300:
            return None
        ident = json.loads(fields['user'])['id']
        if type(ident) is int and 0 < ident < 2**63:
            return ident
    except (KeyError, ValueError, TypeError, RecursionError):
        pass
    return None


def linked(pk, user_id):
    return TelegramSubscription.objects.filter(pk=pk, user_id=user_id, user__is_active=True).exists()


class DashboardAuthentication(JWTAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result and 'telegram_subscription' in result[1]:
            user, token = result
            if not linked(token['telegram_subscription'], user.pk):
                raise AuthenticationFailed('Telegram access revoked')
            if request.method not in ('GET', 'HEAD', 'OPTIONS') or request.path.startswith('/api/telegram/'):
                raise PermissionDenied('Read-only Mini App')
        return result
