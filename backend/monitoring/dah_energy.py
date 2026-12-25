"""Daily DAH energy from whole-kWh counters in the aligned 485..504 read."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import DahEnergyState, Inverter, InverterData

CONFIG = 'dahsolar_dhn-lveh3p12k-eu-g1'
COUNTERS = {
    'daily_production': 'production_counter',
    'daily_import': 'total_energy_buy',
    'daily_export': 'total_energy_sell',
    'daily_consumption': 'total_consumption_energy',
}
BOUNDARY_WINDOW = timedelta(minutes=15)


def _initial_sample(inv_id, midnight, now):
    # First deployment or lost state. Never use the old scaled daily fields.
    rows = InverterData.objects.filter(inverter_id=inv_id, timestamp__lt=now)
    before = rows.filter(timestamp__gte=midnight - BOUNDARY_WINDOW,
                         timestamp__lt=midnight).order_by('-timestamp').first()
    first = rows.filter(timestamp__gte=midnight).order_by('timestamp').first()
    if first and first.timestamp < midnight + timedelta(minutes=1):
        return first.timestamp, first.raw_metrics
    if before and now <= midnight + BOUNDARY_WINDOW:
        return before.timestamp, before.raw_metrics
    return (first.timestamp, first.raw_metrics) if first else (None, {})


def _start_day(now, midnight, previous, counters):
    stamp, base = previous
    totals = dict.fromkeys(COUNTERS, 0)
    if now < midnight + timedelta(minutes=1):
        return totals, 'midnight'
    if not stamp or stamp < midnight - BOUNDARY_WINDOW:
        return totals, 'partial'
    if stamp < midnight:
        if now > midnight + BOUNDARY_WINDOW:
            return totals, 'partial'
        quality = 'estimated'
    else:
        quality = 'midnight' if stamp < midnight + timedelta(minutes=1) else 'partial'
    for daily, key in COUNTERS.items():
        if base.get(key) is None or counters[key] < base[key]:
            quality = 'partial'
        else:
            totals[daily] = counters[key] - base[key]
    return totals, quality


@transaction.atomic
def daily_totals(inv_id, now, metrics):
    """Commit before publication so a crash in the first minute loses no baseline."""
    midnight = timezone.localtime(now, timezone.get_default_timezone()).replace(
        hour=0, minute=0, second=0, microsecond=0)
    counters = {key: metrics[key] for key in COUNTERS.values()}
    # Serialize the first insert as well as updates from overlapping workers.
    Inverter.objects.select_for_update().only('pk').get(pk=inv_id)
    state = DahEnergyState.objects.filter(inverter_id=inv_id).first()
    if state and now < state.timestamp:
        raise ValueError('Out-of-order DAH reading')
    new_day = not state or state.timestamp < midnight
    if new_day:
        previous = ((state.timestamp, state.counters) if state else
                    _initial_sample(inv_id, midnight, now))
        totals, quality = _start_day(now, midnight, previous, counters)
    else:
        totals, quality = state.totals.copy(), state.quality
        for daily, key in COUNTERS.items():
            delta = counters[key] - state.counters[key]
            if delta < 0:
                # Reset or wrap: keep energy already observed, restart this counter.
                quality = 'partial'
            else:
                totals[daily] += delta

    # Heartbeat once per minute even when all counters are stationary.
    if new_day or counters != state.counters or now - state.timestamp >= timedelta(minutes=1):
        state = state or DahEnergyState(inverter_id=inv_id)
        state.timestamp, state.counters = now, counters
        state.totals, state.quality = totals, quality
        state.save()
    return {**totals, 'daily_quality': quality}
