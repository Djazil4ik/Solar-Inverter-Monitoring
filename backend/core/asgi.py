# asgi.py (в корневой папке проекта, рядом с settings.py)
import os
import django
from django.core.asgi import get_asgi_application

# 1. Устанавливаем настройки
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings') # проверь имя проекта!
django.setup()

# 2. Импортируем остальное ПОСЛЕ django.setup()
from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
import monitoring.routing 

application = ProtocolTypeRouter({
    "http": get_asgi_application(),
    "websocket": URLRouter(monitoring.routing.websocket_urlpatterns)
})