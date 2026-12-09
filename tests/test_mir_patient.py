"""Patient-validation integration, combining recorded read-only audit and FVC.

The two recordings are deliberately composed for engineering tests. This is
not evidence that the conditions read on 29/11 belong to the FVC of 30/11.
"""
from copy import deepcopy
from contextlib import contextmanager
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import QApplication
from app import db
from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.devices.mir_protocol import MirProtocolError
from app.devices.mir_quality import annotate
from app.fvc_display import display_curves, validation_notices
from app.interpretation import generate_report
from app.session_quality import session_feedback
from app.study_transfer import export_studies, read_package
from test_mir_driver import Clock
from test_mir_validation_20261130 import RecordedUSB, FIXTURE

AUDIT = json.loads((Path(__file__).parent/'fixtures/mir_conditions_20261129.json').read_text())


def operations():
    audit = [dict(kind=e['event'], **{key:e[key] for key in ('request','raw_hex') if key in e})
             for e in AUDIT['usb_events'] if e['event'] in ('command','query','bulk')]
    return audit + deepcopy(FIXTURE['operations'][2:])


def acquire(driver, usb):
    config = CaptureConfig(driver.environment_for_patient(False))
    driver.start_capture(config)
    samples = []
    while usb.operations[usb.cursor]['kind'] == 'query':
        for sample in driver.read_samples():
            samples.append(driver.capture_sample(sample, samples[0] if samples else sample, config))
    return driver.finalize_capture(samples, config)


class MirPatientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    @contextmanager
    def driver(self, folder, ops=None):
        usb = RecordedUSB(operations() if ops is None else ops)
        clock = Clock()
        driver = MiniSpirDriver(transport=usb, clock=clock, sleep=clock.sleep,
                               record_path=Path(folder)/'patient.jsonl')
        try:
            driver.open(); driver.prepare(lambda _: None)
            yield driver, usb
        finally:driver.close()

    def test_single_physical_patient_session_reads_conditions_then_downloads_complete_loop(self):
        self.check_physical_patient_session('mir_patient_20261201.json', [74,71,35], [3.4,3.72])

    def test_december_2_physical_capture_downloads_exact_a3_with_final_inspiration(self):
        self.check_physical_patient_session('mir_patient_20261202.json', [74,75,37], [3.61,3.69])

    def check_physical_patient_session(self, filename, counts, endpoint):
        fixture = json.loads((Path(__file__).parent/'fixtures'/filename).read_text())
        with TemporaryDirectory() as folder,self.driver(folder,fixture['operations']) as (driver,usb):
            result = acquire(driver, usb)
            self.assertEqual(usb.cursor, len(usb.operations))
            params, expected = result.params, fixture['expected']
            for key, value in expected['metrics'].items():
                self.assertEqual(params[key], value)
            for block in ('a2', 'a3'):
                self.assertEqual(params['mir'][block]['raw_hex'], expected[block+'_hex'])
            conditions = params['mir']['measurement_conditions']
            self.assertEqual(conditions['coefficients_wire_hex'], expected['coefficients_wire_hex'])
            self.assertEqual(conditions['reported_in87_factor'], expected['reported_in87_factor'])
            self.assertEqual(conditions, params['environment']['measurement_conditions'])
            self.assertEqual(conditions['scope'], 'before-this-fvc')
            self.assertEqual(params['device']['validation'], 'patient-validation')
            self.assertFalse(params['device']['clinical_release'])
            self.assertEqual([params['mir']['a3'][key] for key in ('n_fv','n_insp','n_vt')], counts)
            announced = next(op for op in usb.operations if op.get('request') == 0xa3)
            self.assertEqual(int(announced['raw_hex'],16), 2*sum(counts))
            self.assertEqual(len(bytes.fromhex(params['mir']['a3']['raw_hex'])), 2*sum(counts))
            fv, vt = display_curves(params)
            self.assertTrue(any(point[2] < 0 for point in fv))
            self.assertEqual(vt[-1][:2], endpoint)
            requests = [op['request'] for op in usb.operations if op['kind'] == 'command']
            self.assertNotIn(0x85, requests)
            # Verify the physical result survives persistence and transfer,
            # including conditions and the complete inspiratory raw segment.
            with patch.object(db, 'DB_PATH', Path(folder)/'physical.db'):
                db.init_db()
                pid = db.create_patient('Validación', 'MIR')
                sid = db.create_session(pid)
                db.save_maneuver(sid, params, result.samples)
                saved = dict(db.list_maneuvers_for_session(sid)[0])
                self.assertEqual(display_curves(json.loads(saved['processing_json'])), (fv,vt))
                package = Path(folder)/'physical.espiro'
                export_studies(package, [sid])
                imported = read_package(package)[0].maneuvers[0]
                self.assertEqual(json.loads(imported['processing_json']), json.loads(json.dumps(params)))

    def test_patient_audit_results_reopen_export_report_and_manual_selection(self):
        from app.main_window import MainWindow
        with TemporaryDirectory() as folder, patch.object(db,'DB_PATH',Path(folder)/'patient.db'), patch.object(QThread,'start'), \
                self.driver(folder) as (driver,usb):
            result = acquire(driver, usb)
            self.assertEqual(usb.cursor,len(usb.operations))
            self.assertNotIn(0x85,[o.get('request') for o in usb.operations if o['kind']=='command'])
            params = result.params
            self.assertEqual(params['fvc'],3.10)
            self.assertEqual(params['fev1'],2.22)
            self.assertEqual(params['pef'],2.51)
            self.assertEqual(params['duracion'],2.85)
            self.assertFalse(params['device']['clinical_release'])
            self.assertEqual(params['environment']['mode'],'patient')
            conditions = params['mir']['measurement_conditions']
            self.assertEqual(conditions['coefficients_wire_hex'],'feedfe00')
            self.assertEqual(conditions['reported_in87_factor'],1.078)
            self.assertEqual(conditions['scope'],'before-this-fvc')
            self.assertEqual(conditions,params['environment']['measurement_conditions'])
            self.assertEqual(display_curves(params)[1][-1][:2],[2.85,3.10])
            self.assertEqual(params['mir']['supported_scope']['inspiratory_curve'],'not-present')
            window = MainWindow()
            try:
                window.driver_combo.setCurrentIndex(window.driver_combo.findData('mir-minispir-ii'))
                pid=db.create_patient('Validación','MIR',birth_date='2000-01-01',sex='M')
                window.current_patient_id=pid
                window.study_weight_input.setText('75')
                window.study_height_input.setText('170')
                window.start_study()
                sid=window.current_session_id
                self.assertIsNotNone(sid)
                self.assertFalse(db.get_patient(pid)['no_btps'])
                self.assertEqual(window.measurement_environment()['status'],'patient-validation')
                window.measurement_finished(result.samples,params)
                saved=dict(db.list_maneuvers_for_session(sid)[0])
                key=saved['id']
                original=saved['processing_json']
                window.load_study(sid)
                self.assertEqual(db.list_maneuvers_for_session(sid)[0]['processing_json'],original)
                self.assertEqual(window._summary_best_values([saved])['fvc'],3.10)
                notices=validation_notices([saved],db.get_patient(pid),db.get_session(sid))
                self.assertTrue(any('sin reaplicación' in n for n in notices))
                self.assertTrue(any('C07416' in n and 'esp -3 %' in n for n in notices))
                export=Path(folder)/'patient.espiro'
                export_studies(export,[sid])
                imported=read_package(export)[0].maneuvers[0]
                self.assertEqual(json.loads(imported['processing_json']),json.loads(original))
                self.assertEqual(json.loads(imported['samples_json']),result.samples)
                report=generate_report(db.get_patient(pid),db.get_session(sid),[saved])
                self.assertIn('FVC 3.10 L; FEV1 2.22 L',report)
                self.assertNotIn('liberación clínica pendiente',report)
                self.assertIn('revisar curvas y condiciones de adquisición',report)
                self.assertNotIn('corrección ambiental de la adquisición no documentada',report)
                window.maneuver_table.item(window._row_for_maneuver(key),2).setCheckState(Qt.Unchecked)
                self.assertIsNone(window._summary_best_values(db.list_maneuvers_for_session(sid))['fvc'])
                self.assertEqual(db.list_maneuvers_for_session(sid)[0]['processing_json'],original)
            finally:
                window.close()

    def test_repeated_capture_reads_fresh_conditions_without_changing_first_result(self):
        second=operations()
        for op in second:
            if op.get('raw_hex')=='fefeed':op['raw_hex']='fefea4'
        with TemporaryDirectory() as folder,self.driver(folder,operations()+second) as (driver,usb):
            first=acquire(driver,usb)
            snapshot=deepcopy(first.params)
            latest=acquire(driver,usb)
            self.assertEqual(first.params,snapshot)
            self.assertEqual(first.params['mir']['measurement_conditions']['expiration_pct'],-2.75)
            self.assertEqual(latest.params['mir']['measurement_conditions']['expiration_pct'],-3.48)
            self.assertEqual(usb.cursor,len(usb.operations))

    def test_bad_audit_or_device_change_prevents_start_without_writes(self):
        for failure in ('factor','identity'):
            with self.subTest(failure=failure),TemporaryDirectory() as folder:
                ops=operations()
                if failure=='factor':
                    next(o for o in ops if o.get('request')==0x87)['raw_hex']='870000'
                else:
                    identities=[o for o in ops if o['kind']=='bulk']
                    identities[1]['raw_hex']=identities[1]['raw_hex'].replace('433037343136','433037343137')
                with self.driver(folder,ops) as (driver,usb):
                    with self.assertRaises(MirProtocolError):acquire(driver,usb)
                    self.assertFalse(driver.active)
                    self.assertIsNone(driver.measurement_conditions)
                    self.assertNotIn(8,[o.get('request') for o in ops[:usb.cursor]])

    def test_mir_session_counts_values_but_does_not_invent_acceptability_or_grade(self):
        params=deepcopy(FIXTURE['trial'])
        from app.devices.mir_protocol import decode_results
        params=decode_results(bytes.fromhex(params['a2']['raw_hex']),bytes.fromhex(params['a3']['raw_hex']))
        params['device']={'driver_id':'mir-minispir-ii'}
        params=annotate(params,26)
        for key in ('fvc','fev1'):
            self.assertEqual(params['mir_quality']['parameters'][key]['acceptability'],'unknown')
        rows=[dict(phase='pre',review_status='accepted',fvc=3.10,fev1=2.22,
                   processing_json=json.dumps(params)) for _ in range(3)]
        feedback=session_feedback(rows,'pre',26)
        self.assertEqual(feedback['metrics']['fvc']['count'],3)
        self.assertTrue(feedback['metrics']['fev1']['repeatable'])
        self.assertIn('valores repetibles',feedback['text'])
        self.assertNotIn('calidad clínica pendiente',feedback['text'])
        self.assertFalse(feedback['ready'])
        self.assertIsNone(params['mir_quality']['clinical_grade'])

    def test_patient_curves_do_not_fall_back_to_host_timing_when_projection_fails(self):
        from app.devices.mir_protocol import decode_results
        trial=FIXTURE['trial']
        params=decode_results(bytes.fromhex(trial['a2']['raw_hex']),bytes.fromhex(trial['a3']['raw_hex']))
        params['device']={'driver_id':'mir-minispir-ii','validation':'patient-validation'}
        params['mir']['a2']['raw_hex']='00'
        original=deepcopy(params)
        self.assertEqual(display_curves(params),([],[]))
        self.assertEqual(params,original)


if __name__=='__main__':unittest.main()
