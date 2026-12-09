"""Editing demographics refreshes references, never acquisition results or notes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PySide6.QtCore import QThread,Qt
from PySide6.QtWidgets import QApplication
from app import db
from app.main_window import MainWindow
from app.reference_values import gli2012_predicted
from test_study_transfer import fixture


class PatientReferenceRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def test_completing_and_correcting_sex_updates_open_study_and_report_without_recapture(self):
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'), \
                patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db()
            pid=db.create_patient('Paciente','Referencia',dni='REF-TEST',birth_date='1980-01-01',sex='',ethnicity='caucasian')
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.,notes='Informe manual conservado.')
            params=json.loads(fixture().maneuvers[0]['processing_json'])
            params.update(fvc=3.123456789,fev1=2.412345678,fev1_fvc=.7723,fef2575=2.2345,pef=4.1234)
            mid=db.save_maneuver(sid,params,[[0,1,2,3]],review_status='accepted')
            window=MainWindow()
            try:
                window.load_study(sid)
                before=[dict(m) for m in db.list_maneuvers_for_session(sid)]
                study_before=dict(db.get_session(sid))
                self.assertFalse(window.predicted_values)
                self.assertEqual(window.summary_table.item(0,1).text(),'-')
                predicted=[]
                for sex in ('M','F'):
                    window.show_patients()
                    model=window.patient_table.model()
                    row=next(i for i in range(model.rowCount()) if model.index(i,0).data(Qt.UserRole)==pid)
                    window.patient_table.selectRow(row);window.edit_selected_patient()
                    window.sex_input.setCurrentIndex(window.sex_input.findData(sex))
                    with patch.object(window,'ensure_study_device',side_effect=AssertionError('No USB on patient edit')):
                        window.save_patient()
                    expected=gli2012_predicted(db.get_patient(pid),db.get_session(sid))['fvc']
                    predicted.append(expected)
                    self.assertAlmostEqual(window.predicted_values['fvc'],expected)
                    self.assertEqual(window.maneuver_table.item(0,4).text(),f'{expected:.2f}')
                    record_row=window._row_for_maneuver(mid)
                    for col in (5,6,8,9):self.assertNotEqual(window.maneuver_table.item(record_row,col).text(),'-')
                    payload=window._report_payload()
                    self.assertEqual(payload['summary_rows'][0][1],f'{expected:.2f}')
                    self.assertNotEqual(payload['summary_rows'][0][3],'-')
                    self.assertEqual([dict(m) for m in db.list_maneuvers_for_session(sid)],before)
                    self.assertEqual(dict(db.get_session(sid)),study_before)
                self.assertNotEqual(predicted[0],predicted[1])
                # References also refresh when a demographic update comes from another screen.
                db.update_patient(pid,'Paciente','Referencia','REF-TEST','1980-01-01','', 'caucasian')
                payload=window._report_payload()
                self.assertEqual(payload['summary_rows'][0][1],'-')
                self.assertEqual(payload['summary_rows'][0][3],'-')
            finally:window._device_requested=False;window.close()


if __name__=='__main__':unittest.main()
