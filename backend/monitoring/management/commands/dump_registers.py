# monitoring/management/commands/dump_registers.py
#
# Dump raw Modbus registers of one inverter into a text file, to work out
# register addresses / scales for a YAML config.
#
# Usage (STOP the poller first, the Solarman logger accepts only one TCP client):
#   docker compose stop poller
#   docker compose exec backend python manage.py dump_registers                 # lists inverters
#   docker compose exec backend python manage.py dump_registers --inverter-id 3 --start 0 --end 600
#   docker compose start poller
#
# The file is written to the current directory (/app in the container,
# i.e. ./backend/ on the host because of the volume mount).

import time
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from pysolarmanv5 import PySolarmanV5

from monitoring.models import Inverter


class Command(BaseCommand):
    help = "Dump raw Modbus registers of one inverter to a text file"

    def add_arguments(self, parser):
        parser.add_argument('--inverter-id', type=int,
                            help='Inverter.id from the database')
        parser.add_argument('--start', type=int, default=0,
                            help='First register (default 0)')
        parser.add_argument('--end', type=int, default=600,
                            help='Last register, inclusive (default 600)')
        parser.add_argument('--chunk', type=int, default=20,
                            help='Registers per request (default 20, max 125)')
        parser.add_argument(
            '--function', choices=['holding', 'input'], default='holding')
        parser.add_argument('--bisect', action='store_true',
                            help='If a chunk fails, retry it in halves down to single registers '
                                 '(slow if the logger drops illegal requests instead of answering)')
        parser.add_argument('--out', help='Output file name')

    def handle(self, *args, **o):
        if o['inverter_id'] is None:
            self.stdout.write("Pick one with --inverter-id:")
            for inv in Inverter.objects.all():
                self.stdout.write(
                    f"  {inv.id}: {inv.name}  {inv.ip_address}:{inv.port}  S/N {inv.serial_number}")
            return

        try:
            inv = Inverter.objects.get(id=o['inverter_id'])
        except Inverter.DoesNotExist:
            raise CommandError(f"No inverter with id={o['inverter_id']}")

        start, end = o['start'], o['end']
        chunk = max(1, min(o['chunk'], 125))
        func = o['function']
        out_name = o['out'] or f"registers_{inv.serial_number}_{func}_{datetime.now():%Y%m%d_%H%M%S}.txt"

        self.client = None
        self.inv = inv
        results = {}  # addr -> int | None

        self.stdout.write(f"Dumping {func} registers {start}..{end} of {inv.name} "
                          f"({inv.ip_address}:{inv.port}) -> {out_name}")
        try:
            self._connect()
            for addr in range(start, end + 1, chunk):
                qty = min(chunk, end - addr + 1)
                self._read_range(addr, qty, func, results, o['bisect'])
        finally:
            self._disconnect()

        ok = sum(v is not None for v in results.values())
        with open(out_name, 'w', encoding='utf-8') as f:
            f.write(
                f"# {inv.name}  S/N {inv.serial_number}  {inv.ip_address}:{inv.port}\n")
            f.write(
                f"# function={func}  range={start}..{end}  taken {datetime.now():%Y-%m-%d %H:%M:%S}\n")
            f.write("# addr\traw_u16\tsigned_i16\thex\n")
            for addr in sorted(results):
                v = results[addr]
                if v is None:
                    f.write(f"{addr}\tERR\n")
                else:
                    signed = v - 65536 if v > 32767 else v
                    f.write(f"{addr}\t{v}\t{signed}\t0x{v:04X}\n")

        self.stdout.write(self.style.SUCCESS(
            f"Done: {ok} registers read, {len(results) - ok} failed. File: {out_name}"))

    # ------------------------------------------------------------------ #

    def _connect(self):
        self._disconnect()
        self.client = PySolarmanV5(
            self.inv.ip_address, int(self.inv.serial_number), port=self.inv.port,
            auto_reconnect=False, verbose=False, socket_timeout=10,
            v5_error_correction=True,
        )

    def _disconnect(self):
        if self.client:
            try:
                self.client.disconnect()
            except Exception:
                pass
            self.client = None

    def _read(self, addr, qty, func):
        fn = (self.client.read_input_registers if func == 'input'
              else self.client.read_holding_registers)
        return fn(register_addr=addr, quantity=qty)

    def _read_range(self, addr, qty, func, results, bisect):
        try:
            regs = self._read(addr, qty, func)
            for i, v in enumerate(regs):
                results[addr + i] = v
            self.stdout.write(f"  {addr}..{addr + qty - 1}: ok")
            return
        except Exception as e:
            self.stdout.write(self.style.WARNING(
                f"  {addr}..{addr + qty - 1}: {e}"))
            time.sleep(0.5)
            try:
                self._connect()  # the socket is unreliable after an error
            except Exception as ce:
                self.stdout.write(self.style.ERROR(
                    f"  reconnect failed: {ce}"))

        if bisect and qty > 1:
            half = qty // 2
            self._read_range(addr, half, func, results, bisect)
            self._read_range(addr + half, qty - half, func, results, bisect)
        else:
            for a in range(addr, addr + qty):
                results[a] = None
