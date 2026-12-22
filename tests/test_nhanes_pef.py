"""NHANES III table examples, declared ethnicity and desktop/PDF consistency."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication
from app import db
from app.nhanes_pef import reference
from app.reference_policy import NHANES,NONE,RECOMMENDED,LEGACY,SETTING,snapshot
from app.reference_values import gli2012_for_maneuver,gli2012_predicted
from test_study_transfer import fixture
from test_report_sections import report_window


class NhanesPefTests(unittest.TestCase):
    def test_published_table_examples_for_all_sexes_groups_and_age_segments(self):
        examples=[
            ('M','caucasian',12.,150.,5.42885),
            ('M','african_american',12.,150.,5.140693),
            ('M','mexican_american',12.,150.,5.586303),
            ('F','caucasian',12.,150.,5.423531),
            ('F','african_american',12.,150.,5.16805),
            ('F','mexican_american',12.,150.,5.540383),
            ('M','caucasian',40.,180.,10.367188),
            ('M','african_american',40.,180.,9.448792),
            ('M','mexican_american',40.,180.,10.605732),
            ('F','caucasian',40.,165.,7.11881175),
            ('F','african_american',40.,165.,6.7635485),
            ('F','mexican_american',40.,165.,7.11766675),
        ]
        for sex,group,age,height,expected in examples:
            with self.subTest(sex=sex,group=group,age=age):
                result=reference(sex,age,height,group,expected)
                self.assertAlmostEqual(result['predicted'],expected,places=8)
                self.assertAlmostEqual(result['percent'],100.)
                self.assertAlmostEqual(result['zscore'],0.)
                self.assertEqual(result['equation'],NHANES)
        self.assertAlmostEqual(reference('M',40.,180.,'caucasian')['lln'],7.99324)
        self.assertAlmostEqual(reference('F',40.,165.,'caucasian')['lln'],5.355993)

    def test_boundaries_fractional_age_and_no_fallback_population(self):
        for sex,cutoff in (('M',20.),('F',18.)):
            for group in ('caucasian','african_american','mexican_american'):
                for age in (8.,cutoff-.001,cutoff,40.5,80.):
                    self.assertIsNotNone(reference(sex,age,165.,group))
        for sex,age,height,group in (('M',7.99,165.,'caucasian'),('F',80.01,165.,'caucasian'),
                ('M',float('nan'),165.,'caucasian'),('M',40.,0.,'caucasian'),
                ('M',40.,float('inf'),'caucasian'),('',40.,165.,'caucasian'),
                ('M',40.,165.,''),('M',40.,165.,None),('M',40.,165.,'northeast_asian')):
            self.assertIsNone(reference(sex,age,height,group))

    def test_native_policy_requires_declared_ethnicity_and_keeps_imports_original(self):
        study=fixture();study.session['source_json']=json.dumps({'reference_policy':snapshot(RECOMMENDED,'caucasian')})
        before=deepcopy(study)
        self.assertIn('pef',gli2012_predicted(study.patient,study.session))
        for group in ('',None,'northeast_asian','southeast_asian'):
            patient={**study.patient,'ethnicity':group}
            result=gli2012_for_maneuver(patient,study.session,study.maneuvers[0])
            self.assertIsNone(result['pef'])
            self.assertIsNotNone(result['fvc'])
        for group in ('','northeast_asian'):
            session={**study.session,'source_json':json.dumps({'reference_policy':snapshot(RECOMMENDED,group)})}
            self.assertIsNone(gli2012_for_maneuver(study.patient,session,study.maneuvers[0])['pef'])
        patient={**study.patient,'ethnicity':'mexican_american'}
        session={**study.session,'source_json':json.dumps({'reference_policy':snapshot(RECOMMENDED,'mexican_american')})}
        result=gli2012_for_maneuver(patient,session,study.maneuvers[0])
        self.assertIsNotNone(result['pef']);self.assertIsNotNone(result['fvc'])
        self.assertIsNone(result['fef2575'])  # No Mexican-American GLI-2012 mapping is invented.
        imported={**study.session,'source_json':json.dumps({'origin':'breeze','predicted':{'pef':6.5}})}
        self.assertEqual(gli2012_for_maneuver({**study.patient,'ethnicity':''},imported,{'pef':4.})['pef']['predicted'],6.5)
        self.assertEqual(study,before)


class NhanesPefUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.qt=QApplication.instance() or QApplication([])

    def test_new_model_reaches_table_summary_and_pdf_and_missing_ethnicity_clears_it(self):
        with TemporaryDirectory() as folder,report_window(folder,svc=False,mvv=False) as (w,sid):
            before=[dict(r) for r in db.list_maneuvers_for_session(sid)]
            self.assertGreater(w.predicted_values['pef'],0.)
            self.assertEqual(w.maneuver_table.item(0,15).text(),f"{w.predicted_values['pef']:.2f}")
            self.assertNotEqual(w.summary_table.item(4,3).text(),'-')
            self.assertNotIn('.',w.summary_table.item(4,3).text())
            self.assertNotEqual(w.summary_table.item(4,4).text(),'-')
            payload=w._report_payload()
            self.assertIn('PEF: NHANES III 1999',payload['report_footer']['references'])
            self.assertEqual(payload['summary_rows'][4][1],w.summary_table.item(4,1).text())
            with db.connect() as conn:conn.execute("UPDATE patients SET ethnicity='' WHERE id=?",(w.current_patient_id,))
            w.refresh_study_summary()
            self.assertEqual(w.maneuver_table.item(0,15).text(),'-')
            for col in (1,3,4):self.assertEqual(w.summary_table.item(4,col).text(),'-')
            self.assertEqual(w._report_payload()['summary_rows'][4][1],'-')
            self.assertEqual(before,[dict(r) for r in db.list_maneuvers_for_session(sid)])
            w.show_new_patient()
            self.assertEqual(w.ethnicity_input.currentData(),'')

    def test_default_ethnicity_only_prefills_new_patients(self):
        from app.main_window import MainWindow
        with TemporaryDirectory() as folder, patch.object(db, 'DB_PATH', Path(folder)/'test.db'), patch.object(QThread, 'start'):
            db.init_db()
            existing = db.create_patient('Anterior', 'Paciente', dni='0001')
            db.set_setting('default_patient_ethnicity', 'unknown')
            w = MainWindow()
            try:
                self.assertEqual(w.default_ethnicity_combo.currentData(), '')
                w.default_ethnicity_combo.setCurrentIndex(w.default_ethnicity_combo.findData('caucasian'))
                w.show_new_patient()
                self.assertEqual(w.ethnicity_input.currentData(), 'caucasian')
                self.assertFalse(w.ethnicity_hint.isHidden())
                w.ethnicity_input.setCurrentIndex(w.ethnicity_input.findData('african_american'))
                w.ethnicity_input.activated.emit(w.ethnicity_input.currentIndex())
                self.assertTrue(w.ethnicity_hint.isHidden())
                w.last_name_input.setText('Prueba')
                w.first_name_input.setText('Paciente')
                w.dni_input.setText('0002')
                w.birth_date_input.setText('01/01/1990')
                w.save_patient()
                self.assertEqual(db.get_patient_by_dni('0002')['ethnicity'], 'african_american')
            finally:
                w.close()
            w = MainWindow()
            try:
                w.show_new_patient()
                self.assertEqual(w.ethnicity_input.currentData(), 'caucasian')
                w.show_patients()
                w.patient_search_input.setText('Anterior')
                w.patient_table.selectRow(0)
                w.edit_selected_patient()
                self.assertEqual(w.editing_patient_id, existing)
                self.assertEqual(w.ethnicity_input.currentData(), '')
                self.assertTrue(w.ethnicity_hint.isHidden())
                w.default_ethnicity_combo.setCurrentIndex(0)
                w.show_new_patient()
                self.assertEqual(w.ethnicity_input.currentData(), '')
                self.assertEqual(db.get_setting('default_patient_ethnicity'), '')
            finally:
                w.close()

    def test_upgrade_enables_pef_once_and_respects_later_none_selection(self):
        from app.main_window import MainWindow
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'), \
                patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db();db.set_setting(SETTING,json.dumps(LEGACY))
            w=MainWindow()
            try:
                self.assertEqual(w.reference_combos['pef'].currentData(),NHANES)
                saved=json.loads(db.get_setting(SETTING))
                self.assertEqual(saved,{**LEGACY,'pef':NHANES})
                w.reference_combos['pef'].setCurrentIndex(w.reference_combos['pef'].findData(NONE))
            finally:w.close()
            w=MainWindow()
            try:self.assertEqual(w.reference_combos['pef'].currentData(),NONE)
            finally:w.close()
