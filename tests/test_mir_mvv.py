"""Recorded MVV: device auto-end, scalar/curve identity and cancellation isolation."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.devices.mir_mvv import decode_result
from app.devices.mir_protocol import MirProtocolError
from test_mir_driver import Clock
from test_mir_validation_20261130 import RecordedUSB

FIXTURE=json.loads((Path(__file__).parent/'fixtures/mir_mvv_20261202.json').read_text())
NATIVE=json.loads((Path(__file__).parent/'fixtures/mir_mvv_neumoflow_20261202.json').read_text())


def acquire(folder, patient=False, stop_at=None, operations=None):
    Path(folder).mkdir(parents=True,exist_ok=True)
    ops=deepcopy(FIXTURE['operations'] if operations is None else operations)
    if patient:
        # Audit/FVC recordings are independent sessions; this is only an
        # integration composition, not a physical MVV patient/audit claim.
        from test_mir_patient import AUDIT
        audit=[dict(kind=e['event'],**{k:e[k] for k in ('request','raw_hex') if k in e})
               for e in AUDIT['usb_events'] if e['event'] in ('command','query','bulk')]
        ops=audit+ops[2:]
    usb,clock=RecordedUSB(ops),Clock()
    driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'mvv.jsonl')
    samples=[]
    try:
        driver.open();driver.prepare(lambda _:None)
        config=CaptureConfig(driver.environment_for_patient(not patient),mode='mvv')
        driver.start_capture(config)
        while not driver.capture_complete:
            for sample in driver.read_samples():
                samples.append(driver.capture_sample(sample,samples[0] if samples else sample,config))
            if stop_at is not None and len(samples)>=stop_at:break
        result=driver.finalize_capture(samples,config)
        if usb.cursor!=len(usb.operations):raise AssertionError('MVV USB no consumido')
        return result
    finally:driver.close()


def cancelled_operations(count=100):
    # Real stream prefix; synthetic user stop/ACK. No A2 request may follow.
    ops=[];n=0
    for op in FIXTURE['operations']:
        ops.append(deepcopy(op))
        if op.get('request')==1 and op.get('raw_hex','').startswith('20'):n+=1
        if n==count:break
    return ops+[{'kind':'command','request':0x1b},{'kind':'query','request':1,'raw_hex':'040000'}]


class MirMvvTests(unittest.TestCase):
    def test_exact_replay_matches_winspiro_without_host_mvv_or_stop_command(self):
        with TemporaryDirectory() as folder,patch('app.respiratory_measurements.analyze_curve',side_effect=AssertionError('No CPFS algorithm')):
            result=acquire(folder)
        p=result.params
        self.assertEqual(p['mvv'],float(FIXTURE['stored_parameters']['35']))
        self.assertEqual(p['mvv'],100.8)
        self.assertEqual(p['mir']['mvv_stream']['raw_hex'].upper(),FIXTURE['stored_curve']['CurvePoints'])
        self.assertEqual(p['mir']['mvv_stream']['interval_s'],float(FIXTURE['stored_curve']['Step']))
        self.assertEqual(len(result.samples),500)
        self.assertEqual(len(p['acq_curve']),501)
        self.assertEqual(p['acq_curve'][-1][0],10.)
        self.assertIsNone(p['interval_seconds'])
        self.assertEqual(p['curve_duration_s'],10.)
        self.assertIsNone(p['vt']);self.assertIsNone(p['frequency'])
        self.assertEqual(p['device']['sample_rate_hz'],50.)
        self.assertTrue(p['mir']['device_ended_automatically'])
        self.assertFalse(any(o.get('request')==0x1b for o in FIXTURE['operations']))

    def test_manual_stop_saves_partial_curve_without_downloading_a2(self):
        with TemporaryDirectory() as folder:
            result=acquire(folder,stop_at=100,operations=cancelled_operations())
        p=result.params
        self.assertIsNone(p['mvv'])
        self.assertNotIn('a2',p['mir'])
        self.assertEqual(p['mir']['mvv_stream']['n_volumes'],100)
        self.assertFalse(p['mir']['device_ended_automatically'])
        self.assertEqual(p['mir']['incomplete_reason'],'missing-native-end')

    def test_physical_541_sample_auto_end_downloads_result_regardless_of_count(self):
        # Real NeumoFlow acquisition through automatic end. The old bug skipped
        # A2 entirely, so append a KNOWN Winspiro response as a test double only.
        # Its scalar is not the unknown result of the physical 541-sample trial.
        ops=deepcopy(NATIVE['operations'])+deepcopy(FIXTURE['operations'][-2:])
        with TemporaryDirectory() as folder:result=acquire(folder,operations=ops)
        self.assertEqual(len(result.samples),541)
        self.assertEqual(result.params['mir']['mvv_stream']['n_volumes'],541)
        self.assertAlmostEqual(result.params['curve_duration_s'],10.82)
        self.assertTrue(result.params['mir']['device_ended_automatically'])
        self.assertEqual(result.params['mir']['results_source'],'device-a2')
        self.assertEqual(result.params['mvv'],100.8)  # injected test double
        self.assertFalse(any(o.get('request')==0x1b for o in ops))

    def test_early_native_end_does_not_reuse_old_metrics(self):
        ops=deepcopy(FIXTURE['operations'][:3])+[{'kind':'query','request':1,'raw_hex':'040000'}]
        with TemporaryDirectory() as folder:result=acquire(folder,operations=ops)
        self.assertIsNone(result.params)

    def test_auto_end_state_is_reset_for_next_capture_and_svc(self):
        from test_mir_svc import FIXTURE as SVC
        ops=deepcopy(FIXTURE['operations'])+cancelled_operations()+deepcopy(SVC['operations'])
        usb,clock=RecordedUSB(ops),Clock()
        with TemporaryDirectory() as folder:
            driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'mixed.jsonl')
            try:
                driver.open();driver.prepare(lambda _:None)
                for mode,stop,expected in [('mvv',None,100.8),('mvv',100,None),('svc',None,3.85)]:
                    config=CaptureConfig(driver.environment_for_patient(True),mode=mode)
                    driver.start_capture(config);samples=[]
                    while not driver.capture_complete:
                        if mode=='svc' and usb.operations[usb.cursor]['kind']=='command':break
                        samples.extend(driver.read_samples())
                        if stop and len(samples)>=stop:break
                    result=driver.finalize_capture(samples,config)
                    self.assertEqual(result.params[mode],expected)
                    if mode=='svc':
                        self.assertAlmostEqual(result.params['device']['sample_rate_hz'],1/.108)
                self.assertEqual(usb.cursor,len(ops))
            finally:driver.close()

    def test_bad_a2_and_unknown_curve_formats_are_rejected(self):
        stream=bytes.fromhex(FIXTURE['stored_curve']['CurvePoints'])
        a2=bytearray.fromhex(FIXTURE['operations'][-1]['raw_hex'])
        for offset in (6,108):
            changed=bytearray(a2);changed[offset:offset+2]=b'\0\0'
            with self.assertRaises(MirProtocolError):decode_result(stream,changed)
        with self.assertRaises(MirProtocolError):decode_result(stream[:-1],a2)
        with self.assertRaises(MirProtocolError):decode_result(b'\x40\0\x6c'+stream[3:],a2)

    def test_patient_audit_remains_before_this_mvv_and_does_not_apply_corrections(self):
        with TemporaryDirectory() as folder:result=acquire(folder,patient=True)
        p=result.params
        conditions=p['mir']['measurement_conditions']
        self.assertEqual(conditions['scope'],'before-this-mvv')
        self.assertFalse(conditions['coefficients_written'])
        self.assertEqual(conditions,p['environment']['measurement_conditions'])
        self.assertEqual(p['mvv'],100.8)
        self.assertFalse(p['device']['clinical_release'])

    def test_worker_finishes_mvv_automatically_without_manual_marker(self):
        from app.workers import StudySessionWorker
        usb,clock=RecordedUSB(deepcopy(FIXTURE['operations'])),Clock()
        with TemporaryDirectory() as folder:
            driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'worker.jsonl')
            worker=StudySessionWorker(driver_factory=lambda:driver);results=[];errors=[]
            worker.ready.connect(lambda:worker.start_capture(driver.environment_for_patient(True),mode='mvv'))
            worker.finished.connect(lambda samples,p:(results.append(p),worker.shutdown()))
            worker.failed.connect(errors.append);worker.run()
            self.assertEqual(errors,[]);self.assertEqual(results[0]['mvv'],100.8)
            self.assertIsNone(results[0]['marker_time']);self.assertTrue(usb.closed)


class MirMvvUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_available_native_auto_mode_saves_exports_and_reports(self):
        from app import db
        from app.main_window import MainWindow
        from app.study_transfer import export_studies,read_package
        from PySide6.QtCore import QThread,Qt
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            result=acquire(folder,patient=True)
            db.init_db();pid=db.create_patient('MVV','Prueba',birth_date='2000-01-01',sex='M')
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.)
            w=MainWindow()
            try:
                w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-minispir-ii'))
                self.assertTrue(w.mvv_page.mark.isHidden())
                self.assertTrue(w.mvv_page.table.isColumnHidden(4))
                self.assertTrue(w.mvv_page.table.isColumnHidden(5))
                self.assertFalse(w.mvv_page.option.model().item(1).isEnabled())
                w.driver_combo.setCurrentIndex(w.driver_combo.findData('cpfs-d'))
                self.assertFalse(w.mvv_page.mark.isHidden())
                self.assertFalse(w.mvv_page.table.isColumnHidden(4))
                self.assertFalse(w.mvv_page.table.isColumnHidden(5))
                self.assertTrue(w.mvv_page.option.model().item(1).isEnabled())
                w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-minispir-ii'))
                w.load_study(sid);w.stack.setCurrentWidget(w.mvv_page);w.device_ready=True;w.mvv_page.sync()
                self.assertTrue(w.mvv_page.start.isEnabled())
                w._device_requested=True;w._device_study_id=sid;w._capture_page=w.mvv_page
                w.study_capture_finished(result.samples,result.params)
                self.assertEqual(w.mvv_page.table.item(0,3).text(),'100.80')
                self.assertNotIn('validación',w.mvv_page.guide.text())
                self.assertNotIn('validación',w.mvv_page.table.item(0,10).text())
                self.assertEqual(w.mvv_page.table.item(0,6).text(),'10.00')
                self.assertEqual(w.mvv_page.table.item(0,2).checkState(),Qt.Checked)
                native=deepcopy(result.params['acq_curve'])
                expected=[(t,-v,f) for t,v,f in native]
                self.assertEqual(w.mvv_page.chart.curves[0],expected)
                w.mvv_page.progress(native)
                self.assertEqual(w.mvv_page.chart.curves[0],expected)
                self.assertEqual(result.params['acq_curve'],native)
                w.mvv_page.table.item(0,2).setCheckState(Qt.Checked)
                w.load_study(sid)
                self.assertIn('MVV en validación',w._report_payload()['reference_note'])
                from app.charts import CurveWidget
                curves=[];set_curve=CurveWidget.set_curve
                def record_curve(chart,curve):
                    curves.append(curve);set_curve(chart,curve)
                with patch.object(CurveWidget,'set_curve',record_curve):
                    self.assertTrue(any(c['kind']=='mvv' for c in w._report_payload()['respiratory_charts']))
                self.assertIn(expected,curves)
                package=Path(folder)/'mvv.espiro';export_studies(package,[sid])
                record=read_package(package)[0].respiratory[0]
                self.assertEqual(json.loads(record['result_json']),json.loads(json.dumps(result.params)))
                self.assertEqual(db.list_maneuvers_for_session(sid),[])
            finally:w._device_requested=False;w.close()

    def test_partial_curve_cannot_be_included_and_roundtrips_without_mvv(self):
        from app import db
        from app.main_window import MainWindow
        from app.study_transfer import export_studies,read_package
        from PySide6.QtCore import QThread,Qt
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None),patch('app.respiratory_page.QMessageBox.information') as message:
            result=acquire(folder,stop_at=100,operations=cancelled_operations())
            db.init_db();pid=db.create_patient('MVV','Incompleta',birth_date='2000-01-01',sex='M')
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.);w=MainWindow()
            try:
                w.load_study(sid);w._device_requested=True;w._device_study_id=sid;w._capture_page=w.mvv_page
                w.study_capture_finished(result.samples,result.params)
                self.assertIn('incompleta',w.mvv_page.table.item(0,10).text())
                self.assertNotIn('validación',w.mvv_page.table.item(0,10).text())
                w.mvv_page.table.item(0,2).setCheckState(Qt.Checked)
                message.assert_called_once()
                self.assertFalse(db.list_respiratory_measurements(sid,'mvv')[0]['included'])
                package=Path(folder)/'partial.espiro';export_studies(package,[sid])
                record=read_package(package)[0].respiratory[0]
                self.assertIsNone(json.loads(record['result_json'])['mvv'])
                self.assertEqual(len(json.loads(record['result_json'])['acq_curve']),101)
            finally:w._device_requested=False;w.close()
