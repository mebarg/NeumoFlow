"""Hot unplug is a connection state, not a modal traceback or a completed effort."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock
import usb.core
from app import db
from app.devices.cpfs import CPFSDriver
from app.devices.base import DeviceDisconnectedError
from app.workers import StudySessionWorker
from test_device_drivers import IrregularDriver


class DisconnectTests(unittest.TestCase):
    def test_missing_cpfs_on_open_uses_the_same_offline_worker_path(self):
        driver=CPFSDriver()
        worker=StudySessionWorker(driver_factory=lambda:driver)
        offline=[];failed=[]
        worker.disconnected.connect(offline.append);worker.failed.connect(failed.append)
        with patch('app.spirometry.open_device',side_effect=RuntimeError('Dispositivo no encontrado')):
            worker.run()
        self.assertEqual(failed,[])
        self.assertEqual(len(offline),1)
        self.assertIn('CPFS/D USB',offline[0]);self.assertIn('Conectalo por USB',offline[0])

    def test_disconnected_models_disable_all_maneuvers_without_top_connection_bar(self):
        from PySide6.QtWidgets import QApplication
        from test_report_sections import report_window
        app=QApplication.instance() or QApplication([])
        for driver_id in ('cpfs-d','mir-minispir-ii'):
            with self.subTest(driver=driver_id),TemporaryDirectory() as folder,report_window(folder) as (w,sid):
                w._device_requested=False;w.measurement_thread_finished()
                w.driver_combo.setCurrentIndex(w.driver_combo.findData(driver_id))
                self.assertFalse(hasattr(w,'connect_device_button'))
                self.assertFalse(hasattr(w,'connection_label'))
                before=db.list_respiratory_measurements(sid)
                for button in (w.maneuver_button,w.svc_page.start,w.mvv_page.start):
                    self.assertFalse(button.isEnabled())
                    self.assertEqual(button.text(),'Iniciar maniobra')
                w.start_maneuver();w.start_additional_capture(w.svc_page)
                self.assertIsNone(w.worker);self.assertFalse(w.capture_active)
                w._device_requested=True;w.ensure_study_device();w.study_device_ready()
                for button in (w.maneuver_button,w.svc_page.start,w.mvv_page.start):
                    self.assertTrue(button.isEnabled())
                with patch('app.main_window.QMessageBox.critical') as popup:
                    w.study_device_disconnected('Equipo desconectado.')
                    w.measurement_thread_finished()
                    popup.assert_not_called()
                for button in (w.maneuver_button,w.svc_page.start,w.mvv_page.start):
                    self.assertFalse(button.isEnabled())
                self.assertEqual(db.list_respiratory_measurements(sid),before)

    def test_missing_minispir_on_open_is_offline_without_traceback_or_results(self):
        from app.devices.mir import MiniSpirDriver
        from app.devices.mir_usb import MiniSpirUSB
        with TemporaryDirectory() as folder:
            driver=MiniSpirDriver(transport=MiniSpirUSB(finder=lambda:[]),record_path=Path(folder)/'missing.jsonl')
            worker=StudySessionWorker(driver_factory=lambda:driver)
            failed=[];offline=[];results=[];closed=[]
            worker.failed.connect(failed.append);worker.disconnected.connect(offline.append)
            worker.finished.connect(lambda *args:results.append(args));worker.closed.connect(lambda:closed.append(True))
            worker.run()
            self.assertEqual(failed,[]);self.assertEqual(results,[]);self.assertEqual(closed,[True])
            self.assertEqual(len(offline),1);self.assertIn('Conectalo por USB',offline[0])
            self.assertNotIn('Traceback',offline[0])

    def test_saved_tests_can_be_printed_offline_and_minispir_connection_can_be_retried(self):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
        from app.main_window import MainWindow
        from app.devices.mir import MiniSpirDriver
        from app.devices.mir_usb import MiniSpirUSB
        from app.respiratory_measurements import analyze_curve
        from app.study_transfer import import_studies
        from test_study_transfer import fixture
        from test_respiratory_measurements import svc_curve,curve_for
        from test_support import loaded_pdf
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start') as start,patch('usb.core.find',return_value=None):
            db.init_db();import_studies([fixture()])
            pid=db.list_patients()[0]['id'];sid=db.list_sessions_for_patient(pid)[0]['id']
            curve,marker=svc_curve()
            db.save_respiratory_measurement(sid,'svc','pre',analyze_curve(curve,'svc',marker),[])
            db.save_respiratory_measurement(sid,'mvv','pre',analyze_curve(curve_for([(.5,-1.),(.5,1.)]*13),'mvv',0.),[])
            before=db.list_respiratory_measurements(sid);fvc_before=[dict(r) for r in db.list_maneuvers_for_session(sid)]
            window=MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                window.load_study(sid)
                driver=MiniSpirDriver(transport=MiniSpirUSB(finder=lambda:[]),record_path=Path(folder)/'offline.jsonl')
                window.worker.driver_factory=lambda:driver
                with patch('app.main_window.QMessageBox.critical') as popup:
                    window.worker.run();window.measurement_thread_finished()
                    popup.assert_not_called()
                    self.assertFalse(window.device_ready);self.assertFalse(window.capture_active)
                    self.assertIn('No se encontró MIR',window.status_label.text())
                    for button in (window.maneuver_button,window.svc_page.start,window.mvv_page.start):
                        self.assertFalse(button.isEnabled());self.assertEqual(button.text(),'Iniciar maniobra')
                    window.show_summary();output=Path(folder)/'offline-report.pdf'
                    window.export_report_pdf(output)
                    with loaded_pdf(output) as pdf:self.assertEqual(pdf.pageCount(),3)
                    self.assertEqual(db.list_respiratory_measurements(sid),before)
                    self.assertEqual([dict(r) for r in db.list_maneuvers_for_session(sid)],fvc_before)
                    start.reset_mock();window.stack.setCurrentWidget(window.measurement_page)
                    start.assert_called_once()
                    self.assertIsNotNone(window.worker);self.assertFalse(window.capture_active)
                    window.study_device_ready()
                    self.assertEqual(window.maneuver_button.text(),'Iniciar maniobra')
            finally:window._device_requested=False;window.close()

    def test_missing_and_multiple_minispir_messages_hide_traceback_without_confusing_source_code(self):
        from app.main_window import MainWindow
        missing=MainWindow._device_error_message('Traceback\nRuntimeError: No se encontró MIR MiniSpir II (USB 152b:0003)')
        self.assertIn('imprimir',missing);self.assertNotIn('Traceback',missing)
        multiple=MainWindow._device_error_message("Traceback\n raise RuntimeError('No se encontró MIR MiniSpir II')\nRuntimeError: Conectá un único MIR MiniSpir II")
        self.assertIn('más de un',multiple);self.assertNotIn('Traceback',multiple)

    def test_cpfs_normalizes_no_device_without_swallowing_other_usb_faults(self):
        for error in (usb.core.USBError('No such device',errno=19),usb.core.USBError('LIBUSB_ERROR_NO_DEVICE',error_code=-4)):
            driver=CPFSDriver();driver.device=Mock()
            driver.device.read.side_effect=error
            with self.assertRaises(DeviceDisconnectedError):driver.read_samples()
        driver=CPFSDriver();driver.device=Mock()
        error=usb.core.USBError('Other failure',errno=5)
        driver.device.read.side_effect=error
        with self.assertRaises(usb.core.USBError) as raised:driver.read_samples()
        self.assertIs(raised.exception,error)

    def test_worker_disconnect_idle_and_during_capture_never_fabricates_results(self):
        for active in (False,True):
            driver=IrregularDriver()
            driver.read_samples=Mock(side_effect=DeviceDisconnectedError('CPFS/D USB desconectado'))
            worker=StudySessionWorker(driver_factory=lambda:driver)
            errors=[];disconnected=[];saved=[];closed=[]
            worker.failed.connect(errors.append);worker.disconnected.connect(disconnected.append)
            worker.finished.connect(lambda *args:saved.append(args));worker.closed.connect(lambda:closed.append(True))
            if active:worker.ready.connect(lambda:worker.start_capture({}))
            worker.run()
            self.assertEqual(errors,[]);self.assertEqual(saved,[]);self.assertEqual(closed,[True])
            self.assertTrue(driver.closed)
            self.assertEqual(len(disconnected),1)
            self.assertEqual('incompleta' in disconnected[0],active)

    def test_ui_preserves_saved_svc_and_unlocks_navigation_without_popup(self):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
        from app.main_window import MainWindow
        from app.respiratory_measurements import analyze_curve
        from test_respiratory_measurements import svc_curve
        app=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db();pid=db.create_patient('USB','Prueba',no_btps=True);sid=db.create_session(pid)
            curve,_=svc_curve();mid=db.save_respiratory_measurement(sid,'svc','pre',analyze_curve(curve,'svc'),[])
            before=db.list_respiratory_measurements(sid)
            window=MainWindow()
            try:
                window.load_study(sid)
                window.capture_active=True;window._capture_page=window.svc_page
                window._device_requested=True;window.device_ready=True
                window.lock_capture_navigation(True)
                with patch('app.main_window.QMessageBox.critical') as popup:
                    window.study_device_disconnected('CPFS/D USB desconectado. Reconectá el equipo.')
                    popup.assert_not_called()
                self.assertFalse(window.capture_active)
                self.assertFalse(window.device_ready)
                self.assertFalse(window._device_requested)
                self.assertTrue(window.settings_button.isEnabled())
                self.assertIn('desconectado',window.svc_page.status.text())
                self.assertEqual(db.list_respiratory_measurements(sid),before)
                window.measurement_thread_finished()
                self.assertTrue(window.svc_page.zero.isEnabled())
            finally:
                window._device_requested=False;window.close()

    def test_cpfs_usb_io_error_stops_capture_and_allows_manual_recovery(self):
        from PySide6.QtWidgets import QApplication
        from test_report_sections import report_window
        app = QApplication.instance() or QApplication([])
        trace = 'Traceback (most recent call last):\nusb.core.USBError: [Errno 5] Input/Output Error'
        for mode in ('idle', 'fvc', 'svc', 'mvv'):
            with self.subTest(mode=mode), TemporaryDirectory() as folder, report_window(folder) as (w,sid):
                before = [dict(row) for row in db.list_maneuvers_for_session(sid)]
                respiratory = db.list_respiratory_measurements(sid)
                w._usb_snapshot = ('cpfs-d',)
                w._device_requested = True
                w.ensure_study_device()
                w.study_device_ready()
                w.capture_active = mode != 'idle'
                w._capture_page = {'svc':w.svc_page, 'mvv':w.mvv_page}.get(mode)
                if w.capture_active:
                    w.lock_capture_navigation(True)
                if mode == 'fvc':
                    w.flow_volume_chart.set_curves([[(0.,0.,0.),(1.,1.,1.)]])
                with patch('app.main_window.QMessageBox.critical') as popup:
                    w.study_device_failed(trace)
                    w.measurement_thread_finished()
                    popup.assert_not_called()
                self.assertFalse(w.capture_active)
                self.assertFalse(w.device_ready)
                self.assertTrue(w.zero_button.isEnabled())
                self.assertFalse(w.maneuver_button.isEnabled())
                self.assertIn('Flujo cero',w.status_label.text())
                self.assertEqual('incompleta' in w.status_label.text(),mode!='idle')
                self.assertEqual(w.status_label.property('state'), 'error')
                self.assertNotIn('Traceback',w.device_status_label.toolTip())
                self.assertIn('error 5',w.device_status_label.toolTip())
                if mode == 'fvc':
                    self.assertEqual(w.flow_volume_chart.curves, w.study_curves)
                w.usb_devices_detected(['cpfs-d'])
                self.assertIsNone(w.worker)
                w.repeat_zero()
                self.assertIsNotNone(w.worker)
                self.assertFalse(w.maneuver_button.isEnabled())
                w.study_device_ready()
                self.assertTrue(w.maneuver_button.isEnabled())
                self.assertEqual(before,[dict(row) for row in db.list_maneuvers_for_session(sid)])
                self.assertEqual(respiratory, db.list_respiratory_measurements(sid))

    def test_usb_io_message_does_not_hide_a_later_failure(self):
        from app.main_window import MainWindow
        trace = 'usb.core.USBError: [Errno 5] Input/Output Error'
        self.assertNotIn('Traceback', MainWindow._device_error_message('Traceback\n'+trace))
        self.assertFalse(MainWindow._usb_io_failure(trace+'\nRuntimeError: No se pudo restaurar'))
        self.assertFalse(MainWindow._usb_io_failure('OSError: [Errno 5] Input/output error'))
