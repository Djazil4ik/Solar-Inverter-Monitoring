# monitoring/inverter_reader.py
import yaml
import logging
from datetime import datetime
from pysolarmanv5 import PySolarmanV5
import time

logger = logging.getLogger(__name__)


class GenericInverterReader:
    def __init__(self, ip: str, serial_number: str | int, port: int, config_path: str):
        self.ip = ip
        self.serial = int(serial_number)
        self.port = port
        self.config_path = config_path
        self.client = None
        self.config = self._load_config()

    def _load_config(self) -> dict:
        with open(self.config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)

    def connect(self, retries=3, delay=5):
        if self.client:
            return
        last_exc = None
        for attempt in range(retries):
            try:
                self.client = PySolarmanV5(
                    self.ip, self.serial, port=self.port,
                    auto_reconnect=False, verbose=False,
                    socket_timeout=10,
                    v5_error_correction=True,
                )
                return
            except Exception as e:
                last_exc = e
                logger.warning(
                    f"Connect attempt {attempt+1}/{retries} failed: {e}")
                time.sleep(delay)
        raise last_exc

    def _parse_value(self, raw_val: int, reg_type: str, scale: float) -> float | int:
        val = raw_val
        if reg_type == 'int16' and val > 32767:
            val -= 65536
        return round(val * scale, 2)

    def _parse_register_value(
        self,
        raw_registers: dict[int, int],
        addr: int,
        reg_type: str,
        scale: float,
    ) -> float:
        if reg_type in ("uint32", "int32"):
            high = raw_registers.get(addr, 0)
            low = raw_registers.get(addr + 1, 0)
            value = (high << 16) | low

            if reg_type == "int32" and value >= 0x80000000:
                value -= 0x100000000

            return round(value * scale, 2)

        return self._parse_value(
            raw_registers.get(addr, 0),
            reg_type,
            scale,
        )

    def read_all(self):
        self.connect()
        raw_registers = {}

        blocks = (
            self.config.get("register_blocks")
            or self.config.get("read_blocks")
            or []
        )

        for block in blocks:
            start = block["start"]
            qty = block["quantity"]
            function = block.get("function", "holding")

            read_registers = (
                self.client.read_input_registers
                if function == "input"
                else self.client.read_holding_registers
            )

            try:
                regs = read_registers(
                    register_addr=start,
                    quantity=qty,
                )

                for idx, value in enumerate(regs):
                    raw_registers[start + idx] = value

            except Exception as e:
                logger.error(
                    f"Error reading registers {start}-{start + qty - 1}: {e}"
                )
                self.close()
                raise

        parsed_data = {}
        registers_map = self.config.get('registers', {})

        for metric_name, info in registers_map.items():
            parsed_data[metric_name] = self._parse_register_value(
                raw_registers=raw_registers,
                addr=info["address"],
                reg_type=info.get("type", "uint16"),
                scale=info.get("scale", 1.0),
            )

        # PV strings -> pv1_voltage/pv1_current/pv1_power etc. (standard naming!)
        for string_name, info in self.config.get('pv_strings', {}).items():
            v = self._parse_value(raw_registers.get(
                info['voltage_addr'], 0), 'uint16', info.get('v_scale', 0.1))
            i = self._parse_value(raw_registers.get(
                info['current_addr'], 0), 'uint16', info.get('i_scale', 0.1))
            parsed_data[f'{string_name}_voltage'] = v
            parsed_data[f'{string_name}_current'] = i
            parsed_data[f'{string_name}_power'] = round(v * i, 1)

        # PV total power — sum of the sources defined in the config
        pv_sources = self.config.get("pv_total_power_sources", [])
        if pv_sources:
            parsed_data["pv_total_power"] = sum(
                self._parse_value(
                    raw_registers.get(src["address"], 0),
                    src.get("type", "uint16"),
                    src.get("scale", 1.0),
                )
                for src in pv_sources
            )
        elif "pv_total_power" not in parsed_data:
            parsed_data["pv_total_power"] = sum(
                parsed_data.get(f"{name}_power", 0)
                for name in self.config.get("pv_strings", {})
            )

        # Grid total power — sum of per-phase power (L1+L2+L3), if configured
        grid_sources = self.config.get("grid_total_power_sources", [])
        if grid_sources:
            parsed_data["grid_power"] = sum(
                self._parse_value(
                    raw_registers.get(src["address"], 0),
                    src.get("type", "int16"),
                    src.get("scale", 1.0),
                )
                for src in grid_sources
            )

        # load_current — derived from load_power and load_voltage, if present
        load_power = parsed_data.get('load_power', 0)
        load_voltage = parsed_data.get('load_voltage', 0)
        parsed_data['load_current'] = round(
            load_power / load_voltage, 1) if load_voltage > 10 else 0

        # battery_status — derived from the sign of battery_power
        if not parsed_data.get('battery_power'):
            bv = parsed_data.get('battery_voltage', 0)
            bc = self._parse_value(raw_registers.get(276, 0), 'int16', 0.1)
            parsed_data['battery_power'] = round(bv * bc, 1)
        bp = parsed_data['battery_power']
        parsed_data['battery_status'] = 'charging' if bp < 0 else 'discharging' if bp > 0 else 'idle'

        return parsed_data

    def close(self):
        if self.client:
            try:
                self.client.disconnect()
            except Exception:
                pass
            finally:
                self.client = None
