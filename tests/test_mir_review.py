"""MIR operator adjudication, independent grading and persistence, without metric suppression."""
from copy import deepcopy
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from app import db
from app.devices.mir_review import apply_review, validate_review, grade_session
from app.devices.mir_quality import annotate
from app.fvc_quality import metric_eligible, assessment
from app.session_quality import session_feedback
from app.fvc_display import validation_notices
from app.study_transfer import export_studies, read_package, validate, TransferError
from test_mir_quality import params_for, FIXTURE

STAMP='2026-12-01T12:00:00'


def record(fvc=3., fev1=2., fvc_choice='acceptable', fev1_choice='acceptable', phase='pre'):
    params=params_for(FIXTURE['trials'][0])
    params.update(fvc=fvc,fev1=fev1)
    params=apply_review(params,{'fvc':fvc_choice,'fev1':fev1_choice},STAMP)
    return dict(fvc=fvc,fev1=fev1,phase=phase,review_status='accepted',processing_json=json.dumps(params))


class MirReviewTests(unittest.TestCase):
    def test_table10_boundaries_and_top_two_acceptable(self):
        for delta, grade in [(.15,'A'),(.15001,'C'),(.20,'C'),(.20001,'D'),(.25,'D'),(.25001,'E')]:
            with self.subTest(delta=delta):
                rows=[record(3.),record(3.-delta),record(1.)]
                self.assertEqual(grade_session(rows,'pre',26)['fvc']['grade'],grade)
        self.assertEqual(grade_session([record(),record(2.9)],'pre',26)['fvc']['grade'],'B')
        self.assertEqual(grade_session([record()],'pre',26)['fvc']['grade'],'E')
        rows=[record(fvc_choice='usable',fev1_choice='unusable')]
        grades=grade_session(rows,'pre',26)
        self.assertEqual(grades['fvc']['grade'],'U')
        self.assertEqual(grades['fev1']['grade'],'F')

    def test_child_absolute_limits_and_ten_percent_for_every_grade(self):
        for delta,grade in [(.1,'A'),(.1001,'C'),(.15,'C'),(.1501,'D'),(.2,'D'),(.2001,'E')]:
            rows=[record(.8),record(.8-delta),record(.3)]
            self.assertEqual(grade_session(rows,'pre',6)['fvc']['grade'],grade)
        rows=[record(2.),record(1.8),record(1.)]
        self.assertEqual(grade_session(rows,'pre',6)['fvc']['grade'],'A')
        self.assertEqual(grade_session(rows,'pre',6.01)['fvc']['grade'],'C')
        self.assertEqual(grade_session(rows,'pre',6)['fvc']['limits'],[.2,.2,.2])

    def test_independent_parameters_phases_pending_exclusions_and_missing_age(self):
        rows=[record(),record(2.9,1.9),record(2.8,1.8,fev1_choice='usable'),record(4.,3.,phase='post')]
        grades=grade_session(rows,'pre',26)
        self.assertEqual(grades['fvc']['grade'],'A')
        self.assertEqual(grades['fev1']['grade'],'B')
        rows.append(record(fvc_choice='pending'))
        self.assertIsNone(grade_session(rows,'pre',26)['fvc']['grade'])
        self.assertIsNotNone(grade_session(rows,'pre',26)['fev1']['grade'])
        rows[-1]['review_status']='excluded'
        self.assertEqual(grade_session(rows,'pre',26)['fvc']['grade'],'A')
        self.assertEqual(grade_session(rows,'post',26)['fvc']['grade'],'E')
        self.assertIsNone(grade_session(rows,'pre',None)['fvc']['grade'])
        self.assertIsNone(grade_session([],'pre',26)['fvc']['grade'])
        invalid=deepcopy(rows[0]);invalid['fvc']=10.
        self.assertIsNone(grade_session([invalid],'pre',26)['fvc']['grade'])

    def test_reviews_bind_sources_audit_transitions_and_never_suppress_values(self):
        source=annotate(params_for(FIXTURE['trials'][0]),26)
        before=deepcopy(source)
        choices={'fvc':'unusable','fev1':'acceptable'}
        reviewed=apply_review(source,choices,STAMP)
        self.assertEqual(source,before)
        for key in ('fvc','fev1','mir','vol_curve','acq_curve'):
            self.assertEqual(reviewed.get(key),source.get(key))
        self.assertEqual(assessment(reviewed)['fvc']['state'],'unusable')
        self.assertEqual(assessment(reviewed)['fev1']['state'],'clear')
        row=dict(review_status='accepted',processing_json=json.dumps(reviewed))
        self.assertTrue(metric_eligible(row,'fvc'))
        self.assertTrue(metric_eligible(row,'fev1'))
        revised=apply_review(reviewed,dict(fvc='acceptable',fev1='usable'),'2026-12-01T12:01:00')
        self.assertEqual(len(revised['mir_quality_reviews']),2)
        self.assertEqual(revised['mir_quality_reviews'][1]['before'],choices)
        self.assertEqual(annotate(reviewed,26)['mir_quality']['quality_code'],before['mir_quality']['quality_code'])
        for mutation in ('scalar','source','history','version','missing'):
            bad=deepcopy(reviewed)
            if mutation=='scalar':bad['fvc']+=.01
            if mutation=='source':bad['mir']['a3']['raw_hex']='0000'
            if mutation=='history':bad['mir_quality_reviews'][0]['before']['fvc']='acceptable'
            if mutation=='version':bad['mir_quality_review']['version']=True
            if mutation=='missing':bad.pop('mir_quality_reviews')
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):validate_review(bad)

    def test_feedback_and_report_keep_clinical_limit_and_pending_unknown(self):
        rows=[record(),record(2.95),record(2.9)]
        result=session_feedback(rows,'pre',26)
        self.assertIn('valores repetibles',result['text'])
        self.assertNotIn('grado',result['text'])
        self.assertFalse(result['ready'])
        notices=validation_notices(rows,dict(birth_date='2000-01-01'),dict(created_at=STAMP))
        self.assertFalse(any('grado' in n or 'tabla 10' in n for n in notices))
        raw=params_for(FIXTURE['trials'][0])
        old=dict(rows[0],processing_json=json.dumps(raw))
        self.assertIsNone(grade_session([old],'pre',26)['fvc']['grade'])


class MirReviewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_legacy_review_reopens_without_dialog_and_checkbox_controls_inclusion(self):
        from app.main_window import MainWindow
        from PySide6.QtCore import QThread, Qt
        from PySide6.QtWidgets import QPushButton
        with TemporaryDirectory() as tmp, patch.object(db,'DB_PATH',Path(tmp)/'test.db'), patch.object(QThread,'start'), patch('usb.core.find',return_value=None):
            db.init_db()
            pid=db.create_patient('Revisión','MIR',birth_date='2000-01-01',no_btps=True)
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.)
            params=annotate(params_for(FIXTURE['trials'][0]),26)
            key=db.save_maneuver(sid,params,[[0,0,0]])
            original=dict(db.list_maneuvers_for_session(sid)[0])
            window=MainWindow()
            try:
                window.load_study(sid)
                window.maneuver_table.selectRow(window._row_for_maneuver(key))
                self.assertFalse(any(b.text() in ('Calidad FVC/FEV1', 'Revisar calidad')
                                     for b in window.findChildren(QPushButton)))
                self.assertFalse(hasattr(window, 'review_selected_quality'))
                original=dict(db.list_maneuvers_for_session(sid)[0])
                # Simulate a legacy saved review, without presenting any dialog.
                db.review_mir_maneuver_quality(key,params,dict(fvc='unusable',fev1='acceptable'))
                saved=dict(db.list_maneuvers_for_session(sid)[0])
                reviewed=json.loads(saved['processing_json'])
                self.assertEqual(reviewed['mir_quality_review']['parameters'],dict(fvc='unusable',fev1='acceptable'))
                for column in original:
                    if column!='processing_json':self.assertEqual(saved[column],original[column],column)
                self.assertEqual(window._summary_best_values([saved])['fvc'],original['fvc'])
                self.assertEqual(window.maneuver_table.item(window._row_for_maneuver(key),2).checkState(),Qt.Checked)
                window.load_study(sid)
                quality = window.maneuver_table.item(window._row_for_maneuver(key), 17).text()
                self.assertIn('Avisos MIR', quality)
                self.assertNotIn('Volumen extrapolado', quality)
                with self.assertRaisesRegex(ValueError,'cambió'):
                    db.review_mir_maneuver_quality(key,params,dict(fvc='acceptable',fev1='acceptable'))
                from app.interpretation import generate_report
                patient=dict(db.get_patient(pid));patient['no_btps']=False
                report=generate_report(patient,db.get_session(sid),[saved])
                self.assertNotIn('FVC: F',report)
                self.assertNotIn('FEV1: E',report)
                self.assertNotIn('liberación clínica pendiente',report)
                self.assertIn('revisar curvas y condiciones de adquisición',report)
                window.maneuver_table.selectRow(window._row_for_maneuver(key))
                include=window.maneuver_table.item(window._row_for_maneuver(key),2)
                include.setCheckState(Qt.Unchecked)
                excluded=dict(db.list_maneuvers_for_session(sid)[0])
                self.assertIsNone(window._summary_best_values([excluded])['fvc'])
                include.setCheckState(Qt.Checked)
                included=dict(db.list_maneuvers_for_session(sid)[0])
                self.assertEqual(window._summary_best_values([included])['fvc'],original['fvc'])
                package=Path(tmp)/'review.espiro'
                export_studies(package,[sid])
                study=read_package(package)[0]
                self.assertEqual(json.loads(study.maneuvers[0]['processing_json']),reviewed)
                bad=deepcopy(study)
                altered=json.loads(bad.maneuvers[0]['processing_json']);altered['fev1']+=.1
                bad.maneuvers[0]['processing_json']=json.dumps(altered)
                with self.assertRaises(TransferError):validate(bad)
            finally:
                window._device_requested=False
                window.close()
