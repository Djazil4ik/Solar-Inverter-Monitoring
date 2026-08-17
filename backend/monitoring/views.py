from django.shortcuts import render
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from datetime import timedelta
from django.db.models import Max

from .models import Inverter, InverterData, EnergyStats
from .serializers import InverterSerializer, InverterDataSerializer, EnergyStatsSerializer


class InverterViewSet(viewsets.ModelViewSet):
    serializer_class = InverterSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Inverter.objects.filter(user=self.request.user)

    def perform_create(self, serializer):
        # Опрос подхватывается автоматически: run_polling читает
        # is_active=True из БД на каждой итерации своего цикла (每 10с),
        # так что отдельный запуск опроса здесь не нужен.
        serializer.save(user=self.request.user)

    @action(detail=True, methods=['get'])
    def realtime(self, request, pk=None):
        """Получение последних данных"""
        inverter = self.get_object()
        latest_data = InverterData.objects.filter(inverter=inverter).first()

        if latest_data:
            serializer = InverterDataSerializer(latest_data)
            return Response(serializer.data)
        return Response({'detail': 'No data available'}, status=404)

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        """Получение исторических данных"""
        inverter = self.get_object()
        hours = int(request.query_params.get('hours', 24))

        since = timezone.now() - timedelta(hours=hours)
        data = InverterData.objects.filter(
            inverter=inverter,
            timestamp__gte=since
        ).order_by('timestamp')

        serializer = InverterDataSerializer(data, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def stats(self, request, pk=None):
        inverter = self.get_object()
        days = int(request.query_params.get('days', 7))

        stats_queryset = EnergyStats.objects.filter(
            inverter=inverter).order_by('-date')[:days]

        if stats_queryset.exists():
            serializer = EnergyStatsSerializer(stats_queryset, many=True)
            return Response(serializer.data)

        # Таблица EnergyStats ещё не наполнена -- собираем то же самое
        # "на лету" за сегодня из InverterData, включая реальные
        # суточные счётчики инвертора из raw_metrics (не все модели их
        # отдают: daily_export/total_consumption_energy сейчас есть у
        # DAH Solar, у остальных будет 0 пока не добавишь эти регистры
        # в их конфиги тоже).
        today = timezone.now().date()
        today_data = InverterData.objects.filter(
            inverter=inverter, timestamp__date=today
        )

        aggregates = today_data.aggregate(prod=Max('daily_production'))

        # daily_export и total_consumption_energy лежат внутри JSONField
        # raw_metrics, а не отдельными колонками -- берём последнюю
        # запись за сегодня и читаем прямо из её raw_metrics в Python,
        # т.к. это уже готовый суточный счётчик самого инвертора
        # (не нужно и нельзя пересуммировать по записям).
        latest_today = today_data.order_by('-timestamp').first()
        raw = (latest_today.raw_metrics or {}) if latest_today else {}

        daily_production = aggregates['prod'] or 0
        daily_export = raw.get('daily_export', 0) or 0
        # На однофазниках потребление дома отдельно не считается --
        # используем то, что реально пришло, без выдуманного *0.8.
        daily_consumption = raw.get('total_consumption_energy', 0) or 0

        return Response([{
            "date": today.isoformat(),
            "total_production": daily_production,
            "total_consumption": daily_consumption,
            "total_export": daily_export,
            "total_import": 0.0,  # daily_import ещё не подтверждён ни на одной модели
            "revenue": 0.0
        }])
  