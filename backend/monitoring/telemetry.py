"""Latest readings expire independently of the historical minute writer."""
import json
import logging
from datetime import datetime
from functools import lru_cache
from math import isfinite
from statistics import fmean

from django.conf import settings
from redis import Redis, RedisError

logger = logging.getLogger(__name__)
TTL = 45
FIELDS = {'pv_total_power', 'daily_production', 'battery_soc',
          'battery_power', 'grid_power', 'load_power'}


@lru_cache(maxsize=1)
def client():
    host, port = settings.CHANNEL_LAYERS['default']['CONFIG']['hosts'][0]
    return Redis(host=host, port=port, socket_connect_timeout=1, socket_timeout=1)


def values(metrics, mapping):
    return {field: metrics[key] for field, key in mapping.items()
            if field in FIELDS and metrics.get(key) is not None}


def publish_latest(inverter_id, sample):
    try:
        client().set(f'solar:latest:{inverter_id}', json.dumps(sample, allow_nan=False), ex=TTL)
    except (RedisError, ValueError):
        logger.exception('Cannot cache reading for %s', inverter_id)


def latest(inverter_id, now):
    try:
        raw = client().get(f'solar:latest:{inverter_id}')
        if raw:
            sample = json.loads(raw)
            age = (now - datetime.fromisoformat(sample['timestamp'])).total_seconds()
            if sample['inverter'] == inverter_id and 0 <= age < TTL:
                return sample
    except (RedisError, ValueError, TypeError, KeyError):
        logger.exception('Cannot read cached telemetry for %s', inverter_id)
    return None


def aggregate(samples):
    """Samples arrive in poll order. Never average counters or SOC."""
    result, powers = {}, {}
    for sample in samples:
        for key, value in sample.items():
            if value is None or (isinstance(value, float) and not isfinite(value)):
                continue
            result[key] = value
            if key.endswith('_power') or key.startswith('grid_power_l'):
                powers.setdefault(key, []).append(value)
    for key, readings in powers.items():
        result[key] = round(fmean(readings), 2)
    return result

# A separate key survives poller restarts and expiry of the live reading.
PENDING = 'solar:pending:v1:'
RECOVERY_TTL = 24 * 3600


def checkpoint_key(inv_id, minute):
    return f'{PENDING}{inv_id}:{int(minute.timestamp())}'


def checkpoint(inv_id, minute, timestamp, data, mapping):
    key = checkpoint_key(inv_id, minute)
    try:
        with client().pipeline() as pipe:
            pipe.hset(key, mapping={
                'mapping': json.dumps(mapping),
                timestamp: json.dumps(data, allow_nan=False),
            })
            pipe.expire(key, RECOVERY_TTL)
            pipe.execute()
    except (RedisError, ValueError):
        logger.exception('Cannot checkpoint %s', key)


def pending_minutes():
    from datetime import UTC
    keys = []
    for key in client().scan_iter(match=PENDING + '*'):
        inv_id, epoch = key.decode().removeprefix(PENDING).split(':')
        keys.append((int(inv_id), datetime.fromtimestamp(int(epoch), UTC)))
    return keys


def recover(inv_id, minute):
    raw = client().hgetall(checkpoint_key(inv_id, minute))
    mapping = json.loads(raw.pop(b'mapping', b'{}'))
    return {stamp.decode(): json.loads(data) for stamp, data in raw.items()}, mapping


def forget(inv_id, minute):
    try:
        client().delete(checkpoint_key(inv_id, minute))
    except RedisError:
        logger.exception('Cannot clear checkpoint for %s', inv_id)
