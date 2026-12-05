import copy
import json
import math
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from app import db
from app.respiratory_measurements import analyze_curve, analyze_samples, acquisition_curve, tidal_baseline, summary, estimate_svc_start
from app.cpfs_signal import FlowSample
from app.study_transfer import import_studies, export_studies, read_package, validate, TransferError
from test_study_transfer import fixture


def curve_for(parts):
    curve=[(0.,0.,0.)];vol=0.
    for seconds,flow in parts:
        for _ in range(round(seconds*100)):
            vol+=flow*.01;curve.append((len(curve)*.01,vol,flow))
    return curve


def svc_curve(drift=0.,ivc=False):
    # Four quiet breaths, plus the beginning of an inspiration to close the last expiration.
    baseline=[]
    for i in range(4):baseline += [(1.,-.5),(1.,.5+drift)]
    baseline += [(.2,-.5)]
    marker=8.2
    # Start the maximal excursion from the tidal end-expiratory level (0 L).
    effort=[(2.,1.05),(1.2,0.),(4.,-1.),(1.2,0.)] if ivc else [(2.,-.95),(4.,1.),(1.2,0.)]
    return curve_for(baseline+effort),marker


class RespiratoryCalculationTests(unittest.TestCase):
    def test_svc_expiratory_and_inspiratory_with_stable_tidal_baseline(self):
        for ivc in (False,True):
            curve,marker=svc_curve(ivc=ivc)
            r=analyze_curve(curve,'svc',marker,'ivc' if ivc else 'evc')
            self.assertTrue(r['baseline_stable'])
            self.assertGreaterEqual(r['tidal_breaths'],3)
            self.assertAlmostEqual(r['svc'],4.,places=9)
            self.assertAlmostEqual(r['ic'],2.,places=9)
            self.assertAlmostEqual(r['erv'],2.,places=9)
            self.assertAlmostEqual(r['vt'],.5,places=9)
            self.assertTrue(r['plateau'])
            self.assertEqual(r['acq_curve'],curve)

    def test_automatic_onset_preserves_full_trace_and_matches_explicit_svc_values(self):
        for ivc in (False,True):
            curve,marker=svc_curve(ivc=ivc)
            original=copy.deepcopy(curve)
            direction='ivc' if ivc else 'evc'
            automatic=analyze_curve(curve,'svc',direction=direction)
            explicit=analyze_curve(curve,'svc',marker,direction)
            self.assertEqual(automatic['marker_source'],'automatic')
            self.assertEqual(automatic['onset']['algorithm'],'svc-excursion-onset-v2')
            for key in ('svc','ic','erv','vt'):
                self.assertAlmostEqual(automatic[key],explicit[key],places=9)
            self.assertAlmostEqual(automatic['marker_time'],8.2 if ivc else 8.,places=9)
            self.assertEqual(curve,original)
            self.assertEqual(automatic['acq_curve'],original)

    def test_automatic_onset_is_retrospective_and_never_marks_quiet_breathing(self):
        curve,_=svc_curve()
        self.assertIsNone(estimate_svc_start(curve[:801]))
        detected=estimate_svc_start(curve[:1001])
        self.assertIsNotNone(detected)
        self.assertAlmostEqual(detected['time'],8.)
        self.assertLess(detected['time'],curve[1000][0])
        quiet=curve_for([(1.,-.5),(1.,.5)]*8)
        self.assertIsNone(estimate_svc_start(quiet))
        self.assertIsNone(analyze_curve(quiet,'svc')['svc'])
        no_reference=curve_for([(2.,-1.),(4.,1.)])
        self.assertIsNone(estimate_svc_start(no_reference))
        self.assertIn('No se pudo estimar',analyze_curve(no_reference,'svc')['warnings'][0])
        # Returning to tidal breathing cannot move the earlier onset.
        returned=curve_for([(1.,-.5),(1.,.5)]*4+[(2.,-1.),(4.,1.),(4.,-1.),(1.,.5)])
        self.assertAlmostEqual(estimate_svc_start(returned)['time'],8.)
        # MVV continues to require an explicitly selected interval.
        self.assertIsNone(analyze_curve(quiet,'mvv')['marker_time'])

    def test_unstable_baseline_suppresses_ic_and_erv_but_not_svc(self):
        curve,marker=svc_curve(drift=.1)
        r=analyze_curve(curve,'svc',marker)
        self.assertFalse(r['baseline_stable'])
        self.assertIsNone(r['ic']);self.assertIsNone(r['erv'])
        self.assertAlmostEqual(r['svc'],4.,places=9)
        self.assertTrue(r['warnings'])

    def test_single_svc_detects_either_order_after_four_stable_breaths(self):
        for ivc in (False,True):
            curve,_=svc_curve(ivc=ivc);original=copy.deepcopy(curve)
            result=analyze_curve(curve,'svc',direction='auto')
            self.assertEqual(result['protocol'],'svc-single-v1')
            self.assertEqual(result['direction'],'ivc' if ivc else 'evc')
            self.assertAlmostEqual(result['svc'],4.)
            self.assertAlmostEqual(result['ic'],2.)
            self.assertAlmostEqual(result['erv'],2.)
            self.assertEqual(result['stable_tidal_breaths'],4)
            self.assertEqual(result['acq_curve'],original)

    def test_four_consecutive_stable_breaths_are_required_not_three_or_total_count(self):
        quiet=[(1.,-.5),(1.,.5)]
        three=curve_for(quiet*3+[(.3,0.)])
        self.assertFalse(tidal_baseline(three)['baseline_stable'])
        self.assertEqual(tidal_baseline(three)['stable_tidal_breaths'],3)
        # Last three end-expiratory levels agree, but the oldest of four differs.
        preparation=quiet+[(1.,-.5),(1.,.7)]+quiet*2
        unstable=curve_for(preparation+[(.3,0.)])
        self.assertEqual(tidal_baseline(unstable)['tidal_breaths'],4)
        self.assertFalse(tidal_baseline(unstable)['baseline_stable'])
        self.assertEqual(tidal_baseline(unstable)['stable_tidal_breaths'],3)
        stable=curve_for(preparation+quiet+[(.3,0.)])
        self.assertTrue(tidal_baseline(stable)['baseline_stable'])
        for before in (quiet*3,preparation):
            effort=curve_for(before+[(2.,-1.),(4.,1.),(1.2,0.)])
            self.assertIsNone(estimate_svc_start(effort,'auto'))
            result=analyze_curve(effort,'svc',direction='auto')
            self.assertIsNone(result['svc']);self.assertIsNone(result['ic']);self.assertIsNone(result['erv'])
        ready=curve_for(preparation+quiet+[(2.,-1.),(4.,1.),(1.2,0.)])
        self.assertAlmostEqual(analyze_curve(ready,'svc',direction='auto')['svc'],4.)

    def test_single_mixed_svc_keeps_the_largest_excursion_including_final_inspiration(self):
        curve=curve_for([(1.,-.5),(1.,.5)]*4+[(2.,-1.),(4.,1.),(4.5,-1.),(1.2,0.)])
        result=analyze_curve(curve,'svc',direction='auto')
        self.assertAlmostEqual(result['svc'],4.5)
        self.assertAlmostEqual(result['ic'],2.5)
        self.assertAlmostEqual(result['erv'],2.)
        self.assertEqual(result['direction'],'ivc')
        self.assertTrue(result['plateau'])
        self.assertEqual(result['acq_curve'],curve)

    def test_marker_and_correct_direction_required(self):
        curve,marker=svc_curve()
        self.assertAlmostEqual(analyze_curve(curve,'svc')['svc'],4.,places=9)
        self.assertIsNone(analyze_curve(curve_for([(10.,0.)]),'svc',2.)['svc'])
        self.assertIsNone(analyze_curve(curve_for([(2.,-1.)]),'svc',0.,'evc')['svc'])

    def test_mvv_uses_expired_volume_once_and_excludes_preparation(self):
        # 12 complete cycles at 60/min: 1 L exhaled/cycle => 60 L/min, not 120.
        curve=curve_for([(3.,5.)]+[(.5,-2.),(.5,2.)]*12)
        r=analyze_curve(curve,'mvv',3.)
        self.assertAlmostEqual(r['expired_volume'],12.)
        self.assertAlmostEqual(r['interval_seconds'],12.)
        self.assertAlmostEqual(r['mvv'],60.)
        self.assertAlmostEqual(r['vt'],1.)
        self.assertAlmostEqual(r['frequency'],60.)
        short=analyze_curve(curve_for([(.5,-2.),(.5,2.)]*8),'mvv',0.)
        self.assertIsNone(short['mvv']);self.assertAlmostEqual(short['mvv_estimate'],60.)
        self.assertTrue(short['warnings'])
        fifteen=analyze_curve(curve_for([(.5,-2.),(.5,2.)]*18),'mvv',0.,target_seconds=15)
        self.assertAlmostEqual(fifteen['interval_seconds'],15.)
        self.assertAlmostEqual(fifteen['mvv'],60.)

    def test_missing_cycles_and_invalid_or_discontinuous_data(self):
        self.assertIsNone(analyze_curve(curve_for([(12.,1.)]),'mvv',0.)['mvv'])
        samples=[FlowSample(0.,0,0,0,1.),FlowSample(.03,1,0,0,1.)]
        with self.assertRaises(ValueError):acquisition_curve(samples)
        samples[1]=FlowSample(.01,1,0,0,float('nan'))
        with self.assertRaises(ValueError):acquisition_curve(samples)

    def test_summary_largest_vc_and_mvv_average_ic_and_phase_separation(self):
        records=[]
        for phase,svc,ic,include in [('pre',4.,2.,1),('pre',3.8,1.8,1),('post',5.,2.5,1),('pre',9.,4.,0)]:
            records.append(dict(kind='svc',phase=phase,included=include,result={'svc':svc,'ic':ic,'erv':svc-ic,'vt':.5}))
        result=summary(records)
        self.assertEqual(result[('pre','svc')],4.)
        self.assertAlmostEqual(result[('pre','ic')],1.9)
        self.assertEqual(result[('post','svc')],5.)


class RespiratoryPersistenceUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_cpfs_single_svc_cues_only_after_four_stable_breaths(self):
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
        from app.main_window import MainWindow
        with TemporaryDirectory() as tmp,patch.object(db,'DB_PATH',Path(tmp)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db();pid=db.create_patient('SVC','Estabilidad');sid=db.create_session(pid)
            w=MainWindow()
            try:
                w.load_study(sid);page=w.svc_page
                self.assertTrue(page.option.isHidden());self.assertEqual(page.svc_direction(),'auto')
                quiet=[(1.,-.5),(1.,.5)]
                unstable=quiet+[(1.,-.5),(1.,.7)]+quiet*2
                with patch.object(QApplication,'beep') as beep:
                    page.progress(curve_for(quiet*3+[(.3,0.)]))
                    self.assertIn('3/4',page.status.text());beep.assert_not_called()
                    page.progress(curve_for(unstable+[(.3,0.)]))
                    self.assertIn('3/4',page.status.text());beep.assert_not_called()
                    page.progress(curve_for(unstable+quiet+[(.3,0.)]))
                    self.assertIn('4/4',page.status.text());beep.assert_called_once()
                    page.progress(curve_for(unstable+quiet+[(.3,0.)]))
                    beep.assert_called_once()
                for ivc in (False,True):
                    curve,_=svc_curve(ivc=ivc)
                    db.save_respiratory_measurement(sid,'svc','pre',analyze_curve(curve,'svc',direction='auto'),[])
                page.load()
                self.assertIn('PRE SVC: 2 incluidas',page.repeatability.text())
                self.assertNotIn('PRE EVC',page.repeatability.text())
                w._device_requested=False;w.measurement_thread_finished()
                w.driver_combo.setCurrentIndex(w.driver_combo.findData('mir-minispir-ii'))
                self.assertTrue(page.option.isHidden())
                self.assertEqual(page.svc_direction(),'auto')
            finally:w._device_requested=False;w.close()

    def test_valid_defaults_and_delete_excluded_preserve_checked_other_kind_and_study(self):
        from PySide6.QtCore import QThread,Qt
        from PySide6.QtWidgets import QMessageBox
        from app.main_window import MainWindow
        with TemporaryDirectory() as tmp,patch.object(db,'DB_PATH',Path(tmp)/'test.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
            db.init_db();pid=db.create_patient('Prueba','Excluidas',birth_date='1980-01-01',sex='M')
            curve,marker=svc_curve()
            results={'svc':analyze_curve(curve,'svc',marker),
                     'mvv':analyze_curve(curve_for([(.5,-1.),(.5,1.)]*13),'mvv',0.)}
            w=MainWindow()
            try:
                for kind in ('svc','mvv'):
                    with self.subTest(kind=kind):
                        sid=db.create_session(pid,height_cm=175.)
                        other_sid=db.create_session(pid,height_cm=175.)
                        other_kind='mvv' if kind=='svc' else 'svc'
                        keep=db.save_respiratory_measurement(sid,kind,'pre',results[kind],[])
                        exclude=db.save_respiratory_measurement(sid,kind,'post',results[kind],[])
                        incomplete={**results[kind],kind:None}
                        partial=db.save_respiratory_measurement(sid,kind,'pre',incomplete,[])
                        unrelated=db.save_respiratory_measurement(sid,other_kind,'pre',{**results[other_kind],other_kind:None},[])
                        other_study=db.save_respiratory_measurement(other_sid,kind,'pre',incomplete,[])
                        records={r['id']:r for r in db.list_respiratory_measurements(sid)}
                        self.assertTrue(records[keep]['included']);self.assertTrue(records[exclude]['included'])
                        self.assertFalse(records[partial]['included'])
                        w.load_study(sid);page=getattr(w,kind+'_page')
                        # Deselect one valid measurement, while highlighting the
                        # included row: deletion follows checkboxes, not focus.
                        page.table.item(1,2).setCheckState(Qt.Unchecked)
                        page.table.selectRow(0)
                        self.assertEqual(page.remove.text(),'Borrar excluidas')
                        with patch('app.respiratory_page.QMessageBox.question',return_value=QMessageBox.No):page.remove.click()
                        self.assertEqual(len(db.list_respiratory_measurements(sid,kind)),3)
                        with patch('app.respiratory_page.QMessageBox.question',return_value=QMessageBox.Yes) as confirm:page.remove.click()
                        confirm.assert_called_once()
                        remaining=db.list_respiratory_measurements(sid,kind)
                        self.assertEqual([r['id'] for r in remaining],[keep])
                        self.assertTrue(remaining[0]['included'])
                        self.assertEqual(page.table.rowCount(),1)
                        self.assertEqual(page.table.item(0,2).checkState(),Qt.Checked)
                        self.assertFalse(page.remove.isEnabled())
                        self.assertEqual(db.list_respiratory_measurements(sid,other_kind)[0]['id'],unrelated)
                        self.assertEqual(db.list_respiratory_measurements(other_sid,kind)[0]['id'],other_study)
                        self.assertTrue(w._report_payload()['respiratory_charts'])
                        w.load_study(sid)
                        self.assertTrue(db.list_respiratory_measurements(sid,kind)[0]['included'])
            finally:w._device_requested=False;w.close()

    def test_store_reopen_select_export_replace_and_rollback_preserve_separate_measurements(self):
        with TemporaryDirectory() as tmp,patch.object(db,'DB_PATH',Path(tmp)/'test.db'):
            db.init_db();s=fixture();import_studies([s]);pid=db.list_patients()[0]['id'];sid=db.list_sessions_for_patient(pid)[0]['id']
            curve,marker=svc_curve();result=json.loads(json.dumps(analyze_curve(curve,'svc',marker)))
            mid=db.save_respiratory_measurement(sid,'svc','pre',result,[])
            self.assertTrue(db.list_respiratory_measurements(sid)[0]['included'])
            db.include_respiratory_measurement(mid,True)
            before=db.list_respiratory_measurements(sid)[0]
            self.assertEqual(before['result'],result)
            self.assertEqual(len(db.list_maneuvers_for_session(sid)),1)
            archive=Path(tmp)/'test.espiro';export_studies(archive,[sid]);imported=read_package(archive)[0]
            self.assertEqual(json.loads(imported.respiratory[0]['result_json']),result)
            self.assertEqual(import_studies([imported])['skipped'],1)
            self.assertEqual(import_studies([imported],replace=True)['replaced'],1)
            new_sid=db.list_sessions_for_patient(pid)[0]['id']
            self.assertEqual(len(db.list_respiratory_measurements(new_sid)),1)
            self.assertEqual(db.list_respiratory_measurements(new_sid)[0]['result'],result)
            with db.connect() as c:
                c.execute("CREATE TRIGGER fail_respiratory BEFORE INSERT ON respiratory_measurements BEGIN SELECT RAISE(ABORT,'test failure'); END")
            import sqlite3
            with self.assertRaises(sqlite3.IntegrityError):import_studies([imported],replace=True)
            self.assertEqual(db.list_respiratory_measurements(new_sid)[0]['result'],result)
            self.assertEqual(len(db.list_maneuvers_for_session(new_sid)),1)
            bad=copy.deepcopy(imported)
            r=json.loads(bad.respiratory[0]['result_json']);r['acq_curve']=[[0.,0.,0.],[0.,1.,1.]]
            bad.respiratory[0]['result_json']=json.dumps(r)
            with self.assertRaises(TransferError):validate(bad)

    def test_tabs_capture_routing_review_summary_and_keyboard(self):
        from PySide6.QtCore import QThread,Qt
        from PySide6.QtTest import QTest
        from app.main_window import MainWindow
        with TemporaryDirectory() as tmp,patch.object(db,'DB_PATH',Path(tmp)/'test.db'),patch.object(QThread,'start'):
            window=MainWindow()
            try:
                pid=db.create_patient('Synthetic','Respiratory',dni='TEST',birth_date='1980-01-01',sex='M',ethnicity='caucasian')
                sid=db.create_session(pid,height_cm=175.)
                window.current_patient_id=pid;window.load_study(sid)
                window.resize(1300,900);window.show();self.qt.processEvents()
                window.svc_tab.click();self.qt.processEvents()
                self.assertIs(window.stack.currentWidget(),window.svc_page)
                self.assertIs(window.study_tabs.parentWidget(),window.svc_page)
                worker=window.worker;window.device_ready=True;window.svc_page.sync()
                with patch.object(worker,'start_capture') as start,patch.object(worker,'stop') as stop,patch.object(worker,'mark_effort') as mark, \
                     patch.object(window,'measurement_environment',return_value={}):
                    QTest.keyClick(window,Qt.Key_Space);self.qt.processEvents()
                    self.assertTrue(window.capture_active);self.assertIs(window._capture_page,window.svc_page)
                    start.assert_called_once_with({},mode='svc',direction='auto',target_seconds=12)
                    self.assertTrue(window.svc_page.option.isHidden())
                    self.assertFalse(window.mvv_tab.isEnabled())
                    self.assertTrue(window.svc_page.mark.isHidden())
                    curve,marker=svc_curve()
                    window.svc_page.progress(curve)
                    self.assertEqual(window.svc_page.chart.curves,[curve])
                    self.assertTrue(window.svc_page.chart.time_markers)
                    mark.assert_not_called()
                    QTest.keyClick(window,Qt.Key_Space);stop.assert_called_once()
                    curve,marker=svc_curve();result=analyze_curve(curve,'svc')
                    window._device_requested=True;window._device_study_id=sid
                    window.study_capture_finished([],result);window.capture_closed()
                self.assertEqual(len(db.list_maneuvers_for_session(sid)),0)
                self.assertEqual(window.svc_page.table.rowCount(),1)
                self.assertEqual(window.svc_page.chart.curves,[result['acq_curve']])
                self.assertEqual(window.svc_page.chart.time_markers[0][1],'Inicio estimado')
                window.svc_page.table.item(0,2).setCheckState(Qt.Checked)
                window.show_summary();self.qt.processEvents()
                labels=[window.summary_table.item(i,0).text() for i in range(window.summary_table.rowCount())]
                self.assertIn('SVC (L)',labels)
                row=labels.index('SVC (L)');self.assertEqual(window.summary_table.item(row,2).text(),'4.00')
                payload=window._report_payload()
                self.assertEqual(payload['summary_rows'][row][2],'4.00')
                self.assertEqual(len(payload['respiratory_charts']),1)
                self.assertEqual(payload['respiratory_charts'][0]['kind'],'svc')
                window.mvv_tab.click();self.assertIs(window.stack.currentWidget(),window.mvv_page)
                window.mvv_page.option.setCurrentIndex(1)
                window.device_ready=True;window.mvv_page.sync()
                with patch.object(worker,'start_capture') as start,patch.object(window,'measurement_environment',return_value={}):
                    window.start_additional_capture(window.mvv_page)
                    start.assert_called_once_with({},mode='mvv',direction='evc',target_seconds=15)
                window.capture_closed()
                window.svc_page.load();self.assertEqual(window.svc_page.table.rowCount(),1)
                if os.environ.get('RESPIRATORY_UI_IMAGE'):
                    window.svc_tab.click();self.qt.processEvents();window.grab().save(os.environ['RESPIRATORY_UI_IMAGE'])
            finally:window.close()


class RespiratoryWorkerTests(unittest.TestCase):
    def test_mvv_mark_is_sample_clock_based_and_stops_at_exact_interval(self):
        from collections import deque
        from app import spirometry as sp
        from app.cpfs_environment import measurement_environment
        from app.workers import StudySessionWorker
        worker=StudySessionWorker()
        class Session:
            def __init__(self):self.samples=deque();self.count=0
            def feed(self,chunk):
                for _ in range(37):
                    i=self.count
                    sample=FlowSample(i*.01,i%128,0,0,-2. if i%100<50 else 2.)
                    sample.sample_index=i
                    self.samples.append(sample);self.count+=1
        class Device:
            def __init__(self):self._cpfs_session=Session()
            def read(self,*args,**kwargs):
                if self._cpfs_session.count>3000:raise AssertionError('No se detuvo MVV')
                return b'x'
        device=Device();captures=[];marked=[];errors=[]
        worker.ready.connect(lambda:worker.start_capture(measurement_environment('syringe'),mode='mvv',target_seconds=12))
        worker.capture_started.connect(worker.mark_effort)
        worker.effort_marked.connect(marked.append)
        def finish(samples,params):captures.append((samples,params));worker.shutdown()
        worker.finished.connect(finish);worker.failed.connect(errors.append)
        with patch.object(sp,'open_device',return_value=device),patch.object(sp,'inicializar',return_value=0), \
             patch.object(sp,'send_bytes'),patch.object(sp.usb.util,'release_interface'),patch.object(sp.usb.util,'dispose_resources'):
            worker.run()
        self.assertEqual(errors,[])
        self.assertEqual(marked,[.37])
        self.assertEqual(len(captures[0][0]),1237)
        self.assertAlmostEqual(captures[0][1]['interval_seconds'],12.)
        self.assertAlmostEqual(captures[0][1]['mvv'],60.)
        self.assertEqual(captures[0][1]['marker_time'],.37)
