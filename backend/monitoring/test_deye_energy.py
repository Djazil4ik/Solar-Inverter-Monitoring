from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from . import deye_energy, telemetry
from .models import Inverter, InverterData
from .test_registers import reader
from .views import InverterViewSet


@override_settings(TIME_ZONE='Asia/Tashkent')
class DeyeEnergyTests(TestCase):
    def setUp(self):
        self.inv = Inverter.objects.create(
            user=User.objects.create(username='owner'), name='Deye',
            serial_number='2302024432', ip_address='127.0.0.1',
            config_name=deye_energy.HYBRID)
        self.midnight = datetime(2026, 12, 24, 19, tzinfo=timezone.utc)

    def add(self, minute, **data):
        InverterData.objects.create(
            inverter=self.inv, timestamp=self.midnight + timedelta(minutes=minute),
            daily_production=data.get('daily_production', 0), raw_metrics=data)

    def stats(self):
        req = APIRequestFactory().get('/stats/')
        force_authenticate(req, self.inv.user)
        with patch('monitoring.views.timezone.now', return_value=self.midnight + timedelta(hours=19)):
            response = InverterViewSet.as_view({'get': 'stats'})(req, pk=self.inv.pk)
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_hybrid_snapshot_and_midnight_reset(self):
        previous = dict(daily_production=9.9, daily_import=12.1, daily_export=6.9,
                        total_consumption_energy=15.1)
        self.add(-1, **previous)
        self.add(2, **previous)
        self.add(3, daily_production=0, daily_import=0, daily_export=0,
                 total_consumption_energy=0)
        self.add(176, daily_production=6553.5, daily_import=1.4)
        self.add(400, daily_production=6553.4, daily_import=2.8)
        self.assertEqual(self.stats()[0]['total_production'], 0)
        device = reader(deye_energy.HYBRID, {
            60: 86, 76: 63, 77: 54, 84: 95, 96: 45636, 97: 1, 108: 97})
        data = device.read_all()
        self.assertEqual(data['daily_production'], 9.7)
        self.assertEqual(data['total_production'], 11117.2)
        self.assertEqual(data['daily_consumption'], 9.5)
        self.assertEqual(telemetry.values(data, device.config['database_mapping'])['daily_production'], 9.7)
        self.add(1086, **data)
        today, yesterday = self.stats()
        self.assertEqual(today, dict(date='2026-12-25', total_production=9.7,
                                     total_consumption=9.5, total_export=5.4,
                                     total_import=6.3, revenue=0.0))
        self.assertEqual(yesterday['total_consumption'], 15.1)
        self.assertTrue(InverterData.objects.filter(daily_production=6553.5).exists())

    def test_string_startup_reset_and_lower_yield(self):
        self.inv.config_name = deye_energy.STRING
        self.inv.save()
        self.add(488, inverter_state=0, daily_production=0.9, daily_export=0.9)
        self.add(490, inverter_state=1, daily_production=0.9, daily_export=0.9)
        self.add(491, inverter_state=2, daily_production=0, daily_export=0)
        self.assertEqual(self.stats()[0]['total_export'], 0)
        self.add(800, inverter_state=2, daily_production=0.3, daily_export=0.3)
        self.add(900, inverter_state=0, daily_production=6553.5, daily_export=655.35)
        current = self.stats()[0]
        self.assertEqual(current['total_production'], 0.3)
        self.assertEqual(current['total_export'], 0.3)

    def test_last_valid_values_are_independent(self):
        self.add(800, daily_production=7, daily_import=4, daily_export=2,
                 total_consumption_energy=5)
        self.add(820, daily_production=6553.5, daily_import=4.5, daily_export=6553.5)
        self.add(830, daily_consumption=6, daily_import=6553.5)
        current = self.stats()[0]
        self.assertEqual([current[k] for k in ('total_production', 'total_import',
                                              'total_export', 'total_consumption')], [7, 4.5, 2, 6])

    def test_invalid_registers_do_not_hide_other_readings(self):
        for config, addresses in [(deye_energy.HYBRID, [76, 77, 84, 96, 97, 108]),
                                  (deye_energy.STRING, [60, 63, 64, 200, 201, 202])]:
            data = reader(config, {**dict.fromkeys(addresses, 65535), 101: 65535}).read_all()
            self.assertFalse(set(data) & {'daily_production', 'total_production',
                             'daily_import', 'daily_export', 'total_export', 'daily_consumption'})
            self.assertEqual(data['deye_flags_101'], 65535)
        data = reader(deye_energy.HYBRID, {60: 65535, 96: 65535, 97: 1, 108: 0}).read_all()
        self.assertEqual(data['total_production'], 13107.1)
        self.assertEqual(data['daily_production'], 0)
