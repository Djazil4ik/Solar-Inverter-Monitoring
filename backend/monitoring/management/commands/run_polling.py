import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import time

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from django import db as django_db
from django.db import connection

from monitoring.inverter_reader import GenericInverterReader
from monitoring.models import Inverter, InverterData

logger = logging.getLogger(__name__)

MODEL_FIELDS = {
    "pv_total_power",
    "daily_production",
    "battery_soc",
    "battery_power",
    "grid_power",
    "load_power",
}


class Command(BaseCommand):
    help = 'Universal parallel polling of inverters based on YAML configs'

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS(
            'Starting universal inverter polling...'))
        channel_layer = get_channel_layer()

        configs_dir = Path(settings.BASE_DIR) / 'monitoring' / 'configs'

        while True:
            inverters = list(Inverter.objects.filter(is_active=True))

            if not inverters:
                self.stdout.write(self.style.WARNING(
                    "No active inverters in the database. Waiting..."))
                time.sleep(10)
                continue

            with ThreadPoolExecutor(max_workers=min(len(inverters), 10)) as executor:
                futures = {
                    executor.submit(self.poll_single_inverter, inv, configs_dir, channel_layer): inv
                    for inv in inverters
                }

                for future in as_completed(futures):
                    inv = futures[future]
                    try:
                        future.result()
                    except Exception as e:
                        logger.error(
                            f"Unexpected error in polling thread for {inv.name}: {e}")
            django_db.close_old_connections()

            time.sleep(10)

    def poll_single_inverter(self, inv: Inverter, configs_dir: Path, channel_layer) -> None:
        """Polls a single inverter (runs in its own thread)."""
        reader = None
        try:
            config_path = configs_dir / f"{inv.config_name}.yaml"

            if not config_path.exists():
                self.stdout.write(self.style.ERROR(
                    f"Config file not found: {config_path}"))
                return

            reader = GenericInverterReader(
                ip=inv.ip_address,
                serial_number=inv.serial_number,
                port=inv.port,
                config_path=str(config_path)
            )

            data = reader.read_all()
            if not data:
                logger.warning(f"Inverter {inv.name} returned empty data.")
                return

            mapping = reader.config.get("database_mapping", {})

            db_values = {
                db_field: data.get(metric_name, 0)
                for db_field, metric_name in mapping.items()
                if db_field in MODEL_FIELDS
            }

            entry = InverterData.objects.create(
                inverter=inv,
                raw_metrics=data,
                **db_values
            )

            local_time_str = timezone.localtime(
                entry.timestamp).strftime('%H:%M:%S')

            self.stdout.write(self.style.SUCCESS(
                f"[{local_time_str}] {inv.name} ({inv.config_name}): "
                f"PV {entry.pv_total_power}W | Bat {entry.battery_soc}% | Grid {entry.grid_power}W"
            ))

            ws_payload = {
                'type': 'inverter_data',
                'data': {
                    'inverter_id': inv.id,
                    'timestamp': entry.timestamp.isoformat(),
                    'metrics': data
                }
            }

            async_to_sync(channel_layer.group_send)(
                f'inverter_{inv.id}', ws_payload)

        except Exception as e:
            logger.error(
                f"Error polling {inv.name} ({inv.ip_address}): {e}")
            self.stdout.write(self.style.ERROR(
                f"Polling error for {inv.name}: {e}"))

        finally:
            if reader:
                try:
                    reader.close()
                except Exception as e:
                    logger.debug(f"Error closing socket for {inv.name}: {e}")
            try:
                connection.close()
            except Exception as e:
                logger.debug(
                    f"Error closing DB connection for thread {inv.name}: {e}")
