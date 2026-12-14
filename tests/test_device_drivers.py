"""Extension boundary, irregular sample clocks, UI selection and stored provenance."""
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import db, devices, spirometry
from app.devices import (CaptureConfig, CaptureResult, DeviceSample, DriverDescriptor,
                         SpirometerDriver, create_driver, register_driver)
from app.workers import StudySessionWorker


class IrregularDriver(SpirometerDriver):
    """Independent synthetic instrument; no ADC channels and no fixed rate."""
    descriptor = DriverDescriptor('test-irregular', 'Equipo de prueba', frozenset({'fvc', 'mvv'}), timing='device')

    def __init__(self):
        self.opened = self.closed = False
        self.read_count = 0
        self.finalized = []

    def open(self): self.opened = True
    def prepare(self, status, recorder=None): status('Listo para la prueba')
    def read_samples(self, timeout_ms=100):
        self.read_count += 1
        if self.read_count == 1:
            return [DeviceSample(100., 1., .02), DeviceSample(100.02, 1., .08),
                    DeviceSample(100.10, 1., .07)]
        if self.read_count == 2:
            return [DeviceSample(100.17, 1., .05), DeviceSample(100.22, 1., .08)]
        if self.read_count == 3:
            return []  # Idle read after the effort has closed.
        raise AssertionError('La prueba no detuvo la adquisición')
    def preview(self, samples, config):
        curve, volume = [(0., 0., 1.)], 0.
        for sample in samples:
            volume += sample.flow_lps * sample.interval_s
            curve.append((sample.end_s, volume, sample.flow_lps))
        return curve
    def finish_capture(self, samples, config, marker_time):
        self.finalized.append((list(samples), config, marker_time))
        curve = self.preview(samples, config)
        return CaptureResult([{'t_s': s.t_s, 'flow_lps': s.flow_lps,
                               'interval_s': s.interval_s, 'raw': dict(s.raw)} for s in samples],
                             {'fvc': curve[-1][1], 'vol_curve': curve,
                              'acq_curve': curve, 'marker_time': marker_time,
                              'device': {'driver_id': self.descriptor.id, 'results_source': 'synthetic-test'}})
    def environment_for_patient(self, no_btps=False):
        return {'model': 'test-already-corrected', 'mode': 'patient', 'factor': 1.}
    def close(self): self.closed = True


class DriverContractTests(unittest.TestCase):
    def run_driver(self, mode='fvc', driver=None):
        driver = driver or IrregularDriver()
        worker = StudySessionWorker(driver_factory=lambda: driver)
        captures, marks, errors = [], [], []
        worker.ready.connect(lambda: worker.start_capture({'model': 'independent'}, mode=mode))
        if mode == 'mvv':
            worker.capture_started.connect(worker.mark_effort)
        worker.effort_marked.connect(marks.append)
        worker.progress.connect(lambda _: worker.stop() if mode == 'fvc' or marks else None)
        worker.finished.connect(lambda samples, params: (captures.append((samples, params)), worker.shutdown()))
        worker.failed.connect(errors.append)
        with patch.object(spirometry, 'open_device', side_effect=AssertionError('No CPFS USB')), \
             patch.object(spirometry, 'calcular_parametros', side_effect=AssertionError('No CPFS metrics')), \
             patch.object(spirometry, 'calcular_curva_parcial', side_effect=AssertionError('No CPFS clock')):
            worker.run()
        return driver, captures, marks, errors

    def test_non_cpfs_driver_runs_without_worker_changes_or_fake_raw_channels(self):
        driver, captures, marks, errors = self.run_driver()
        self.assertEqual(errors, [])
        self.assertTrue(driver.opened and driver.closed)
        samples, params = captures[0]
        self.assertEqual(len(samples), 3)
        self.assertAlmostEqual(params['fvc'], .17)
        self.assertAlmostEqual(params['vol_curve'][-1][0], .17)
        self.assertEqual(samples[0]['raw'], {})
        self.assertEqual(driver.finalized[0][1].environment, {'model': 'independent'})
        self.assertEqual(marks, [])
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'study.sqlite3'):
            db.init_db()
            patient = db.create_patient('Prueba', 'Controlador')
            study = db.create_session(patient)
            db.save_maneuver(study, params, samples)
            row = db.list_maneuvers_for_session(study)[0]
            self.assertEqual(json.loads(row['samples_json']), samples)
            self.assertEqual(json.loads(row['processing_json'])['device']['driver_id'], 'test-irregular')
            from app.study_transfer import export_studies, read_package
            package = Path(tmp) / 'driver-study.espiro'
            export_studies(package, [study])
            transferred = read_package(package)[0].maneuvers[0]
            self.assertEqual(json.loads(transferred['samples_json']), samples)
            self.assertEqual(json.loads(transferred['processing_json']), json.loads(json.dumps(params)))

    def test_operator_marker_uses_driver_clock_instead_of_count_divided_by_100(self):
        driver, captures, marks, errors = self.run_driver('mvv')
        self.assertEqual(errors, [])
        self.assertEqual(len(marks), 1)
        self.assertAlmostEqual(marks[0], .17)
        self.assertAlmostEqual(captures[0][1]['marker_time'], .17)
        self.assertAlmostEqual(captures[0][1]['fvc'], .30)
        self.assertTrue(driver.closed)

    def test_prepare_failure_releases_the_driver(self):
        driver = IrregularDriver()
        with patch.object(driver, 'prepare', side_effect=RuntimeError('preparación fallida')):
            driver, captures, marks, errors = self.run_driver(driver=driver)
        self.assertEqual(captures, [])
        self.assertEqual(len(errors), 1)
        self.assertIn('preparación fallida', errors[0])
        self.assertTrue(driver.closed)

    def test_duration_limits_use_elapsed_seconds_for_non_100hz_devices(self):
        class SlowDriver(IrregularDriver):
            descriptor = DriverDescriptor('test-slow', 'Reloj lento', frozenset({'fvc', 'svc'}))
            def read_samples(self, timeout_ms=100):
                index = self.read_count
                self.read_count += 1
                if index > 100:
                    raise AssertionError('Se aplicó un límite por cantidad de muestras')
                return [DeviceSample(100. + index * .7, 1., .7)]
        for mode, seconds, count in (('fvc', 30, 43), ('svc', 60, 86)):
            with self.subTest(mode=mode):
                driver = SlowDriver()
                worker = StudySessionWorker(driver_factory=lambda: driver)
                results, errors = [], []
                worker.ready.connect(lambda mode=mode: worker.start_capture({}, mode=mode))
                worker.finished.connect(lambda samples, params: (results.append((samples, params)), worker.shutdown()))
                worker.failed.connect(errors.append)
                worker.run()
                self.assertEqual(errors, [])
                self.assertEqual(len(results[0][0]), count)
                self.assertGreaterEqual(results[0][1]['vol_curve'][-1][0], seconds)
                self.assertLess(results[0][1]['vol_curve'][-1][0], seconds + .7)
                self.assertTrue(driver.closed)

    def test_non_increasing_clock_is_rejected_and_closed(self):
        driver = IrregularDriver()
        with patch.object(driver, 'read_samples', return_value=[DeviceSample(1., 1.), DeviceSample(.9, 1.)]):
            driver, captures, marks, errors = self.run_driver(driver=driver)
        self.assertEqual(captures, [])
        self.assertIn('no crecientes', errors[0])
        self.assertTrue(driver.closed)

    def test_samples_and_config_validate_physical_values_without_fixed_rate(self):
        self.assertIsNone(DeviceSample(2., -1.).interval_s)
        for kwargs in ({'t_s': float('nan'), 'flow_lps': 0.},
                       {'t_s': 0., 'flow_lps': 1., 'interval_s': 0.},
                       {'t_s': 0., 'flow_lps': 1., 'volume_l': float('inf')}):
            with self.assertRaises(ValueError): DeviceSample(**kwargs)
        context = {'conditions': {'temperature': 20.}}
        config = CaptureConfig(context)
        context['conditions']['temperature'] = 30.
        self.assertEqual(config.environment['conditions']['temperature'], 20.)
        with self.assertRaises(ValueError): CaptureConfig({}, mode='unknown')

    def test_registry_rejects_missing_duplicate_or_nonconforming_driver(self):
        with patch.dict(devices._drivers, clear=False):
            register_driver(IrregularDriver.descriptor, IrregularDriver)
            self.assertIsInstance(create_driver('test-irregular'), IrregularDriver)
            with self.assertRaises(ValueError): register_driver(IrregularDriver.descriptor, IrregularDriver)
            with self.assertRaises(ValueError): create_driver('driver-does-not-exist')
            bad = DriverDescriptor('test-bad', 'Prueba inválida')
            register_driver(bad, object)
            with self.assertRaises(TypeError): create_driver('test-bad')
        from app.devices.cpfs import CPFSDriver
        self.assertEqual(create_driver().descriptor, CPFSDriver.descriptor)

    def test_partial_usb_open_is_disposed_before_adapter_can_own_it(self):
        from types import SimpleNamespace
        from app.devices.cpfs import CPFSDriver
        for failing_stage in ('inspect', 'configure', 'claim'):
            with self.subTest(stage=failing_stage):
                device = unittest.mock.Mock()
                device.get_active_configuration.return_value = SimpleNamespace(bNumInterfaces=0)
                if failing_stage == 'inspect':
                    device.get_active_configuration.side_effect = NotImplementedError('fallo USB')
                device.set_configuration.side_effect = RuntimeError('fallo USB') if failing_stage == 'configure' else None
                with patch.object(spirometry, 'find_device', return_value=device), \
                     patch.object(spirometry.usb.util, 'claim_interface',
                                  side_effect=RuntimeError('fallo USB') if failing_stage == 'claim' else None), \
                     patch.object(spirometry.usb.util, 'dispose_resources') as dispose:
                    driver = CPFSDriver()
                    with self.assertRaisesRegex(RuntimeError, 'fallo USB'): driver.open()
                    driver.close()
                    dispose.assert_called_once_with(device)

    def test_device_quality_is_not_reinterpreted_as_cpfs_quality(self):
        from app.fvc_quality import annotate, assessment, quality_text, plot_regions
        params = {'device': {'driver_id': 'test-irregular'}, 'quality_version': 1,
                  'vol_curve': [(0., 0., 1.), (.07, .07, 1.), (.19, .19, 1.)]}
        with self.assertRaises(ValueError): annotate(params)
        self.assertEqual({s['state'] for s in assessment(params).values()}, {'unknown'})
        self.assertEqual(plot_regions(params), [])
        self.assertIn('sin evaluación automática', quality_text(params))

    def test_finalization_stamps_identity_without_manufacturer_quality_assumptions(self):
        driver = IrregularDriver()
        config = CaptureConfig({'description': 'Corregido por el equipo'})
        with patch.object(driver, 'finish_capture', return_value=CaptureResult([], {'fvc': 3.})):
            result = driver.finalize_capture([], config)
        self.assertEqual(result.params['device']['driver_id'], 'test-irregular')
        self.assertIsNone(result.params['device']['sample_rate_hz'])
        self.assertIsNone(result.params['device']['quality_profile'])
        self.assertEqual(result.params['environment_description'], 'Corregido por el equipo')
        for params in ({'device': {'driver_id': 'another-driver'}},
                       {'quality_version': 1}, {'fvc': float('nan')},
                       {'vol_curve': [(1., 0., 0.), (.5, 0., 0.)]}):
            with patch.object(driver, 'finish_capture', return_value=CaptureResult([], params)):
                with self.assertRaises(ValueError): driver.finalize_capture([], config)


class DriverSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def test_selecting_driver_persists_identity_and_controls_capabilities(self):
        from app.main_window import MainWindow
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'settings.sqlite3'), \
             patch.dict(devices._drivers, clear=False), patch.object(spirometry, 'open_device') as opened:
            register_driver(IrregularDriver.descriptor, IrregularDriver)
            window = MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('test-irregular'))
                self.assertEqual(db.get_setting(devices.SETTING), 'test-irregular')
                self.assertEqual(window.device_title.text(), 'Equipo de prueba')
                self.assertFalse(window.zero_button.isEnabled())
                self.assertFalse(window.calibration_start_button.isEnabled())
                window.device_ready = True
                window.svc_page.sync(); window.mvv_page.sync()
                self.assertFalse(window.svc_page.start.isEnabled())
                self.assertTrue(window.mvv_page.start.isEnabled())
                self.assertEqual(create_driver(window.driver_id).environment_for_patient()['model'], 'test-already-corrected')
                with patch('app.main_window.QMessageBox.information') as message:
                    window.capture_active = True
                    window.driver_combo.setCurrentIndex(window.driver_combo.findData('cpfs-d'))
                    message.assert_called_once()
                self.assertEqual(window.driver_id, 'test-irregular')
                self.assertEqual(db.get_setting(devices.SETTING), 'test-irregular')
                window.capture_active = False
                opened.assert_not_called()
            finally:
                window.close()
            reopened = MainWindow()
            try: self.assertEqual(reopened.driver_id, 'test-irregular')
            finally: reopened.close()

    def test_missing_saved_plugin_does_not_select_cpfs_silently(self):
        from app.main_window import MainWindow
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'settings.sqlite3'):
            db.init_db()
            db.set_setting(devices.SETTING, 'uninstalled-driver')
            window = MainWindow()
            try:
                self.assertEqual(window.driver_id, 'uninstalled-driver')
                self.assertIsNone(window.selected_driver())
                self.assertFalse(window.supports_measurement('fvc'))
                self.assertFalse(window.zero_button.isEnabled())
            finally: window.close()

    def test_new_driver_does_not_inherit_cpfs_calibration_or_automatic_review(self):
        from PySide6.QtCore import QThread
        from app.main_window import MainWindow
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'settings.sqlite3'), \
             patch.dict(devices._drivers, clear=False), patch.object(QThread, 'start'), \
             patch.dict(spirometry._cal, {'fecha': 'CPFS-ONLY'}):
            register_driver(IrregularDriver.descriptor, IrregularDriver)
            window = MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('test-irregular'))
                patient = db.create_patient('Prueba', 'Otro equipo', no_btps=True)
                window.current_patient_id = patient
                window.study_weight_input.setText('75')
                window.study_height_input.setText('175')
                window.start_study()
                session = db.get_session(window.current_session_id)
                self.assertIsNone(session['calibration_date'])
                self.assertNotIn('CPFS', window.zero_button.toolTip())
                params = {'fvc': 3., 'vol_curve': [(0., 0., 0.), (.1, .1, 1.), (.3, .3, 1.)],
                          'device': {'driver_id': 'test-irregular'}}
                key = db.save_maneuver(session['id'], params, [])
                window.load_study(session['id'])
                window.maneuver_table.selectRow(window._row_for_maneuver(key))
                self.assertFalse(hasattr(window, 'review_selected_quality'))
                saved = json.loads(db.list_maneuvers_for_session(session['id'])[0]['processing_json'])
                self.assertNotIn('quality_version', saved)
                self.assertEqual(saved, json.loads(json.dumps(params)))
            finally: window.close()
