"""Owner-scoped Telegram journal and per-recipient notification preferences."""
import re

from django.db import transaction
from django.utils import timezone

from .diagnostics import SOURCES, active, payload
from .models import DiagnosticEvent, Inverter, TelegramDelivery, TelegramSubscription

LABELS = {'fault': 'Ошибки', 'warning': 'Предупреждения', 'recovery': 'Восстановления'}
PAGE = 6
BACK = [('← К списку', 'refresh')]
DENIED = ('Нет доступа. Откройте /start заново.', [BACK])


@transaction.atomic
def preferences(telegram_id, action):
    sub = TelegramSubscription.objects.select_for_update().filter(
        telegram_id=telegram_id, user__is_active=True,
    ).first()
    if not sub:
        return DENIED
    if action != 'settings':
        match = re.fullmatch(r'pref:(\d+):(fault|warning|recovery):([01])', action)
        if not match or match[1] != str(sub.pk):
            return DENIED
        kind, enabled = match[2], match[3] == '1'
        field = f'notify_{kind}'
        setattr(sub, field, enabled)
        sub.save(update_fields=[field])
        if not enabled:
            pending = TelegramDelivery.objects.filter(subscription=sub, sent_at=None, cancelled=False)
            if kind == 'recovery':
                pending = pending.filter(event__opening__isnull=False)
            else:
                sources = [src for src, level in SOURCES.items() if level == kind]
                pending = pending.filter(event__source__in=sources)
            pending.update(cancelled=True)
    rows = []
    for kind, label in LABELS.items():
        enabled = getattr(sub, f'notify_{kind}')
        state = '✅' if enabled else '⬜'
        rows.append([(f'{state} {label}', f'pref:{sub.pk}:{kind}:{int(not enabled)}')])
    return ('🔔 Уведомления для этого чата\n\n'
            'Нажмите на строку, чтобы изменить настройку. Восстановления приходят только '
            'для включённых типов событий. Отключение отменяет ожидающие отправки. '
            'Все события остаются в журнале.', rows + [BACK])


def entry(event):
    data = payload(event)
    warning = data['severity'] == 'warning'
    code = data.get('code') or f"BMS {data['mask']} · бит {event.bit}"
    label = '🟠 Предупреждение' if warning else '🔴 Ошибка'
    when = timezone.localtime(event.observed_at)
    if event.opening_id:
        label = '🟢 Предупреждение снято' if warning else '🟢 Ошибка устранена'
        elapsed = int((event.observed_at - event.opening.observed_at).total_seconds())
        duration = f'{elapsed // 3600}:{elapsed // 60 % 60:02d}:{elapsed % 60:02d}'
        timing = f'{when:%d.%m.%y %H:%M:%S} · длилось {duration}'
    else:
        timing = f'Начало {when:%d.%m.%y %H:%M:%S}'
    return f'{label} · {code}\n{event.inverter.name}\n{timing}'


def journal_page(telegram_id, action):
    match = re.fullmatch(r'log:(active|all):(\d{1,18}):(-?\d{1,18})', action)
    if not match:
        return DENIED
    mode, target, cursor = match[1], int(match[2]), int(match[3])
    owner = TelegramSubscription.objects.filter(
        telegram_id=telegram_id, user__is_active=True,
    ).values_list('user_id', flat=True).first()
    if not owner:
        return DENIED
    devices = Inverter.objects.filter(user_id=owner, is_active=True)
    if target:
        devices = devices.filter(pk=target)
        if not devices.exists():
            return DENIED
    events = DiagnosticEvent.objects.filter(inverter__in=devices).select_related('inverter', 'opening')
    if mode == 'active':
        events = active(events)
    if cursor < 0:
        page = list(events.filter(pk__gt=-cursor).order_by('pk')[:PAGE])[::-1]
    else:
        subset = events.filter(pk__lt=cursor) if cursor else events
        page = list(subset.order_by('-pk')[:PAGE])
    title = 'Активные события' if mode == 'active' else 'История событий'
    text = [f'📋 {title} · Ташкент']
    if page:
        text.extend(entry(event) for event in page)
    else:
        text.append('Активных событий нет.' if mode == 'active' and not cursor else 'Нет записей.')
    rows = []
    nav = []
    if page and events.filter(pk__gt=page[0].pk).exists():
        nav.append(('← Новее', f'log:{mode}:{target}:{-page[0].pk}'))
    if page and events.filter(pk__lt=page[-1].pk).exists():
        nav.append(('Старее →', f'log:{mode}:{target}:{page[-1].pk}'))
    if nav:
        rows.append(nav)
    rows.append([('Активные', f'log:active:{target}:0'), ('История', f'log:all:{target}:0')])
    if target:
        rows.append([('← К инвертору', f'card:{target}'), ('Все инверторы', 'log:active:0:0')])
    rows.append(BACK)
    return '\n\n'.join(text), rows
