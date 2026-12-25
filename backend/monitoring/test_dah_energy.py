from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from django.contrib.auth.models import User
from django.db import OperationalError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from . import dah_energy, telemetry
from .management.commands.run_polling import Command
from .models import DahEnergyState, Inverter, InverterData
from .views import InverterViewSet


def counters(p=19665, buy=291, sell=8823, use=234):
    return dict(production_counter=p, total_energy_buy=buy,
                total_energy_sell=sell, total_consumption_energy=use)


@override_settings(TIME_ZONE='Asia/Tashkent')
class DahEnergyTests(TestCase):
    def setUp(self):
        self.inv = Inverter.objects.create(
            user=User.objects.create(username='owner'), name='DAH',
            serial_number='123', ip_address='127.0.0.1', config_name=dah_energy.CONFIG)
        self.start = datetime(2026, 12, 24, 19, tzinfo=dt_timezone.utc)

    def read(self, minutes, **kw):
        return dah_energy.daily_totals(
            self.inv.pk, self.start + timedelta(minutes=minutes), counters(**kw))

    def test_live_trace_and_local_midnight(self):
        self.read(-1, p=19664)
        self.assertEqual(self.read(0)['daily_production'], 0)
        self.assertEqual(self.read(573, p=19666)['daily_export'], 0)
        sample = self.read(1050, p=19676, sell=8834)
        self.assertEqual(sample, dict(daily_production=11, daily_export=11,
                                     daily_import=0, daily_consumption=0,
                                     daily_quality='midnight'))
        self.assertEqual(self.read(1440, p=19676, sell=8834)['daily_export'], 0)

    def test_short_outage_around_midnight(self):
        self.read(-3)
        value = self.read(4, buy=292, use=236)
        self.assertEqual(value['daily_quality'], 'estimated')
        self.assertEqual(value['daily_import'], 1)
        self.assertEqual(value['daily_consumption'], 2)

    def test_long_gap_and_multiple_days_do_not_carry_over(self):
        self.read(-1)
        self.assertEqual(self.read(300, p=19700)['daily_production'], 0)
        value = self.read(400, p=19705)
        self.assertEqual(value['daily_quality'], 'partial')
        self.assertEqual(value['daily_production'], 5)
        self.assertEqual(self.read(4324, p=19900)['daily_production'], 0)

    def test_first_install_uses_available_midnight_counters_only(self):
        old = counters()
        del old['production_counter']
        old.update(daily_export=1.1, daily_production=1.18)
        InverterData.objects.create(inverter=self.inv, timestamp=self.start, raw_metrics=old)
        value = self.read(600, sell=8834, p=19676)
        self.assertEqual(value['daily_production'], 0)
        self.assertEqual(value['daily_export'], 11)
        self.assertEqual(value['daily_quality'], 'partial')

    def test_reset_keeps_prior_energy_and_other_counters(self):
        self.read(0)
        self.read(60, p=19670)
        self.read(65, p=0, sell=8824)
        value = self.read(70, p=2, sell=8825)
        self.assertEqual(value['daily_production'], 7)
        self.assertEqual(value['daily_export'], 2)
        self.assertEqual(value['daily_quality'], 'partial')
        self.assertEqual(self.read(70, p=2, sell=8825), value)

    def test_stale_poll_cannot_roll_state_back(self):
        self.read(0)
        self.read(30, p=19668)
        with self.assertRaises(ValueError):
            self.read(10)
        self.assertEqual(self.read(40, p=19669)['daily_production'], 4)

    def poll(self, when, metrics):
        cmd = Command()
        cmd.buckets, cmd.timeout, cmd.executor = {}, 5, None
        cmd.broadcast = AsyncMock()
        mapping = {'daily_production': 'daily_production'}
        with patch.object(cmd, '_read_blocking', return_value=(metrics, mapping)), \
                patch.object(timezone, 'now', return_value=when), \
                patch.object(telemetry, 'checkpoint') as checkpoint, \
                patch.object(telemetry, 'publish_latest') as latest:
            async_to_sync(cmd.poll_single_inverter)(self.inv)
        sample = latest.call_args.args[1]
        self.assertEqual(sample['raw_metrics'], checkpoint.call_args.args[3])
        self.assertEqual(sample['raw_metrics'], cmd.broadcast.await_args.kwargs['metrics'])
        return sample

    def test_new_worker_after_crash_before_first_flush(self):
        self.poll(self.start, counters())
        self.assertFalse(InverterData.objects.exists())
        sample = self.poll(self.start + timedelta(seconds=25), counters(p=19666))
        self.assertEqual(sample['daily_production'], 1)
        self.assertEqual(DahEnergyState.objects.count(), 1)

    def test_database_outage_keeps_power_and_catches_up(self):
        self.poll(self.start, counters())
        with patch.object(dah_energy, 'daily_totals', side_effect=OperationalError), \
                patch('monitoring.management.commands.run_polling.close_old_connections'), \
                self.assertLogs(Command.__module__, 'ERROR'):
            sample = self.poll(self.start + timedelta(minutes=5),
                               dict(counters(p=19666), pv_total_power=2200))
        self.assertEqual(sample['raw_metrics']['pv_total_power'], 2200)
        self.assertNotIn('daily_production', sample)
        sample = self.poll(self.start + timedelta(minutes=10), counters(p=19667))
        self.assertEqual(sample['daily_production'], 2)

    def test_midday_restore_prefers_today_over_yesterdays_last_minute(self):
        for offset, p in [(-1, 19664), (0, 19665)]:
            InverterData.objects.create(inverter=self.inv, raw_metrics=counters(p=p),
                                        timestamp=self.start + timedelta(minutes=offset))
        value = self.read(600, p=19676)
        self.assertEqual(value['daily_production'], 11)
        self.assertEqual(value['daily_quality'], 'midnight')

    def test_deye_passthrough(self):
        self.inv.config_name = 'deye_sun-6k-sg05lp1-eu'
        metrics = dict(daily_production=3.1, daily_export=2.8)
        self.assertEqual(self.poll(self.start, metrics.copy())['raw_metrics'], metrics)
        self.assertFalse(DahEnergyState.objects.exists())

    def test_stats_do_not_mix_legacy_totals(self):
        now = timezone.now()
        InverterData.objects.create(inverter=self.inv, timestamp=now - timedelta(minutes=1),
                                    daily_production=99, raw_metrics={'daily_export': 123})
        metrics = dict(counters(), daily_quality='partial', daily_consumption=2,
                       daily_import=1, daily_export=4)
        InverterData.objects.create(inverter=self.inv, timestamp=now,
                                    daily_production=5, raw_metrics=metrics)
        request = APIRequestFactory().get('/stats/')
        force_authenticate(request, self.inv.user)
        response = InverterViewSet.as_view({'get': 'stats'})(request, pk=self.inv.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual([response.data[0]['total_' + k] for k in
                          ('production', 'consumption', 'export', 'import')], [5, 2, 4, 1])
