"""Recorded, non-patient syringe payloads; no hardware or sibling repo required."""
import json
import math
from pathlib import Path
import unittest

from app.devices.mir_protocol import (MirProtocolError, decode_flow, decode_results,
                                      decode_step, parse_identity, parse_record)


FIXTURE = json.loads((Path(__file__).parent / 'fixtures' / 'mir_minispir_ii_19.json').read_text())


class MirProtocolTests(unittest.TestCase):
    def test_identity_is_scoped_to_observed_profile_and_serial_is_not_hardcoded(self):
        raw = bytes.fromhex(FIXTURE['identity']['raw_hex'])
        identity = parse_identity(raw)
        self.assertEqual(identity['profile'], FIXTURE['profile'])
        self.assertEqual(identity['firmware'], '1.9')
        self.assertEqual(identity['serial'], 'C07416')
        self.assertEqual(identity['raw_hex'], raw.hex())
        self.assertEqual(parse_identity(raw[:6] + b'D12345' + raw[12:])['serial'], 'D12345')
        for bad in (raw[:-1], raw + b'\0', b'\x0c' + raw[1:], raw[:1] + b'2.0\0' + raw[5:],
                    raw[:5] + b'\xc3' + raw[6:], raw[:6] + b'\0' + raw[7:]):
            with self.subTest(raw=bad):
                with self.assertRaises(MirProtocolError): parse_identity(bad)

    def test_status_records_are_not_flow_and_step_is_volume_not_period(self):
        for trial in FIXTURE['trials']:
            records = trial['live']
            tag, _ = parse_record(bytes.fromhex(records['idle']['raw_hex']))
            self.assertEqual(tag, 0xff)
            self.assertNotEqual(tag, 0x10)
            self.assertEqual(parse_record(bytes.fromhex(records['stop_ack']['raw_hex'])), (4, 0))
            self.assertEqual(decode_step(bytes.fromhex(records['step']['raw_hex'])), .03)
            tag, word = parse_record(bytes.fromhex(records['flow_negative']['raw_hex']))
            self.assertEqual(tag, 0x10)
            self.assertLess(decode_flow(word), 0)
            tag, word = parse_record(bytes.fromhex(records['flow_positive']['raw_hex']))
            self.assertEqual(tag, 0x10)
            self.assertGreater(decode_flow(word), 0)
        for bad in (b'', b'\x10\0', b'\x10\0\0\0'):
            with self.assertRaises(MirProtocolError): parse_record(bad)
        for bad in (b'\xff\x01\x2c', b'\x30\0\0'):
            with self.assertRaises(MirProtocolError): decode_step(bad)

    def test_literal_vb6_sign_arithmetic_including_32768_boundary(self):
        self.assertEqual(decode_flow(0), 0)
        self.assertEqual(decode_flow(100), 1)
        self.assertEqual(decode_flow(32768), 327.68)
        self.assertEqual(decode_flow(32769), -327.66)
        self.assertEqual(decode_flow(65535), 0)
        self.assertEqual(decode_flow(65534), -.01)
        for bad in (-1, 65536, float('nan'), 12.5, '12', True):
            with self.assertRaises(MirProtocolError): decode_flow(bad)

    def test_all_twelve_device_metrics_match_three_syringe_trials(self):
        mapping = {'fvc':'FVC_L', 'fev1':'FEV1_L', 'pef':'PEF_Lps',
                   'fef2575':'FEF2575_Lps', 'duracion':'FET_s',
                   'fef25':'FEF25_Lps', 'fef50':'FEF50_Lps', 'fef75':'FEF75_Lps',
                   'fev3':'FEV3_L'}
        for trial in FIXTURE['trials']:
            with self.subTest(trial=trial['name']):
                a2, a3 = (bytes.fromhex(trial[key]['raw_hex']) for key in ('a2', 'a3'))
                params = decode_results(a2, a3)
                expected = trial['expected_metrics']
                for key, source in mapping.items(): self.assertEqual(params[key], expected[source])
                self.assertAlmostEqual(params['fev1_fvc'], expected['FEV1_FVC_pct'] / 100)
                self.assertAlmostEqual(params['fev3_fvc'], expected['FEV3_FVC_pct'] / 100)
                self.assertEqual(params['bev'], expected['EVol_mL'] / 1000)
                self.assertEqual(params['mir']['a2']['raw_hex'], a2.hex())
                self.assertEqual(params['mir']['a3']['raw_hex'], a3.hex())
                self.assertEqual(params['mir']['curve_status'], 'experimental_base_scales')
                self.assertEqual(len(params['mir']['experimental_fv']), params['mir']['a3']['n_fv'])
                curve = params['vol_curve']
                self.assertEqual(curve[0], (0., 0., 0.))
                self.assertTrue(all(math.isfinite(v) for point in curve for v in point))
                self.assertTrue(all(a[0] < b[0] for a,b in zip(curve, curve[1:])))
                for a,b in zip(curve, curve[1:]):
                    self.assertAlmostEqual((b[0]-a[0])*b[2], .05)
                self.assertNotEqual(curve[-1][0], params['duracion'])
                self.assertNotEqual(curve[-1][1], params['fvc'])
                json.dumps(params, allow_nan=False)

    def test_corrupt_or_unsupported_blocks_fail_without_inventing_curves(self):
        trial = FIXTURE['trials'][0]
        a2, a3 = (bytes.fromhex(trial[key]['raw_hex']) for key in ('a2', 'a3'))
        for bad2,bad3 in ((a2[:-1],a3), (a2+b'\0',a3), (a2,a3[:-1]),
                          (a2,a3[:-2]), (a2,a3+b'\0\0'), (a2,b''),
                          (a2,b'\x01\0'+a3[2:]),
                          (a2[:2]+b'\0\0'+a2[4:],a3),
                          (a2[:4]+b'\0\0'+a2[6:],a3)):
            with self.subTest(a2=bad2.hex(),a3=bad3.hex()):
                with self.assertRaises(MirProtocolError): decode_results(bad2,bad3)


if __name__ == '__main__':
    unittest.main()
