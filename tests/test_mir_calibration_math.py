import json
from pathlib import Path
import unittest

from app.devices.mir_calibration_math import MirCalibrationAccumulator


class MirCalibrationMathTests(unittest.TestCase):
    def test_original_capture_reproduces_both_written_coefficients(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/mir_calibration_flow_20261127.json').read_text())
        raw = bytes.fromhex(fixture['records_hex'])
        accumulator = MirCalibrationAccumulator()
        strokes = [stroke for i in range(0, len(raw), 3)
                   if (stroke := accumulator.add_record(raw[i:i + 3])) is not None]
        result = accumulator.result()
        self.assertEqual(len(strokes), 13)
        self.assertEqual(result['expiration_pct'], 4.36)
        self.assertEqual(result['inspiration_pct'], 4.02)
        self.assertEqual(result['expiration_raw'], -436)
        self.assertEqual(result['inspiration_raw'], -402)
        self.assertEqual(result['wire_hex'], 'fe4cfe6e')
        self.assertTrue(result['coverage_complete'])
        for direction, name in [('push', 'exp'), ('pull', 'insp')]:
            bins = result['flow_bins'][direction]
            self.assertEqual(bins['counts'], fixture['expected'][name]['counts'])
            for actual, expected in zip(bins['means_pct'], fixture['expected'][name]['bucket_means']):
                self.assertAlmostEqual(actual, expected, places=12)
        # Volume-only averaging is a different algorithm and must not replace it.
        self.assertNotAlmostEqual(result['expiration_pct'], sum(s['error_pct'] for s in strokes if s['direction'] == 'push') / 6, places=2)

    def test_zero_and_idle_do_not_count_and_partial_tail_is_discarded(self):
        a = MirCalibrationAccumulator()
        for record in ['ff0000', '060000', '100000', '100064', 'a1012c',
                       '10ff9b', 'a3012c']:
            a.add_record(bytes.fromhex(record))
        result = a.result()
        self.assertFalse(result['coverage_complete'])
        self.assertEqual(result['wire_hex'], '00000000')
        a.add_record(bytes.fromhex('100064'))
        tail = a.result()
        self.assertEqual(tail['wire_hex'], result['wire_hex'])
        self.assertEqual(tail['discarded_pending_counts']['push'], [0, 1, 0, 0])
        tail['flow_bins']['push']['counts'][1] = 900
        self.assertEqual(a.result()['flow_bins']['push']['counts'][1], 1)

    def test_out_of_range_stroke_is_discarded_and_later_attempt_can_complete(self):
        a = MirCalibrationAccumulator()
        with self.assertRaises(ValueError):
            a.result()
        a.add_record(bytes.fromhex('100064'))
        rejected = a.add_record(bytes.fromhex('a30190'))
        self.assertFalse(rejected['accepted'])
        self.assertEqual(rejected['discard_reason'], 'volume-outside-±15-percent')
        self.assertEqual(a.attempts['pull'], 1)
        a.add_record(bytes.fromhex('10ff9b'))
        accepted = a.add_record(bytes.fromhex('a3012c'))
        self.assertTrue(accepted['accepted'])
        with self.assertRaises(ValueError):
            a.result()
        a.add_record(bytes.fromhex('100064'))
        a.add_record(bytes.fromhex('a1012c'))
        self.assertEqual(a.result()['flow_bins']['pull']['stroke_count'], 1)

    def test_attempt_limit_is_per_direction(self):
        a = MirCalibrationAccumulator(max_attempts_per_direction=2)
        for marker in ('a10190', 'a10190'):
            a.add_record(bytes.fromhex('100064'))
            self.assertFalse(a.add_record(bytes.fromhex(marker))['accepted'])
        a.add_record(bytes.fromhex('100064'))
        with self.assertRaisesRegex(ValueError, '20 intentos'):
            a.add_record(bytes.fromhex('a10190'))

    def test_unsupported_records_and_gross_strokes_invalidate_session(self):
        for record in [b'', bytes.fromhex('a20000')]:
            a = MirCalibrationAccumulator()
            a.add_record(bytes.fromhex('100064'))
            with self.assertRaises(ValueError):
                a.add_record(record)
            with self.assertRaises(ValueError):
                a.result()

    def test_only_observed_syringe_profile_and_conservative_guard(self):
        for target in [True, 0, 1, float('nan'), float('inf'), '3']:
            with self.assertRaises(ValueError):
                MirCalibrationAccumulator(target)
        for margin in [0, -1, 16, float('nan'), True]:
            with self.assertRaises(ValueError):
                MirCalibrationAccumulator(max_stroke_error_pct=margin)


if __name__ == '__main__':
    unittest.main()
