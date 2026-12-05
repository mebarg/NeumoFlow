"""Regression against matched Winspiro storage, not just USB-to-USB replay."""
import json
from pathlib import Path
import unittest

from app.devices.mir_protocol import decode_results
from app.fvc_display import display_curves

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/mir_winspiro_stored_20261127.json').read_text())
NEW_FIXTURE = json.loads((Path(__file__).parent / 'fixtures/mir_winspiro_stored_20261128.json').read_text())
TRIALS = FIXTURE['trials'] + NEW_FIXTURE['trials']


class WinspiroStoredCurveTests(unittest.TestCase):
    def test_vt_points_match_actual_teechart_calls_including_both_endpoints(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/mir_winspiro_runtime_vt_20261129.json').read_text())
        entries = []
        for trial in fixture['trials']:
            with self.subTest(trial=trial['label']):
                params = decode_results(bytes.fromhex(trial['a2_hex']), bytes.fromhex(trial['a3_hex']))
                params['device'] = {'driver_id': 'mir-minispir-ii', 'quality_profile': None}
                _, displayed = display_curves(params)
                actual = params['mir']['drawing']['volume_time']
                self.assertEqual(displayed[0], [0., 0., 0.])
                self.assertEqual([point[:2] for point in displayed[1:]], actual)
                calls = trial['calls']
                entries.extend(calls)
                self.assertEqual(len(actual), len(calls))
                for point, call in zip(actual, calls):
                    self.assertAlmostEqual(point[0], call['argument1'], places=12)
                    self.assertAlmostEqual(point[1], call['argument2'], places=12)
                self.assertEqual(calls[-2]['caller_rva'], '0x2202f45')
                self.assertEqual(calls[-1]['caller_rva'], '0x22030e0')
                self.assertEqual(actual[-2], actual[-1])
        self.assertEqual(len(entries), 187)
        self.assertEqual({e['id'] for e in entries}, {r['id'] for r in fixture['returns']})
        self.assertTrue(all(r['hresult'] == 0 for r in fixture['returns']))

    def test_fv_points_match_observed_teechart_calls(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/mir_winspiro_runtime_fv_20261129.json').read_text())
        entries = []
        for trial in fixture['trials']:
            with self.subTest(sequence=trial['sequence']):
                calls = trial['runtime_calls']
                entries.extend(calls)
                self.assertEqual(calls[0]['caller_rva'], '0x23cf933')
                self.assertEqual(calls[-1]['caller_rva'], '0x23d0417')
                for boundary in (calls[0], calls[-1]):
                    self.assertEqual([boundary['argument1'], boundary['argument2']], [0., 0.])
                # Winspiro adds two origin/closure calls around the actual FV points.
                actual = [[c['argument1'], c['argument2']] for c in calls[1:-1]]
                params = decode_results(bytes.fromhex(trial['a2_hex']), bytes.fromhex(trial['a3_hex']))
                expected = params['mir']['drawing']['flow_volume']
                self.assertEqual(len(actual), len(expected))
                for point, wanted in zip(actual, expected):
                    for coordinate, reference in zip(point, wanted):
                        self.assertAlmostEqual(coordinate, reference, places=12)
        self.assertEqual(len(entries), 318)
        self.assertEqual({e['id'] for e in entries}, {r['id'] for r in fixture['returns']})
        self.assertTrue(all(r['hresult'] == 0 for r in fixture['returns']))

    def test_usb_decoder_matches_original_stored_bytes_indices_scales_and_all_twelve_metrics(self):
        mapping = {'fvc': 'FVC_L', 'fev1': 'FEV1_L', 'pef': 'PEF_Lps',
                   'fef75': 'FEF75_Lps', 'fef2575': 'FEF2575_Lps', 'duracion': 'FET_s',
                   'fef25': 'FEF25_Lps', 'fef50': 'FEF50_Lps', 'fev3': 'FEV3_L'}
        for trial in TRIALS:
            with self.subTest(trial=trial['label']):
                params = decode_results(bytes.fromhex(trial['a2_hex']), bytes.fromhex(trial['a3_hex']))
                stored = trial['stored']; metrics = trial['stored_metrics']
                raw = params['mir']['a3']
                self.assertEqual(bytes(raw['fv_raw_be16'] + raw['vt_raw_be16']).hex(), stored['curve_hex'])
                self.assertEqual(int(stored['EXPStart']), 0)
                self.assertEqual(int(stored['INSPStart']), raw['n_fv'])
                self.assertEqual(int(stored['VTStart']), raw['n_fv'])
                self.assertAlmostEqual(params['mir']['scale_selection']['step_L'], float(stored['step']), places=12)
                self.assertAlmostEqual(params['mir']['scale_selection']['amplitude_Lps_per_unit'], float(stored['ampliFlusso']), places=12)
                for key, db_key in mapping.items():
                    self.assertEqual(params[key], metrics[db_key])
                self.assertAlmostEqual(params['bev'], metrics['EVol_mL'] / 1000.)
                self.assertAlmostEqual(params['fev1_fvc'], metrics['FEV1_FVC_pct'] / 100.)
                self.assertAlmostEqual(params['fev3_fvc'], metrics['FEV3_FVC_pct'] / 100.)

    def test_fv_projection_matches_static_transcription_applied_to_stored_arrays(self):
        for trial in TRIALS:
            with self.subTest(trial=trial['label']):
                params = decode_results(bytes.fromhex(trial['a2_hex']), bytes.fromhex(trial['a3_hex']))
                params['device'] = {'driver_id': 'mir-minispir-ii', 'quality_profile': None}
                fv, vt = display_curves(params)
                actual = [[p[1], p[2]] for p in fv]
                expected = (trial['expected_fv'] if 'expected_fv' in trial else
                            trial['expected_fv_from_native_transcription'])
                # Historical VT transcriptions remain archived in the fixtures;
                # their end-current-index guard was disproven by runtime calls.
                self.assertEqual(len(actual), len(expected))
                for point, known in zip(actual, expected):
                    for value, wanted in zip(point, known):
                        self.assertAlmostEqual(value, wanted, places=12)

    def test_device_quality_word_matches_winspiro_record_quality_without_inferring_acceptability(self):
        for trial in NEW_FIXTURE['trials']:
            with self.subTest(trial=trial['label']):
                raw = bytes.fromhex(trial['a2_hex'])
                quality_word = int.from_bytes(raw[10:12], 'big')
                self.assertEqual(format(quality_word, '016b'), trial['stored_quality']['RecordQuality'])


if __name__ == '__main__':
    unittest.main()
