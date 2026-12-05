"""Four-breath guidance and optional, audited IC/ERV corrections on a saved curve."""
from copy import deepcopy
import json
import math
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from app import db
from app.respiratory_measurements import analyze_curve, tidal_baseline
from app.svc_reference import bounds, adjust, validate_adjustment
from app.study_transfer import export_studies, read_package, validate, TransferError
from test_respiratory_measurements import svc_curve, curve_for

STAMP='2026-12-01T19:00:00'


def original():
    curve,_=svc_curve()
    return analyze_curve(curve,'svc')


class SvcReferenceTests(unittest.TestCase):
    def test_native_partition_preserves_device_scalar_and_raw_provenance(self):
        from test_mir_svc import acquire,PROFILE,IVC
        for fixture in (PROFILE,IVC):
            with self.subTest(fixture=fixture['stored_parameters']['26']),TemporaryDirectory() as folder:
                result,_=acquire(folder,fixture=fixture)
                source=result.params
                # The scalar VC is authoritative even if sampled extrema differ.
                source['acq_curve']=[(t,v*.99,f) for t,v,f in source['acq_curve']]
                before=deepcopy(source)
                revised=adjust(source,2.5,STAMP)
                self.assertEqual(source,before)
                self.assertEqual(revised['ic'],2.5)
                self.assertAlmostEqual(revised['erv'],source['svc']-2.5)
                for key in ('svc','acq_curve','mir','device','evc','ivc'):
                    self.assertEqual(revised[key],source[key])
                self.assertEqual(revised['svc_reference_original']['ic'],source['ic'])
                self.assertEqual(revised['svc_reference_adjustment']['version'],2)
                self.assertNotIn('reference_volume',revised['svc_reference_adjustment'])
                validate_adjustment(revised)
                second=adjust(revised,2.6,STAMP)
                self.assertEqual(len(second['svc_reference_history']),2)
                broken=deepcopy(revised);broken['erv']+=.1
                with self.assertRaises(ValueError):validate_adjustment(broken)
                with self.assertRaises(ValueError):adjust(source,source['svc']+.01,STAMP)

    def test_adjustment_preserves_svc_and_original_curve_with_auditable_history(self):
        result=original();before=deepcopy(result)
        revised=adjust(result,.5,STAMP)
        self.assertEqual(result,before)
        self.assertAlmostEqual(revised['ic'],2.5)
        self.assertAlmostEqual(revised['erv'],1.5)
        self.assertAlmostEqual(revised['ic']+revised['erv'],revised['svc'])
        for key in ('svc','acq_curve','marker_time','baseline_volume','environment'):
            self.assertEqual(revised.get(key),result.get(key))
        self.assertEqual(len(revised['svc_reference_history']),1)
        second=adjust(revised,0.,STAMP)
        self.assertAlmostEqual(second['ic'],2.)
        self.assertAlmostEqual(second['erv'],2.)
        self.assertEqual(len(second['svc_reference_history']),2)
        self.assertEqual(second['svc_reference_original']['ic'],result['ic'])

    def test_unsafe_reference_and_source_or_metric_edits_are_rejected(self):
        result=original()
        for bad in (-10.,10.,float('nan'),True,None):
            with self.subTest(value=bad),self.assertRaises(ValueError):adjust(result,bad,STAMP)
        for field in ('svc','curve','ic','history'):
            modified=adjust(result,.5,STAMP)
            if field=='svc':modified['svc']+=.1
            if field=='curve':
                modified['acq_curve'][100]=list(modified['acq_curve'][100]);modified['acq_curve'][100][1]+=.1
            if field=='ic':modified['ic']+=.01
            if field=='history':modified['svc_reference_history']=[]
            with self.subTest(field=field),self.assertRaises(ValueError):validate_adjustment(modified)
        missing=dict(result,acq_curve=[])
        with self.assertRaises(ValueError):bounds(missing)

    def test_guidance_counts_four_completed_breaths_including_a_terminal_pause(self):
        for n in (3,4):
            curve=curve_for([(1.,-.5),(1.,.5)]*n+[(.3,0.)])
            self.assertEqual(tidal_baseline(curve)['tidal_breaths'],n)
        incomplete=curve_for([(1.,-.5),(1.,.5)]*3+[(1.,-.5),(.4,.5)])
        self.assertEqual(tidal_baseline(incomplete)['tidal_breaths'],3)


class SvcReferenceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_optional_editor_save_cancel_reopen_export_and_include_are_independent(self):
        from app.main_window import MainWindow
        from app.svc_reference_dialog import SvcReferenceDialog
        from PySide6.QtCore import QThread,Qt
        from PySide6.QtWidgets import QDialog
        with TemporaryDirectory() as folder,patch.object(db,'DB_PATH',Path(folder)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db()
            pid=db.create_patient('SVC','Prueba',birth_date='1980-01-01',no_btps=True)
            sid=db.create_session(pid,height_cm=175.,weight_kg=75.)
            record=original()
            mid=db.save_respiratory_measurement(sid,'svc','pre',record,[[1.,2.,3.]])
            db.include_respiratory_measurement(mid,False)
            window=MainWindow()
            try:
                with patch.object(SvcReferenceDialog,'exec',new=lambda _:self.fail('No debe abrirse automáticamente')):
                    window.load_study(sid)
                page=window.svc_page
                page.table.selectRow(0)
                window.study_device_disconnected('CPFS/D USB desconectado')
                window.measurement_thread_finished()
                self.assertFalse(window.device_ready)
                before=db.list_respiratory_measurements(sid)[0]
                self.assertTrue(page.adjust_reference.isEnabled())
                with patch.object(SvcReferenceDialog,'exec',new=lambda _:QDialog.Rejected):page.adjust_reference.click()
                self.assertEqual(db.list_respiratory_measurements(sid)[0],before)
                def save(dialog):
                    dialog.pick_level(.5)
                    self.assertIn('2.500',dialog.values.text())
                    self.assertEqual(len(dialog.chart.reference_levels),1)
                    return QDialog.Accepted
                with patch.object(SvcReferenceDialog,'exec',new=save):page.adjust_reference.click()
                after=db.list_respiratory_measurements(sid)[0]
                self.assertAlmostEqual(after['result']['ic'],2.5)
                self.assertFalse(after['included'])
                self.assertEqual(before['samples_json'],after['samples_json'])
                self.assertEqual(before['result']['acq_curve'],after['result']['acq_curve'])
                window.load_study(sid);page.table.selectRow(0)
                self.assertAlmostEqual(page.chart.reference_levels[0][0],.5)
                page.table.item(0,2).setCheckState(Qt.Checked)
                self.assertTrue(db.list_respiratory_measurements(sid)[0]['included'])
                self.assertEqual(window._report_payload()['respiratory_charts'][0]['result']['ic'],after['result']['ic'])
                with self.assertRaisesRegex(ValueError,'cambió'):db.adjust_svc_reference(mid,record,0.)
                archive=Path(folder)/'svc.espiro';export_studies(archive,[sid]);study=read_package(archive)[0]
                self.assertEqual(json.loads(study.respiratory[0]['result_json']),after['result'])
                damaged=deepcopy(study);payload=json.loads(damaged.respiratory[0]['result_json']);payload['ic']+=.1
                damaged.respiratory[0]['result_json']=json.dumps(payload)
                with self.assertRaises(TransferError):validate(damaged)
                self.assertTrue(page.adjust_reference.isVisibleTo(page))
                for n in (3,4):
                    page.progress(curve_for([(1.,-.5),(1.,.5)]*n+[(.3,0.)]))
                    self.assertIn(f'{n}/4',page.status.text())
                    if n==4:self.assertIn('realizá',page.status.text())
            finally:
                window._device_requested=False;window.close()

    def test_native_and_imported_curve_can_be_adjusted_offline_with_cpfs_selected(self):
        from test_report_sections import report_window
        from app.svc_reference_dialog import SvcReferenceDialog
        from app.respiratory_display import volume_time_curve
        from PySide6.QtWidgets import QDialog
        for imported in (False,True):
            with self.subTest(imported=imported),TemporaryDirectory() as folder,report_window(folder,post=False) as (window,sid):
                page=window.svc_page
                record=db.list_respiratory_measurements(sid,'svc')[0]
                if imported:
                    record['result']['origin']='winspiro'
                    record['result']['device']['driver_id']='winspiro-volume'
                    with db.connect() as conn:
                        conn.execute('UPDATE respiratory_measurements SET result_json=? WHERE id=?',
                                     (json.dumps(record['result']),record['id']))
                page.load();page.table.selectRow(0)
                window.study_device_disconnected('Equipo desconectado')
                window.measurement_thread_finished()
                before=db.list_respiratory_measurements(sid,'svc')[0]
                self.assertFalse(window.device_ready)
                self.assertTrue(page.adjust_reference.isEnabled())
                with patch.object(SvcReferenceDialog,'exec',return_value=QDialog.Rejected):page.adjust_reference.click()
                self.assertEqual(db.list_respiratory_measurements(sid,'svc')[0],before)
                def save(dialog):
                    self.assertTrue(dialog.native)
                    self.assertFalse(dialog.chart.reference_editable)
                    self.assertEqual(dialog.chart.curves[0],volume_time_curve(before['result']['acq_curve'],
                                      before['result']['device']['driver_id']))
                    dialog.pick_level(2.5)
                    self.assertEqual(dialog.chart.reference_levels,[])
                    self.assertIn('2.500',dialog.values.text())
                    return QDialog.Accepted
                with patch.object(SvcReferenceDialog,'exec',new=save):page.adjust_reference.click()
                after=db.list_respiratory_measurements(sid,'svc')[0]
                self.assertEqual(after['result']['ic'],2.5)
                self.assertEqual(after['included'],before['included'])
                self.assertEqual(after['result']['acq_curve'],before['result']['acq_curve'])
                window.load_study(sid);page.table.selectRow(0)
                self.assertEqual(page.chart.reference_levels,[])
                self.assertTrue(page.adjust_reference.isEnabled())
                archive=Path(folder)/'native.espiro';export_studies(archive,[sid]);study=read_package(archive)[0]
                exported=[json.loads(r['result_json']) for r in study.respiratory]
                self.assertIn(after['result'],exported)
                validate(study)
