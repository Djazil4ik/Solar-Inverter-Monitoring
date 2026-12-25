from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from datetime import timedelta
from django.db.models import Max, FloatField
from django.db.models.functions import Cast, TruncDate
from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone

from . import dah_energy, deye_energy, diagnostics, telemetry
from .models import Inverter, InverterData
from .serializers import InverterSerializer, InverterDataSerializer


def _json_max(key: str):
    """Max of a numeric value stored inside InverterData.raw_metrics."""
    return Max(Cast(KeyTextTransform(key, 'raw_metrics'), FloatField()))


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
    def diagnostics(self, request, pk=None):
        inverter = self.get_object()
        before = request.query_params.get('before')
        if before is not None:
            try:
                before = int(before)
                if not 0 < before < 2**63:
                    raise ValueError
            except ValueError:
                return Response({'detail': 'Invalid event cursor'}, status=400)
        return Response(diagnostics.journal(inverter, before))

    @action(detail=True, methods=['get'])
    def realtime(self, request, pk=None):
        """Получение последних данных"""
        inverter = self.get_object()
        sample = telemetry.latest(inverter.pk, timezone.now()) if inverter.is_active else None
        if sample:
            return Response({**sample, 'online': True, 'ttl': telemetry.TTL})

        row = InverterData.objects.filter(inverter=inverter).first()
        payload = InverterDataSerializer(row).data if row else {
            'inverter': inverter.pk, 'timestamp': None, 'raw_metrics': {},
        }
        return Response({**payload, 'online': False, 'ttl': telemetry.TTL})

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
        """
        Daily energy stats for the last N local days, newest first
        (the frontend reverses the list to get chronological order).

        Built directly from InverterData, no EnergyStats table and no Celery.
        Deye devices can still report yesterday's totals after midnight
        or on startup. Use the last valid daily reading for these models.
        """
        inverter = self.get_object()
        try:
            days = int(request.query_params.get('days', 7))
        except ValueError:
            days = 7
        days = max(1, min(days, 90))

        # Midnight of the first day in the window, in settings.TIME_ZONE.
        # TruncDate below also works in that timezone, so both agree.
        start_of_today = timezone.localtime().replace(
            hour=0, minute=0, second=0, microsecond=0)
        since = start_of_today - timedelta(days=days - 1)

        history = InverterData.objects.filter(inverter=inverter, timestamp__gte=since)
        consumption_key = 'total_consumption_energy'
        if inverter.config_name == dah_energy.CONFIG:
            # Pre-upgrade DAH rows contain unrelated scaled counters. They must
            # not win MAX on the transition day or appear as valid daily stats.
            history = history.filter(raw_metrics__has_key='daily_quality')
            consumption_key = 'daily_consumption'

        if inverter.config_name in (deye_energy.STRING, deye_energy.HYBRID):
            rows = deye_energy.daily_rows(history, inverter.config_name)
        else:
            rows = (
                history
                .annotate(day=TruncDate('timestamp'))
                .values('day')
                .annotate(
                    production=Max('daily_production'),
                    imported=_json_max('daily_import'),
                    exported=_json_max('daily_export'),
                    consumption=_json_max(consumption_key),
                )
                # explicit: overrides Meta.ordering, which would break GROUP BY
                .order_by('-day')
            )

        return Response([
            {
                'date': r['day'].isoformat(),
                'total_production': round(r['production'] or 0, 1),
                'total_consumption': round(r['consumption'] or 0, 1),
                'total_export': round(r['exported'] or 0, 1),
                'total_import': round(r['imported'] or 0, 1),
                'revenue': 0.0,
            }
            for r in rows
        ])
