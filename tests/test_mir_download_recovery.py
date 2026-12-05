"""A3 mismatch regression: actual header/A2 evidence, synthetic unknown bulk scenarios."""
from copy import deepcopy
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import usb.core
from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.devices.mir_usb import MiniSpirUSB, MirBulkReadError
from app.devices.mir_protocol import decode_results, decode_metrics_only, MirProtocolError
from app.fvc_display import display_curves
from test_mir_driver import Clock, ReplayUSB, FIXTURE, USBDevice

BAD=json.loads((Path(__file__).parent/'fixtures/mir_a3_length_20261201.json').read_text())


class DownloadRecoveryTests(unittest.TestCase):
    @contextmanager
    def driver(self, folder, incomplete=False):
        trial=deepcopy(FIXTURE['trials'][0])
        trial['a2']['raw_hex']=BAD['a2_hex']
        # The real A3 was NOT read. This synthetic body tests retention only.
        trial['a3']['raw_hex']=(b'\x55'*385).hex()
        class Transport(ReplayUSB):
            def read_exact(self,length):
                if incomplete and self.pending=='a3':
                    raise MirBulkReadError('synthetic short transfer',b'\x55'*384,length)
                return super().read_exact(length)
        usb=Transport(trial)
        clock=Clock()
        driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'trace.jsonl')
        try:
            driver.open();driver.prepare(lambda _:None)
            config=CaptureConfig(driver.environment_for_patient(True))
            driver.start_capture(config)
            samples=[]
            for _ in trial['live']['records']:samples.extend(driver.read_samples())
            yield driver,usb,config,samples
        finally:driver.close()

    def test_odd_announced_block_is_consumed_and_preserved_without_trimming_or_drawing(self):
        with TemporaryDirectory() as folder,self.driver(folder) as (driver,usb,config,samples):
            result=driver.finalize_capture(samples,config)
            p=result.params
            self.assertEqual((p['fvc'],p['fev1'],p['pef']),(3.85,3.02,7.31))
            self.assertEqual(p['mir']['a2']['raw_hex'],BAD['a2_hex'])
            a3=p['mir']['a3']
            self.assertEqual(a3['raw_hex'],(b'\x55'*385).hex())
            self.assertEqual(a3['download']['header_hex'],BAD['a3_header_hex'])
            self.assertEqual(a3['expected_bytes_from_a2'],384)
            self.assertEqual(a3['received_bytes'],385)
            self.assertEqual(p['mir']['curve_status'],'unavailable')
            self.assertEqual(display_curves(p),([],[]))
            self.assertEqual(p['vol_curve'],[])
            self.assertTrue(p['acq_curve'])
            self.assertEqual(p['mir']['supported_scope']['final_curves'],'unavailable')
            self.assertFalse(driver.requires_reconnect)
            trace=[json.loads(l) for l in driver.record_path.read_text().splitlines()]
            self.assertTrue(any(e['event']=='curve_download_unavailable' for e in trace))
            self.assertEqual(trace[-1]['event'],'capture_finished')
            with self.assertRaises(MirProtocolError):
                decode_results(bytes.fromhex(BAD['a2_hex']),b'\x55'*385)

    def test_short_transfer_keeps_a2_and_partial_bytes_and_requires_reconnection(self):
        with TemporaryDirectory() as folder,self.driver(folder,incomplete=True) as (driver,usb,config,samples):
            p=driver.finalize_capture(samples,config).params
            self.assertEqual(p['fvc'],3.85)
            self.assertEqual(p['mir']['a3']['received_bytes'],384)
            self.assertEqual(p['mir']['a3']['raw_hex'],(b'\x55'*384).hex())
            self.assertTrue(p['mir']['requires_reconnect'])
            previous=list(usb.commands)
            with self.assertRaisesRegex(RuntimeError,'reconectá'):driver.start_capture(config)
            self.assertEqual(usb.commands,previous)
            self.assertEqual(display_curves(p),([],[]))

    def test_a2_failure_is_still_fatal_and_metrics_only_rejects_unrecognized_a2(self):
        with TemporaryDirectory() as folder,self.driver(folder) as (driver,usb,config,samples):
            usb.trial['a2']['raw_hex']='0000'
            with self.assertRaises(MirProtocolError):driver.finalize_capture(samples,config)
        with self.assertRaises(MirProtocolError):decode_metrics_only(b'\0'*120,b'','test')

    def test_a3_header_usb_failure_keeps_a2_without_reusing_its_download_metadata(self):
        for error in (usb.core.USBTimeoutError('header timeout'),
                      usb.core.USBError('device disconnected', errno=19)):
            with self.subTest(error=type(error).__name__), TemporaryDirectory() as folder, \
                    self.driver(folder) as (driver,transport,config,samples):
                query = transport.query
                def fail_a3(request, timeout_ms=100):
                    if request == 0xa3:
                        raise error
                    return query(request, timeout_ms)
                transport.query = fail_a3
                params = driver.finalize_capture(samples, config).params
                self.assertEqual(params['fvc'], 3.85)
                self.assertEqual(params['mir']['a2']['raw_hex'], BAD['a2_hex'])
                self.assertEqual(params['mir']['a3']['download'], {'command': 0xa3})
                self.assertEqual(params['mir']['a3']['raw_hex'], '')
                self.assertEqual(display_curves(params), ([], []))
                self.assertTrue(params['mir']['requires_reconnect'])
                with self.assertRaisesRegex(RuntimeError, 'reconectá'):
                    driver.start_capture(config)

    def test_transport_timeout_and_overflow_keep_every_received_byte(self):
        for overflow in (False,True):
            device=USBDevice([b'a'*256,b'b'*130])
            raw_read=device.read
            def read(*args,**kwargs):
                if not overflow and len(device.chunks)==1:raise usb.core.USBTimeoutError('timeout')
                return raw_read(*args,**kwargs)
            device.read=read
            transport=MiniSpirUSB();transport.device=device
            with self.assertRaises(MirBulkReadError) as raised:transport.read_exact(385)
            self.assertEqual(raised.exception.expected,385)
            self.assertEqual(raised.exception.data,b'a'*256+(b'b'*130 if overflow else b''))
            transport.device=None


class DownloadRecoveryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_partial_result_saves_reopens_and_exports_without_inventing_final_curves(self):
        from app import db
        from app.main_window import MainWindow
        from app.study_transfer import export_studies, read_package
        from PySide6.QtCore import QThread
        with TemporaryDirectory() as folder, patch.object(db,'DB_PATH',Path(folder)/'test.db'), patch.object(QThread,'start'), patch('usb.core.find',return_value=None):
            db.init_db()
            pid=db.create_patient('Descarga','Prueba',birth_date='2000-01-01',no_btps=True)
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.)
            params=decode_metrics_only(bytes.fromhex(BAD['a2_hex']),b'x'*385,'synthetic mismatch',
                                       {'header_hex':BAD['a3_header_hex'],'announced_bytes':385})
            params['device']={'driver_id':'mir-minispir-ii','validation':'bench-only'}
            params['acq_curve']=[[0.,0.,0.],[1.,3.,3.]]
            window=MainWindow()
            try:
                window.load_study(sid)
                window.measurement_finished([],params)
                self.assertIn('curvas finales no disponibles',window.status_label.text())
                record=dict(db.list_maneuvers_for_session(sid)[0])
                self.assertEqual(record['fvc'],3.85)
                self.assertEqual(record['review_status'],'accepted')
                original=record['processing_json']
                window.load_study(sid)
                self.assertEqual(display_curves(json.loads(original)),([],[]))
                self.assertEqual(db.list_maneuvers_for_session(sid)[0]['processing_json'],original)
                package=Path(folder)/'partial.espiro'
                export_studies(package,[sid])
                imported=read_package(package)[0].maneuvers[0]
                self.assertEqual(json.loads(imported['processing_json']),json.loads(original))
            finally:
                window._device_requested=False
                window.close()
