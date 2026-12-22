"""Replay USB captures from a physical Spirobank II New 3.2."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.devices import CaptureConfig, create_driver
from app.devices.mir import SpirobankDriver
from app.devices.mir_protocol import MirProtocolError, SPIROBANK_PROFILE, parse_identity
from test_mir_driver import Clock, ReplayUSB

FIXTURE = json.loads((Path(__file__).parent / 'fixtures/mir_spirobank_ii_32.json').read_text())


class SpirobankReplay(ReplayUSB):
    def read_exact(self, length):
        if self.pending is None:
            return bytes.fromhex(FIXTURE['identity']['raw_hex'])
        return super().read_exact(length)


class SpirobankTests(unittest.TestCase):
    def test_identity_is_separate_from_minispir(self):
        raw = bytes.fromhex(FIXTURE['identity']['raw_hex'])
        with self.assertRaises(MirProtocolError):
            parse_identity(raw)
        self.assertEqual(parse_identity(raw, SPIROBANK_PROFILE)['firmware'], '3.2')
        descriptor = create_driver('mir-spirobank-ii').descriptor
        self.assertEqual(descriptor.modes, frozenset({'fvc','svc','mvv'}))
        self.assertEqual(descriptor.calibration_profile, 'mir-verification')
        self.assertEqual(descriptor.name, 'MIR Spirobank II New')
        self.assertTrue(descriptor.can_adjust_calibration)

    def _replay_winspiro(self, filename):
        # Manual stop, USB payloads and independent Winspiro Jet values.
        path = Path(__file__).parent / 'fixtures' / filename
        trial = json.loads(path.read_text())
        reference = trial['winspiro']
        records = [bytes.fromhex(x) for x in trial['live']['flow_hex']]
        clock = Clock()
        transport = SpirobankReplay(trial, records=records)
        with TemporaryDirectory() as folder:
            driver = SpirobankDriver(transport=transport, clock=clock, sleep=clock.sleep,
                                     record_path=Path(folder) / 'record.jsonl')
            try:
                driver.open()
                driver.prepare(lambda _: None)
                config = CaptureConfig(driver.environment_for_patient(True))
                driver.start_capture(config)
                samples = []
                for _ in records:
                    samples.extend(driver.read_samples())
                params = driver.finalize_capture(samples, config).params
                curves = driver.render_saved_curves(params)
            finally:
                driver.close()
        self.assertIn(0x1b, transport.commands)
        self.assertEqual({k: params[k] for k in reference['params']}, reference['params'])
        mir = params['mir']
        scale = mir['scale_selection']
        self.assertEqual(scale['step_L'], reference['step'])
        self.assertEqual(scale['amplitude_Lps_per_unit'], reference['amplitude'])
        a3 = mir['a3']
        points = bytes.fromhex(reference['curve_hex'])
        start, end = reference['insp_start'], reference['vt_start']
        self.assertEqual(bytes(a3['fv_raw_be16']), points[:start])
        self.assertEqual(bytes(a3['insp_raw_be16']), points[start:end])
        self.assertEqual(bytes(a3['vt_raw_be16']), points[end:])
        return params, curves

    def test_winspiro_fvc_with_final_inspiration(self):
        params, curves = self._replay_winspiro('mir_spirobank_winspiro_inspiration_32.json')
        mir = params['mir']
        self.assertEqual(mir['a3']['n_insp'], 82)
        self.assertEqual(params['fivc'], 4.07)
        branch = curves.flow_volume[-82:]
        for i, (v, q) in enumerate(branch, 1):
            self.assertAlmostEqual(v, 3.82 - i * 0.05)
            self.assertAlmostEqual(q, -mir['a3']['insp_raw_be16'][i-1] * 0.0627)
        self.assertEqual(tuple(curves.volume_time[-1]), (4.27, 3.82))

    def test_winspiro_fvc_without_final_inspiration(self):
        params, curves = self._replay_winspiro('mir_spirobank_winspiro_fvc_32.json')
        self.assertNotIn('fivc', params)
        mir = params['mir']
        self.assertEqual(mir['a3']['n_insp'], 0)
        self.assertFalse(mir['drawing']['flow_volume_inspiration'])
        self.assertTrue(all(q >= 0 for _, q in curves.flow_volume))
        self.assertEqual(tuple(curves.volume_time[-1]), (4.61, 3.89))

    def test_manual_and_automatic_end_replay(self):
        for trial, expected, automatic in zip(FIXTURE['trials'], [(3.02, 2.73, 6.01), (3.54, 2.85, 6.49), (3.58, 2.04, 2.43)], [False, True, True]):
            with self.subTest(trial=trial['name']), TemporaryDirectory() as folder:
                clock = Clock()
                transport = SpirobankReplay(trial, natural_end=automatic)
                driver = SpirobankDriver(transport=transport, clock=clock, sleep=clock.sleep,
                                         record_path=Path(folder) / 'record.jsonl')
                try:
                    driver.open()
                    driver.prepare(lambda _: None)
                    config = CaptureConfig(driver.environment_for_patient(True))
                    driver.start_capture(config)
                    samples = []
                    for _ in trial['live']['records']:
                        samples.extend(driver.read_samples())
                    if automatic:
                        driver.read_samples()
                        self.assertTrue(driver.capture_complete)
                    result = driver.finalize_capture(samples, config)
                    params = result.params
                    self.assertEqual(tuple(params[k] for k in ('fvc', 'fev1', 'pef')), expected)
                    self.assertEqual(params['device']['driver_id'], 'mir-spirobank-ii')
                    self.assertEqual(params['mir']['profile'], SPIROBANK_PROFILE)
                    self.assertEqual(params['mir']['a2']['raw_hex'], trial['a2']['raw_hex'])
                    curves = driver.render_saved_curves(params)
                    self.assertIsNotNone(curves)
                    if trial['name'] == 'final-inspiration-automatic-end':
                        self.assertEqual(params['mir']['a3']['n_insp'], 73)
                        self.assertTrue(any(flow < 0 for _, flow in curves.flow_volume))
                    self.assertEqual(0x1b in transport.commands, not automatic)
                finally:
                    driver.close()


class SpirobankVolumeTransport(SpirobankReplay):
    def query(self, request, timeout_ms=100):
        if request in (2, 4):
            return bytes.fromhex(self.trial['header'])
        return super().query(request, timeout_ms)


class SpirobankSvcTests(unittest.TestCase):
    def test_winspiro_svc_profile_manual_stop(self):
        self._check_winspiro_svc('mir_spirobank_winspiro_svc_32.json', 'evc', 198)

    def test_winspiro_ivc_profile_manual_stop(self):
        self._check_winspiro_svc('mir_spirobank_winspiro_ivc_32.json', 'ivc', 205)

    def _check_winspiro_svc(self, filename, direction, count):
        # Winspiro sent 1B before the 04 acknowledgement. Exclude idle polls.
        path = Path(__file__).parent / 'fixtures' / filename
        trial = json.loads(path.read_text())
        reference = trial['winspiro']
        records = [bytes.fromhex(x) for x in trial['records']]
        transport = SpirobankVolumeTransport(trial, records=records)
        clock = Clock()
        with TemporaryDirectory() as folder:
            driver = SpirobankDriver(transport=transport, clock=clock, sleep=clock.sleep,
                                     record_path=Path(folder) / 'svc.jsonl')
            try:
                driver.open()
                driver.prepare(lambda _: None)
                config = CaptureConfig(driver.environment_for_patient(True), mode='svc', direction='auto')
                driver.start_capture(config)
                samples = []
                for _ in records:
                    samples.extend(driver.read_samples())
                self.assertFalse(driver.capture_complete)
                params = driver.finalize_capture(samples, config).params
            finally:
                driver.close()
        self.assertIn(0x1b, transport.commands)
        self.assertEqual(params['direction'], direction)
        self.assertEqual({k: params[k] for k in reference['params']}, reference['params'])
        self.assertTrue(params['mir']['live_profile_ready_event']['seen'])
        stream = params['mir']['svc_stream']
        self.assertEqual(stream['raw_hex'], reference['curve_hex'])
        self.assertEqual(stream['interval_s'], reference['step'])
        self.assertEqual(stream['n_volumes'], count)
        raw = bytes.fromhex(reference['curve_hex'])
        curve = params['acq_curve']
        self.assertEqual(len(curve), count + 1)  # Includes the presentation origin.
        for i, (time, volume, _) in enumerate(curve[1:], 1):
            self.assertAlmostEqual(time, i * reference['step'])
            word = int.from_bytes(raw[3*i+1:3*i+3], 'big')
            self.assertAlmostEqual(volume, (word - 5000) / 100)

    def test_native_svc_profile_and_automatic_stop(self):
        trials = json.loads((Path(__file__).parent / 'fixtures/mir_spirobank_svc_32.json').read_text())
        for trial, expected in zip(trials, [(1.10, .83, .27, .61), (3.85, 2.48, 1.37, .47)]):
            with TemporaryDirectory() as folder:
                clock = Clock()
                transport = SpirobankVolumeTransport({'header':trial['header'], 'a2':{'raw_hex':trial['a2']}},
                                                  records=[bytes.fromhex(x) for x in trial['records'] if x != '040000'], natural_end=True)
                driver = SpirobankDriver(transport=transport, clock=clock, sleep=clock.sleep,
                                         record_path=Path(folder) / 'svc.jsonl')
                try:
                    driver.open()
                    driver.prepare(lambda _: None)
                    config = CaptureConfig(driver.environment_for_patient(True), mode='svc', direction='auto')
                    driver.start_capture(config)
                    samples = []
                    for _ in trial['records']:
                        samples.extend(driver.read_samples())
                    self.assertTrue(driver.capture_complete)
                    params = driver.finalize_capture(samples, config).params
                    self.assertEqual(tuple(params[k] for k in ('svc','ic','erv','vt')), expected)
                    self.assertEqual(params['direction'], 'evc')
                    self.assertEqual(params['mir']['profile'], SPIROBANK_PROFILE)
                    self.assertEqual(params['device']['timing'], 'device-40-interval-ms')
                    self.assertEqual(params['mir']['svc_stream']['interval_s'], .108)
                    self.assertTrue(params['mir']['live_profile_ready_event']['seen'])
                    self.assertNotIn(0x1b, transport.commands)
                finally:
                    driver.close()


class SpirobankMvvTests(unittest.TestCase):
    def test_native_mvv_and_manual_interruption(self):
        trials = json.loads((Path(__file__).parent / 'fixtures/mir_spirobank_mvv_32.json').read_text())
        trial, = trials
        for complete in (True, False):
            with self.subTest(complete=complete):
                self._replay_mvv(trial, 97.1, complete)

    def test_winspiro_mvv_native_end(self):
        path = Path(__file__).parent / 'fixtures/mir_spirobank_winspiro_mvv_32.json'
        trial = json.loads(path.read_text())
        reference = trial['winspiro']
        self.assertEqual(trial['records'][-1], '040000')
        params = self._replay_mvv(trial, reference['mvv'], True)
        self.assertTrue(params['mir']['device_ended_automatically'])
        stream = params['mir']['mvv_stream']
        self.assertEqual(stream['raw_hex'], reference['curve_hex'])
        self.assertEqual(stream['interval_s'], reference['step'])
        self.assertEqual(stream['n_volumes'], 437)
        self.assertAlmostEqual(params['curve_duration_s'], 8.74)
        from app.winspiro_import import volume_curve
        expected = volume_curve([dict(CurvePoints=bytes.fromhex(reference['curve_hex']),
                                      Step=reference['step'], EXPStart=3, INSPStart=0, VTStart=0)])
        self.assertEqual([list(point) for point in params['acq_curve']], expected)

    def _replay_mvv(self, trial, expected, complete):
        with TemporaryDirectory() as folder:
            clock = Clock()
            records = [bytes.fromhex(x) for x in trial['records'] if x != '040000']
            transport = SpirobankVolumeTransport({'header':trial['header'], 'a2':{'raw_hex':trial['a2']}},
                                                 records=records, natural_end=complete)
            driver = SpirobankDriver(transport=transport, clock=clock, sleep=clock.sleep,
                                     record_path=Path(folder) / 'mvv.jsonl')
            try:
                driver.open()
                driver.prepare(lambda _: None)
                config = CaptureConfig(driver.environment_for_patient(True), mode='mvv')
                driver.start_capture(config)
                samples = []
                for _ in records:
                    samples.extend(driver.read_samples())
                if complete:
                    driver.read_samples()
                    self.assertTrue(driver.capture_complete)
                params = driver.finalize_capture(samples, config).params
                self.assertEqual(params['mvv'], expected if complete else None)
                self.assertEqual(params['mir']['profile'], SPIROBANK_PROFILE)
                self.assertEqual(params['mir']['mvv_stream']['interval_s'], .02)
                self.assertEqual(params['mir']['mvv_stream']['n_volumes'], len(records))
                self.assertEqual(params['mir']['supported_scope']['native_result_word'], 67)
                self.assertEqual(0xa2 in transport.reads, complete)
                self.assertEqual(0x1b in transport.commands, not complete)
                return params
            finally:
                driver.close()


class SpirobankSyringeTests(unittest.TestCase):
    def test_five_confirmed_strokes_and_automatic_end(self):
        from collections import deque
        from test_mir_calibration import CalibrationUSB
        from app.workers import CalibrationSessionWorker

        class SpirobankSyringeTransport(CalibrationUSB):
            def read_exact(self, length):
                return bytes.fromhex(FIXTURE['identity']['raw_hex'])

        records = json.loads((Path(__file__).parent / 'fixtures/mir_spirobank_syringe_32.json').read_text())
        with TemporaryDirectory() as folder:
            clock = Clock()
            transport = SpirobankSyringeTransport(records)
            transport.coefficients = deque([bytes.fromhex('fe0000'), bytes.fromhex('fd0000')])
            driver = SpirobankDriver(transport=transport, clock=clock, sleep=clock.sleep,
                                     record_path=Path(folder) / 'syringe.jsonl')
            worker = CalibrationSessionWorker({'syringe_volume_L':3, 'mode':'mir-verification'},
                                              driver_factory=lambda:driver)
            strokes, errors, statuses = [], [], []
            worker.stroke_finished.connect(strokes.append)
            worker.failed.connect(errors.append)
            worker.status.connect(statuses.append)
            worker.run()
            self.assertEqual(errors, [])
            self.assertEqual([s['vol_modelo'] for s in strokes if s], [-3.04,2.98,-2.88,2.93,-2.86])
            self.assertIn('Captura MIR finalizada', statuses)
            self.assertNotIn(0x85, transport.commands)
            self.assertEqual(transport.commands.count(0x1c), 1)
            self.assertTrue(transport.closed)

    def test_winspiro_adjustment_and_native_stop(self):
        from test_mir_calibration import TransactionCalibrationUSB

        class SpirobankUSB(TransactionCalibrationUSB):
            def read_exact(self, length):
                return bytes.fromhex(FIXTURE['identity']['raw_hex'])

        fixture = json.loads((Path(__file__).parent / 'fixtures/mir_spirobank_adjust_32.json').read_text())
        data = bytes.fromhex(fixture['records_hex'])
        records = [data[i:i+3].hex() for i in range(0, len(data), 3)]
        for apply in (True, False):
            with self.subTest(apply=apply), TemporaryDirectory() as folder:
                clock = Clock()
                usb = SpirobankUSB(records + ['040000'])
                original = bytes(4) if apply else bytes.fromhex('00a400a4')
                usb.current = original
                driver = SpirobankDriver(transport=usb, clock=clock, sleep=clock.sleep,
                                         record_path=Path(folder) / 'adjust.jsonl')
                try:
                    driver.open()
                    driver.prepare(lambda _: None)
                    driver.begin_calibration({'mode': 'mir-adjust', 'syringe_volume_L': 3})
                    strokes = [driver.capture_calibration_stroke(lambda: False, lambda _: None)
                               for _ in range(12)]
                    self.assertEqual([s['vol_modelo'] for s in strokes],
                                     [2.96, -2.94, 2.92, -2.89, 2.96, -2.97,
                                      2.96, -2.97, 2.95, -2.95, 2.96, -3.00])
                    if apply:
                        proposal = driver.apply_device_calibration()
                        self.assertEqual(proposal['expiration_pct'], -1.64)
                        self.assertEqual(proposal['inspiration_pct'], -1.64)
                        self.assertEqual(usb.writes, ['00000000', fixture['wire_hex']])
                    else:
                        self.assertIsNone(driver.capture_calibration_stroke(lambda: False, lambda _: None))
                        self.assertFalse(driver.verification.committed)
                        self.assertEqual(usb.current, original)
                finally:
                    driver.close()
