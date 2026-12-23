from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TransactionTestCase
from django.utils import timezone

from .diagnostics import record
from .models import Inverter, TelegramDelivery, TelegramSubscription
from .telegram_delivery import claim, finish, notification


class DeliveryTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user('owner')
        self.other = User.objects.create_user('other')
        self.inv = Inverter.objects.create(user=self.user, name='DAH', serial_number='1',
                                           ip_address='127.0.0.1')
        self.sub = TelegramSubscription.objects.create(user=self.user, telegram_id=11)
        TelegramSubscription.objects.create(user=self.other, telegram_id=33)
        self.now = timezone.now() + timedelta(seconds=1)

    def sample(self, seconds, **metrics):
        record(self.inv.pk, metrics, self.now + timedelta(seconds=seconds))

    def test_transition_snapshot_retry_and_order(self):
        self.sample(0, battery_fault_flags=16, battery_temp=-0.3)
        self.sample(1, battery_fault_flags=16)
        self.sample(65, battery_fault_flags=0, battery_temp=2)
        self.assertEqual(TelegramDelivery.objects.count(), 2)
        first = claim()
        self.assertIn('0x0010', notification(first))
        self.assertIn('-0,3 °C', notification(first))
        self.assertIsNone(claim())
        finish(first, 'retry', 40)
        self.assertIsNone(claim())
        TelegramDelivery.objects.filter(pk=first.pk).update(next_attempt=timezone.now())
        retry = claim()
        self.assertEqual(retry.attempts, 2)
        finish(retry, 'sent')
        recovery = claim()
        self.assertIn('1 мин 5 с', notification(recovery))
        self.assertIn('2 °C', notification(recovery))
        finish(recovery, 'sent')
        self.assertIsNone(claim())

    def test_multiple_recipients_and_crash(self):
        TelegramSubscription.objects.create(user=self.user, telegram_id=22)
        self.sample(0, deye_flags_104=2)
        row = claim()
        self.assertIn('F18', notification(row))
        other = claim()
        self.assertEqual({11, 22}, {row.subscription.telegram_id, other.subscription.telegram_id})
        finish(other, 'sent')
        TelegramDelivery.objects.filter(pk=row.pk).update(next_attempt=timezone.now())
        self.assertEqual(claim().pk, row.pk)

    def test_access_revoked(self):
        self.sample(0, deye_flags_101=1)
        self.assertIn('Предупреждение', notification(TelegramDelivery.objects.get()))
        self.inv.user = self.other
        self.inv.save()
        self.assertIsNone(claim())
        self.assertTrue(TelegramDelivery.objects.get().cancelled)
        self.sub.delete()
        self.assertFalse(TelegramDelivery.objects.exists())

    def test_no_backfill_but_existing_incident_recovers(self):
        self.sample(-60, battery_fault_flags=16)
        self.assertFalse(TelegramDelivery.objects.exists())
        self.sample(5, battery_fault_flags=0)
        self.assertIn('Ошибка устранена', notification(claim()))

    def test_preferences_cancel_pending_and_isolate_recipients(self):
        from .telegram_journal import preferences
        other = TelegramSubscription.objects.create(user=self.user, telegram_id=22)
        self.sample(0, battery_alarm_flags=1, battery_fault_flags=16)
        action = f'pref:{self.sub.pk}:warning:0'
        preferences(22, action)
        other.refresh_from_db()
        self.assertTrue(other.notify_warning)
        preferences(11, action)
        preferences(11, action)
        self.sample(5, battery_alarm_flags=0, battery_fault_flags=0)
        pending = TelegramDelivery.objects.filter(cancelled=False)
        self.assertEqual(pending.filter(subscription=other).count(), 4)
        self.assertEqual(pending.filter(subscription=self.sub).count(), 2)
        preferences(11, f'pref:{self.sub.pk}:recovery:0')
        self.assertEqual(pending.filter(subscription=self.sub).count(), 1)
        preferences(11, f'pref:{self.sub.pk}:warning:1')
        self.assertEqual(pending.filter(subscription=self.sub).count(), 1)
        self.sample(10, battery_alarm_flags=1)
        self.sample(15, battery_alarm_flags=0)
        self.assertEqual(pending.filter(subscription=self.sub).count(), 2)
        self.assertEqual(self.inv.diagnosticevent_set.count(), 6)

    def test_journal_permissions_and_paging(self):
        from .telegram_journal import journal_page, DENIED
        for i in range(10):
            self.sample(i, deye_flags_104=2 if i % 2 == 0 else 0)
        key = f'log:all:{self.inv.pk}:0'
        self.assertEqual(journal_page(33, key), DENIED)
        self.assertEqual(journal_page(11, key.replace('all', 'bad')), DENIED)
        self.assertNotIn('F18', journal_page(33, 'log:all:0:0')[0])
        self.assertNotIn('F18', journal_page(11, 'log:active:0:0')[0])
        page, rows = journal_page(11, key)
        self.assertEqual(page.count('F18'), 6)
        self.assertIn('0:00:01', page)
        older, nav = journal_page(11, rows[0][0][1])
        self.assertEqual(older.count('F18'), 4)
        self.assertEqual(journal_page(11, nav[0][0][1])[0], page)
        self.sample(11, deye_flags_104=2)
        self.assertIn('F18', journal_page(11, 'log:active:0:0')[0])
        self.sub.delete()
        self.assertEqual(journal_page(11, key), DENIED)
