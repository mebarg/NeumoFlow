from contextlib import ExitStack
"""Offline Spirobank adjustment bench. Never opens a socket or device.

USB strokes and final payload are observed. Serial write framing is a
hypothesis from WinspiroPRO 7.4.1, not a captured Bluetooth transaction.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.devices.base import DeviceDisconnectedError
from app.devices.mir import SpirobankDriver
from app.devices.mir_bluetooth import SpirobankRFCOMM
from app.devices.mir_protocol import MirProtocolError

FIXTURES = Path(__file__).parent / 'fixtures'
TRIAL = json.loads((FIXTURES / 'mir_spirobank_adjust_32.json').read_text())
IDENTITY = bytes.fromhex(json.loads((FIXTURES / 'mir_spirobank_ii_32.json').read_text())['identity']['raw_hex'])
ORIGINAL = bytes.fromhex('00ba008a')


class MemoryPort:
    """Fragment replies and allow faults after the simulated device stores data."""
    def __init__(self):
        self.current = ORIGINAL
        self.identity = IDENTITY
        self.writes = []
        self.pending = bytearray()
        self.online = True
        self.fault = None

    def settimeout(self, seconds):
        pass

    def recv(self, n):
        if not self.online:
            return b''
        if not self.pending:
            raise AssertionError('Unexpected read')
        size = min(n, 2)
        chunk = bytes(self.pending[:size])
        del self.pending[:size]
        return chunk

    def sendall(self, data):
        if not self.online:
            raise DeviceDisconnectedError('Simulated link loss')
        if data == b'\x1c':
            self.pending.clear()
            return
        if self.pending:
            raise AssertionError('Unread reply')
        if data == b'\xff':
            self.pending.extend(self.identity)
        elif data == b'\x81':
            self.pending.extend(b'\xfe' + self.current[:2] + b'\xfd' + self.current[2:])
        elif data == b'\x87':
            self.pending.extend(b'\x04\x31')
        elif data == b'\x86':
            if self.current != bytes(4):
                raise AssertionError('Replay requires uncorrected volumes')
        elif data == b'\x08':
            self.pending.extend(bytes.fromhex('50001d30012c' + TRIAL['records_hex'] + '040000'))
        elif len(data) == 7 and data[:2] == b'\x85\xfe' and data[4] == 0xfd:
            self.writes.append(data.hex())
            self.current = data[2:4] + data[5:7]
            if self.fault == 'lost':
                self.fault = None
                self.online = False
            elif self.fault == 'mismatch':
                self.current = bytes.fromhex('00000001')
                self.fault = None
        else:
            raise AssertionError(data.hex())


class BenchTransport(SpirobankRFCOMM):
    # Only this isolated test double implements a candidate write.
    def __init__(self):
        super().__init__()
        self.port = MemoryPort()

    def open(self):
        pass

    def close(self):
        self.port.online = False

    def write_calibration(self, payload):
        if type(payload) is not bytes or len(payload) != 4:
            raise ValueError('Invalid simulated payload')
        self.port.sendall(b'\x85\xfe' + payload[:2] + b'\xfd' + payload[2:])


class OfflineAdjustmentTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('app.devices.mir_bluetooth.socket.socket', side_effect=AssertionError('Hardware')))
        self.stack.enter_context(patch('app.devices.mir_bluetooth.time.sleep'))
        self.log = Path(self.stack.enter_context(TemporaryDirectory())) / 'simulation.jsonl'
        self.link = BenchTransport()
        self.port = self.link.port
        self.driver = SpirobankDriver(transport=self.link, record_path=self.log)
        self.addCleanup(self.driver.close)
        self.driver.open()
        self.driver.prepare(lambda _: None)
        self.config = {'mode':'mir-adjust', 'syringe_volume_L':3}

    def start(self):
        self.driver.begin_calibration(self.config)
        self.assertEqual(self.port.writes, ['85fe0000fd0000'])
        self.assertEqual(self.port.current, bytes(4))

    def capture(self):
        self.start()
        for _ in range(12):
            self.assertIsNotNone(self.driver.capture_calibration_stroke(lambda:False, lambda _:None))

    def events(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_apply(self):
        self.capture()
        proposal = self.driver.apply_device_calibration()
        self.driver.end_calibration()
        self.assertEqual(proposal['wire_hex'], TRIAL['wire_hex'])
        self.assertEqual(self.port.writes, ['85fe0000fd0000', '85fe00a4fd00a4'])
        self.assertEqual(self.port.current.hex(), TRIAL['wire_hex'])
        self.assertTrue(self.driver.verification.committed)

    def test_cancel_after_incomplete_coverage(self):
        self.start()
        for _ in range(2):
            self.driver.capture_calibration_stroke(lambda:False, lambda _:None)
        with self.assertRaises(MirProtocolError):
            self.driver.apply_device_calibration()
        self.driver.end_calibration()
        self.assertEqual(self.port.current, ORIGINAL)
        self.assertEqual(self.port.writes[-1], '85fe00bafd008a')

    def test_wrong_readback_restores(self):
        self.capture()
        self.port.fault = 'mismatch'
        with self.assertRaises(MirProtocolError):
            self.driver.apply_device_calibration()
        self.driver.end_calibration()
        self.assertEqual(self.port.current, ORIGINAL)
        self.assertFalse(self.driver.verification.committed)

    def test_link_loss(self):
        self.port.fault = 'lost'
        with self.assertRaises(DeviceDisconnectedError):
            self.driver.begin_calibration(self.config)
        self.assertEqual(self.port.current, bytes(4))
        with self.assertRaisesRegex(MirProtocolError, 'restaurar'):
            self.driver.end_calibration()
        events = self.events()
        backup = next(e for e in events if e['event'] == 'calibration_backup')
        self.assertEqual(backup['original_wire_hex'], ORIGINAL.hex())
        self.assertEqual(events[-1]['event'], 'calibration_restore_failed')
        self.assertTrue(self.driver.verification.needs_restore)
        self.port.online = True
        self.port.identity = IDENTITY[:6] + b'OTHER1' + IDENTITY[12:]
        with self.assertRaises(MirProtocolError):
            self.driver.end_calibration()
        self.assertEqual(len(self.port.writes), 1)
        self.port.identity = IDENTITY
        self.driver.end_calibration()
        self.assertEqual(self.port.current, ORIGINAL)
        self.assertFalse(self.driver.verification.needs_restore)

    def test_lost_after_final_write_is_not_success(self):
        self.capture()
        self.port.fault = 'lost'
        with self.assertRaises(DeviceDisconnectedError):
            self.driver.apply_device_calibration()
        self.assertEqual(self.port.current.hex(), TRIAL['wire_hex'])
        self.assertFalse(self.driver.verification.committed)
        self.assertNotIn('calibration_applied', [e['event'] for e in self.events()])
        self.port.online = True
        self.driver.end_calibration()
        self.assertEqual(self.port.current, ORIGINAL)
