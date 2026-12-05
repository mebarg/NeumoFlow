"""Explicit identity resolution, preview retention and transactional rechecks."""
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from app import db,study_transfer as transfer
from app.import_identity import PatientIndex,identity
from test_study_transfer import fixture


class ImportIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        p=patch.object(db,'DB_PATH',self.root/'test.db');p.start();self.addCleanup(p.stop);db.init_db()
        self.pid=db.create_patient('Muñoz','Prueba',dni='LOCAL',birth_date='1980-02-15',sex='F')

    def choice(self,study):
        return {'patient_id':self.pid,'source_identity':identity(study.patient),
                'target_identity':identity(dict(db.get_patient(self.pid)))}

    def test_name_birth_candidates_are_never_silently_merged_and_explicit_choice_is_remembered(self):
        s=fixture();before=deepcopy(s.patient)
        with db.connect() as c:
            review=PatientIndex(c).review(s.patient)
        self.assertTrue(review['required']);self.assertEqual(review['candidates'][0]['id'],self.pid)
        with self.assertRaisesRegex(transfer.TransferError,'revisá'):transfer.import_studies([s])
        result=transfer.import_studies([s],patient_choices={s.patient['transfer_uid']:self.choice(s)})
        sid=result['session_ids'][s.uid]
        self.assertEqual(db.get_session(sid)['patient_id'],self.pid)
        self.assertEqual(db.get_patient(self.pid)['dni'],'LOCAL')
        self.assertEqual(s.patient,before);self.assertIsNone(s.session['source_json'])
        self.assertEqual(json.loads(db.get_session(sid)['source_json'])['patient_import']['source_patient'],before)
        self.assertEqual(transfer.import_studies([s])['skipped'],1)
        later=deepcopy(s);later.session['transfer_uid']='later';later.session['created_at']='2025-06-17T10:23:45'
        result=transfer.import_studies([later]);self.assertEqual(result['imported'],1)
        self.assertEqual(len(db.list_patients()),1)
        archive=self.root/'roundtrip.espiro';transfer.export_studies(archive,[sid])
        decoded=transfer.read_package(archive)
        self.assertEqual(transfer.import_studies(decoded)['skipped'],1)

    def test_conflicting_dni_is_kept_in_spooled_preview_and_new_patient_can_have_corrected_dni(self):
        s=fixture();s.patient.update(dni='LOCAL',last_name='Otra persona',first_name='Otra',transfer_uid='foreign:other')
        archive=self.root/'source.espiro'
        # Build a package in an isolated source database using the public exporter.
        with patch.object(db,'DB_PATH',self.root/'source.db'):
            db.init_db();r=transfer.import_studies([s]);transfer.export_studies(archive,list(r['session_ids'].values()))
        rows,errors=transfer.scan_folder(archive,spool=True)
        self.assertFalse(errors);self.assertEqual(len(rows),1)
        self.assertTrue(rows[0].patient_review['required'])
        self.assertIsInstance(rows[0],transfer.StoredStudy)
        choice={'create_new':True,'dni':None,'source_identity':identity(s.patient)}
        r=transfer.import_studies(rows,patient_choices={s.patient['transfer_uid']:choice})
        sid=r['session_ids'][s.uid];pid=db.get_session(sid)['patient_id']
        self.assertNotEqual(pid,self.pid);self.assertIsNone(db.get_patient(pid)['dni'])
        self.assertEqual(db.get_patient(self.pid)['dni'],'LOCAL')
        self.assertEqual(transfer.import_studies(rows)['skipped'],1)
        exported=self.root/'corrected.espiro';transfer.export_studies(exported,[sid])
        self.assertEqual(transfer.import_studies(transfer.read_package(exported))['skipped'],1)

    def test_choice_applies_to_all_visits_and_stale_target_rolls_back_everything(self):
        s=fixture();later=deepcopy(s);later.session.update(transfer_uid='later',created_at='2025-01-01T10:00:00')
        choice=self.choice(s)
        with db.connect() as c:c.execute('UPDATE patients SET birth_date=? WHERE id=?',('1981-02-15',self.pid))
        with self.assertRaisesRegex(transfer.TransferError,'destino cambió'):
            transfer.import_studies([s,later],patient_choices={s.patient['transfer_uid']:choice})
        self.assertEqual(db.list_sessions_for_patient(self.pid),[])
        with db.connect() as c:self.assertEqual(c.execute('SELECT COUNT(*) FROM import_patient_links').fetchone()[0],0)
        result=transfer.import_studies([s,later],patient_choices={s.patient['transfer_uid']:self.choice(s)})
        self.assertEqual(result['imported'],2)

    def test_new_patient_resolution_is_shared_across_visits_and_dni_collision_is_rejected(self):
        s=fixture();later=deepcopy(s);later.session.update(transfer_uid='later',created_at='2025-01-01T10:00:00')
        choice={'create_new':True,'dni':'LOCAL','source_identity':identity(s.patient)}
        with self.assertRaisesRegex(transfer.TransferError,'DNI'):transfer.import_studies([s],patient_choices={s.patient['transfer_uid']:choice})
        choice['dni']='NEW'
        result=transfer.import_studies([s,later],patient_choices={s.patient['transfer_uid']:choice})
        self.assertEqual(result['imported'],2);self.assertEqual(len(db.list_patients()),2)

    def test_manual_link_cannot_replace_a_study_of_another_patient(self):
        other=fixture(dni='UNRELATED');other.patient.update(last_name='Distinto',first_name='Paciente',birth_date='1970-01-01')
        transfer.import_studies([other])
        s=fixture(uid=other.uid)
        with self.assertRaisesRegex(transfer.TransferError,'otro paciente'):
            transfer.import_studies([s],replace=True,patient_choices={s.patient['transfer_uid']:self.choice(s)})
        self.assertEqual(len(db.list_patients()),2)

    def test_skipped_existing_visit_remembers_choice_and_cancel_rolls_back_links(self):
        from app.study_transfer import TransferCancelled
        s=fixture();sid=db.create_session(self.pid)
        with db.connect() as c:c.execute('UPDATE sessions SET created_at=? WHERE id=?',(s.session['created_at'],sid))
        result=transfer.import_studies([s],patient_choices={s.patient['transfer_uid']:self.choice(s)})
        self.assertEqual(result['skipped'],1)
        self.assertEqual(transfer.import_studies([s])['skipped'],1)
        later=deepcopy(s);later.session.update(transfer_uid='later',created_at='2025-01-01T10:00:00')
        incoming=deepcopy(s);incoming.patient.update(transfer_uid='different-source',dni='DIFFERENT')
        incoming.session.update(transfer_uid='another',created_at='2025-02-01T10:00:00')
        def progress(stage,done,total,name):
            if stage=='Importando estudios' and done==1:raise TransferCancelled()
        with self.assertRaises(TransferCancelled):
            transfer.import_studies([incoming,later],patient_choices={incoming.patient['transfer_uid']:self.choice(incoming)},progress=progress)
        with db.connect() as c:
            self.assertIsNone(c.execute('SELECT 1 FROM import_patient_links WHERE source_uid=?',('different-source',)).fetchone())
        self.assertEqual(len(db.list_sessions_for_patient(self.pid)),1)

    def test_ui_reviews_before_writing_supports_cancel_skip_and_target_selection(self):
        from PySide6.QtWidgets import QApplication,QDialog
        from PySide6.QtCore import Qt
        from app.import_patient_dialog import ImportPatientDialog
        from app.transfer_dialog import TransferDialog
        qt=QApplication.instance() or QApplication([])
        s=fixture()
        with db.connect() as c:s.patient_review=PatientIndex(c).review(s.patient)
        d=TransferDialog();self.addCleanup(d.close);d.items=[s];d.errors=[];d.fill_table()
        self.assertEqual(d.table.item(0,6).text(),'Revisar paciente')
        with patch.object(ImportPatientDialog,'exec',return_value=QDialog.Rejected):
            self.assertFalse(d.review_patients(required_only=True))
        self.assertEqual(d.patient_choices,{})
        def use(dialog):
            self.assertEqual(len(dialog.shown),1);dialog.table.selectRow(0);dialog.use_selected();return QDialog.Accepted
        with patch.object(ImportPatientDialog,'exec',new=use):self.assertTrue(d.review_patients(required_only=True))
        self.assertIn('paciente revisado',d.table.item(0,6).text())
        self.assertEqual(db.list_sessions_for_patient(self.pid),[])
        d.patient_choices={}
        def skip(dialog):dialog.skip();return QDialog.Accepted
        with patch.object(ImportPatientDialog,'exec',new=skip):self.assertTrue(d.review_patients(required_only=True))
        self.assertEqual(d.table.item(0,0).checkState(),Qt.Unchecked)

    def test_conflicting_identities_in_the_same_batch_cannot_merge_by_dni(self):
        a=fixture('a','SHARED');b=fixture('b','SHARED')
        a.patient['transfer_uid']='incoming:a';b.patient.update(transfer_uid='incoming:b',last_name='Otra persona')
        b.session['created_at']='2025-06-17T10:23:45'
        with self.assertRaisesRegex(transfer.TransferError,'revisá'):transfer.import_studies([a,b])
        choices={p.patient['transfer_uid']:{'create_new':True,'dni':dni,'source_identity':identity(p.patient)}
                 for p,dni in ((a,'CORRECT-A'),(b,'CORRECT-B'))}
        result=transfer.import_studies([a,b],patient_choices=choices)
        ids=[db.get_session(sid)['patient_id'] for sid in result['session_ids'].values()]
        self.assertEqual(len(set(ids)),2)
