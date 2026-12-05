"""Independent Winspiro database comparison for the 2 December USB capture.

Stored BYTE values/indices and all twelve A2 metrics are independently read
from Winspiro. Inspiration's drawing formula remains statically derived;
this capture has no runtime AddXY coordinates.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.fvc_display import display_curves
from test_mir_validation_20261130 import replay


FIXTURE = json.loads((Path(__file__).parent/'fixtures/mir_winspiro_20261202.json').read_text())


class WinspiroDecember2Tests(unittest.TestCase):
    def test_exact_usb_replay_matches_database_metrics_and_complete_three_segment_curve(self):
        self.check_capture(FIXTURE, (72,78,38), (3.62,2.85,6.02,3.68), [32,120,256,120])

    def test_exaggerated_final_inspiration_preserves_the_negative_volume_branch(self):
        fixture = json.loads((Path(__file__).parent/'fixtures/mir_winspiro_exaggerated_20261202.json').read_text())
        params = self.check_capture(fixture, (58,76,37), (2.9,2.25,5.4,3.59), [32,120,256,86])
        inspiration = params['mir']['drawing']['flow_volume_inspiration']
        self.assertAlmostEqual(inspiration[-1][0], -.9)
        self.assertTrue(any(volume < 0 and flow < 0 for volume, flow in inspiration))

    def check_capture(self, fixture, counts, metrics, bulk_sizes):
        with TemporaryDirectory() as folder:
            result, _ = replay(folder, fixture)
        params = result.params
        mapping = {
            'fvc': ('FVC_L', 1), 'fev1': ('FEV1_L', 1), 'pef': ('PEF_Lps', 1),
            'duracion': ('FET_s', 1), 'fef25': ('FEF25_Lps', 1),
            'fef50': ('FEF50_Lps', 1), 'fef75': ('FEF75_Lps', 1),
            'fef2575': ('FEF2575_Lps', 1), 'fev3': ('FEV3_L', 1),
            'fev1_fvc': ('FEV1_FVC_pct', 100),
            'fev3_fvc': ('FEV3_FVC_pct', 100), 'bev': ('EVol_mL', 1000),
        }
        for key, (source, divisor) in mapping.items():
            with self.subTest(metric=key):
                self.assertAlmostEqual(params[key], fixture['winspiro']['stored_parameters'][source]/divisor)
        self.assertEqual((params['fvc'], params['fev1'], params['pef'], params['duracion']),
                         metrics)
        raw = params['mir']['a3']
        stored = fixture['winspiro']['curves'][0]['stored']
        self.assertEqual((raw['n_fv'], raw['n_insp'], raw['n_vt']), counts)
        words = raw['fv_raw_be16'] + raw['insp_raw_be16'] + raw['vt_raw_be16']
        self.assertEqual(bytes(words).hex(), stored['curve_hex'])
        self.assertEqual(len(words), sum(counts))
        # Recorded A3 arrived in two completions; replay must consume both.
        self.assertEqual([len(bytes.fromhex(o['raw_hex'])) for o in fixture['operations']
                          if o['kind'] == 'bulk'], bulk_sizes)
        self.assertEqual(int(stored['INSPStart']), counts[0])
        self.assertEqual(int(stored['VTStart']), sum(counts[:2]))
        data = bytes.fromhex(stored['curve_hex'])
        inspiration = data[counts[0]:sum(counts[:2])]
        projected = params['mir']['drawing']['flow_volume_inspiration']
        self.assertEqual(len(projected), len(inspiration))
        for i, (point, value) in enumerate(zip(projected, inspiration)):
            self.assertAlmostEqual(point[0], metrics[0]-(i+1)*float(stored['step']))
            self.assertAlmostEqual(point[1], -value*float(stored['ampliFlusso']))
        fv, vt = display_curves(params)
        self.assertEqual(len(fv), sum(counts[:2])+1)  # EXP + INSP + visible origin.
        self.assertEqual(vt[0], [0., 0., 0.])
        self.assertEqual(vt[-1], [metrics[3], metrics[0], 0.])
        self.assertLess(min(point[2] for point in fv), 0.)
        for block in ('a2', 'a3'):
            self.assertEqual(params['mir'][block]['raw_hex'], fixture['trial'][block]['raw_hex'])
        return params


if __name__ == '__main__':
    unittest.main()
