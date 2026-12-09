"""Passive enumeration, deferred switching and one reconnect attempt per insertion."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch,Mock
from PySide6.QtWidgets import QApplication
from app.devices.discovery import connected_spirometers


class USBDiscoveryTests(unittest.TestCase):
    def test_only_known_usb_ids_are_detected_without_opening_or_commands(self):
        devices=[SimpleNamespace(idVendor=v,idProduct=p) for v,p in ((0xee5,0x103),(0x152b,3),(1,2))]
        with patch('usb.core.find',return_value=devices) as find:
            self.assertEqual(connected_spirometers(),('cpfs-d','mir-minispir-ii'))
            self.assertTrue(find.call_args.kwargs['find_all'])

    def test_auto_selection_is_idle_safe_and_preserves_manual_choice_with_two_models(self):
        from test_report_sections import report_window
        qt=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            w._device_requested=False;w.measurement_thread_finished();w.show_patients()
            with patch.object(w,'ensure_study_device') as connect:
                w.usb_devices_detected(('mir-minispir-ii',))
                self.assertEqual(w.driver_id,'mir-minispir-ii');connect.assert_not_called()
                self.assertEqual(w.device_status_label.text(),'Equipo detectado')
                w.usb_devices_detected(('cpfs-d','mir-minispir-ii'))
                self.assertEqual(w.driver_id,'mir-minispir-ii')
                w.capture_active=True;w.usb_devices_detected(('cpfs-d',))
                self.assertEqual(w.driver_id,'mir-minispir-ii')
                w.capture_active=False;w.calibration_worker=Mock()
                w.usb_devices_detected(('cpfs-d',));self.assertEqual(w.driver_id,'mir-minispir-ii')
                w.calibration_worker=None
                w.usb_devices_detected(('cpfs-d',));self.assertEqual(w.driver_id,'cpfs-d')

    def test_active_worker_closes_before_switch_and_reinsertion_retries_only_once(self):
        from test_report_sections import report_window
        qt=QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            original=w.worker
            with patch.object(original,'shutdown') as stop:
                w.usb_devices_detected(('mir-minispir-ii',))
                stop.assert_called_once();self.assertEqual(w.driver_id,'cpfs-d')
            with patch.object(w,'ensure_study_device') as connect:
                w.measurement_thread_finished()
                self.assertEqual(w.driver_id,'mir-minispir-ii');connect.assert_called_once()
                connect.reset_mock()
                w.usb_devices_detected(('mir-minispir-ii',));connect.assert_not_called()
                w.usb_devices_detected(())
                w.usb_devices_detected(('mir-minispir-ii',));connect.assert_called_once()
                connect.reset_mock()
                # A rapid unplug/replug can happen between enumeration polls.
                w.study_device_disconnected('Equipo desconectado')
                w.usb_devices_detected(('mir-minispir-ii',));connect.assert_called_once()


if __name__=='__main__':unittest.main()
