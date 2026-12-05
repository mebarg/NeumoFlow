"""Replay the native SVC capture; test persistence and FVC/SVC isolation."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.devices.mir_protocol import MirProtocolError
from app.devices.mir_svc import decode_interval, decode_result
from test_mir_driver import Clock
from test_mir_validation_20261130 import RecordedUSB

FIXTURE = json.loads((Path(__file__).parent/'fixtures/mir_svc_20261202.json').read_text())
PROFILE = json.loads((Path(__file__).parent/'fixtures/mir_vc_profile_20261202.json').read_text())
IVC = json.loads((Path(__file__).parent/'fixtures/mir_ivc_20261202.json').read_text())


def acquire(folder, patient=False, fixture=FIXTURE, status=None, direction=None):
    Path(folder).mkdir(parents=True,exist_ok=True)
    operations = deepcopy(fixture['operations'])
    if patient:
        # Integration-only composition: recorded read-only conditions from a
        # different session, not claimed to be this SVC's physical conditions.
        from test_mir_patient import AUDIT
        audit = [dict(kind=e['event'], **{k:e[k] for k in ('request','raw_hex') if k in e})
                 for e in AUDIT['usb_events'] if e['event'] in ('command','query','bulk')]
        operations = audit + operations[2:]
    usb, clock = RecordedUSB(operations), Clock()
    driver = MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'svc.jsonl')
    samples = []
    try:
        driver.open();driver.prepare(status or (lambda _:None))
        selected_direction = direction or ('ivc' if float(fixture['stored_parameters'].get('24') or 0)>0 else 'evc')
        config = CaptureConfig(driver.environment_for_patient(not patient),mode='svc',direction=selected_direction)
        driver.start_capture(config)
        while usb.operations[usb.cursor]['kind'] == 'query':
            for sample in driver.read_samples():
                samples.append(driver.capture_sample(sample,samples[0] if samples else sample,config))
        preview = driver.preview(samples,config)
        result = driver.finalize_capture(samples,config)
        if usb.cursor != len(usb.operations):raise AssertionError('SVC USB no consumido')
        return result, preview
    finally:
        driver.close()


class MirSvcTests(unittest.TestCase):
    def test_single_svc_uses_the_same_usb_exchange_and_native_scalars_for_either_direction(self):
        for fixture in (FIXTURE,PROFILE,IVC):
            with self.subTest(fixture=fixture.get('schema_version')),TemporaryDirectory() as folder,patch(
                    'app.respiratory_measurements.analyze_curve',side_effect=AssertionError('No CPFS clinical analysis')):
                result,preview=acquire(folder,fixture=fixture,direction='auto')
                self.assertIsNone(result.params['requested_direction'])
                self.assertEqual(result.params['direction'],'ivc' if fixture is IVC else 'evc')
                self.assertEqual(result.params['acq_curve'],preview)
                for key,pid in (('svc','26'),('ic','25'),('erv','27'),('evc','23'),('ivc','24')):
                    expected=float(fixture['stored_parameters'].get(pid) or 0)
                    self.assertEqual(result.params[key],expected if expected else None)
                self.assertFalse(any('se había solicitado' in w for w in result.params['warnings']))

    def test_native_svc_matches_independent_winspiro_stream_clock_and_scalar(self):
        with TemporaryDirectory() as folder, patch('app.respiratory_measurements.analyze_curve',side_effect=AssertionError('No CPFS analysis')):
            result, preview = acquire(folder)
        p = result.params
        self.assertEqual(p['svc'],float(FIXTURE['stored_parameters']['26']))
        self.assertEqual(p['evc'],float(FIXTURE['stored_parameters']['23']))
        self.assertEqual(p['svc'],3.85)
        self.assertEqual(p['mir']['svc_stream']['raw_hex'].upper(),FIXTURE['stored_curve']['CurvePoints'])
        self.assertEqual(p['mir']['svc_stream']['interval_s'],float(FIXTURE['stored_curve']['Step']))
        self.assertEqual(len(result.samples),123)
        self.assertEqual(p['acq_curve'],preview)
        self.assertEqual(len(preview),124)
        self.assertEqual(preview[0],(0.,0.,0.))
        self.assertAlmostEqual(preview[1][0],.108)
        self.assertAlmostEqual(preview[-1][0],123*.108)
        self.assertAlmostEqual(max(v for _,v,_ in preview)-min(v for _,v,_ in preview),3.85)
        self.assertEqual(p['device']['timing'],'device-40-interval-ms')
        self.assertAlmostEqual(p['device']['sample_rate_hz'],1/.108)
        self.assertNotIn('fvc',p)
        self.assertNotIn('a3',p['mir'])
        for key in ('ic','erv','vt'):self.assertIsNone(p[key])

    def test_measured_tidal_profile_matches_catalog_and_every_nonzero_parameter(self):
        messages=[]
        with TemporaryDirectory() as folder:
            result,preview=acquire(folder,fixture=PROFILE,status=messages.append)
        p=result.params
        mapping={'evc':23,'ic':25,'svc':26,'erv':27,'vt':28,'ve':29,
                 'respiratory_rate':30,'ti':31,'te':32,'vt_ti':33,'ti_ttot':34}
        catalog={int(r['ID_Parameter']):r['ParameterName'] for r in PROFILE['catalog']['parameters']}
        self.assertEqual((catalog[25],catalog[27],catalog[28]),('IC','ERV','TV'))
        for key,identifier in mapping.items():
            with self.subTest(parameter=key):
                self.assertAlmostEqual(p[key],float(PROFILE['stored_parameters'][str(identifier)]))
        self.assertEqual((p['svc'],p['ic'],p['erv'],p['vt']),(4.02,3.25,.77,.75))
        self.assertEqual(p['mir']['svc_stream']['raw_hex'].upper(),PROFILE['stored_curve']['CurvePoints'])
        self.assertEqual(len(result.samples),185)
        self.assertEqual(p['acq_curve'],preview)
        self.assertTrue(p['mir']['tidal_profile_measured'])
        self.assertTrue(p['mir']['live_profile_ready_event']['seen'])
        self.assertEqual(sum('perfil listo' in m for m in messages),1)
        self.assertIsNone(p['ivc'])

    def test_ivc_matches_every_database_parameter_and_preserves_native_curve(self):
        with TemporaryDirectory() as folder:
            result,preview=acquire(folder,fixture=IVC)
        p=result.params
        mapping={'ivc':24,'ic':25,'svc':26,'erv':27,'vt':28,'ve':29,
                 'respiratory_rate':30,'ti':31,'te':32,'vt_ti':33,'ti_ttot':34}
        for key,identifier in mapping.items():
            with self.subTest(parameter=key):
                self.assertAlmostEqual(p[key],float(IVC['stored_parameters'][str(identifier)]))
        self.assertEqual((p['svc'],p['ivc'],p['ic'],p['erv'],p['vt']),(4.05,4.05,3.26,.79,.74))
        self.assertEqual((p['direction'],p['requested_direction']),('ivc','ivc'))
        self.assertEqual(p['mir']['measured_directions'],['ivc'])
        self.assertIsNone(p['evc'])
        self.assertEqual(p['mir']['svc_stream']['raw_hex'].upper(),IVC['stored_curve']['CurvePoints'])
        self.assertEqual(len(result.samples),118)
        self.assertEqual(p['acq_curve'],preview)
        self.assertTrue(any(v<0 for _,v,_ in preview))
        self.assertTrue(any(v>0 for _,v,_ in preview))
        self.assertTrue(p['mir']['live_profile_ready_event']['seen'])

    def test_request_does_not_relabel_the_opposite_device_result(self):
        with TemporaryDirectory() as folder:
            p=acquire(folder,fixture=IVC,direction='evc')[0].params
        self.assertEqual((p['direction'],p['requested_direction']),('ivc','evc'))
        self.assertIsNone(p['evc'])
        self.assertEqual(p['ivc'],4.05)
        self.assertTrue(any('se había solicitado EVC' in warning for warning in p['warnings']))

    def test_profile_parameters_are_passed_through_independently(self):
        from app.devices.mir_svc import PROFILE_FIELDS
        a2=bytes.fromhex(PROFILE['operations'][-1]['raw_hex'])
        stream=bytes.fromhex(PROFILE['stored_curve']['CurvePoints'])
        original=decode_result(a2,stream)
        for key,index in PROFILE_FIELDS.items():
            changed=bytearray(a2);word=int.from_bytes(changed[2*index:2*index+2],'big')+1
            changed[2*index:2*index+2]=word.to_bytes(2,'big')
            output=decode_result(changed,stream)
            self.assertAlmostEqual(output[key],original[key]+.01)
            for other in {*PROFILE_FIELDS,'svc','evc'}-{key}:self.assertEqual(output[other],original[other])

    def test_patient_svc_reads_conditions_and_persists_them_separately(self):
        with TemporaryDirectory() as folder:
            result,_ = acquire(folder,patient=True)
        p=result.params
        self.assertEqual(p['device']['validation'],'patient-validation')
        self.assertFalse(p['device']['clinical_release'])
        conditions=p['mir']['measurement_conditions']
        self.assertEqual(conditions['scope'],'before-this-svc')
        self.assertEqual(conditions,p['environment']['measurement_conditions'])
        self.assertFalse(conditions['coefficients_written'])

    def test_unsupported_mode_and_bad_profiles_are_rejected(self):
        driver=MiniSpirDriver()
        with self.assertRaises(ValueError):
            driver.start_capture(CaptureConfig({},mode='mvv',target_seconds=15))
        a2=bytes.fromhex(FIXTURE['operations'][-1]['raw_hex'])
        stream=bytes.fromhex(FIXTURE['stored_curve']['CurvePoints'])
        for invalid in (b'',stream[:-1],b'\x40\0\0'+stream[3:],stream[:3]+b'\x10\0\1'+stream[6:]):
            with self.assertRaises(MirProtocolError):decode_result(a2,invalid)
        for offset in (6,84,90):
            changed=bytearray(a2);changed[offset:offset+2]=b'\0\0'
            with self.assertRaises(MirProtocolError):decode_result(changed,stream)

    def test_fvc_svc_fvc_switches_protocol_and_clock_without_reusing_results(self):
        from test_mir_validation_20261130 import FIXTURE as FVC
        ops = deepcopy(FVC['operations'] + FIXTURE['operations'] + IVC['operations'] + FVC['operations'])
        usb,clock=RecordedUSB(ops),Clock()
        with TemporaryDirectory() as folder:
            driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'switch.jsonl')
            try:
                driver.open();driver.prepare(lambda _:None)
                for mode,direction in (('fvc','evc'),('svc','evc'),('svc','ivc'),('fvc','evc')):
                    config=CaptureConfig(driver.environment_for_patient(True),mode=mode,direction=direction)
                    driver.start_capture(config);samples=[]
                    while usb.operations[usb.cursor]['kind']=='query':
                        for sample in driver.read_samples():
                            samples.append(driver.capture_sample(sample,samples[0] if samples else sample,config))
                    p=driver.finalize_capture(samples,config).params
                    if mode=='svc':
                        self.assertEqual(p['svc'],4.05 if direction=='ivc' else 3.85)
                        self.assertEqual(p['device']['timing'],'device-40-interval-ms')
                    else:
                        self.assertEqual(p['fvc'],3.10)
                        self.assertNotIn('svc',p)
                        self.assertEqual(p['device']['timing'],'host-monotonic-delivery')
                self.assertEqual(usb.cursor,len(usb.operations))
            finally:driver.close()

    def test_svc_worker_uses_native_results_and_shuts_down_cleanly(self):
        from app.workers import StudySessionWorker
        usb,clock=RecordedUSB(deepcopy(FIXTURE['operations'])),Clock()
        with TemporaryDirectory() as folder:
            driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'worker.jsonl')
            worker=StudySessionWorker(driver_factory=lambda:driver)
            query=usb.query
            def read(request,timeout_ms=100):
                data=query(request,timeout_ms)
                if request==1 and usb.operations[usb.cursor]['kind']=='command':worker.stop()
                return data
            usb.query=read
            results,errors=[],[]
            worker.ready.connect(lambda:worker.start_capture(driver.environment_for_patient(True),mode='svc'))
            worker.finished.connect(lambda samples,p:(results.append(p),worker.shutdown()))
            worker.failed.connect(errors.append)
            worker.run()
            self.assertEqual(errors,[])
            self.assertEqual(results[0]['svc'],3.85)
            self.assertTrue(usb.closed)


class MirSvcUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_single_svc_guidance_waits_for_four_stable_breaths_and_native_profile(self):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
        from app import db
        from app.main_window import MainWindow
        from test_respiratory_measurements import curve_for
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db();pid=db.create_patient('MIR','Preparación');sid=db.create_session(pid)
            w=MainWindow()
            try:
                w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-minispir-ii'))
                w.load_study(sid);page=w.svc_page
                def native(parts):return [(t,-v,0.) for t,v,_ in curve_for(parts)]
                quiet=[(1.,-.5),(1.,.5)]
                raw=native(quiet*4+[(.3,0.)]);original=deepcopy(raw)
                with patch.object(QApplication,'beep') as beep:
                    page.progress(raw)
                    self.assertIn('4/4',page.status.text())
                    self.assertNotIn('comenzá',page.status.text());beep.assert_not_called()
                    page.driver_status('MIR SVC · perfil listo')
                    self.assertIn('comenzá el esfuerzo lento',page.status.text());beep.assert_called_once()
                    page.progress(raw);beep.assert_called_once()
                    page.driver_status('Capturando');page.progress(native(quiet*3+[(.3,0.)]))
                    beep.reset_mock();page.driver_status('MIR SVC · perfil listo')
                    self.assertIn('3/4',page.status.text())
                    self.assertNotIn('comenzá',page.status.text());beep.assert_not_called()
                self.assertEqual(raw,original)
                self.assertTrue(page.option.isHidden());self.assertEqual(page.svc_direction(),'auto')
            finally:w._device_requested=False;w.close()

    def test_svc_is_available_and_saved_reopened_exported_and_reported(self):
        self.check_ui(FIXTURE)

    def test_profile_parameters_are_visible_in_table_summary_and_transfer(self):
        self.check_ui(PROFILE)

    def test_ivc_is_detected_without_a_selector_and_native_results_are_preserved(self):
        self.check_ui(IVC)

    def check_ui(self,fixture):
        from PySide6.QtCore import QThread,Qt
        from app import db
        from app.main_window import MainWindow
        from app.study_transfer import export_studies,read_package
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            result,_=acquire(folder,patient=True,fixture=fixture,direction="auto")
            db.init_db();pid=db.create_patient('Prueba','SVC',birth_date='2000-01-01',sex='M')
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.)
            window=MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                self.assertEqual(window.driver_combo.currentText(),'MIR MiniSpir II')
                self.assertNotIn('validación',window.svc_page.guide.text())
                self.assertIn('MIR',window.svc_page.guide.text())
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('cpfs-d'))
                self.assertTrue(window.svc_page.option.model().item(1).isEnabled())
                self.assertIn('cuatro respiraciones consecutivas estables',window.svc_page.guide.text())
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                window.load_study(sid);window.device_ready=True;window.svc_page.sync()
                self.assertTrue(window.svc_page.start.isEnabled())
                self.assertTrue(window.svc_page.option.model().item(1).isEnabled())
                self.assertTrue(window.svc_page.option.isHidden())
                self.assertEqual(window.svc_page.svc_direction(),'auto')
                self.assertIn('inspiración máxima y espiración lenta completa',window.svc_page.guide.text())
                window.mvv_page.sync()
                self.assertTrue(window.mvv_page.start.isEnabled())
                window._device_requested=True;window._device_study_id=sid;window._capture_page=window.svc_page
                window.study_capture_finished(result.samples,result.params)
                saved=db.list_respiratory_measurements(sid,'svc')[0]
                self.assertEqual(saved['result']['svc'],result.params['svc'])
                self.assertTrue(saved['included'])
                self.assertNotIn('validación',window.svc_page.table.item(0,19).text())
                native=deepcopy(result.params['acq_curve'])
                expected=[(t,-v,f) for t,v,f in native]
                self.assertEqual(window.svc_page.chart.curves[0],expected)
                window.svc_page.progress(native)
                self.assertEqual(window.svc_page.chart.curves[0],expected)
                self.assertEqual(result.params['acq_curve'],native)
                window.svc_page.table.selectRow(0);window.svc_page.sync()
                self.assertTrue(window.svc_page.adjust_reference.isEnabled())
                window.svc_page.table.item(0,2).setCheckState(Qt.Checked)
                window.load_study(sid)
                self.assertEqual(db.list_respiratory_measurements(sid,'svc')[0]['result'],json.loads(json.dumps(result.params)))
                self.assertIn('SVC '+('inspiratoria' if fixture is IVC else 'espiratoria')+' en validación',window._report_payload()['reference_note'])
                self.assertTrue(window._report_payload()['respiratory_charts'])
                if fixture is PROFILE:
                    self.assertEqual(window.svc_page.table.item(0,4).text(),'3.25')
                    self.assertEqual(window.svc_page.table.item(0,11).text(),'21.95')
                    self.assertEqual(window.svc_page.table.item(0,12).text(),'29.01')
                    labels=[window.summary_table.item(r,0).text() for r in range(window.summary_table.rowCount())]
                    self.assertIn('VE SVC (L/min)',labels)
                    self.assertIn('TI/Ttot SVC',labels)
                    window.svc_page.driver_status('Capturando')
                    window.svc_page.driver_status('MIR SVC · perfil listo · comenzá el esfuerzo lento')
                    window.svc_page.progress(result.params['acq_curve'])
                    self.assertIn('perfil listo',window.svc_page.status.text())
                package=Path(folder)/'svc.espiro';export_studies(package,[sid])
                imported=read_package(package)[0].respiratory[0]
                self.assertEqual(json.loads(imported['result_json']),json.loads(json.dumps(result.params)))
                self.assertEqual(db.list_maneuvers_for_session(sid),[])
                if fixture is IVC:
                    evc=acquire(Path(folder)/'evc',fixture=PROFILE)[0]
                    key=db.save_respiratory_measurement(sid,'svc','pre',evc.params,evc.samples)
                    db.include_respiratory_measurement(key,True)
                    window.load_study(sid);window.svc_page.load()
                    labels=[window.summary_table.item(r,0).text() for r in range(window.summary_table.rowCount())]
                    for label,value in (('EVC (L)','4.02'),('IVC (L)','4.05')):
                        self.assertEqual(window.summary_table.item(labels.index(label),2).text(),value)
                    self.assertIn('PRE EVC: 1 incluidas',window.svc_page.repeatability.text())
                    self.assertIn('PRE IVC: 1 incluidas',window.svc_page.repeatability.text())
                    self.assertFalse(window.svc_page.table.isColumnHidden(17))
                    self.assertFalse(window.svc_page.table.isColumnHidden(18))
            finally:
                window._device_requested=False;window.close()
