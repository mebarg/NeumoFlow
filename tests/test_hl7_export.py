import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog
from app import db
from app.hl7_export import build_message, export_study
from app.history import fvc_summary
from app.hl7_codes import LOINC, NAMES, loinc_code
from test_report_sections import report_window

try:
    from hl7apy.parser import parse_message
    from hl7apy.exceptions import ValidationError
except ImportError:
    parse_message = None


def parse(message):
    return [segment.split('|') for segment in message.rstrip('\r').split('\r')]


def local_code(observation):
    coding = observation[3].split('^')
    return coding[3] if coding[2]=='LN' else coding[0]


class Hl7ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_export_matches_unrounded_summary_all_tests_and_preserves_database(self):
        with TemporaryDirectory() as folder, report_window(folder) as (w, sid):
            session = dict(db.get_session(sid))
            before = [dict(m) for m in db.list_maneuvers_for_session(sid)]
            path = Path(folder)/'result.hl7'
            export_study(path, sid)
            raw = path.read_bytes()
            self.assertNotIn(b'\n', raw)
            self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))
            segments = parse(raw.decode('utf-8'))
            msh = segments[0]
            self.assertEqual(msh[8], 'ORU^R01^ORU_R01')
            self.assertEqual(msh[11], '2.5.1')
            self.assertEqual(msh[17], 'UNICODE UTF-8')
            obr = next(s for s in segments if s[0]=='OBR')
            self.assertEqual(obr[25], 'P')
            obs = [s for s in segments if s[0]=='OBX']
            lookup = {(local_code(s),s[4]):s for s in obs}
            self.assertEqual({s[4] for s in obs if s[2]=='NM' and s[4]!='PATIENT'},
                             {'FVC.PRE','SVC.PRE','SVC.POST','MVV.PRE','MVV.POST'})
            values = fvc_summary([m for m in before if m['phase']=='pre' and m['review_status']=='accepted'])
            self.assertEqual(float(lookup['FVC','FVC.PRE'][5]), values['fvc'])
            self.assertEqual(float(lookup['FEV1_FVC','FVC.PRE'][5]), values['fev1_fvc']*100)
            self.assertEqual(lookup['FEV1_FVC','FVC.PRE'][6], '%^%^UCUM')
            self.assertIn(('PEF.PRED','FVC.PRE'), lookup)
            self.assertIn(('SVC.PRED','SVC.PRE'), lookup)
            self.assertIn(('MVV.PRED','MVV.PRE'), lookup)
            self.assertTrue(all(s[11]=='P' for s in obs))
            self.assertEqual([int(s[1]) for s in obs], list(range(1,len(obs)+1)))
            self.assertEqual(session,dict(db.get_session(sid)))
            self.assertEqual(before,[dict(m) for m in db.list_maneuvers_for_session(sid)])
            # The report fixture contains only PRE FVC; add a synthetic POST
            # to verify phase separation without changing the database.
            post = [{**m,'phase':'post','fvc':m['fvc']+.5} for m in before]
            text = build_message(db.get_patient(w.current_patient_id),session,before+post,[])
            fvc = {s[4]:float(s[5]) for s in parse(text)
                   if s[0]=='OBX' and local_code(s)=='FVC'}
            self.assertAlmostEqual(fvc['FVC.POST']-fvc['FVC.PRE'],.5)

    def test_escaping_unicode_report_lines_identifiers_and_timestamps(self):
        with TemporaryDirectory() as folder, report_window(folder,svc=False,mvv=False) as (w,sid):
            patient = dict(db.get_patient(w.current_patient_id))
            patient.update(last_name='Muñoz|^~\\&\rOBX',first_name='José',birth_date=None,sex=None,dni=None)
            session = dict(db.get_session(sid))
            session.update(created_at='2026-12-10T12:34:56.123456-03:00', notes='A|B\n\nÑ^C~D\\E&F')
            args = (patient,session,db.list_maneuvers_for_session(sid),[])
            message = build_message(*args,now=datetime(2026,12,10,tzinfo=timezone.utc),message_id='test')
            segments = parse(message)
            self.assertIn(r'Muñoz\F\\S\\R\\E\\T\ OBX^José', message)
            self.assertEqual(next(s for s in segments if s[0]=='PID')[8], 'U')
            self.assertEqual(next(s for s in segments if s[0]=='OBR')[7], '20261210123456.1234-0300')
            report = [s for s in segments if s[0]=='OBX' and local_code(s)=='REPORT']
            self.assertEqual([s[5] for s in report], [r'A\F\B',' ',r'Ñ\S\C\R\D\E\E\T\F'])
            self.assertEqual([s[4] for s in report], ['1','2','3'])
            self.assertEqual(sum(s[0]=='PID' for s in segments),1)
            again = parse(build_message(*args))
            self.assertNotEqual(segments[0][9],again[0][9])
            self.assertEqual(next(s for s in segments if s[0]=='OBR')[3],
                             next(s for s in again if s[0]=='OBR')[3])

    def test_no_results_does_not_replace_existing_file_and_exclusions_are_respected(self):
        with TemporaryDirectory() as folder, report_window(folder,svc=False,mvv=False) as (w,sid):
            with db.connect() as conn:
                conn.execute("UPDATE maneuvers SET review_status='excluded' WHERE session_id=?",(sid,))
            path = Path(folder)/'existing.hl7'
            path.write_bytes(b'original')
            with self.assertRaisesRegex(ValueError,'incluidos'):
                export_study(path,sid)
            self.assertEqual(path.read_bytes(),b'original')
            self.assertEqual(list(Path(folder).glob('.hl7-*')),[])

    def test_missing_ethnicity_omits_pef_references_but_keeps_measurement(self):
        with TemporaryDirectory() as folder, report_window(folder,svc=False,mvv=False) as (w,sid):
            with db.connect() as conn:
                conn.execute("UPDATE patients SET ethnicity='' WHERE id=?",(w.current_patient_id,))
            path=Path(folder)/'blank.hl7';export_study(path,sid)
            codes=[local_code(s) for s in parse(path.read_bytes().decode()) if s[0]=='OBX']
            self.assertIn('PEF',codes)
            self.assertNotIn('PEF.PRED',codes)
            self.assertNotIn('PEF.PCT',codes)

    def test_ui_save_extension_and_report_text(self):
        with TemporaryDirectory() as folder, report_window(folder,svc=False,mvv=False) as (w,sid):
            path=Path(folder)/'ui-export'
            class Dialog:
                def exec(self):return QDialog.Accepted
                def selectedFiles(self):return [str(path)]
                def deleteLater(self):pass
            w.summary_report_input.setPlainText('Informe editado: áéíóú')
            with patch('app.main_window.file_dialog',return_value=Dialog()):
                w.export_hl7_button.click()
            self.assertIn('Informe editado: áéíóú',path.with_suffix('.hl7').read_bytes().decode())
            self.assertEqual(db.get_session(sid)['notes'],'Informe editado: áéíóú')

    def test_verified_codes_separate_phase_measurement_prediction_and_percentage(self):
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            maneuvers=[dict(m) for m in db.list_maneuvers_for_session(sid)]
            maneuvers += [{**m,'phase':'post'} for m in maneuvers]
            text=build_message(db.get_patient(w.current_patient_id),db.get_session(sid),
                               maneuvers,db.list_respiratory_measurements(sid))
            obs={(local_code(s),s[4]):s[3].split('^') for s in parse(text) if s[0]=='OBX'}
            for key,pre,post in (('FVC','19876-2','19874-7'),('FEV1','20157-4','20155-8'),
                                 ('FEF2575','69972-8','69973-6'),('FEV1_FVC','19926-5','69970-2')):
                self.assertEqual(obs[key,'FVC.PRE'][0],pre)
                self.assertEqual(obs[key,'FVC.POST'][0],post)
            for key,code in (('FVC.PRED','19869-7'),('FVC.PCT','19871-3'),
                             ('FEV1.PRED','20149-1'),('FEV1.PCT','20152-5'),
                             ('SVC','19866-3'),('IC','19852-3'),('IC.PCT','19855-6'),
                             ('MVV','20163-2'),('HEIGHT','8302-2'),('WEIGHT','29463-7')):
                coding=next(c for (local,phase),c in obs.items() if local==key)
                self.assertEqual(coding[0],code)
                self.assertEqual(coding[2],'LN')
                self.assertEqual(coding[3],key)
                self.assertEqual(coding[5],'99NEUMOFLOW')
                self.assertEqual(coding[1],NAMES[code])
            self.assertEqual(obs['MVV','MVV.POST'][0],'20160-8')
            # A measured PEF LOINC must never be reused for its predicted value or z-score.
            self.assertEqual(obs['PEF.PRED','FVC.PRE'][2],'99NEUMOFLOW')
            self.assertEqual(obs['FVC.Z','FVC.PRE'][2],'99NEUMOFLOW')
            self.assertIsNone(loinc_code('UNKNOWN','pre'))
            self.assertEqual(set(LOINC.values()),set(NAMES))

    @unittest.skipUnless(parse_message,'Instalá requirements-build.txt para validar con hl7apy')
    def test_independent_hl7_parser_validates_all_test_types_and_detects_broken_structure(self):
        for fvc,svc,mvv in ((True,True,True),(False,True,False),(False,False,True)):
            with self.subTest(fvc=fvc,svc=svc,mvv=mvv),TemporaryDirectory() as folder, \
                    report_window(folder,fvc=fvc,svc=svc,mvv=mvv) as (w,sid):
                session=dict(db.get_session(sid))
                session['notes']='Texto con ñ | ^ ~ \\ &\n\nSegunda línea'
                patient=dict(db.get_patient(w.current_patient_id))
                patient.update(sex=None,birth_date=None,dni=None)
                records=[dict(m) for m in db.list_maneuvers_for_session(sid)]
                records += [{**m,'phase':'post'} for m in records]
                message=build_message(patient,session,records,db.list_respiratory_measurements(sid))
                parsed=parse_message(message)
                self.assertTrue(parsed.validate())
                self.assertEqual(parsed.msh.msh_18.value,'UNICODE UTF-8')
                self.assertLessEqual(len(parsed.msh.msh_10.value),20)
                self.assertEqual(parsed.sft.sft_3.value,'NeumoFlow')
                broken='\r'.join(line for line in message.split('\r') if not line.startswith('OBR|'))
                with self.assertRaises(ValidationError):
                    parse_message(broken).validate()
