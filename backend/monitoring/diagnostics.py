"""Inverter and BMS bit transitions and durable events for the Telegram worker."""
from django.db import close_old_connections, transaction

from .models import DiagnosticEvent, Inverter, TelegramDelivery, TelegramSubscription

DEYE_WORDS = {f'deye_flags_{addr}': addr for addr in range(101, 107)}
SOURCES = {
    'battery_fault_flags': 'fault',
    'battery_alarm_flags': 'warning',
    **{name: 'warning' if addr < 103 else 'fault' for name, addr in DEYE_WORDS.items()},
}


def deye_code(register, bit):
    # Fault numbers are one-based across four 16-bit words. Keep warning
    # positions explicit because warning labels differ between firmware versions.
    if register < 103:
        return f'R{register}.{bit}'
    return f'F{(register - 103) * 16 + bit + 1:02d}'


def masks(metrics):
    # A missing or malformed word cannot confirm recovery.
    return {key: metrics[key] for key in SOURCES
            if type(metrics.get(key)) is int and 0 <= metrics[key] <= 0xFFFF}


def active(events):
    return events.filter(opening__isnull=True, recovery__isnull=True)


def record(inverter_id, metrics, observed_at):
    words = masks(metrics)
    if not words:
        return None
    close_old_connections()
    try:
        with transaction.atomic():
            inverter = Inverter.objects.select_for_update().get(pk=inverter_id)
            events = DiagnosticEvent.objects.filter(inverter_id=inverter_id)
            latest = events.first()
            if latest and observed_at <= latest.observed_at:
                return latest.pk
            revision = latest.pk if latest else 0
            opened = {(e.source, e.bit): e for e in active(events)}
            created = []
            for source, word in words.items():
                for bit in range(16):
                    opening = opened.get((source, bit))
                    if bool(word & (1 << bit)) == (opening is not None):
                        continue
                    revision = DiagnosticEvent.objects.create(
                        inverter_id=inverter_id, source=source, bit=bit,
                        observed_at=observed_at, opening=opening,
                    ).pk
                    created.append((revision, SOURCES[source], opening is not None))
            if created and inverter.is_active:
                subscribers = TelegramSubscription.objects.select_for_update().filter(
                    user_id=inverter.user_id, user__is_active=True, linked_at__lte=observed_at,
                    telegram_id__gt=0,
                ).order_by('pk')
                snapshot = {key: metrics[key] for key in (
                    'battery_soc', 'battery_temp', 'battery_voltage', 'inverter_temp',
                ) if key in metrics}
                TelegramDelivery.objects.bulk_create([
                    TelegramDelivery(event_id=pk, subscription=sub, snapshot=snapshot)
                    for sub in subscribers for pk, severity, recovered in created
                    if sub.accepts(severity, recovered)
                ])
            return revision
    finally:
        close_old_connections()


def payload(event):
    register = DEYE_WORDS.get(event.source)
    return {
        **({'register': register, 'code': deye_code(register, event.bit)} if register else {}),
        'id': event.pk,
        'incident_id': event.opening_id or event.pk,
        'inverter_id': event.inverter_id,
        'type': 'diagnostic.recovered' if event.opening_id else 'diagnostic.raised',
        'severity': SOURCES[event.source],
        'source': event.source,
        'bit': event.bit,
        'mask': f'0x{1 << event.bit:04X}',
        'observed_at': event.observed_at.isoformat(),
    }


def pending_telegram_events(limit=100):
    """Read without consuming. The sender can deduplicate by event id."""
    events = DiagnosticEvent.objects.filter(telegram_sent_at__isnull=True).order_by('id')
    return [payload(e) for e in events[:limit]]


def journal(inverter, before=None):
    events = DiagnosticEvent.objects.filter(inverter=inverter)
    current = [payload(e) for e in active(events)]
    if before:
        events = events.filter(pk__lt=before)
    page = list(events[:51])
    return {'active': current, 'events': [payload(e) for e in page[:50]],
            'next_before': page[49].pk if len(page) > 50 else None}
