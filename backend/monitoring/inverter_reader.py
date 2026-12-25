import yaml
import logging
from pysolarmanv5 import PySolarmanV5
import time

logger = logging.getLogger(__name__)


class InverterConnection:
    def __init__(self, ip: str, serial_number: int, port: int):
        self.ip = ip
        self.serial = int(serial_number)
        self.port = port
        self.client = None

    def connect(self, retries=3, delay=5):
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

    def disconnect(self):
        if self.client:
            try:
                self.client.disconnect()
            except Exception:
                pass
            finally:
                self.client = None


class InverterReader:
    def __init__(self, connection: InverterConnection, config_path: str):
        self.connection = connection
        self.config_path = config_path
        self.config = self._load_config()

    def _load_config(self) -> dict:
        with open(self.config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)

    def read_all(self):
        self.connection.connect()
        try:
            raw = {}
            blocks = self.config.get("register_blocks") or self.config.get("read_blocks", [])
            for block in blocks:
                start, qty = block["start"], block["quantity"]
                client = self.connection.client
                read = (client.read_input_registers if block.get("function") == "input"
                        else client.read_holding_registers)
                try:
                    words = read(register_addr=start, quantity=qty)
                    if len(words) != qty:
                        raise ValueError(f"Expected {qty} words, received {len(words)}")
                    raw.update(enumerate(words, start))
                except Exception:
                    logger.exception("Error reading registers %s-%s", start, start + qty - 1)
                    raise
            return self.decode(raw)
        finally:
            self.connection.disconnect()

    def decode(self, raw_registers: dict[int, int]) -> dict:
        """Decode one poll using only this model's register map."""
        parsed_data = {}
        registers_map = self.config.get('registers', {})

        for metric_name, info in registers_map.items():
            if "invalid_values" in info:
                addr = info["address"]
                raw = raw_registers.get(addr)
                if raw is None:
                    continue
                # A low word of 0xFFFF is valid in a larger counter.
                if info.get("type") == "uint32_lsw_first":
                    if addr + 1 not in raw_registers:
                        continue
                    raw |= raw_registers[addr + 1] << 16
                if raw in info["invalid_values"]:
                    continue
            if info.get("format") == "bitmask16":
                word = raw_registers.get(info["address"])
                if type(word) is int and 0 <= word <= 0xFFFF:
                    parsed_data[metric_name] = word
                continue
            if info.get("format") == "hex16":
                parsed_data[metric_name] = f"{raw_registers[info['address']]:04X}"
                continue
            if "raw_offset" in info and raw_registers.get(info["address"]) in (None, 0xFFFF):
                continue
            parsed_data[metric_name] = self._parse_register_value(
                raw_registers=raw_registers,
                addr=info["address"],
                reg_type=info.get("type", "uint16"),
                scale=info.get("scale", 1.0),
                raw_offset=info.get("raw_offset", 0),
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

        # Prefer measured power, including zero. DAH reports voltage and current.
        if 'battery_power' not in parsed_data:
            voltage = parsed_data.get('battery_voltage', 0)
            current = parsed_data.get('battery_current', 0)
            parsed_data['battery_power'] = round(voltage * current, 1)
        bp = parsed_data['battery_power']
        parsed_data['battery_status'] = 'charging' if bp < 0 else 'discharging' if bp > 0 else 'idle'

        return parsed_data

    def _parse_value(self, raw_val: int, reg_type: str, scale: float, raw_offset: int = 0) -> float | int:
        val = raw_val
        if reg_type == 'int16' and val > 32767:
            val -= 65536
        return round((val - raw_offset) * scale, 2)

    def _parse_register_value(
            self,
            raw_registers: dict[int, int],
            addr: int,
            reg_type: str,
            scale: float,
            raw_offset: int = 0,
    ) -> float:
        if reg_type in ("uint32", "int32", "uint32_lsw_first"):
            high = raw_registers.get(addr, 0)
            low = raw_registers.get(addr + 1, 0)
            if reg_type == "uint32_lsw_first":
                high, low = low, high
            value = (high << 16) | low

            if reg_type == "int32" and value >= 0x80000000:
                value -= 0x100000000

            return round((value - raw_offset) * scale, 2)

        return self._parse_value(
            raw_registers.get(addr, 0),
            reg_type,
            scale,
            raw_offset,
        )


# Пример использования
if __name__ == "__main__":
    connection = InverterConnection(
        ip="192.168.1.1", serial_number=123456789, port=502)
    reader = InverterReader(connection, config_path="config.yaml")
    data = reader.read_all()
    print(data)
