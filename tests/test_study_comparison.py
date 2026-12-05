"""Stored two-visit comparisons: phase isolation, native signs and no writes."""
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from app import db
from app.study_comparison import comparison_study,difference,StudyComparisonDialog,COLORS


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        p=patch.object(db,'DB_PATH',Path(self.tmp.name)/'test.db');p.start();self.addCleanup(p.stop);db.init_db()
        self.pid=db.create_patient('Comparación','Prueba',birth_date='1980-01-01')
        self.a=db.create_session(self.pid);self.b=db.create_session(self.pid)
        with db.connect() as c:
            for sid,stamp in ((self.a,'2020-01-01T10:00:00'),(self.b,'2025-01-01T10:00:00')):
                c.execute('UPDATE sessions SET created_at=? WHERE id=?',(stamp,sid))

    def store(self,sid,value,phase='pre',status='accepted',driver='cpfs-d'):
        processing={'fvc':value,'fev1':value*.8,'acq_curve':[[0.,0.,0.],[1.,value,2.]],'vol_curve':[[0.,0.,0.],[1.,value,2.]]}
        mid=db.save_maneuver(sid,processing,[],phase=phase,review_status=status)
        for kind in ('svc','mvv'):
            db.save_respiratory_measurement(sid,kind,phase,{'measurement_type':kind,kind:value,
                'device':{'driver_id':driver},'acq_curve':[[0.,0.,0.],[1.,value,0.]]},[])
        return mid

    def test_included_curve_choice_summaries_native_signs_and_phase_gaps(self):
        self.store(self.a,3.)
        selected=self.store(self.b,4.,driver='mir-minispir-ii')
        self.store(self.b,99.,status='excluded')
        # Respiratory exclusions are independent of FVC quality decisions.
        for r in db.list_respiratory_measurements(self.b):
            if r['result'][r['kind']]==99.:db.include_respiratory_measurement(r['id'],False)
        db.set_print_selected(self.b,'pre',selected)
        with db.connect() as c:before='\n'.join(c.iterdump())
        with patch('app.devices.create_driver',side_effect=AssertionError('Comparison must not open USB')):
            a=comparison_study(self.pid,self.a,'pre');b=comparison_study(self.pid,self.b,'pre')
        self.assertEqual(a['values']['fvc'],3.);self.assertEqual(b['values']['fvc'],4.)
        self.assertEqual(b['curves']['fv'][-1][1],4.)
        self.assertEqual(b['curves']['svc'][-1][1],-4.)
        self.assertEqual(b['curves']['mvv'][-1][1],-4.)
        missing=comparison_study(self.pid,self.b,'post')
        self.assertTrue(all(v is None for v in missing['values'].values()))
        self.assertTrue(all(not v for v in missing['curves'].values()))
        with db.connect() as c:self.assertEqual('\n'.join(c.iterdump()),before)
        other=db.create_patient('Otro','Paciente',dni='OTHER')
        with self.assertRaises(ValueError):comparison_study(other,self.a,'pre')
        with db.connect() as c:
            # Only the explicitly created other patient differs from the snapshot.
            self.assertEqual(c.execute('SELECT COUNT(*) FROM sessions').fetchone()[0],2)
        self.assertEqual(difference('fvc',3.,4.),('+1.00','+33.3%'))
        self.assertEqual(difference('fev1_fvc',.7,.8),('+10.0 pp','+14.3%'))
        self.assertEqual(difference('mvv',0.,4.),('+4.00','–'))
        self.assertEqual(difference('svc',None,4.),('–','–'))

    def test_dialog_keeps_study_colors_when_one_phase_is_missing_and_clears_same_visit(self):
        from PySide6.QtWidgets import QApplication
        q=QApplication.instance() or QApplication([])
        self.store(self.a,3.);self.store(self.b,4.,phase='post')
        with db.connect() as c:before='\n'.join(c.iterdump())
        dialog=StudyComparisonDialog(self.pid,selected=[self.a,self.b]);self.addCleanup(dialog.close)
        self.assertEqual(len(dialog.charts['fv'].curves),1)
        self.assertEqual(dialog.charts['fv'].curve_colors,[COLORS[0]])
        dialog.phase.setCurrentIndex(1)
        self.assertEqual(dialog.charts['fv'].curve_colors,[COLORS[1]])
        self.assertIn('sin curva',dialog.legends['fv'].text())
        dialog.selectors[0].setCurrentIndex(dialog.selectors[0].findData(self.b))
        self.assertEqual(dialog.charts['fv'].curves,[])
        self.assertIn('diferentes',dialog.notice.text())
        with db.connect() as c:self.assertEqual('\n'.join(c.iterdump()),before)
