"""Replay the captured bench protocol without touching hardware."""
from collections import deque
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.devices import CaptureConfig, create_driver
from app.devices.mir import MiniSpirDriver
from app.devices.mir_protocol import MirProtocolError
from app.devices.mir_usb import MiniSpirUSB
from app.devices.base import DeviceSample
from app.workers import StudySessionWorker


FIXTURE = json.loads((Path(__file__).parent / 'fixtures/mir_minispir_ii_19.json').read_text())


class Clock:
    def __init__(self): self.now = 1000.
    def __call__(self): return self.now
    def sleep(self, seconds): self.now += seconds


class ReplayUSB:
    def __init__(self, trial, records=None, natural_end=False):
        self.trial = trial
        self.records = deque(bytes.fromhex(p['raw_hex']) for p in trial['live']['records']) if records is None else deque(records)
        self.commands, self.reads = [], []
        self.closed = self.stopped = self.acked = False
        self.natural_end = natural_end
        self.pending = None
        self.record = lambda *args, **kwargs: None
    def open(self): pass
    def command(self, request):
        self.commands.append(request)
        self.record('command', request=request)
        if request == 0x00:
            self.pending = None
            self.stopped = self.acked = False
        if request == 0x1b: self.stopped = True
    def query(self, request, timeout_ms=100):
        self.reads.append(request)
        if request == 8:
            data = bytes.fromhex(self.trial['live']['step']['raw_hex'])
        elif request == 1:
            if self.stopped or self.natural_end and not self.records:
                data = b'\x04\0\0'
                self.acked = True
            else:
                data = self.records.popleft() if self.records else b'\xff\0\0'
        else:
            if not self.acked: raise AssertionError('Descarga sin confirmación de parada')
            self.pending = 'a2' if request == 0xa2 else 'a3'
            data = (len(bytes.fromhex(self.trial[self.pending]['raw_hex']))).to_bytes(4, 'big')
        self.record('query', request=request, raw_hex=data.hex())
        return data
    def read_exact(self, length):
        data = bytes.fromhex(FIXTURE['identity']['raw_hex'] if self.pending is None else self.trial[self.pending]['raw_hex'])
        if len(data) != length: raise AssertionError('Longitud incorrecta')
        self.record('bulk', raw_hex=data.hex())
        return data
    def close(self): self.closed = True


class MIRDriverTests(unittest.TestCase):
    def test_live_vt_follows_flow_instead_of_usb_poll_intervals(self):
        from dataclasses import replace
        driver = MiniSpirDriver()
        samples = [DeviceSample(t, q, volume_l=v) for t, q, v in
                   [(0., 3., .03), (.015, 1.5, .06), (.030, .75, .09)]]
        curve = driver.preview(samples, None)
        self.assertEqual(curve[0], (0., 0., 0.))
        for point, expected in zip(curve[1:], [.01, .03, .07]):
            self.assertAlmostEqual(point[0], expected)
        self.assertEqual([(v, q) for _, v, q in curve[1:]],
                         [(s.volume_l, s.flow_lps) for s in samples])
        delayed = [replace(s, t_s=s.t_s*10+4) for s in samples]
        self.assertEqual(curve, driver.preview(delayed, None))
        self.assertEqual(driver.preview(samples[:2], None), curve[:3])
        self.assertEqual([s.t_s for s in samples], [0., .015, .030])

    def test_live_vt_handles_zero_flow_reversal_and_empty_capture(self):
        driver = MiniSpirDriver()
        self.assertEqual(driver.preview([], None), [])
        samples = [DeviceSample(t, q, volume_l=v) for t, q, v in
                   [(0., 0., 0.), (.015, -2., -.03), (.030, 0., -.03),
                    (.045, 1., 0.)]]
        curve = driver.preview(samples, None)
        for point, expected in zip(curve, [0., 0., .015, .015, .045]):
            self.assertAlmostEqual(point[0], expected)
        self.assertEqual([v for _, v, _ in curve], [0., 0., -.03, -.03, 0.])

    def make_driver(self, folder, trial=None, **kwargs):
        trial = trial or FIXTURE['trials'][0]
        clock = Clock()
        usb = ReplayUSB(trial, **kwargs)
        driver = MiniSpirDriver(transport=usb, clock=clock, sleep=clock.sleep,
                               record_path=Path(folder) / 'record.jsonl')
        return driver, usb, clock

    def test_repeated_efforts_repeat_identity_and_do_not_reuse_previous_metrics(self):
        with TemporaryDirectory() as tmp:
            driver, usb, clock = self.make_driver(tmp)
            driver.open(); driver.prepare(lambda _: None)
            config = CaptureConfig(driver.environment_for_patient(True))
            for trial in FIXTURE['trials']:
                usb.trial = trial
                usb.records = deque(bytes.fromhex(p['raw_hex']) for p in trial['live']['records'])
                driver.start_capture(config)
                samples = []
                for _ in trial['live']['records']:
                    samples.extend(driver.read_samples())
                result = driver.finalize_capture(samples, config)
                self.assertEqual(result.params['fvc'], trial['expected_metrics']['FVC_L'])
                self.assertEqual(result.params['pef'], trial['expected_metrics']['PEF_Lps'])
            self.assertEqual(usb.commands, [0x00, 0x1b, 0x00, 0x1b, 0x00, 0x1b])
            driver.close()

    def test_three_real_trials_keep_device_metrics_and_raw_evidence(self):
        for trial in FIXTURE['trials']:
            with self.subTest(trial=trial['name']), TemporaryDirectory() as tmp:
                driver, usb, clock = self.make_driver(tmp, trial)
                driver.open(); driver.prepare(lambda _: None)
                config = CaptureConfig(driver.environment_for_patient(True))
                driver.start_capture(config)
                samples = []
                # Full non-idle pulse sequence from each usbmon capture.
                for _ in trial['live']['records']:
                    for sample in driver.read_samples():
                        samples.append(driver.capture_sample(sample, samples[0] if samples else sample, config))
                result = driver.finalize_capture(samples, config)
                for key, source in (('fvc', 'FVC_L'), ('fev1', 'FEV1_L'), ('pef', 'PEF_Lps'), ('duracion', 'FET_s')):
                    self.assertEqual(result.params[key], trial['expected_metrics'][source])
                self.assertAlmostEqual(result.params['fev1_fvc'], trial['expected_metrics']['FEV1_FVC_pct'] / 100)
                self.assertEqual(result.params['mir']['a2']['raw_hex'], trial['a2']['raw_hex'])
                self.assertEqual(result.params['mir']['a3']['raw_hex'], trial['a3']['raw_hex'])
                self.assertEqual(result.params['acq_curve'],
                                 [(s.t_s, s.volume_l, s.flow_lps) for s in samples])
                preview = driver.preview(samples, config)
                self.assertEqual(preview[:len(samples)//2+1],
                                 driver.preview(samples[:len(samples)//2], config))
                self.assertEqual([(v, q) for _, v, q in preview[1:]],
                                 [(s.volume_l, s.flow_lps) for s in samples])
                self.assertEqual(result.params['device']['timing'], 'host-monotonic-delivery')
                self.assertIsNone(result.params['device']['sample_rate_hz'])
                self.assertNotIn('quality_version', result.params)
                self.assertTrue(any(s['flow_lps'] < 0 for s in result.samples))
                self.assertTrue(any(s['flow_lps'] > 0 for s in result.samples))
                self.assertNotEqual(result.params['mir']['experimental_vt'][-1]['time_s'], result.params['duracion'])
                self.assertEqual(usb.commands, [0x00, 0x1b])
                self.assertEqual(usb.reads[-2:], [0xa2, 0xa3])
                driver.close(); driver.close()
                self.assertTrue(usb.closed)
                log = [json.loads(line) for line in (Path(tmp) / 'record.jsonl').read_text().splitlines()]
                self.assertEqual(log[-1]['event'], 'session_closed')
                self.assertTrue(any(r['event'] == 'capture_finished' for r in log))
                # Persist/export the same normalized result and device data.
                from app import db
                from app.study_transfer import export_studies, read_package
                with patch.object(db, 'DB_PATH', Path(tmp) / 'db.sqlite3'):
                    db.init_db()
                    patient = db.create_patient('Jeringa', 'MIR', no_btps=True)
                    study = db.create_session(patient)
                    db.save_maneuver(study, result.params, result.samples)
                    package = Path(tmp) / 'mir.espiro'
                    export_studies(package, [study])
                    row = read_package(package)[0].maneuvers[0]
                    self.assertEqual(json.loads(row['processing_json']), json.loads(json.dumps(result.params)))
                    self.assertEqual(json.loads(row['samples_json']), result.samples)

    def test_no_cpfs_corrections_and_patient_mode_refused(self):
        driver = create_driver('mir-minispir-ii')
        self.assertIsInstance(driver, MiniSpirDriver)
        self.assertFalse(driver.descriptor.can_zero)
        self.assertEqual(driver.descriptor.calibration_profile, 'mir-verification')
        self.assertEqual(driver.descriptor.modes, frozenset({'fvc', 'svc', 'mvv'}))
        self.assertEqual(driver.environment_for_patient(False)['status'], 'patient-validation')
        self.assertFalse(driver.environment_for_patient(False)['clinical_release'])
        self.assertFalse(driver.environment_for_patient(True)['btps_applied_by_neumoflow'])
        with self.assertRaises(ValueError):
            driver.start_capture(CaptureConfig({}, mode='mvv',target_seconds=15))
        driver.close()

    def test_idle_ff_and_six_are_not_flow_and_no_pulses_still_finish(self):
        with TemporaryDirectory() as tmp:
            driver, usb, clock = self.make_driver(tmp, records=[b'\xff\x12\xd8', b'\x06\0\0'])
            driver.open(); driver.prepare(lambda _: None)
            config = CaptureConfig(driver.environment_for_patient(True))
            driver.start_capture(config)
            self.assertEqual(driver.read_samples(), [])
            self.assertEqual(driver.read_samples(), [])
            self.assertFalse(driver.capture_complete)
            clock.now += 31
            self.assertEqual(driver.read_samples(), [])
            self.assertTrue(driver.capture_complete)
            self.assertIsNone(driver.finalize_capture([], config).params)
            self.assertNotIn(0xa2, usb.reads)
            driver.close()

    def test_watchdog_closes_worker_without_needing_an_extra_sample(self):
        with TemporaryDirectory() as tmp:
            driver, usb, clock = self.make_driver(tmp, records=[b'\x10\x01\xf3'])
            original_query = usb.query
            def query(request, timeout_ms=100):
                if request == 1 and not usb.records and not usb.stopped:
                    clock.now += 31
                return original_query(request, timeout_ms)
            usb.query = query
            worker = StudySessionWorker(driver_factory=lambda: driver)
            captures, errors = [], []
            worker.ready.connect(lambda: worker.start_capture(driver.environment_for_patient(True)))
            worker.finished.connect(lambda samples, params: (captures.append(params), worker.shutdown()))
            worker.failed.connect(errors.append)
            worker.run()
            self.assertEqual(errors, [])
            self.assertEqual(len(captures), 1)
            self.assertTrue(usb.closed)
            self.assertEqual(usb.commands, [0x00, 0x1b])

    def test_residual_end_status_is_not_accepted_as_a_new_maneuver(self):
        with TemporaryDirectory() as tmp:
            driver, usb, clock = self.make_driver(tmp, records=[b'\x04\0\0'])
            driver.open(); driver.prepare(lambda _: None)
            driver.start_capture(CaptureConfig(driver.environment_for_patient(True)))
            with self.assertRaisesRegex(MirProtocolError, 'captura anterior'):
                driver.read_samples()
            self.assertNotIn(0xa2, usb.reads)
            driver.close()

    def test_missing_stop_ack_never_downloads_or_saves_previous_results(self):
        with TemporaryDirectory() as tmp:
            driver, usb, clock = self.make_driver(tmp, records=[])
            original_query = usb.query
            usb.query = lambda request, timeout_ms=100: b'\xff\0\0' if request == 1 else original_query(request, timeout_ms)
            driver.open(); driver.prepare(lambda _: None)
            config = CaptureConfig(driver.environment_for_patient(True))
            driver.start_capture(config)
            with self.assertRaisesRegex(RuntimeError, 'confirmó la parada'):
                driver.finish_capture([], config)
            self.assertNotIn(0xa2, usb.reads)
            driver.close()
            self.assertTrue(usb.closed)

    def test_failure_after_start_always_stops_and_releases(self):
        with TemporaryDirectory() as tmp:
            driver, usb, clock = self.make_driver(tmp)
            original_query = usb.query
            usb.query = lambda request, timeout_ms=100: b'bad-data' if request == 8 else original_query(request, timeout_ms)
            worker = StudySessionWorker(driver_factory=lambda: driver)
            errors, results = [], []
            worker.ready.connect(lambda: worker.start_capture(driver.environment_for_patient(True)))
            worker.failed.connect(errors.append)
            worker.finished.connect(lambda *args: results.append(args))
            worker.run()
            self.assertEqual(len(errors), 1)
            self.assertEqual(results, [])
            self.assertTrue(usb.closed)
            self.assertEqual(usb.commands, [0x00, 0x1b])


class USBDevice:
    def __init__(self, chunks=()): self.chunks = deque(chunks); self.calls = []
    def is_kernel_driver_active(self, interface): return True
    def detach_kernel_driver(self, interface): self.calls.append(('detach', interface))
    def attach_kernel_driver(self, interface): self.calls.append(('attach', interface))
    def get_active_configuration(self):
        endpoints = [SimpleNamespace(bEndpointAddress=address, bmAttributes=2) for address in (0x81, 0x02)]
        class Configuration:
            bConfigurationValue = 1
            def __getitem__(self, key): return endpoints
        return Configuration()
    def set_configuration(self, value): raise AssertionError('No resetear una configuración ya activa')
    def ctrl_transfer(self, *args, **kwargs): self.calls.append((args, kwargs)); return b'\x30\x01\x2c'
    def read(self, endpoint, length, timeout):
        self.calls.append(('read', endpoint, length, timeout))
        return self.chunks.popleft()


class MIRUSBTests(unittest.TestCase):
    def test_total_bulk_deadline_bounds_even_a_trickle_of_fragments(self):
        clock = Clock()
        device = USBDevice([b'x', b'y'])
        original_read = device.read
        def read(*args, **kwargs):
            clock.now += 6
            return original_read(*args, **kwargs)
        device.read = read
        transport = MiniSpirUSB(clock=clock)
        transport.device = device
        with self.assertRaisesRegex(RuntimeError, 'plazo total'):
            transport.read_exact(120)
        self.assertEqual(len(device.chunks), 1)
        transport.device = None


class MIRUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def test_selection_input_validation_reopen_and_print_keep_device_results(self):
        from app import db
        from app.main_window import MainWindow
        from app.devices.mir_protocol import decode_results
        from PySide6.QtCore import QThread
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'ui.sqlite3'), \
             patch.object(QThread, 'start') as start_thread:
            window = MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                self.assertFalse(window.zero_button.isEnabled())
                self.assertTrue(window.calibration_start_button.isEnabled())
                patient = db.create_patient('Paciente', 'Sin medir')
                window.current_patient_id = patient
                with patch('app.main_window.QMessageBox.warning') as message:
                    window.start_study()
                    message.assert_called_once()
                    self.assertIn('Peso y altura', message.call_args.args[-1])
                self.assertEqual(db.list_sessions_for_patient(patient), [])
                start_thread.assert_not_called()
                patient = db.create_patient('Jeringa', 'MIR', dni='MIR-JERINGA', no_btps=True)
                study = db.create_session(patient, height_cm=175., weight_kg=75.)
                trial = FIXTURE['trials'][0]
                params = decode_results(bytes.fromhex(trial['a2']['raw_hex']), bytes.fromhex(trial['a3']['raw_hex']))
                params['device'] = {'driver_id': 'mir-minispir-ii', 'quality_profile': None}
                db.save_maneuver(study, params, [])
                window.load_study(study)
                window.device_ready = True
                window.svc_page.sync(); window.mvv_page.sync()
                self.assertTrue(window.svc_page.start.isEnabled())
                self.assertTrue(window.mvv_page.start.isEnabled())
                row = next(r for r in range(window.maneuver_table.rowCount()) if window._row_is_maneuver(r))
                self.assertNotIn('experimental', window.maneuver_table.item(row, 17).text())
                self.assertNotIn('validación', window.maneuver_table.item(row, 17).text())
                window.refresh_summary_page()
                self.assertTrue(window.summary_reference_note.text().startswith('Referencias:'))
                self.assertNotIn('experimental', window.summary_reference_note.text())
                self.assertIn('No es un estudio clínico', window._report_payload()['reference_note'])
            finally:
                window._device_requested = False
                window.close()

class MIRUSBTransferTests(unittest.TestCase):
    def test_vendor_control_short_responses_and_fragmented_bulk(self):
        device = USBDevice([b'a' * 64, b'b' * 56])
        with patch('usb.util.claim_interface') as claim, patch('usb.util.release_interface') as release, patch('usb.util.dispose_resources') as dispose:
            transport = MiniSpirUSB(finder=lambda: [device])
            transport.open()
            self.assertEqual(transport.query(8), b'\x30\x01\x2c')
            self.assertEqual(device.calls[-1][0], (0xc0, 8, 0, 0, 8))
            self.assertEqual(transport.read_exact(120), b'a' * 64 + b'b' * 56)
            self.assertEqual([c[2] for c in device.calls if c[0] == 'read'], [128, 64])
            with self.assertRaises(ValueError): transport.command(0xf0)
            with self.assertRaises(ValueError): transport.query(0x88)
            transport.close(); transport.close()
            claim.assert_called_once_with(device, 0)
            release.assert_called_once_with(device, 0)
            dispose.assert_called_once_with(device)
            if sys.platform != 'win32':
                self.assertEqual(device.calls[-1], ('attach', 0))

    def test_partial_open_and_malformed_bulk_release_without_reset(self):
        device = USBDevice([b'x' * 121])
        with patch('usb.util.claim_interface', side_effect=RuntimeError('claim failed')), patch('usb.util.dispose_resources') as dispose:
            transport = MiniSpirUSB(finder=lambda: [device])
            with self.assertRaisesRegex(RuntimeError, 'claim failed'): transport.open()
            dispose.assert_called_once_with(device)
            if sys.platform != 'win32':
                self.assertIn(('attach', 0), device.calls)
            self.assertIsNone(transport.device)
        transport = MiniSpirUSB(finder=lambda: [])
        with self.assertRaisesRegex(RuntimeError, 'No se encontró'): transport.open()
        transport = MiniSpirUSB(finder=lambda: [device, device])
        with self.assertRaisesRegex(RuntimeError, 'único'): transport.open()
        transport.device = device
        with self.assertRaisesRegex(RuntimeError, 'longitud'): transport.read_exact(120)
        transport.device = None


if __name__ == '__main__':
    unittest.main()
