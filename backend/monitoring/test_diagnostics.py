from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from .diagnostics import journal, pending_telegram_events, record
from .models import DiagnosticEvent, Inverter
from .views import InverterViewSet


class DiagnosticTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create(username='owner')
        self.inv = Inverter.objects.create(user=self.user, serial_number='123',
                                           name='DAH', ip_address='127.0.0.1')
        self.now = timezone.now()

    def sample(self, seconds, **metrics):
        return record(self.inv.pk, metrics, self.now + timedelta(seconds=seconds))

    def test_duplicate_restart_recovery_and_recurrence(self):
        first = self.sample(0, battery_fault_flags=16)
        self.assertEqual(first, self.sample(10, battery_fault_flags=16))
        self.sample(20, battery_fault_flags=0)
        self.sample(30, battery_fault_flags=0)
        self.sample(40, battery_fault_flags=16)
        events = pending_telegram_events()
        self.assertEqual([e['type'] for e in events],
                         ['diagnostic.raised', 'diagnostic.recovered', 'diagnostic.raised'])
        self.assertEqual(events[1]['incident_id'], first)
        self.assertEqual(events[0]['mask'], '0x0010')
        self.assertEqual(events[0]['bit'], 4)
        self.assertEqual(journal(self.inv)['active'], [events[2]])
        self.assertEqual(pending_telegram_events(), events)
        DiagnosticEvent.objects.filter(pk=first).update(telegram_sent_at=self.now)
        self.assertEqual(pending_telegram_events(), events[1:])

    def test_missing_invalid_and_old_samples_do_not_recover(self):
        self.sample(10, battery_fault_flags=16)
        for value in [None, '0', -1, 65536, False]:
            self.sample(20, battery_fault_flags=value)
        self.sample(30, battery_alarm_flags=0)
        self.sample(0, battery_fault_flags=0)
        self.assertEqual(len(journal(self.inv)['active']), 1)
        self.assertEqual(DiagnosticEvent.objects.count(), 1)

    def test_bits_are_independent(self):
        self.sample(0, battery_alarm_flags=16, battery_fault_flags=17)
        self.sample(10, battery_alarm_flags=0, battery_fault_flags=16)
        data = journal(self.inv)
        self.assertEqual(len(data['events']), 5)
        self.assertEqual([(e['severity'], e['bit']) for e in data['active']], [('fault', 4)])

    def test_deye_word_boundaries_and_independent_recovery(self):
        self.sample(0, deye_flags_101=1, deye_flags_102=32768,
                    deye_flags_103=32769, deye_flags_104=3,
                    deye_flags_105=1, deye_flags_106=32768)
        initial = {e['code']: e for e in journal(self.inv)['active']}
        self.assertEqual(set(initial), {'R101.0', 'R102.15', 'F01', 'F16', 'F17',
                                        'F18', 'F33', 'F64'})
        self.assertEqual(initial['R102.15']['severity'], 'warning')
        self.assertEqual(initial['F18']['register'], 104)
        self.assertEqual(initial['F64']['mask'], '0x8000')
        self.sample(10, deye_flags_104=1)
        self.sample(20, deye_flags_104=1)
        result = journal(self.inv)
        self.assertEqual(len(result['active']), 7)
        self.assertEqual(len(result['events']), 9)
        closed = result['events'][0]
        self.assertEqual(closed['type'], 'diagnostic.recovered')
        self.assertEqual(closed['incident_id'], initial['F18']['id'])
        self.assertEqual(closed['code'], 'F18')

    def test_owner_only_and_cursor(self):
        def get(user, params):
            req = APIRequestFactory().get('/', params)
            force_authenticate(req, user=user)
            return InverterViewSet.as_view({'get': 'diagnostics'})(req, pk=self.inv.pk)

        self.sample(0, battery_fault_flags=16)
        self.sample(1, battery_fault_flags=0)
        self.assertEqual(get(User.objects.create(username='other'), {}).status_code, 404)
        self.assertEqual(get(self.user, {'before': 'invalid'}).status_code, 400)
        data = get(self.user, {}).data
        self.assertEqual(data['active'], [])
        self.assertEqual(get(self.user, {'before': data['events'][0]['id']}).data['events'],
                         data['events'][1:])
