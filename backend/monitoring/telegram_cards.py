"""Read-only snapshots for the private Telegram menu."""
from datetime import datetime
from math import isfinite

from django.utils import timezone

from .telemetry import latest
from .telegram_links import devices


def number(value, unit):
    if type(value) not in (int, float) or not isfinite(value):
        return 'нет данных'
    if unit == '°C' and not -60 <= value <= 150:
        return 'нет данных'
    return f'{value or 0:.2f}'.rstrip('0').rstrip('.').replace('.', ',') + ' ' + unit


def card(device, sample):
    _, name, config = device
    m = (sample or {}).get('raw_metrics')
    if not isinstance(m, dict) or not m:
        return (f'⚪ {name} · OFFLINE\n\nНет свежих показаний. '
                'Нажмите «Обновить», чтобы проверить связь.')
    stamp = timezone.localtime(datetime.fromisoformat(sample['timestamp']))
    rows = [f'🟢 {name}', f'Замер {stamp:%d.%m %H:%M:%S} · Ташкент']

    def line(title, *fields):
        values = [number(m[key], unit) for key, unit in fields if key in m]
        if values:
            rows.append(title + '  ' + ' · '.join(values))

    line('\n☀️ Генерация', ('pv_total_power', 'Вт'))
    line('Сегодня', ('daily_production', 'кВт·ч'))
    line('Всего', ('total_production', 'кВт·ч'))
    for pv in ('pv1', 'pv2'):
        line(pv.upper(), (pv + '_voltage', 'В'), (pv + '_current', 'А'), (pv + '_power', 'Вт'))

    if 'battery_soc' in m:
        line('\n🔋 АКБ · SOC', ('battery_soc', '%'))
        line('SOH', ('battery_soh', '%'))
        line('Температура АКБ', ('battery_temp', '°C'))
        line('АКБ', ('battery_voltage', 'В'), ('battery_current', 'А'))
        status = {'charging': 'Заряд', 'discharging': 'Разряд', 'idle': 'Ожидание'}
        watts = m.get('battery_power')
        if type(watts) in (int, float):
            label = status.get(m.get('battery_status'), 'Мощность АКБ')
            rows.append(label + '  ' + number(abs(watts), 'Вт'))
        line('Рекомендация BMS', ('battery_recommended_voltage', 'В'))

    rows.append('\n⚡ Сеть')
    if 'inverter_state' in m:
        rows.append({0: 'Ожидание', 1: 'Самотестирование', 2: 'Подключён к сети',
                     3: 'Предупреждение', 4: 'Ошибка'}.get(m['inverter_state'], 'Статус неизвестен'))
    power = m.get('grid_power')
    if type(power) in (float, int) and isfinite(power):
        label = 'Импорт' if power > 0 else 'Экспорт' if power < 0 else 'Баланс'
        if config.startswith('deye_sun-5k') and power < 0:
            label += ' (оценка)'
        rows.append(label + '  ' + number(abs(power), 'Вт'))
    if 'grid_l1_voltage' in m:
        for phase in ('l1', 'l2', 'l3'):
            line(phase.upper(), (f'grid_{phase}_voltage', 'В'), (f'grid_power_{phase}', 'Вт'))
        line('Частота', ('grid_frequency', 'Гц'))
    else:
        line('Параметры', ('grid_voltage', 'В'), ('grid_current', 'А'), ('grid_frequency', 'Гц'))
    line('Продано сегодня', ('daily_export', 'кВт·ч'))
    line('Куплено сегодня', ('daily_import', 'кВт·ч'))
    line('Продано всего', ('total_export', 'кВт·ч'), ('total_energy_sell', 'кВт·ч'))
    line('\n🏠 Нагрузка', ('load_power', 'Вт'))
    line('🌡 Инвертор', ('inverter_temp', '°C'))
    line('DC', ('dc_temp', '°C'))
    return '\n'.join(rows)


def screen(telegram_id, action):
    owned = devices(telegram_id)
    if owned is None or action == 'help':
        return owned, None
    now = timezone.now()
    if action.startswith('card:'):
        for device in owned:
            if action == f'card:{device[0]}':
                return owned, card(device, latest(device[0], now))
    return [(pk, name, bool((latest(pk, now) or {}).get('raw_metrics')))
            for pk, name, _ in owned[:25]], None
