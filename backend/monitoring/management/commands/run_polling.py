import asyncio
import logging
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections, transaction
from django.utils import timezone

from monitoring import dah_energy, diagnostics, telemetry

from monitoring.inverter_reader import InverterConnection, InverterReader
from monitoring.models import Inverter, InverterData


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Universal asynchronous polling of inverters based on YAML configs'

    def add_arguments(self, parser):
        parser.add_argument(
            '--interval', type=float, default=10.0,
            help='Seconds between the START of two polls of the same inverter (default 10).')
        parser.add_argument(
            '--timeout', type=float, default=30.0,
            help='Max seconds for one poll of one inverter (default 30).')
        parser.add_argument(
            '--refresh', type=float, default=60.0,
            help='How often to re-read the list of active inverters from the DB (default 60).')
        parser.add_argument(
            '--max-threads', type=int, default=32,
            help='Size of the thread pool for blocking inverter I/O (default 32).')

    def handle(self, *args, **options):
        self.interval = options['interval']
        self.timeout = options['timeout']
        self.refresh = options['refresh']
        self.max_threads = options['max_threads']
        self.verbosity = options['verbosity']

        self.stdout.write(self.style.SUCCESS(
            'Starting universal async inverter polling...'))
        try:
            asyncio.run(self.main())
        except KeyboardInterrupt:
            pass
        self.stdout.write('Polling stopped.')

    # ------------------------------------------------------------------ #
    # Supervisor: one independent worker task per active inverter
    # ------------------------------------------------------------------ #

    async def main(self):
        self.channel_layer = get_channel_layer()
        self.configs_dir = Path(settings.BASE_DIR) / 'monitoring' / 'configs'
        self.stop = asyncio.Event()
        self.current = {}  # inverter id -> latest Inverter instance from DB

        # Dedicated pool for blocking socket I/O, so hung inverters can't
        # starve the default executor used by sync_to_async / to_thread.
        self.executor = ThreadPoolExecutor(
            max_workers=self.max_threads, thread_name_prefix='inverter-io')

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:  # e.g. Windows
                pass

        self.buckets = {}
        self.recovery_pending = True
        writer = asyncio.create_task(self.write_minutes())
        workers = {}  # inverter id -> asyncio.Task
        try:
            while not self.stop.is_set():
                inverters = await self.load_inverters()

                if not inverters:
                    self.stdout.write(self.style.WARNING(
                        "No active inverters in the database. Waiting..."))

                self.current = {inv.id: inv for inv in inverters}

                # Stop workers of removed / deactivated inverters
                for inv_id in list(workers):
                    if inv_id not in self.current:
                        workers.pop(inv_id).cancel()

                # Start workers for new inverters (or restart dead ones)
                for inv_id in self.current:
                    task = workers.get(inv_id)
                    if task is None or task.done():
                        workers[inv_id] = asyncio.create_task(
                            self.worker(inv_id), name=f'poll-inverter-{inv_id}')

                await self.sleep_or_stop(self.refresh)
        finally:
            for task in workers.values():
                task.cancel()
            await asyncio.gather(*workers.values(), return_exceptions=True)
            self.stop.set()
            await writer
            await self.flush_minutes(timezone.now(), final=True)
            self.executor.shutdown(wait=False, cancel_futures=True)

    async def sleep_or_stop(self, delay: float) -> None:
        """Sleep for `delay` seconds, returning early on shutdown."""
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=max(0.0, delay))
        except asyncio.TimeoutError:
            pass

    async def worker(self, inv_id: int) -> None:
        """Polls one inverter forever. A slow inverter only delays itself."""
        while not self.stop.is_set():
            started = time.monotonic()
            inv = self.current.get(inv_id)
            if inv is None:
                return
            if self.verbosity >= 2:
                self.stdout.write(f"... polling {inv.name}")
            try:
                await self.poll_single_inverter(inv)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # never let the worker die
                logger.error(f"Unexpected error in poller for {inv.name}: {e}")

            elapsed = time.monotonic() - started
            # Keep normal cadence, but never catch up with back-to-back reads.
            delay = max(self.interval / 2, self.interval - elapsed)
            if elapsed >= self.interval:
                delay = self.interval
            if self.verbosity >= 2:
                self.stdout.write(
                    f"... {inv.name}: poll took {elapsed:.1f}s, "
                    f"next in {delay:.1f}s")
            await self.sleep_or_stop(delay)

    # ------------------------------------------------------------------ #
    # One poll of one inverter
    # ------------------------------------------------------------------ #

    async def poll_single_inverter(self, inv: Inverter) -> None:
        loop = asyncio.get_running_loop()
        holder = {}  # lets us reach the socket from the event loop to abort it

        try:
            data, mapping = await asyncio.wait_for(
                loop.run_in_executor(
                    self.executor, self._read_blocking, inv, holder),
                timeout=self.timeout,
            )
        except asyncio.TimeoutError:
            logger.error(
                f"Timeout ({self.timeout:g}s) polling {inv.name} ({inv.ip_address})")
            self.stdout.write(self.style.ERROR(
                f"Polling timeout for {inv.name} ({inv.ip_address})"))
            await self._abort_connection(holder)
            return
        except asyncio.CancelledError:
            await self._abort_connection(holder)
            raise
        except Exception as e:
            logger.error(f"Error polling {inv.name} ({inv.ip_address}): {e}")
            self.stdout.write(self.style.ERROR(
                f"Polling error for {inv.name}: {e}"))
            return

        if not data:
            logger.warning(f"Inverter {inv.name} returned empty data.")
            return

        now = timezone.now()
        if inv.config_name == dah_energy.CONFIG:
            try:
                data.update(await sync_to_async(dah_energy.daily_totals)(inv.pk, now, data))
            except DatabaseError:
                # Keep live power and alarms available. The next valid reading
                # spans the gap because its counters are cumulative.
                logger.exception('DAH daily energy unavailable for inverter %s', inv.pk)
                await sync_to_async(close_old_connections)()
        minute = now.replace(second=0, microsecond=0)
        key = (inv.id, minute)
        samples, _ = self.buckets.setdefault(key, ({}, mapping))
        samples[now.isoformat()] = data
        self.buckets[key] = samples, mapping
        await asyncio.to_thread(telemetry.checkpoint, inv.id, minute, now.isoformat(), data, mapping)
        sample = dict(inverter=inv.id, timestamp=now.isoformat(), raw_metrics=data,
                      **telemetry.values(data, mapping))
        await asyncio.to_thread(telemetry.publish_latest, inv.id, sample)
        revision = None
        if diagnostics.masks(data):
            try:
                revision = await sync_to_async(diagnostics.record)(inv.id, data, now)
            except Exception:
                logger.exception('Cannot persist diagnostics for inverter %s', inv.id)
        await self.broadcast(inv.id, timestamp=sample['timestamp'], metrics=data,
                             diagnostic_revision=revision,
                             ttl=telemetry.TTL)

    async def broadcast(self, inv_id, **payload):
        if self.channel_layer is None:
            return
        try:
            await asyncio.wait_for(self.channel_layer.group_send(
                f'inverter_{inv_id}', {
                    'type': 'inverter_data',
                    'data': {'inverter_id': inv_id, **payload},
                }), timeout=5)
        except Exception:
            logger.exception('Cannot broadcast telemetry for %s', inv_id)

    async def write_minutes(self):
        # Independent timer closes the last bucket even if the device stops responding.
        while not self.stop.is_set():
            if self.recovery_pending:
                try:
                    for key in await asyncio.to_thread(telemetry.pending_minutes):
                        self.buckets.setdefault(key, ({}, {}))
                    self.recovery_pending = False
                except Exception:
                    logger.exception('Redis recovery deferred')
            await self.sleep_or_stop(2)
            await self.flush_minutes(timezone.now())

    async def flush_minutes(self, now, final=False):
        current = now.replace(second=0, microsecond=0)
        for key, (samples, mapping) in list(self.buckets.items()):
            inv_id, minute = key
            if minute >= current and not final:
                continue
            try:
                try:
                    stored, old_mapping = await asyncio.to_thread(telemetry.recover, inv_id, minute)
                except telemetry.RedisError:
                    # Keep polling and retry recovery before committing a partial minute.
                    if not samples or self.recovery_pending:
                        raise
                    stored, old_mapping = {}, {}
                stored.update(samples)
                if not stored:
                    del self.buckets[key]
                    continue
                mapping = mapping or old_mapping
                metrics = telemetry.aggregate(stored[t] for t in sorted(stored))
                fields = telemetry.values(metrics, mapping)
                saved = await sync_to_async(self._save_entry)(inv_id, minute, metrics, fields)
            except Exception:
                logger.exception('Minute write failed for %s at %s', inv_id, minute)
                continue
            del self.buckets[key]
            if minute < current or not saved:
                await asyncio.to_thread(telemetry.forget, inv_id, minute)
            # A shutdown snapshot can still change before the minute closes.
            if saved and minute < current:
                await self.broadcast(inv_id, minute=dict(timestamp=minute.isoformat(), **fields))

    # ------------------------------------------------------------------ #
    # Blocking helpers (run in threads)
    # ------------------------------------------------------------------ #

    def _read_blocking(self, inv: Inverter, holder: dict):
        """Blocking read of one inverter. Runs in the I/O thread pool."""
        config_path = self.configs_dir / f"{inv.config_name}.yaml"
        if not config_path.exists():
            raise FileNotFoundError(f"Config file not found: {config_path}")

        connection = InverterConnection(
            ip=inv.ip_address,
            serial_number=inv.serial_number,
            port=inv.port,
        )
        holder['connection'] = connection

        try:
            reader = InverterReader(connection, str(config_path))
            data = reader.read_all()
            mapping = reader.config.get("database_mapping", {}) if data else {}
            return data, mapping
        finally:
            try:
                connection.disconnect()
            except Exception as e:
                logger.debug(f"Error closing socket for {inv.name}: {e}")

    async def _abort_connection(self, holder: dict) -> None:
        """Close the socket from outside so a hung thread gets an error and exits."""
        connection = holder.get('connection')
        if connection is None:
            return
        try:
            # default executor (not ours) so this works even if our pool is busy
            await asyncio.wait_for(asyncio.to_thread(connection.disconnect), timeout=5)
        except Exception as e:
            logger.debug(f"Error aborting connection: {e}")

    # ------------------------------------------------------------------ #
    # DB helpers (run via sync_to_async)
    # ------------------------------------------------------------------ #

    async def load_inverters(self) -> list:
        return await sync_to_async(self._load_inverters)()

    @staticmethod
    def _load_inverters() -> list:
        close_old_connections()
        try:
            return list(Inverter.objects.filter(is_active=True))
        finally:
            close_old_connections()

    @staticmethod
    def _save_entry(inv_id, minute, metrics, fields):
        close_old_connections()
        try:
            with transaction.atomic():
                # Serialize concurrent writers without changing existing hypertable indexes.
                if not Inverter.objects.select_for_update().filter(pk=inv_id).exists():
                    return False
                InverterData.objects.update_or_create(
                    inverter_id=inv_id, timestamp=minute,
                    defaults={'raw_metrics': metrics, **fields})
                return True
        finally:
            close_old_connections()
