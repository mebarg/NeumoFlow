"""Replay the complete 30 November Winspiro FVC vendor exchange offline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.fvc_display import display_curves
from test_mir_driver import Clock


FIXTURE = json.loads((Path(__file__).parent / 'fixtures/mir_winspiro_validation_20261130.json').read_text())


class RecordedUSB:
    """Strictly consume recorded operations; never synthesize ACK or payloads."""
    def __init__(self, operations=None):
        self.cursor = 0
        self.closed = False
        self.operations = FIXTURE['operations'] if operations is None else operations

    def open(self):
        pass

    def take(self, kind, request=None):
        operation = self.operations[self.cursor]
        if operation['kind'] != kind or (request is not None and operation['request'] != request):
            raise AssertionError((self.cursor, operation, kind, request))
        self.cursor += 1
        return operation

    def command(self, request):
        self.take('command', request)

    def query(self, request, timeout_ms=100):
        return bytes.fromhex(self.take('query', request)['raw_hex'])

    def read_exact(self, length):
        raw = bytearray()
        while len(raw) < length:
            chunk = bytes.fromhex(self.take('bulk')['raw_hex'])
            if not chunk:
                raise AssertionError('Empty recorded bulk chunk')
            raw.extend(chunk)
        if len(raw) != length:
            raise AssertionError((len(raw), length))
        return bytes(raw)

    def close(self):
        self.closed = True


def replay(folder, fixture=FIXTURE):
    clock = Clock()
    usb = RecordedUSB(fixture['operations'])
    driver = MiniSpirDriver(transport=usb, clock=clock, sleep=clock.sleep,
                           record_path=Path(folder) / 'replay.usb.jsonl')
    samples = []
    try:
        driver.open()
        driver.prepare(lambda _: None)
        config = CaptureConfig(driver.environment_for_patient(True))
        driver.start_capture(config)
        while fixture['operations'][usb.cursor]['kind'] == 'query':
            for sample in driver.read_samples():
                samples.append(driver.capture_sample(sample, samples[0] if samples else sample, config))
        preview = driver.preview(samples, config)
        result = driver.finalize_capture(samples, config)
        if usb.cursor != len(fixture['operations']):
            raise AssertionError('Recorded exchange not fully consumed')
        return result, preview
    finally:
        driver.close()


class RecordedWinspiroValidationTests(unittest.TestCase):
    def test_full_driver_replay_matches_twelve_stored_metrics_and_all_curve_values(self):
        with TemporaryDirectory() as folder:
            result, preview = replay(folder)
        params = result.params
        stored = FIXTURE['winspiro']['stored_parameters']
        mappings = {
            'fvc': ('FVC_L', 1), 'fev1': ('FEV1_L', 1), 'pef': ('PEF_Lps', 1),
            'duracion': ('FET_s', 1), 'fef75': ('FEF75_Lps', 1),
            'fef2575': ('FEF2575_Lps', 1), 'fef25': ('FEF25_Lps', 1),
            'fef50': ('FEF50_Lps', 1), 'fev3': ('FEV3_L', 1),
            'bev': ('EVol_mL', 1000), 'fev1_fvc': ('FEV1_FVC_pct', 100),
            'fev3_fvc': ('FEV3_FVC_pct', 100),
        }
        for key, (source, divisor) in mappings.items():
            with self.subTest(metric=key):
                self.assertAlmostEqual(params[key], stored[source]/divisor, places=12)
        for block in ('a2', 'a3'):
            self.assertEqual(params['mir'][block]['raw_hex'], FIXTURE['trial'][block]['raw_hex'])
        stored_curve = FIXTURE['winspiro']['curves'][0]['stored']
        words = params['mir']['a3']['fv_raw_be16'] + params['mir']['a3']['vt_raw_be16']
        self.assertEqual(bytes(words).hex(), stored_curve['curve_hex'])
        self.assertEqual(len(words), 92)
        self.assertEqual(params['mir']['a3']['n_fv'], 62)
        self.assertEqual(params['mir']['a3']['n_vt'], 30)
        self.assertAlmostEqual(params['mir']['scale_selection']['step_L'], float(stored_curve['step']))
        self.assertAlmostEqual(params['mir']['scale_selection']['amplitude_Lps_per_unit'],
                               float(stored_curve['ampliFlusso']))
        fv, vt = display_curves(params)
        self.assertEqual(len(fv), 62)
        self.assertEqual(vt[-1][:2], [params['duracion'], params['fvc']])
        self.assertEqual(preview[0], (0., 0., 0.))
        self.assertEqual([(v, q) for _, v, q in preview[1:]],
                         [(s['volume_l'], s['flow_lps']) for s in result.samples])
        self.assertEqual(params['acq_curve'], [(s['t_s'], s['volume_l'], s['flow_lps']) for s in result.samples])
        self.assertFalse(params['mir']['measurement_policy']['host_btps_applied'])
        self.assertFalse(params['mir']['measurement_policy']['host_calibration_applied'])


if __name__ == '__main__':
    unittest.main()
