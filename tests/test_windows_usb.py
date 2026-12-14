"""Windows USB diagnosis and explicit consent, without installing a real driver."""
import base64
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import sys
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QProcess, QThread
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from app import db, windows_usb
from app.windows_usb_dialog import WindowsUSBDialog


def device(service='WinUSB', code=0):
    return dict(name='Medical Graphics CPFS USB', service=service, error_code=code,
                device_id=windows_usb.HARDWARE_ID + r'\001', inf='oem12.inf',
                provider='Medical Graphics', driver_version='1.0')


class WindowsUSBTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_classification_does_not_blame_breeze_for_missing_unknown_or_working_driver(self):
        for rows, status in (([], 'missing'), ([device()], 'compatible'),
                             ([device('usbser')], 'incompatible'), ([device(None, 28)], 'incompatible'),
                             ([device(code=10)], 'device_error'), ([device(), device()], 'multiple')):
            with self.subTest(status=status):
                result = windows_usb.parse_diagnosis(json.dumps(rows))
                self.assertEqual(result['status'], status)
                self.assertTrue(windows_usb.diagnosis_text(result))
        for rows in (None, {}, [device() | {'device_id': r'USB\VID_1234&PID_0103\1'}],
                     [device() | {'device_id': r'USB\VID_0EE5&PID_01030\1'}],
                     [device() | {'error_code': None}], [device() | {'service': 123}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                windows_usb.parse_diagnosis(json.dumps(rows))
        result = {'status': 'unknown', 'error': 'CIM no disponible'}
        self.assertIn('No se confirma', windows_usb.diagnosis_text(result))

    def test_commands_use_encoded_fixed_scripts_and_exact_hardware_without_shell(self):
        command = windows_usb.powershell_command(windows_usb.DIAGNOSTIC_SCRIPT)
        decoded = base64.b64decode(command[-1]).decode('utf-16-le')
        self.assertEqual(decoded, windows_usb.DIAGNOSTIC_SCRIPT)
        self.assertNotIn('Start-Process', decoded)
        self.assertNotIn('pnputil', decoded)
        with tempfile.TemporaryDirectory(prefix="USB test ' ") as folder:
            script = Path(folder)/'setup-usb-windows.ps1'
            package = Path(folder)/'package'
            with patch.object(windows_usb, 'repair_files', return_value=(script, package)):
                command = windows_usb.repair_command()
            elevated = base64.b64decode(command[-1]).decode('utf-16-le')
            self.assertIn('-Verb RunAs -WindowStyle Hidden -Wait -PassThru', elevated)
            self.assertIn('-ConfigureConnected', elevated)
            self.assertIn(str(script).replace("'", "''"), elevated)
            self.assertIn('-Package "', elevated)
        with patch.object(windows_usb, 'repair_files', return_value=None), self.assertRaises(FileNotFoundError):
            windows_usb.repair_command()
        self.assertTrue(windows_usb.needs_diagnosis('usb/backend/libusb1.py\nNotImplementedError: Operation not supported'))
        self.assertFalse(windows_usb.needs_diagnosis('app/report.py\nNotImplementedError: otra función'))

    def test_powershell_query_is_async_and_only_incompatible_result_enables_repair(self):
        owner = QWidget()
        owner.worker = owner.calibration_worker = None
        output = json.dumps([device('breeze_driver')])
        command = [sys.executable, '-c', 'print(' + repr(output) + ')']
        with patch.object(windows_usb, 'powershell_command', return_value=command):
            dialog = WindowsUSBDialog(owner)
            try:
                deadline = time.monotonic() + 5
                while dialog.process is not None and time.monotonic() < deadline:
                    QTest.qWait(10)
                self.assertIsNone(dialog.process)
                self.assertEqual(dialog.diagnosis_result['status'], 'incompatible')
                self.assertTrue(dialog.repair.isEnabled())
                dialog.copy_diagnosis()
                self.assertIn('breeze_driver', self.qt.clipboard().text())
                self.assertIn('oem12.inf', dialog.details.toPlainText())
            finally:
                dialog.reject()

    def test_cancel_and_active_worker_never_launch_repair_and_missing_package_is_explained(self):
        owner = QWidget()
        owner.worker = owner.calibration_worker = None
        with patch.object(WindowsUSBDialog, 'diagnose'):
            dialog = WindowsUSBDialog(owner)
        try:
            dialog.show_result(windows_usb.parse_diagnosis(json.dumps([device('other')])))
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.No) as consent, \
                    patch.object(windows_usb, 'repair_command') as command:
                dialog.configure()
                command.assert_not_called()
                self.assertIn('Breeze podría dejar', consent.call_args.args[2])
            owner.worker = Mock()
            with patch.object(QMessageBox, 'information'), patch.object(QMessageBox, 'question') as consent:
                dialog.configure()
                consent.assert_not_called()
            owner.worker = None
            with patch.object(windows_usb, 'repair_files', return_value=None):
                dialog.show_result(windows_usb.parse_diagnosis(json.dumps([device('other')])))
                self.assertFalse(dialog.repair.isEnabled())
                self.assertIn('instalador completo', dialog.details.toPlainText())
        finally:
            dialog.reject()

    def test_repair_requires_yes_and_only_then_starts_the_elevated_helper(self):
        owner = QWidget()
        owner.worker = owner.calibration_worker = None
        with patch.object(WindowsUSBDialog, 'diagnose'):
            dialog = WindowsUSBDialog(owner)
        try:
            dialog.show_result(windows_usb.parse_diagnosis(json.dumps([device('other')])))
            with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes), \
                    patch.object(windows_usb, 'repair_command', return_value=['approved-helper']) as command, \
                    patch.object(dialog, 'start_process') as start:
                dialog.configure()
                command.assert_called_once_with()
                start.assert_called_once_with(['approved-helper'], 'repair')
            dialog.mode = 'repair'
            dialog.process = Mock()
            dialog.reject()
            dialog.process.kill.assert_not_called()
            dialog.process = None
        finally:
            dialog.reject()

    @unittest.skipUnless(sys.platform == 'win32', 'PowerShell del sistema solo está disponible en Windows')
    def test_windows_parses_all_powershell_and_executes_only_the_read_only_query(self):
        script = (Path(__file__).resolve().parent.parent/'packaging/setup-usb-windows.ps1').read_text()
        repair_script = base64.b64decode(windows_usb.repair_command()[-1]).decode('utf-16-le')
        for source in (script, windows_usb.DIAGNOSTIC_SCRIPT, repair_script):
            literal = source.replace("'", "''")
            parser = ("$tokens=$null; $errors=$null; "
                      "[void][System.Management.Automation.Language.Parser]::ParseInput('" + literal +
                      "',[ref]$tokens,[ref]$errors); if ($errors.Count) { "
                      "$errors | Out-String | Write-Error; exit 1 }")
            result = subprocess.run(windows_usb.powershell_command(parser), capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        # No elevated helper is executed: this is just CIM inventory on the runner.
        result = subprocess.run(windows_usb.powershell_command(windows_usb.DIAGNOSTIC_SCRIPT),
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))
        self.assertIn(windows_usb.parse_diagnosis(result.stdout.decode('utf-8'))['status'],
                      ('missing', 'multiple', 'incompatible', 'compatible', 'device_error'))

    def test_admin_cancel_failure_reboot_and_timeout_never_report_verified_success(self):
        owner = QWidget()
        for mode, code in (('repair', 1223), ('repair', 1), ('repair', 3010), ('diagnose', -1)):
            with self.subTest(mode=mode, code=code), patch.object(WindowsUSBDialog, 'diagnose'):
                dialog = WindowsUSBDialog(owner)
                dialog.mode = mode
                dialog.process = Mock()
                dialog.process.readAllStandardOutput.return_value = b''
                dialog.process.readAllStandardError.return_value = b''
                dialog.timed_out = mode == 'diagnose'
                dialog.process_finished(code, QProcess.NormalExit)
                self.assertNotIn('Conexión configurada.', dialog.status.text())
                if code == 3010:
                    self.assertTrue(dialog.restart_required)
                    self.assertIn('reiniciarse', dialog.status.text())
                    dialog.show_result(windows_usb.parse_diagnosis(json.dumps([device()])))
                    self.assertIn('reiniciarse', dialog.status.text())
                    self.assertNotIn('Conexión configurada.', dialog.status.text())
                if mode == 'diagnose':
                    self.assertEqual(dialog.diagnosis_result['status'], 'unknown')
                    self.assertFalse(dialog.repair.isEnabled())
                dialog.reject()

    def test_measurement_and_calibration_open_same_wizard_without_repeated_tracebacks(self):
        from app.main_window import MainWindow
        trace = 'usb/backend/libusb1.py\nNotImplementedError: Operation not supported or unimplemented on this platform'
        message = MainWindow._device_error_message(trace)
        self.assertIn('controlador USB incompatible', message)
        self.assertNotIn('Traceback', message)
        with tempfile.TemporaryDirectory() as folder, patch.object(db, 'DB_PATH', Path(folder)/'test.db'), \
                patch.object(QThread, 'start'):
            window = MainWindow()
            window.driver_id = 'cpfs-d'
            try:
                with patch('app.main_window.sys.platform', 'win32'), \
                        patch('app.windows_usb_dialog.WindowsUSBDialog') as wizard, \
                        patch.object(QMessageBox, 'critical') as popup:
                    wizard.return_value.diagnosis_result = windows_usb.parse_diagnosis(json.dumps([device('breeze')]))
                    wizard.return_value.restart_required = False
                    window.measurement_failed(trace)
                    window.calibration_failed(trace)
                    self.assertEqual(wizard.return_value.exec.call_count, 2)
                    popup.assert_not_called()
                    self.assertEqual(window._connection_issue, 'Controlador USB incompatible')
                    self.assertFalse(window.device_ready)
                    self.assertFalse(window._usb_diagnostic_active)
            finally:
                window.close()


if __name__ == '__main__':
    unittest.main()
