"""Anonymized register snapshots. These tests never contact an inverter."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from .inverter_reader import InverterReader
from .telemetry import aggregate

CONFIGS = Path(__file__).parent / 'configs'
DAH = 'dahsolar_dhn-lveh3p12k-eu-g1'
DEYE5 = 'deye_sun-5k-g05p1-eu-am2'
DEYE6 = 'deye_sun-6k-sg05lp1-eu'


def reader(model, words):
    connection = Mock()

    def read(register_addr, quantity):
        return [words.get(i, 0) for i in range(register_addr, register_addr + quantity)]

    connection.client.read_holding_registers.side_effect = read
    return InverterReader(connection, CONFIGS / f'{model}.yaml')


class RegisterTests(TestCase):
    def test_all_maps_cover_declared_addresses(self):
        for model in (DAH, DEYE5, DEYE6):
            with self.subTest(model=model):
                cfg = reader(model, {}).config
                covered = set()
                for block in cfg['register_blocks']:
                    start, count = block['start'], block['quantity']
                    self.assertTrue(1 <= count <= 125)
                    covered.update(range(start, start + count))
                for spec in [*cfg['registers'].values(), *cfg.get('pv_total_power_sources', []),
                             *cfg.get('grid_total_power_sources', [])]:
                    self.assertIn(spec['address'], covered)
                    if spec.get('type') in ('int32', 'uint32', 'uint32_lsw_first'):
                        self.assertIn(spec['address'] + 1, covered)
                for string in cfg['pv_strings'].values():
                    self.assertIn(string['voltage_addr'], covered)
                    self.assertIn(string['current_addr'], covered)
                self.assertEqual(set(cfg['ui']['pv_strings']), set(cfg['pv_strings']))
                decoded = reader(model, {}).read_all()
                if model == DAH:
                    self.assertNotIn('daily_production', decoded)
                    decoded['daily_production'] = 0  # calculated after the timestamp is known
                self.assertTrue(set(cfg['database_mapping'].values()) <= decoded.keys())

    def test_dah_firmware_and_bms(self):
        data = reader(DAH, {
            1: 12000, 2: 2, 7: 290, 9: 62801, 10: 4874,
            272: 16, 273: 0, 275: 5282, 276: 65529, 277: 20,
            278: 576, 281: 93, 282: 100,
        }).read_all()
        expected = dict(rated_power=12000, mppt_count=2, main_dsp_version='0122',
                        arm_version='F551', afci_version='130A', battery_fault_flags=16,
                        battery_alarm_flags=0, battery_voltage=52.82, battery_current=-0.7,
                        battery_temp=2, battery_recommended_voltage=57.6, battery_soc=93,
                        battery_soh=100, battery_power=-37.0)
        for key, value in expected.items():
            self.assertEqual(data[key], value, key)
        self.assertIsInstance(data['battery_fault_flags'], int)
        self.assertEqual(aggregate([data, data])['main_dsp_version'], '0122')

    def test_dah_phase_voltages_and_signed_grid(self):
        volts = [2204, 2207, 2289, 2268, 2256, 2259, 2183, 2189, 2271]
        words = dict(enumerate(volts, 311))
        words.update({335: 62726, 336: 62587, 337: 62684, 369: 65163})
        data = reader(DAH, words).read_all()
        keys = [f'{group}_l{phase}_voltage' for group in ('grid', 'inverter', 'load')
                for phase in (1, 2, 3)]
        self.assertEqual([data[k] for k in keys], [v / 10 for v in volts])
        self.assertEqual(data['grid_voltage'], data['grid_l1_voltage'])
        self.assertEqual(data['grid_power'], -8611)
        self.assertEqual(data['load_power'], 373)

    def test_dah_only_pv1_and_aligned_energy_block(self):
        device = reader(DAH, {284: 5650, 285: 17, 288: 146, 493: 290, 498: 8818, 503: 232})
        data = device.read_all()
        self.assertEqual(data['pv1_power'], 96.1)
        self.assertEqual(data['pv_total_power'], 146)
        self.assertNotIn('pv2_power', data)
        calls = device.connection.client.read_holding_registers.call_args_list
        self.assertEqual([(c.kwargs['register_addr'], c.kwargs['quantity']) for c in calls if c.kwargs['register_addr'] >= 480],
                         [(485, 20)])
        self.assertEqual([data[k] for k in ('total_energy_buy', 'total_energy_sell',
                                            'total_consumption_energy')], [290, 8818, 232])

    def test_dah_live_energy_snapshot(self):
        words = [106, 171, 0, 19665, 0, 7, 28, 0, 291, 0,
                 101, 166, 0, 8823, 0, 5, 16, 0, 234, 0]
        data = reader(DAH, dict(enumerate(words, 485))).read_all()
        self.assertEqual(data['production_counter'], 19665)
        self.assertEqual(data['total_energy_buy'], 291)
        self.assertEqual(data['total_energy_sell'], 8823)
        self.assertEqual(data['total_consumption_energy'], 234)

    def test_deye5_unsigned_export_and_only_pv2(self):
        for raw, watts in [(0, 0), (32767, 3276.7), (32768, 3276.8), (53226, 5322.6)]:
            with self.subTest(raw=raw):
                data = reader(DEYE5, {86: raw, 111: 3384, 112: 156}).read_all()
                self.assertEqual(data['pv_total_power'], watts)
                self.assertEqual(data['grid_power'], -watts)
                self.assertNotIn('pv1_power', data)
                self.assertEqual(data['pv2_power'], 5279.0)

    def test_deye6_two_strings_and_measured_zero(self):
        data = reader(DEYE6, {109: 754, 111: 233, 183: 5589, 186: 0, 187: 1,
                              190: 0, 191: 8}).read_all()
        self.assertEqual((data['pv1_voltage'], data['pv2_voltage']), (75.4, 23.3))
        self.assertEqual(data['pv_total_power'], 1)
        self.assertEqual(data['battery_power'], 0)

    def test_diagnostics_on_both_deye_models(self):
        words = {101: 0, 102: 1, 103: 4096, 104: 2, 105: 0, 106: 32768}
        device = reader(DEYE6, words)
        data = device.read_all()
        self.assertEqual(device.connection.client.read_holding_registers.call_count, 2)
        for addr, value in words.items():
            self.assertEqual(data[f'deye_flags_{addr}'], value)
            self.assertIsInstance(data[f'deye_flags_{addr}'], int)
        self.assertNotIn('deye_flags_103', device.decode({}))
        device = reader(DEYE5, words)
        data = device.read_all()
        self.assertEqual(device.connection.client.read_holding_registers.call_count, 2)
        for addr, value in words.items():
            self.assertEqual(data[f'deye_flags_{addr}'], value)
        self.assertNotIn('deye_flags_103', device.decode({}))

    def test_deye5_string_snapshot(self):
        data = reader(DEYE5, {59: 2, 60: 7, 63: 46838, 64: 0, 80: 673, 82: 262,
                              86: 664, 90: 1097, 111: 2314, 112: 1,
                              200: 70, 201: 46838, 202: 0}).read_all()
        self.assertEqual(data['inverter_state'], 2)
        self.assertEqual(data['total_production'], 4683.8)
        self.assertEqual(data['total_export'], 4683.8)
        self.assertEqual(data['daily_export'], 0.7)
        self.assertEqual(data['ac_output_power'], 67.3)
        self.assertEqual(data['dc_input_power'], 26.2)
        self.assertEqual(data['grid_power'], -66.4)
        self.assertEqual(data['inverter_temp'], 9.7)
        self.assertNotIn('load_power', data)
        self.assertNotIn('dc_temp', data)

    def test_deye5_export_is_independent_of_production(self):
        data = reader(DEYE5, {59: 3, 60: 7, 63: 46838, 64: 1, 90: 0,
                              200: 73, 201: 10, 202: 1}).read_all()
        self.assertEqual(data['inverter_state'], 3)
        self.assertEqual(data['daily_export'], 0.73)
        self.assertEqual(data['total_export'], 6554.6)
        self.assertEqual(data['total_production'], 11237.4)
        self.assertNotIn('inverter_temp', data)

    def test_deye6_temperatures_with_raw_offset(self):
        device = reader(DEYE6, {90: 1407, 91: 1345, 182: 1180})
        data = device.read_all()
        self.assertEqual((data['dc_temp'], data['inverter_temp'], data['battery_temp']),
                         (40.7, 34.5, 18.0))
        cold = device.decode({90: 65535, 91: 1000, 182: 985})
        self.assertNotIn('dc_temp', cold)
        self.assertEqual(cold['inverter_temp'], 0)
        self.assertEqual(cold['battery_temp'], -1.5)
        self.assertNotIn('battery_temp', device.decode({}))

    def test_short_response_does_not_become_zero_readings(self):
        device = reader(DAH, {})
        device.connection.client.read_holding_registers.side_effect = lambda **kwargs: [0]
        with self.assertLogs('monitoring.inverter_reader', level='ERROR'), self.assertRaises(ValueError):
            device.read_all()
        device.connection.disconnect.assert_called_once()
