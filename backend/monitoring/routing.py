from . import consumers
from django.urls import path
websocket_urlpatterns = [
    path('ws/inverter/<int:inverter_id>/', consumers.InverterConsumer.as_asgi()), #type: ignore
]