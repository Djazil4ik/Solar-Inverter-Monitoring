from unittest.mock import patch

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from .models import Inverter, TelegramLink, TelegramSubscription
from .telegram_links import devices, redeem


class TelegramTests(APITestCase):
    def setUp(self):
        self.owner = User.objects.create_user('owner')
        self.other = User.objects.create_user('other')
        self.client.force_authenticate(self.owner)
        redis = patch('monitoring.telegram_links.client')
        self.redis = redis.start().return_value
        self.addCleanup(redis.stop)
        self.redis.get.return_value = b'solar_test_bot'

    def issue(self):
        response = self.client.post('/api/telegram/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertTrue(response.data['url'].startswith('https://t.me/solar_test_bot?start='))
        return response.data['url'].split('=')[1]

    def test_single_use_and_expiration(self):
        old, new = self.issue(), self.issue()
        self.assertFalse(redeem(old, 123))
        self.assertNotEqual(TelegramLink.objects.get().digest, new)
        self.assertTrue(redeem(new, 123))
        self.assertFalse(redeem(new, 456))
        expired = self.issue()
        TelegramLink.objects.update(expires_at=timezone.now())
        self.assertFalse(redeem(expired, 456))

    def test_permissions_and_bot_offline(self):
        self.redis.get.return_value = None
        self.assertEqual(self.client.post('/api/telegram/').status_code, 503)
        self.client.force_authenticate(None)
        self.assertEqual(self.client.post('/api/telegram/').status_code, 401)
        self.assertEqual(self.client.get('/api/telegram/').status_code, 401)

    def test_isolation_and_revocation(self):
        Inverter.objects.create(ip_address='127.0.0.1', user=self.owner, name='mine', serial_number='1')
        Inverter.objects.create(ip_address='127.0.0.1', user=self.other, name='private', serial_number='2')
        Inverter.objects.create(ip_address='127.0.0.1', user=self.owner, name='inactive', serial_number='3', is_active=False)
        for ident in (123, 456):
            self.assertTrue(redeem(self.issue(), ident))
            self.assertEqual([row[1] for row in devices(ident)], ['mine'])
        self.assertEqual(len(self.client.get('/api/telegram/').data), 2)
        pk = TelegramSubscription.objects.get(telegram_id=123).pk
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get('/api/telegram/').data, [])
        self.assertFalse(redeem(self.issue(), 123))
        self.assertEqual(self.client.delete(f'/api/telegram/{pk}/').status_code, 404)
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.delete(f'/api/telegram/{pk}/').status_code, 204)
        self.assertIsNone(devices(123))
        User.objects.filter(pk=self.owner.pk).update(is_active=False)
        self.assertIsNone(devices(456))


class CardTests(APITestCase):
    def setUp(self):
        from .telegram_cards import screen
        self.screen = screen
        self.owner = User.objects.create_user('viewer')
        TelegramSubscription.objects.create(user=self.owner, telegram_id=88)
        self.device = Inverter.objects.create(user=self.owner, name='Deye', serial_number='23',
                                               ip_address='127.0.0.1', config_name='deye_sun-5k')
        self.action = f'card:{self.device.pk}'
        cache = patch('monitoring.telemetry.client')
        self.cache = cache.start().return_value
        self.cache.get.return_value = None
        self.addCleanup(cache.stop)

    def sample(self, age=0, **metrics):
        import json
        from datetime import timedelta
        self.cache.get.return_value = json.dumps({
            'timestamp': (timezone.now() - timedelta(seconds=age)).isoformat(),
            'inverter': self.device.pk, 'raw_metrics': metrics,
        })
        return self.screen(88, self.action)[1]

    def test_ttl_and_recovery(self):
        text = self.sample(45, pv_total_power=500)
        self.assertIn('OFFLINE', text)
        self.assertNotIn('500', text)
        self.cache.get.return_value = None
        self.assertIn('OFFLINE', self.screen(88, self.action)[1])
        text = self.sample(pv_total_power=0, pv2_voltage=211, battery_power=0, grid_power=-55)
        self.assertIn('0 Вт', text)
        self.assertIn('PV2', text)
        self.assertIn('Экспорт (оценка)', text)
        for hidden in ('PV1', 'АКБ', 'Нагрузка', 'OFFLINE'):
            self.assertNotIn(hidden, text)

    def test_hybrid_metrics(self):
        text = self.sample(pv1_power=12, pv2_power=34, battery_soc=92, battery_power=-50,
                           battery_status='charging', load_power=0, grid_power=42)
        for field in ('PV1', 'PV2', '92 %', 'Заряд  50 Вт', 'Импорт', 'Нагрузка'):
            self.assertIn(field, text)
        text = self.sample(grid_l1_voltage=211, grid_l2_voltage=212, grid_l3_voltage=213,
                           battery_temp=6553.3, battery_soc=80, battery_soh=100)
        for field in ('L1', 'L2', 'L3', 'SOH', 'нет данных'):
            self.assertIn(field, text)
        self.assertNotIn('6553', text)

    def test_revoked_and_foreign_callbacks(self):
        foreign = Inverter.objects.create(user=User.objects.create_user('another'),
                                          serial_number='24', ip_address='127.0.0.1')
        self.assertIsNone(self.screen(88, f'card:{foreign.pk}')[1])
        self.cache.get.assert_called_once_with(f'solar:latest:{self.device.pk}')
        TelegramSubscription.objects.all().delete()
        self.assertEqual(self.screen(88, self.action), (None, None))
