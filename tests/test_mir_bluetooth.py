from contextlib import ExitStack
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from app.devices import mir_bluetooth as bt


class SpirobankBluetoothTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        fixture = Path(__file__).parent / 'fixtures/mir_spirobank_ii_32.json'
        self.raw = bytes.fromhex(json.loads(fixture.read_text())['identity']['raw_hex'])
        self.address = '00:11:22:33:44:55'
        fake = self.stack.enter_context(patch.object(bt, 'socket'))
        self.port = fake.socket.return_value.__enter__.return_value
        self.closed = fake.socket.return_value.__exit__
        self.delay = self.stack.enter_context(patch.object(bt.time, 'sleep'))

    def test_split_reply(self):
        self.port.recv.side_effect = [self.raw[:5], self.raw[5:]]
        result = bt.identify(self.address)
        self.assertEqual(result['raw_hex'], self.raw.hex())
        self.port.connect.assert_called_once_with((self.address, 1))
        self.delay.assert_called_once_with(1.25)
        self.port.sendall.assert_called_once_with(b'\xff')
        self.closed.assert_called_once()

    def test_no_retry_or_fallback(self):
        for reply, error in [([self.raw[:10], b''], bt.MirProtocolError),
                             ([bytes(32)], bt.MirProtocolError), ([TimeoutError()], TimeoutError)]:
            with self.subTest(reply=reply):
                self.port.reset_mock()
                self.closed.reset_mock()
                self.port.recv.side_effect = reply
                with self.assertRaises(error):
                    bt.identify(self.address)
                self.port.sendall.assert_called_once_with(b'\xff')
                self.closed.assert_called_once()

    def test_invalid_target(self):
        for address, channel in [('MIR DEVICE', 1), (self.address, 0), (self.address, 31)]:
            with self.assertRaises(ValueError):
                bt.identify(address, channel)
        self.port.connect.assert_not_called()

    def test_replay_syringe(self):
        self._replay_syringe(False)

    def test_replay_windows_syringe(self):
        self._replay_syringe(True)

    def _replay_syringe(self, windows):
        from tempfile import TemporaryDirectory
        from app.devices.base import CaptureConfig
        from app.devices.mir import SpirobankDriver
        fixture = Path(__file__).parent / 'fixtures/mir_spirobank_bluetooth_32.json'
        self.stack.enter_context(patch.object(bt, 'paired_address', return_value=self.address))
        if windows:
            self.stack.enter_context(patch.object(bt, 'windows_spp_ports', return_value={'COM12':'HWID'}))
            port = self.stack.enter_context(patch('serial.Serial')).return_value
        else:
            port = bt.socket.socket.return_value
        for trial, expected in zip(json.loads(fixture.read_text()), [3.08, None, 115.9, 3.10], strict=True):
            mode = {2:'svc', 4:'mvv', 8:'fvc'}[trial['mode']]
            with self.subTest(mode=mode, expected=expected), TemporaryDirectory() as folder:
                queue = bytearray()
                sent = []
                def send(data):
                    self.assertFalse(queue)
                    sent.append(data[0])
                    queue.extend({255:self.raw, 129:bytes.fromhex('fe00bafd008a'),
                                  135:bytes.fromhex('0436'), trial['mode']:bytes.fromhex(trial['stream']),
                                  162:bytes.fromhex(trial['a2'])}[data[0]])
                    return len(data)
                def receive(n):
                    part = bytes(queue[:min(n, 2)])
                    del queue[:len(part)]
                    return part
                if windows:
                    port.write.side_effect = send
                    port.read.side_effect = receive
                    transport = bt.WindowsSPP('COM12|HWID')
                else:
                    port.sendall.side_effect = send
                    port.recv.side_effect = receive
                    transport = bt.SpirobankRFCOMM()
                driver = SpirobankDriver(transport=transport, record_path=Path(folder)/'test.jsonl')
                try:
                    driver.open()
                    driver.prepare(lambda _: None)
                    config = CaptureConfig(driver.environment_for_patient(False), mode=mode)
                    driver.start_capture(config)
                    samples = []
                    while not driver.capture_complete:
                        samples.extend(driver.read_samples())
                    result = driver.finish_capture(samples, config).params
                    self.assertEqual(sent, [255,129,255,135,255,trial['mode'],162])
                    self.assertFalse(queue)
                    self.assertEqual(result['device']['transport'], 'bluetooth')
                    self.assertFalse(result['device']['clinical_release'])
                    self.assertEqual(result[mode], expected)
                    if mode == 'fvc':
                        self.assertEqual(result['fev1'], 2.02)
                        self.assertNotIn('drawing_unavailable', result['mir'])
                    if expected is None:
                        self.assertEqual(result['mir']['incomplete_reason'], 'no-native-result')
                finally:
                    driver.close()

    def test_partial_and_corrupt(self):
        transport = bt.SpirobankRFCOMM()
        transport.port = self.port
        self.port.recv.side_effect = [b'\x20', TimeoutError(), b'\x13\x88', b'']
        self.assertEqual(transport.query(1, 100), b'\xff\0\0')
        self.assertEqual(transport.query(1, 100), b'\x20\x13\x88')
        with self.assertRaises(bt.DeviceDisconnectedError):
            transport.query(1, 100)
        with self.assertRaises(bt.MirProtocolError):
            transport.command(0x82)
        self.port.sendall.assert_not_called()
        for reply in ([bytes(3)], [b'\0\0\x97', bytes(148)]):
            self.port.recv.side_effect = reply
            transport.mode = 8
            with self.assertRaises(bt.MirProtocolError):
                transport.download(0xa2)
            with self.assertRaises(bt.MirProtocolError):
                transport.download(0xa3)

    def test_single_paired_device(self):
        with patch('subprocess.run') as run:
            line = f'Device {self.address} MIR DEVICE\n'
            run.return_value.stdout = line
            self.assertEqual(bt.paired_address(), self.address)
            for output in ('', line*2):
                run.return_value.stdout = output
                with self.assertRaises(bt.MirProtocolError):
                    bt.paired_address()

    def test_selector(self):
        from tempfile import TemporaryDirectory
        from PySide6.QtWidgets import QApplication
        from test_report_sections import report_window
        qt = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder, report_window(folder, False, False, False) as (w, sid):
            w._device_requested = False
            w.measurement_thread_finished()
            w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-spirobank-ii'))
            if not w.transport_combo.isHidden():
                self.assertIn('solo por USB', w.driver_description.text())
                self.assertIn('FVC, SVC, MVV', w.driver_description.text())
                self.assertNotIn('MIR DEVICE', w.driver_description.text())
            w.transport_combo.setCurrentIndex(1)
            if not w.transport_combo.isHidden():
                self.assertIn('solo por USB', w.driver_description.text())
                self.assertIn('sin cambiar los coeficientes', w.driver_description.text())
                self.assertIn('MIR DEVICE', w.driver_description.text())
            self.assertTrue(w.using_bluetooth())
            self.assertTrue(w.calibration_start_button.isEnabled())
            self.assertEqual(w.calibration_mir_mode.currentData(), 'mir-verification')
            self.assertFalse(w.calibration_mir_mode.isEnabled())
            self.assertFalse(w.calibration_mir_mode.model().item(0).isEnabled())
            w.start_calibration_session()
            if w.spp_combo.isHidden():
                self.assertIs(w.calibration_worker.driver_factory, bt.bluetooth_driver)
            else:
                self.assertIsInstance(w.calibration_worker.driver_factory().transport, bt.WindowsSPP)
            w.calibration_thread_finished()
            w.calibration_device_applied(dict(expiration_raw=186, inspiration_raw=138,
                                              expiration_pct=-1.86, inspiration_pct=-1.38))
            self.assertIn('esp +1.86% · ins +1.38%', w.calibration_result_label.text())
            w.usb_devices_detected(['cpfs-d'])
            self.assertTrue(w.using_bluetooth())
            with patch('app.main_window.QMessageBox.information'), patch.object(w, 'capture_active', True):
                w.transport_combo.setCurrentIndex(0)
                self.assertTrue(w.using_bluetooth())
                self.assertEqual(w.transport_combo.currentIndex(), 1)
            w.transport_combo.setCurrentIndex(0)
            self.assertTrue(w.calibration_start_button.isEnabled())
            w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-minispir-ii'))
            self.assertTrue(w.transport_combo.isHidden())
            self.assertNotIn('Bluetooth', w.driver_description.text())

    def test_bluetooth_verification_only(self):
        from tempfile import TemporaryDirectory
        from app.devices.mir import SpirobankDriver
        from app.workers import CalibrationSessionWorker
        self.stack.enter_context(patch.object(bt, 'paired_address', return_value=self.address))
        port = bt.socket.socket.return_value
        fixture = Path(__file__).parent / 'fixtures/mir_spirobank_bluetooth_syringe_32.json'
        trial = json.loads(fixture.read_text())
        data = bytearray(self.raw + bytes.fromhex('fe00bafd008a') + self.raw + bytes.fromhex('0431')
                         + self.raw + bytes.fromhex(trial['stream']))
        clock = [0.]
        def receive(n):
            if len(data) <= len(trial['offset_ms'])*3 and data:
                clock[0] = trial['offset_ms'][-len(data)//3] / 1000
            part = bytes(data[:n])
            del data[:n]
            return part
        port.recv.side_effect = receive
        with TemporaryDirectory() as folder:
            driver = SpirobankDriver(clock=lambda:clock[0], transport=bt.SpirobankRFCOMM(), record_path=Path(folder)/'verification.jsonl')
            with self.assertRaises(bt.MirProtocolError):
                driver.begin_calibration({'mode':'mir-adjust'})
            with self.assertRaises(bt.MirProtocolError):
                driver.transport.command(0x85)
            worker = CalibrationSessionWorker({'syringe_volume_L':3, 'mode':'mir-verification'},
                                              driver_factory=lambda:driver)
            errors, strokes = [], []
            worker.failed.connect(errors.append)
            worker.stroke_finished.connect(strokes.append)
            worker.run()
            self.assertEqual(errors, [])
            self.assertTrue(driver.verification.verification_complete())
            self.assertEqual([s['vol_modelo'] for s in strokes if s], trial['volumes'])
            self.assertEqual([call.args[0][0] for call in port.sendall.call_args_list],
                             [255,129,255,135,255,134,8,28])
            port.close.assert_called_once()

    def test_windows_port_filter_and_reassignment(self):
        from types import SimpleNamespace
        spp = r'BTHENUM\{00001101-0000-1000-8000-00805F9B34FB}_LOCALMFG&0000\7&AB&0&'
        devices = [SimpleNamespace(device='COM12', hwid=spp+'112233445566_C00000000'),
                   SimpleNamespace(device='COM4', hwid=spp+'000000000000_C00000000'),
                   SimpleNamespace(device='COM1', hwid='USB\\VID_152B')]
        with patch('serial.tools.list_ports.comports',return_value=devices), patch('serial.Serial') as serial:
            self.assertEqual(bt.windows_spp_ports(), {'COM12':devices[0].hwid})
            transport = bt.WindowsSPP('COM12|'+devices[0].hwid)
            devices[0].hwid = spp+'AAAAAAAAAAAA_C00000000'
            with self.assertRaises(bt.DeviceDisconnectedError):
                transport.open()
            serial.assert_not_called()
            other = bt.WindowsSPP('COM12|'+devices[0].hwid)
            other.open()
            serial.return_value.read.side_effect = [b'\x20', b'', b'\x13\x88']
            self.assertEqual(other.query(1,100), b'\xff\0\0')
            self.assertEqual(other.query(1,100), b'\x20\x13\x88')
            with self.assertRaises(bt.MirProtocolError):
                other.command(0x85)
            serial.return_value.write.assert_not_called()
            other.close()

    def test_windows_selector(self):
        from tempfile import TemporaryDirectory
        from PySide6.QtWidgets import QApplication
        from test_report_sections import report_window
        from app import db
        qt = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as folder, report_window(folder,False,False,False) as (w, sid), \
                patch('app.main_window.sys') as platform, \
                patch.object(bt,'windows_spp_ports',return_value={'COM12':'HWID'}):
            platform.platform = 'win32'
            w._device_requested = False
            w.measurement_thread_finished()
            w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-spirobank-ii'))
            w.transport_combo.setCurrentIndex(1)
            self.assertFalse(w.spp_combo.isHidden())
            self.assertIn('puerto saliente', w.driver_description.text())
            self.assertEqual(w.spp_combo.currentData(), '')
            w.spp_combo.setCurrentIndex(1)
            self.assertEqual(db.get_setting('spirobank_windows_spp'), 'COM12|HWID')
            self.assertEqual(w.bluetooth_factory()().transport.selection, 'COM12|HWID')
            self.assertFalse(w.calibration_mir_mode.model().item(0).isEnabled())
            w.transport_combo.setCurrentIndex(0)
            self.assertTrue(w.spp_combo.isHidden())

    def test_offline_spirobank_saved_study_can_be_printed(self):
        from tempfile import TemporaryDirectory
        from PySide6.QtWidgets import QApplication
        from app import db
        from app.devices.mir import SpirobankDriver
        from test_report_sections import report_window
        from test_support import loaded_pdf
        qt = QApplication.instance() or QApplication([])
        self.stack.enter_context(patch.object(bt, 'paired_address', return_value=self.address))
        port = bt.socket.socket.return_value
        port.connect.side_effect = OSError(112, 'Host is down')
        with TemporaryDirectory() as folder, report_window(folder, True, False, False) as (w, sid):
            w._device_requested = False
            w.measurement_thread_finished()
            w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-spirobank-ii'))
            w.transport_combo.setCurrentIndex(1)
            before = [dict(row) for row in db.list_maneuvers_for_session(sid)]
            self.assertTrue(before)
            w._device_requested = True
            w.ensure_study_device()
            w.worker.driver_factory = lambda: SpirobankDriver(
                transport=bt.SpirobankRFCOMM(), record_path=Path(folder)/'offline.jsonl')
            with patch('app.main_window.QMessageBox.critical') as popup:
                w.worker.run()
                w.measurement_thread_finished()
                popup.assert_not_called()
            port.close.assert_called_once()
            port.sendall.assert_not_called()
            self.assertFalse(w.maneuver_button.isEnabled())
            self.assertFalse(w.device_ready)
            self.assertIn('sin conexión Bluetooth', w.status_label.text())
            self.assertNotIn('Traceback', w.device_status_label.toolTip())
            w.show_summary()
            self.assertIsNone(w.worker)
            path = Path(folder)/'offline.pdf'
            w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                self.assertEqual(pdf.pageCount(), 1)
            self.assertEqual(before, [dict(row) for row in db.list_maneuvers_for_session(sid)])
            w.stack.setCurrentWidget(w.measurement_page)
            self.assertIsNotNone(w.worker)
