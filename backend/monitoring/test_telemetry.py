import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework_simplejwt.tokens import AccessToken

from . import telemetry
from .management.commands import run_polling
from .models import Inverter, InverterData
from .routing import websocket_urlpatterns
from .views import InverterViewSet


class TelemetryTests(SimpleTestCase):
    def test_power_mean_and_last_valid_counters(self):
        result = telemetry.aggregate([
            dict(grid_power=-20, battery_soc=50, daily_production=9),
            dict(grid_power=10, battery_soc=0, daily_production=0),
            dict(grid_power=None, battery_soc=None, daily_production=None),
        ])
        self.assertEqual(result, dict(grid_power=-5, battery_soc=0, daily_production=0))

    @patch.object(telemetry, 'client')
    def test_latest_expires_at_45_seconds(self, client):
        now = timezone.now()
        sample = dict(inverter=7, timestamp=now.isoformat(), raw_metrics={})
        telemetry.publish_latest(7, sample)
        call = client.return_value.set.call_args
        self.assertEqual(call.kwargs['ex'], 45)
        client.return_value.get.return_value = call.args[1]
        self.assertEqual(telemetry.latest(7, now + timedelta(seconds=44)), sample)
        self.assertIsNone(telemetry.latest(7, now + timedelta(seconds=45)))
        self.assertIsNone(telemetry.latest(8, now))

    async def test_no_catch_up_burst(self):
        for elapsed, delay in [(0.5, 9.5), (9.9, 5), (10, 10), (22.37, 10)]:
            with self.subTest(elapsed=elapsed), patch.object(run_polling, 'time') as clock:
                clock.monotonic.side_effect = [0, elapsed]
                cmd = run_polling.Command()
                cmd.interval, cmd.verbosity = 10, 0
                cmd.current, cmd.stop = {1: object()}, asyncio.Event()
                cmd.poll_single_inverter = AsyncMock()
                cmd.sleep_or_stop = AsyncMock(side_effect=lambda _: cmd.stop.set())
                await cmd.worker(1)
                cmd.sleep_or_stop.assert_awaited_once_with(delay)


@override_settings(CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class PipelineTests(TransactionTestCase):
    def setUp(self):
        self.owner = User.objects.create(username='owner')
        self.other = User.objects.create(username='other')
        self.inv = Inverter.objects.create(user=self.owner, name='test',
                                           serial_number='123', ip_address='127.0.0.1')
        self.minute = timezone.now().replace(second=0, microsecond=0)
        self.key = (self.inv.pk, self.minute)
        self.mapping = {'grid_power': 'grid_power', 'battery_soc': 'battery_soc'}
        self.first = {self.minute.isoformat(): dict(grid_power=-10, battery_soc=41)}
        self.last = {(self.minute + timedelta(seconds=30)).isoformat():
                     dict(grid_power=40, battery_soc=45)}

    def worker(self, samples):
        cmd = run_polling.Command()
        cmd.buckets = {self.key: (samples, self.mapping)}
        cmd.broadcast = AsyncMock()
        return cmd

    @patch.object(telemetry, 'forget')
    @patch.object(telemetry, 'recover')
    def test_shutdown_then_recovery_sends_only_closed_minute(self, recover, forget):
        cmd = self.worker(self.first)
        recover.return_value = self.first.copy(), self.mapping
        async_to_sync(cmd.flush_minutes)(self.minute, final=True)
        cmd.broadcast.assert_not_awaited()
        forget.assert_not_called()
        self.assertEqual(InverterData.objects.get().grid_power, -10)
        cmd = self.worker(self.last)
        recover.return_value = {**self.first, **self.last}, self.mapping
        async_to_sync(cmd.flush_minutes)(self.minute + timedelta(minutes=1))
        cmd.broadcast.assert_awaited_once()
        forget.assert_called_once_with(*self.key)
        row = InverterData.objects.get()
        self.assertEqual((row.timestamp, row.grid_power, row.battery_soc), (self.minute, 15, 45))

    @patch.object(telemetry, 'forget')
    @patch.object(telemetry, 'recover')
    def test_crash_checkpoint_only_and_retry(self, recover, forget):
        cmd = self.worker({})
        cmd.buckets[self.key] = ({}, {})
        recover.side_effect = lambda *_: ({**self.first, **self.last}, self.mapping)
        flush = async_to_sync(cmd.flush_minutes)
        later = self.minute + timedelta(minutes=1)
        with patch.object(cmd, '_save_entry', side_effect=RuntimeError), self.assertLogs(
                run_polling.logger, level='ERROR'):
            flush(later)
        forget.assert_not_called()
        self.assertIn(self.key, cmd.buckets)
        flush(later)
        self.assertEqual(InverterData.objects.get().grid_power, 15)
        self.assertFalse(cmd.buckets)
        forget.assert_called_once_with(*self.key)

    def realtime(self, user):
        req = APIRequestFactory().get('/')
        force_authenticate(req, user=user)
        return InverterViewSet.as_view({'get': 'realtime'})(req, pk=self.inv.pk)

    @patch.object(telemetry, 'latest', return_value=None)
    def test_offline_fallback_and_ownership(self, latest):
        self.assertEqual(self.realtime(self.other).status_code, 404)
        latest.assert_not_called()
        self.assertFalse(self.realtime(self.owner).data['online'])
        InverterData.objects.create(inverter=self.inv, grid_power=12)
        data = self.realtime(self.owner).data
        self.assertFalse(data['online'])
        self.assertEqual(data['grid_power'], 12)

    async def test_socket_rejects_invalid_and_foreign_tokens(self):
        for token, code in [('invalid', 4401), (str(AccessToken.for_user(self.other)), 4403)]:
            ws = WebsocketCommunicator(URLRouter(websocket_urlpatterns),
                                       f'/ws/inverter/{self.inv.pk}/')
            try:
                self.assertTrue((await ws.connect())[0])
                await ws.send_json_to({'type': 'auth', 'token': token})
                self.assertEqual((await ws.receive_output())['code'], code)
            finally:
                await ws.disconnect()
