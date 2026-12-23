#monitoring/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import InverterViewSet
from .telegram_links import TelegramLinks, TelegramDisconnect, MiniAppLogin

router = DefaultRouter()
router.register(r'inverters', InverterViewSet, basename='inverter')

urlpatterns = [
    path("telegram/auth/", MiniAppLogin.as_view()),
    path('telegram/', TelegramLinks.as_view()),
    path('telegram/<int:pk>/', TelegramDisconnect.as_view()),
    path('', include(router.urls)),
]