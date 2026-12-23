"""Settings for the private Docker network behind a trusted HTTPS proxy."""
import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F403

DEBUG = False
if not SECRET_KEY or len(SECRET_KEY) < 50:
    raise ImproperlyConfigured("Set a random DJANGO_SECRET_KEY of at least 50 characters")

PUBLIC_HOST = os.environ['PUBLIC_HOST']
if not PUBLIC_HOST or any(c in PUBLIC_HOST for c in ' /*,:'):
    raise ImproperlyConfigured("PUBLIC_HOST must be one hostname without scheme or port")
ALLOWED_HOSTS = [PUBLIC_HOST, 'localhost', '127.0.0.1']
CSRF_TRUSTED_ORIGINS = [f'https://{PUBLIC_HOST}']
CORS_ALLOWED_ORIGINS = CSRF_TRUSTED_ORIGINS
STATIC_URL = '/static/'
STATIC_ROOT = '/srv/static'
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = True
SECURE_REDIRECT_EXEMPT = [r'^health/$']
SECURE_HSTS_SECONDS = 3600
