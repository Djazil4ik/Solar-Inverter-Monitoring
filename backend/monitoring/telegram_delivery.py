"""Durable FIFO delivery per Telegram subscription, independent of Redis."""
from datetime import timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone

from .diagnostics import SOURCES, payload
from .models import DiagnosticEvent, TelegramDelivery
from .telegram_cards import number


def notification(delivery):
    event = delivery.event
    info = payload(event)
    warning = info['severity'] == 'warning'
    if event.opening_id:
        title = '🟢 Предупреждение снято' if warning else '🟢 Ошибка устранена'
    else:
        title = '🟠 Предупреждение' if warning else '🔴 Возникла ошибка'
    code = info.get('code') or f"BMS · {info['mask']} · бит {event.bit}"
    lines = [title, event.inverter.name, code, '']
    if event.opening_id:
        start = event.opening.observed_at
        seconds = int((event.observed_at - start).total_seconds())
        hours, rest = divmod(seconds, 3600)
        lines.append(f'Начало: {timezone.localtime(start):%d.%m.%Y %H:%M:%S}')
        lines.append(f'Восстановление: {timezone.localtime(event.observed_at):%d.%m.%Y %H:%M:%S}')
        lines.append(f'Длительность: {hours} ч {rest // 60} мин {rest % 60} с')
    else:
        lines.append(f'Начало: {timezone.localtime(event.observed_at):%d.%m.%Y %H:%M:%S}')
    lines.append('Время Ташкента')
    for key, label, unit in [('battery_soc', 'Заряд АКБ', '%'), ('battery_temp', 'АКБ', '°C'),
                             ('battery_voltage', 'Напряжение АКБ', 'В'), ('inverter_temp', 'Инвертор', '°C')]:
        if key in delivery.snapshot:
            lines.append(f'{label}: {number(delivery.snapshot[key], unit)}')
    return '\n'.join(lines)


@transaction.atomic
def claim():
    now = timezone.now()
    pending = TelegramDelivery.objects.filter(sent_at=None, cancelled=False)
    earlier = pending.filter(subscription_id=OuterRef('subscription_id'), pk__lt=OuterRef('pk'))
    row = (pending.filter(next_attempt__lte=now).filter(~Exists(earlier))
           .select_related('subscription__user', 'event__inverter', 'event__opening')
           .select_for_update(of=('self',), skip_locked=True).order_by('next_attempt', 'pk').first())
    if not row:
        return None
    sub, inv = row.subscription, row.event.inverter
    if (not sub.user.is_active or not inv.is_active or inv.user_id != sub.user_id
            or not sub.accepts(SOURCES[row.event.source], row.event.opening_id is not None)):
        row.cancelled = True
        row.save(update_fields=['cancelled'])
        return None
    row.attempts += 1
    # A crashed sender releases its claim automatically after the network timeout.
    row.next_attempt = now + timedelta(seconds=90)
    row.save(update_fields=['attempts', 'next_attempt'])
    return row


@transaction.atomic
def finish(row, result, delay=0):
    current = TelegramDelivery.objects.filter(pk=row.pk, attempts=row.attempts, sent_at=None)
    if result == 'retry':
        backoff = min(300, 3 * 2 ** min(row.attempts - 1, 7))
        current.update(next_attempt=timezone.now() + timedelta(seconds=max(delay, backoff)))
    elif result == 'cancel':
        current.update(cancelled=True)
    elif result == 'sent':
        now = timezone.now()
        if current.update(sent_at=now):
            DiagnosticEvent.objects.filter(pk=row.event_id, telegram_sent_at=None).update(telegram_sent_at=now)
