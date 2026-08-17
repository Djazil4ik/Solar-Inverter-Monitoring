#monitoring/urls.py
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import InverterViewSet

router = DefaultRouter()
router.register(r'inverters', InverterViewSet, basename='inverter')

urlpatterns = [
    path('', include(router.urls)),
]