"""Calibration-profile isolation and captured A1/A3 stroke replay."""
from collections import deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.devices.mir import MiniSpirDriver
from app.devices.mir_calibration import verification_result
from app.devices.mir_protocol import MirProtocolError
from app.workers import CalibrationSessionWorker
from test_mir_driver import Clock, FIXTURE


class CalibrationUSB:
    def __init__(self, records=()):
        self.records = deque(bytes.fromhex(r) for r in records)
        self.commands = []
        self.coefficients = deque([bytes.fromhex('feff0a'), bytes.fromhex('fdfedf')])
        self.active = False
        self.closed = False
    def open(self): pass
    def command(self, request):
        self.commands.append(request)
        if request == 0x86: self.active = True
    def read_exact(self, length):
        return bytes.fromhex(FIXTURE['identity']['raw_hex'])
    def query(self, request, timeout_ms=100):
        if request == 0x87: return bytes.fromhex('870444')
        if request == 8: return bytes.fromhex('30012c')
        if request == 1:
            if not self.active: return self.coefficients.popleft() if self.coefficients else bytes.fromhex('ff0000')
            return self.records.popleft() if self.records else bytes.fromhex('ff0000')
        raise AssertionError(request)
    def close(self): self.closed = True


class MirCalibrationTests(unittest.TestCase):
    def driver(self, folder, usb):
        clock = Clock()
        return MiniSpirDriver(transport=usb, clock=clock, sleep=clock.sleep,
                              record_path=Path(folder) / 'mir.jsonl')

    def test_worker_decodes_captured_markers_without_writing_coefficients_or_using_cpfs(self):
        with TemporaryDirectory() as folder:
            usb = CalibrationUSB(['100064', 'a1013b', '10ff9b', 'a30130'])
            driver = self.driver(folder, usb)
            worker = CalibrationSessionWorker({'syringe_volume_L': 3}, driver_factory=lambda: driver)
            strokes, errors, info, saved = [], [], [], []
            worker.stroke_finished.connect(lambda s: (strokes.append(s), worker.shutdown() if len(strokes) == 2 else None))
            worker.failed.connect(errors.append)
            worker.calibration_info.connect(info.append)
            worker.recording_saved.connect(saved.append)
            worker.run()
            self.assertEqual(errors, [])
            self.assertEqual([s['vol_modelo'] for s in strokes], [3.15, -3.04])
            self.assertEqual([s['direction'] for s in strokes], ['push', 'pull'])
            self.assertEqual(info[0]['expiration_pct'], -2.46)
            self.assertEqual(info[0]['inspiration_pct'], -2.89)
            self.assertEqual(info[0]['device_btps'], 1.092)
            self.assertEqual(usb.commands, [0, 0x81, 0, 0, 0x86, 0x1c])
            self.assertNotIn(0x85, usb.commands)
            self.assertTrue(usb.closed)
            self.assertEqual(saved, [str(driver.record_path)])
            log = [json.loads(r) for r in driver.record_path.read_text().splitlines()]
            self.assertEqual(log[-1]['event'], 'session_closed')
            self.assertIn('verification_finished', [r['event'] for r in log])
            self.assertFalse(any('cpfs' in json.dumps(r).lower() for r in log))

    def test_all_thirteen_real_capture_markers_match_winspiro_volume_table(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures/mir_calibration_20261127.json').read_text())
        with TemporaryDirectory() as folder:
            usb = CalibrationUSB([m['raw_hex'] for m in fixture['markers']])
            driver = self.driver(folder, usb)
            worker = CalibrationSessionWorker({'syringe_volume_L': 3}, driver_factory=lambda: driver)
            strokes, errors = [], []
            worker.stroke_finished.connect(lambda s: (strokes.append(s), worker.shutdown() if len(strokes) == 13 else None))
            worker.failed.connect(errors.append)
            worker.run()
            self.assertEqual(errors, [])
            self.assertEqual([s['vol_modelo'] for s in strokes if s['direction'] == 'push'],
                             [3.15, 3.12, 3.11, 3.10, 3.14, 3.14])
            self.assertEqual([abs(s['vol_modelo']) for s in strokes if s['direction'] == 'pull'],
                             [3.04, 3.07, 3.02, 3.11, 3.15, 3.18, 3.16])
            self.assertNotIn(0x85, usb.commands)

    def test_missing_coefficients_prevents_start_and_is_bounded(self):
        with TemporaryDirectory() as folder:
            usb = CalibrationUSB()
            usb.coefficients.clear()
            driver = self.driver(folder, usb)
            worker = CalibrationSessionWorker({'syringe_volume_L': 3}, driver_factory=lambda: driver)
            errors = []
            worker.failed.connect(errors.append)
            worker.run()
            self.assertEqual(len(errors), 1)
            self.assertIn('ambas correcciones', errors[0])
            self.assertNotIn(0x86, usb.commands)
            self.assertTrue(usb.closed)

    def test_partial_start_failure_stops_calibration_and_releases_usb(self):
        with TemporaryDirectory() as folder:
            usb = CalibrationUSB()
            original = usb.query
            usb.query = lambda r, **kw: b'invalid' if r == 8 else original(r, **kw)
            driver = self.driver(folder, usb)
            worker = CalibrationSessionWorker({'syringe_volume_L': 3}, driver_factory=lambda: driver)
            errors = []
            worker.failed.connect(errors.append)
            worker.run()
            self.assertEqual(len(errors), 1)
            self.assertEqual(usb.commands[-1], 0x1c)
            self.assertTrue(usb.closed)

    def test_stopping_discards_partial_stroke_and_result_uses_marker_not_preview(self):
        with TemporaryDirectory() as folder:
            usb = CalibrationUSB(['100064', 'ff0000'])
            driver = self.driver(folder, usb)
            driver.open(); driver.prepare(lambda _: None)
            driver.begin_calibration({'syringe_volume_L': 3})
            preview = []
            stroke = driver.capture_calibration_stroke(lambda: bool(preview), preview.append)
            self.assertIsNone(stroke)
            self.assertEqual(driver.verification.strokes, [])
            driver.close()
            stats = verification_result([{'direction': 'push', 'vol_modelo': 3.15}], 3)
            self.assertAlmostEqual(stats['push']['errors_pct'][0], 5.)
            self.assertEqual(stats['pull']['count'], 0)

    def test_verification_completion_waits_for_high_flow_stroke(self):
        from app.devices.mir_calibration import verification_quality
        strokes = []
        for index, (direction, volume) in enumerate([('push', 3.0), ('pull', -3.0)] * 3):
            strokes.append({'direction': direction, 'vol_modelo': volume,
                            'duracion': 2.0, 'pico': [1.5, 3.0, 5.75][index // 2]})
        quality = verification_quality(strokes)
        self.assertTrue(quality['volumes_ok'])
        self.assertTrue(quality['directions_ok'])
        self.assertFalse(quality['high_flow_covered'])
        self.assertFalse(quality['complete'])
        strokes[-1]['pico'] = 6.1
        self.assertTrue(verification_quality(strokes)['complete'])

    def test_preview_keeps_reversal_pulses_for_next_marker(self):
        records = ['100064', '100064', *(['ff0000'] * 300),
                   '10ff9b', '10ff9b', 'a10137', '10ff9b', 'a30137']
        with TemporaryDirectory() as folder:
            driver = self.driver(folder, CalibrationUSB(records))
            driver.open()
            try:
                driver.prepare(lambda _: None)
                driver.begin_calibration({'syringe_volume_L': 3})
                push_preview, pull_preview = [], []
                push = driver.capture_calibration_stroke(lambda: False, push_preview.append)
                pull = driver.capture_calibration_stroke(lambda: False, pull_preview.append)

                self.assertEqual(push['curva'], push_preview)
                self.assertEqual(pull['curva'], pull_preview)
                self.assertEqual([point[1] for point in push_preview], [.03, .06])
                self.assertEqual([point[1] for point in pull_preview], [-.03, -.06, -.09])
                self.assertEqual([push['vol_modelo'], pull['vol_modelo']], [3.11, -3.11])
                self.assertAlmostEqual(push['duracion'], .015)
                self.assertAlmostEqual(pull['duracion'], .045)
            finally:
                driver.close()


class MirCalibrationUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def test_ready_adjustment_can_be_submitted_until_device_ends_capture(self):
        from app import db
        from app.main_window import MainWindow
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QMessageBox
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'ui.sqlite3'):
            window = MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                with patch.object(QThread, 'start'):
                    window.start_calibration_session()
                proposal = {'coverage_complete': False, 'expiration_pct': 5.93, 'inspiration_pct': 3.21,
                            'expiration_raw': -593, 'inspiration_raw': -321,
                            'flow_bounds_cl_s': [[0, 99], [100, 299], [300, 599], [600, 1000]],
                            'flow_bins': {direction: {'counts': [20, 40, 30, 0]} for direction in ('push', 'pull')}}
                strokes = [{'direction': direction, 'vol_modelo': volume, 'pico': 6.26,
                            'duracion': 2., 'curva': [], 'calibration_proposal': proposal}
                           for direction, volume in [('push', 3.11), ('pull', -3.08)] * 3]
                for stroke in strokes:
                    window.calibration_stroke_finished(stroke)

                self.assertFalse(window.calibration_save_button.isEnabled())
                self.assertIn('esp -5.93% · ins -3.21%', window.calibration_result_label.text())
                self.assertIn('Falta completar espiración a 6–10 L/s · inspiración a 6–10 L/s',
                              window.calibration_result_label.text())
                strokes[-1]['calibration_proposal'] = dict(proposal, coverage_complete=True,
                    flow_bins={direction: {'counts': [20, 40, 30, 10]} for direction in ('push', 'pull')})
                window.refresh_calibration_result()

                self.assertTrue(window.calibration_save_button.isEnabled())
                self.assertIn('Ajuste listo', window.calibration_result_label.text())
                with patch.object(window.calibration_worker, 'apply_calibration') as apply:
                    window.calibration_save_button.click()
                    apply.assert_called_once_with()
                with patch.object(QMessageBox, 'warning'):
                    window.calibration_failed('El MiniSpir II finalizó la captura de jeringa (04).')
                window.calibration_recording_saved('mir.jsonl')

                self.assertFalse(window.calibration_save_button.isEnabled())
                self.assertEqual(window.calibration_status_label.text(), 'Captura MIR finalizada')
            finally:
                window.close()

    def test_mir_reuses_table_but_never_saves_cpfs_gains_or_reads_its_environment(self):
        from app import db, spirometry
        from app.main_window import MainWindow
        from PySide6.QtCore import QThread
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'ui.sqlite3'):
            window = MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                window.calibration_mir_mode.setCurrentIndex(1)
                self.assertTrue(window.calibration_start_button.isEnabled())
                self.assertTrue(window.calibration_save_button.isHidden())
                self.assertFalse(window.calibration_temp_input.isEnabled())
                window.calibration_strokes = [{'direction': 'push', 'vol_modelo': 3.15,
                    'pico': 1, 'duracion': 3, 'curva': []}]
                with patch.object(spirometry, 'calcular_resultado_calibracion') as calculate, \
                     patch.object(spirometry, 'guardar_calibracion') as save:
                    window.refresh_calibration_table()
                    window.refresh_calibration_result()
                    window.save_calibration()
                    calculate.assert_not_called(); save.assert_not_called()
                self.assertEqual(window.calibration_table.item(0, 5).text(), '+5%')
                self.assertIn('3.150', window.calibration_result_label.text())
                window.calibration_strokes = [dict(window.calibration_strokes[0], vol_modelo=v)
                                              for v in (-2.90, 2.92, -2.91, 3.09)]
                window.refresh_calibration_table()
                errors = [window.calibration_table.item(row, 5) for row in range(4)]
                self.assertEqual([item.text() for item in errors], ['-3,33%', '-2,67%', '-3%', '+3%'])
                self.assertEqual([bool(item.toolTip()) for item in errors], [True, False, False, False])
                with patch.object(QThread, 'start'):
                    window.start_calibration_session()
                self.assertEqual(window.calibration_worker.environment,
                    {'syringe_volume_L': 3., 'mode': 'mir-verification', 'host_btps_applied': False})
                self.assertFalse(window.calibration_volume_input.isEnabled())
            finally:
                window.close()


class TransactionCalibrationUSB(CalibrationUSB):
    def __init__(self, records=(), fail_new=False, fail_restore=False):
        super().__init__(records)
        self.current = bytes.fromhex('ff0afedf')
        self.writes = []
        self.fail_new, self.fail_restore = fail_new, fail_restore
    def command(self, request):
        super().command(request)
        if request in (0, 0x1c): self.active = False
        if request == 0x81:
            self.coefficients = deque([b'\xfe' + self.current[:2], b'\xfd' + self.current[2:]])
    def query(self, request, timeout_ms=100):
        if request == 1 and self.coefficients:
            return self.coefficients.popleft()
        return super().query(request, timeout_ms)
    def write_calibration(self, payload):
        self.writes.append(payload.hex())
        if self.fail_new and payload.hex() == 'fe4cfe6e':
            self.current = payload  # Simulate failure after the device got it.
            raise RuntimeError('readback/write failure')
        if self.fail_restore and payload.hex() == 'ff0afedf':
            raise RuntimeError('device disconnected')
        self.current = payload


class MirAdjustmentTests(unittest.TestCase):
    driver = MirCalibrationTests.driver

    def test_device_ends_capture_before_stop_and_restores_original_coefficients(self):
        with TemporaryDirectory() as folder:
            usb = TransactionCalibrationUSB(['100064', 'a10137', '100064', '040000'])
            driver = self.driver(folder, usb)
            worker = CalibrationSessionWorker({'mode': 'mir-adjust'}, driver_factory=lambda: driver)
            errors, applied = [], []
            worker.failed.connect(errors.append)
            worker.calibration_applied.connect(applied.append)
            worker.run()

            self.assertEqual(len(errors), 1)
            self.assertIn('El MiniSpir II finalizó la captura de jeringa (04).', errors[0])
            self.assertEqual(applied, [])
            self.assertEqual(usb.writes, ['00000000', 'ff0afedf'])
            self.assertEqual(usb.commands.count(0x1c), 1)
            self.assertTrue(usb.closed)
            log = [json.loads(row) for row in driver.record_path.read_text().splitlines()]
            self.assertEqual([row['vol_modelo'] for row in log if row['event'] == 'verification_stroke'], [3.11])
            self.assertIn('calibration_original_restored', [row['event'] for row in log])

    def test_readback_mismatch_restores_original_and_does_not_report_success(self):
        with TemporaryDirectory() as folder:
            usb = TransactionCalibrationUSB()
            driver = self.driver(folder, usb)
            driver.open(); driver.prepare(lambda _: None)
            driver.begin_calibration({'syringe_volume_L': 3, 'mode': 'mir-adjust'})
            original_write = usb.write_calibration
            def wrong_once(payload):
                original_write(payload)
                if payload.hex() == 'fe4cfe6e':
                    usb.current = bytes(4)
            usb.write_calibration = wrong_once
            raw = bytes.fromhex(json.loads((Path(__file__).parent / 'fixtures/mir_calibration_flow_20261127.json').read_text())['records_hex'])
            for i in range(0, len(raw), 3):
                stroke = driver.verification.accumulator.add_record(raw[i:i + 3])
                if stroke:
                    driver.verification.strokes.append(stroke)
            with self.assertRaisesRegex(MirProtocolError, 'no coincide'):
                driver.apply_device_calibration()
            self.assertFalse(driver.verification.committed)
            driver.close()
            self.assertEqual(usb.current.hex(), 'ff0afedf')
            self.assertTrue(usb.closed)

    def test_apply_with_missing_flow_ranges_is_rejected_and_cancel_restores_backup(self):
        with TemporaryDirectory() as folder:
            usb = TransactionCalibrationUSB()
            driver = self.driver(folder, usb)
            driver.open(); driver.prepare(lambda _: None)
            driver.begin_calibration({'syringe_volume_L': 3, 'mode': 'mir-adjust'})
            for _ in range(3):
                for raw in ['100064', 'a1012c', '10ff9b', 'a3012c']:
                    stroke = driver.verification.accumulator.add_record(bytes.fromhex(raw))
                    if stroke:
                        driver.verification.strokes.append(stroke)
            with self.assertRaisesRegex(MirProtocolError, 'cuatro rangos'):
                driver.apply_device_calibration()
            driver.close()
            self.assertEqual(usb.writes, ['00000000', 'ff0afedf'])
    def replay(self, folder, apply=False, **kwargs):
        fixture = json.loads((Path(__file__).parent / 'fixtures/mir_calibration_flow_20261127.json').read_text())
        raw = fixture['records_hex']
        usb = TransactionCalibrationUSB([raw[i:i + 6] for i in range(0, len(raw), 6)], **kwargs)
        driver = self.driver(folder, usb)
        worker = CalibrationSessionWorker({'syringe_volume_L': 3, 'mode': 'mir-adjust'}, driver_factory=lambda: driver)
        strokes, errors, applied = [], [], []
        def stroke(s):
            strokes.append(s)
            if len(strokes) == 13:
                worker.apply_calibration() if apply else worker.shutdown()
        worker.stroke_finished.connect(stroke)
        worker.failed.connect(errors.append)
        worker.calibration_applied.connect(applied.append)
        worker.run()
        return driver, usb, errors, applied

    def test_commit_writes_captured_coefficients_and_verifies_readback(self):
        with TemporaryDirectory() as folder:
            driver, usb, errors, applied = self.replay(folder, apply=True)
            self.assertEqual(errors, [])
            self.assertEqual(usb.writes, ['00000000', 'fe4cfe6e'])
            self.assertEqual(usb.current.hex(), 'fe4cfe6e')
            self.assertEqual(applied[0]['wire_hex'], 'fe4cfe6e')
            self.assertTrue(usb.closed)
            log = [json.loads(r) for r in driver.record_path.read_text().splitlines()]
            self.assertIn('calibration_backup', [r['event'] for r in log])
            self.assertEqual(sum(r['event'] == 'calibration_readback_verified' for r in log), 2)

    def test_cancel_restores_original_coefficients_instead_of_applying_proposal(self):
        with TemporaryDirectory() as folder:
            driver, usb, errors, applied = self.replay(folder)
            self.assertEqual(errors, [])
            self.assertEqual(applied, [])
            self.assertEqual(usb.writes, ['00000000', 'ff0afedf'])
            self.assertEqual(usb.current.hex(), 'ff0afedf')

    def test_failed_commit_rolls_back_even_if_write_reached_device(self):
        with TemporaryDirectory() as folder:
            driver, usb, errors, applied = self.replay(folder, apply=True, fail_new=True)
            self.assertEqual(len(errors), 1)
            self.assertEqual(applied, [])
            self.assertEqual(usb.writes, ['00000000', 'fe4cfe6e', 'ff0afedf'])
            self.assertEqual(usb.current.hex(), 'ff0afedf')
            self.assertTrue(usb.closed)

    def test_disconnection_during_restore_reports_failure_and_keeps_original_payload(self):
        with TemporaryDirectory() as folder:
            driver, usb, errors, applied = self.replay(folder, fail_restore=True)
            self.assertTrue(any('No se pudo restaurar' in e for e in errors))
            self.assertEqual(applied, [])
            self.assertTrue(usb.closed)
            log = driver.record_path.read_text()
            self.assertIn('calibration_restore_failed', log)
            self.assertIn('ff0afedf', log)
