"""Synthetic Winspiro records; no real patient database in the test suite."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
import struct
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app import db
from app.study_transfer import (TransferCancelled,TransferError,import_studies,export_studies,
                                read_package,scan_folder,materialize,validate)
from app.winspiro_import import CATALOG,convert_tables,read_winspiro,_exact_memo,_read_table


def tables():
    day=(datetime(2024,6,17)-datetime(1899,12,30)).days
    t={'Subjects':[dict(ID_Subject=10,SubjectCode='WSP-TEST',SubjectSurname='Sintético',
        SubjectName='Paciente',BirthDate=29221,Sex=0)],
       'Visits':[dict(ID_Visit=20,ID_Subject=10,HEIGHT=175.,WEIGHT=80.,MedicalReport='Informe original.')],
       'Sessions':[dict(ID_Session=30,ID_Visit=20,SessionDate=day,SessionTime=.5,SessionNote='Nota de sesión.',BestTrialID=1)],
       'Trials':[],'TrialsParameters':[],'TrialsCurves':[],'SessionPredicted':[],
       'ParametersList_ENG':[dict(ID_Parameter=i,ParameterName=name) for i,name in CATALOG.items()],
       'Devices':[dict(ID_Device=1,ID_DeviceType=194,DeviceSerial='SYNTHETIC',DeviceSwVersion='1.9')],
       'DevicesType':[dict(ID_DeviceType=194,DeviceTypeName='Minispir II')]}
    for tid,kind,phase in ((1,0,0),(2,0,1),(3,1,0),(4,2,1),(5,0,1),(6,4,0)):
        t['Trials'].append(dict(ID_Trial=tid,ID_Session=30,ID_TrialType=kind,PrePost=phase,
            PStep=2 if tid==5 else phase,TrialDate=day,TrialTime=.5+tid/86400,
            ID_Device=1,QualityCode='NNYY',Acceptable=1,BestOrder=0))
        metrics={1:3.2,2:2.5,3:6.,5:2.4,6:5.,10:78.1,16:40.} if kind==0 else (
            {23:4.,24:3.9,25:2.8,26:4.,27:1.2,28:.5} if kind==1 else {35:100.8})
        for key,value in metrics.items():
            t['TrialsParameters'].append(dict(ID_Trial=tid,ID_Parameter=key,MeasuredValue=value,PredictedValue=0.))
        if kind==0:
            raw=bytes([5,40,70,50,20,0]+[20]*70+[0,1,2])
            curve=dict(Step=.05,AmpliFlusso=.0627,EXPStart=0,INSPStart=6,VTStart=76,CurvePoints=raw)
        else:
            interval=108 if kind==1 else 20
            raw=b'\x40'+interval.to_bytes(2,'big')+b''.join(b'\x20'+n.to_bytes(2,'big') for n in (5000,5100,4900))
            curve=dict(Step=interval/1000,AmpliFlusso=0.,EXPStart=3,INSPStart=0,VTStart=0,CurvePoints=raw)
        t['TrialsCurves'].append(dict(ID_Trial=tid,**curve))
    for key,pred,lln in ((1,5.,3.),(2,4.,2.),(10,80.,70.),(26,5.2,3.2),(35,120.,None)):
        t['SessionPredicted'].append(dict(ID_Session=30,ID_Parameter=key,PredictedValue=pred,LLNvalue=lln,
            zScoreFormula="__import__('os').system('invalid')"))
    return t


class WinspiroImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        p=patch.object(db,'DB_PATH',Path(self.tmp.name)/'neumoflow.db');p.start();self.addCleanup(p.stop)
        db.init_db()

    def study(self,t=None):
        found,errors=convert_tables(t or tables(),'synthetic.wdb','a'*64)
        self.assertEqual(errors,[])
        self.assertEqual(len(found),1)
        return found[0]

    def test_original_metrics_dates_phases_notes_curves_and_review_status(self):
        t=tables();original=deepcopy(t);s=self.study(t)
        self.assertEqual(t,original)
        self.assertEqual(s.session['created_at'],'2024-06-17T12:00:00')
        self.assertEqual(s.maneuvers[0]['created_at'],'2024-06-17T12:00:01')
        self.assertEqual(s.patient['sex'],'M');self.assertEqual(s.patient['ethnicity'],'')
        self.assertIn('Informe original.',s.session['notes'])
        self.assertEqual([m['phase'] for m in s.maneuvers],['pre','post'])
        self.assertEqual(s.maneuvers[0]['fvc'],3.2);self.assertEqual(s.maneuvers[0]['bev'],.04)
        self.assertAlmostEqual(s.maneuvers[0]['fev1_fvc'],.781)
        self.assertTrue(all(m['review_status']=='accepted' and m['accepted']==1 for m in s.maneuvers))
        self.assertTrue(all(m['included']==1 for m in s.respiratory))
        from app.fvc_display import display_curves
        fv,vt=display_curves(json.loads(s.maneuvers[0]['processing_json']))
        self.assertLess(min(p[1] for p in fv),0.)
        self.assertEqual(vt[-1],[5.,3.2,0.])
        svc=json.loads(s.respiratory[0]['result_json'])
        self.assertEqual(svc['svc'],4.);self.assertEqual(svc['ic'],2.8)
        self.assertAlmostEqual(svc['acq_curve'][2][1],1.)
        from app.respiratory_display import volume_time_curve
        self.assertEqual(volume_time_curve(svc['acq_curve'],'winspiro-volume')[2][1],-1.)
        mvv=json.loads(s.respiratory[1]['result_json'])
        self.assertEqual(mvv['mvv'],100.8);self.assertIsNone(mvv['interval_seconds'])
        self.assertEqual(len(json.loads(s.session['source_json'])['omitted_trials']),2)

    def test_original_references_survive_missing_demographics_without_executing_formulas(self):
        from app.reference_values import gli2012_for_maneuver,respiratory_references
        from app.reference_policy import reference_label,reference_description
        s=self.study();values={'fvc':3.2,'fev1_fvc':.781,'svc':4.,'mvv':100.8}
        patient={**s.patient,'sex':'','birth_date':'','height_cm':None}
        refs=gli2012_for_maneuver(patient,s.session,values)
        self.assertEqual(refs['fvc']['predicted'],5.);self.assertEqual(refs['fvc']['lln'],3.)
        self.assertEqual(refs['fvc']['percent'],64.);self.assertIsNone(refs['fvc']['zscore'])
        self.assertAlmostEqual(refs['fev1_fvc']['lln'],.7)
        extra=respiratory_references(patient,s.session,values)
        self.assertEqual(extra['svc']['predicted'],5.2);self.assertEqual(extra['mvv']['predicted'],120.)
        self.assertEqual(reference_label(s.session),'Winspiro original')
        self.assertIn('Winspiro',reference_description(s.session))
        self.assertEqual(respiratory_references({**patient,'no_btps':1},s.session,values),{})

    def test_unmarked_trials_stay_excluded_regardless_of_rank_or_quality_code(self):
        for mark in (0,None,2,'1','missing'):
            with self.subTest(mark=mark):
                t=tables()
                t['Sessions'][0]['BestTrialID']=0
                for trial in t['Trials']:
                    if mark=='missing':trial.pop('Acceptable')
                    else:trial['Acceptable']=mark
                    trial['BestChoosen']=0;trial['BestOrder']=0;trial['QualityCode']='YYYY'
                s=self.study(t)
                self.assertTrue(all(m['accepted']==0 and m['review_status']=='pending' for m in s.maneuvers))
                self.assertTrue(all(m['included']==0 for m in s.respiratory))
        t=tables()
        t['Sessions'][0]['BestTrialID']=0
        for trial in t['Trials']:trial['Acceptable']=int(trial['ID_Trial'] in (2,3))
        s=self.study(t)
        self.assertEqual([(m['phase'],m['accepted']) for m in s.maneuvers],[('pre',0),('post',1)])
        self.assertEqual([(m['kind'],m['included']) for m in s.respiratory],[('svc',1),('mvv',0)])
        sid=import_studies([s])['session_ids'][s.uid]
        self.assertEqual([m['accepted'] for m in db.list_maneuvers_for_session(sid)],[0,1])
        self.assertEqual([m['included'] for m in db.list_respiratory_measurements(sid)],[1,0])

    def test_acceptable_or_best_includes_all_types_and_preserves_original_marks(self):
        t=tables()
        t['Sessions'][0].update(BestTrialID=2,VCBestTrialID=3,MVVBestTrialID=4)
        for trial in t['Trials']:trial['Acceptable']=0
        t['Trials'][0]['Acceptable']=1
        s=self.study(t)
        self.assertEqual([m['accepted'] for m in s.maneuvers],[1,1])
        self.assertEqual([m['included'] for m in s.respiratory],[1,1])
        self.assertEqual(json.loads(s.maneuvers[1]['processing_json'])['original_trial']['Acceptable'],0)
        t['Sessions'][0].update(BestTrialID=0,VCBestTrialID=0,MVVBestTrialID=0)
        for trial in t['Trials']:
            trial['Acceptable']=0;trial['BestChoosen']=int(trial['ID_Trial'] in (1,3,4))
        s=self.study(t)
        self.assertEqual([m['accepted'] for m in s.maneuvers],[1,0])
        self.assertEqual([m['included'] for m in s.respiratory],[1,1])
        sid=import_studies([s])['session_ids'][s.uid]
        self.assertEqual([m['accepted'] for m in db.list_maneuvers_for_session(sid)],[1,0])
        self.assertEqual([m['included'] for m in db.list_respiratory_measurements(sid)],[1,1])

    def test_transaction_duplicates_export_roundtrip_and_identity_collision(self):
        s=self.study();result=import_studies([s]);sid=result['session_ids'][s.uid]
        self.assertEqual(result['imported'],1)
        self.assertEqual(import_studies([s])['skipped'],1)
        path=Path(self.tmp.name)/'roundtrip.espiro';export_studies(path,[sid])
        reread=read_package(path)[0]
        self.assertEqual(reread.session,s.session);self.assertEqual(reread.maneuvers,s.maneuvers)
        self.assertEqual(reread.respiratory,s.respiratory)
        # Same source database after new trials: stable patient/study identities.
        other=self.study();self.assertEqual(other.uid,s.uid)
        changed=deepcopy(s);changed.patient['transfer_uid']='different-source';changed.patient['last_name']='Otra persona'
        with self.assertRaisesRegex(TransferError,'otra identidad'):import_studies([changed])

    def test_unknown_curve_is_retained_but_not_invented_and_invalid_catalog_or_relations_fail(self):
        t=tables();t['TrialsCurves'][0]['CurvePoints']=b'unsupported'
        s=self.study(t);params=json.loads(s.maneuvers[0]['processing_json'])
        self.assertNotIn('winspiro_drawing',params)
        self.assertIn('base64',params['original_curves'][0]['CurvePoints'])
        self.assertEqual(s.maneuvers[0]['fvc'],3.2)
        self.assertTrue(any('Curva FVC' in w for w in s.warnings))
        for change in ('catalog','relation'):
            t=tables()
            if change=='catalog':t['ParametersList_ENG'][0]['ParameterName']='other'
            else:t['Trials'][0]['ID_Session']=999
            with self.assertRaises(ValueError):convert_tables(t,'bad.wdb','a'*64)
        s=self.study();p=json.loads(s.maneuvers[0]['processing_json']);p['winspiro_drawing']['volume_time']=[[1.,2.],[0.,3.]]
        s.maneuvers[0]['processing_json']=json.dumps(p)
        with self.assertRaisesRegex(TransferError,'Tiempos Winspiro'):validate(s)

    def test_read_only_snapshot_preview_cancellation_and_lock_detection(self):
        source=Path(self.tmp.name)/'test.wdb';source.write_bytes(b'\0'*4+b'Standard Jet DB\0'+b'\0'*128)
        before=hashlib.sha256(source.read_bytes()).hexdigest();t=tables()
        class Parser:
            def __init__(self,path):
                self.catalog=t
                if Path(path)==source:raise AssertionError('Must parse a private snapshot')
            def get_table(self,name):
                rows=t[name]
                return SimpleNamespace(parse=lambda:{key:[r.get(key) for r in rows] for key in rows[0]} if rows else {})
        with patch('access_parser.AccessParser',Parser),patch.object(hashlib,'file_digest',
                side_effect=AssertionError('No disponible en Python 3.10'),create=True):
            studies,errors=scan_folder(source,spool=True)
            self.assertEqual(errors,[]);self.assertEqual(len(studies),1)
            self.assertEqual(materialize(studies[0]).maneuvers[0]['fvc'],3.2)
            self.assertEqual(db.list_patients(),[])
            with self.assertRaises(TransferCancelled):scan_folder(source,cancelled=lambda:True)
            with self.assertRaises(TransferCancelled):read_winspiro(source,cancelled=lambda:True)
        from construct import ConstructError
        with patch('access_parser.AccessParser',side_effect=ConstructError('archivo incompleto')):
            studies,errors=scan_folder(source)
            self.assertEqual(studies,[])
            self.assertIn('No se pudo leer',errors[0][1])
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),before)
        source.with_suffix('.ldb').touch()
        with self.assertRaisesRegex(TransferError,'Cerrá Winspiro'):read_winspiro(source)

    def test_jet_long_fields_are_bounded_by_declared_length_and_reject_broken_chains(self):
        table=SimpleNamespace(_get_overflow_record=lambda ptr:b'curve'+b'other-field-data',version=4)
        descriptor=struct.pack('<III',0x40000000|5,123,0)
        self.assertEqual(_exact_memo(table,descriptor,True),b'curve')
        inline=struct.pack('<III',0x80000000|3,0,0)+b'abcEXTRA'
        self.assertEqual(_exact_memo(table,inline,True),b'abc')
        chunks={1:struct.pack('<I',2)+b'ab',2:struct.pack('<I',0)+b'cd'}
        table._get_overflow_record=chunks.get
        self.assertEqual(_exact_memo(table,struct.pack('<III',4,1,0),True),b'abcd')
        with self.assertRaises(ValueError):_exact_memo(table,struct.pack('<III',5,1,0),True)
        table._get_overflow_record=lambda ptr:struct.pack('<I',ptr)+b'a'
        with self.assertRaisesRegex(ValueError,'circular'):_exact_memo(table,struct.pack('<III',3,1,0),True)

    def test_jet_byte_codes_keep_unsigned_values_without_altering_signed_long_fields(self):
        columns={'ProtocolType':[-1,0,-128],'Other':[-1,0,-128]}
        table=SimpleNamespace(columns={0:SimpleNamespace(type=2,col_name_str='ProtocolType'),
                                      1:SimpleNamespace(type=4,col_name_str='Other')},parse=lambda:columns)
        result=_read_table(SimpleNamespace(get_table=lambda name:table),'Trials')
        self.assertEqual(result['ProtocolType'],[255,0,128])
        self.assertEqual(result['Other'],[-1,0,-128])

    def test_preview_ui_and_opened_study_keep_native_results_and_pdf(self):
        from PySide6.QtCore import QThread,Qt
        from PySide6.QtWidgets import QApplication
        from app.transfer_dialog import TransferDialog
        from app.main_window import MainWindow
        from app.fvc_display import display_curves
        from test_support import loaded_pdf
        qt=QApplication.instance() or QApplication([])
        study=self.study()
        dialog=TransferDialog()
        try:
            dialog.items=[study];dialog.errors=[];dialog.fill_table();dialog.table.selectRow(0)
            self.assertEqual(dialog.table.item(0,5).text(),'Winspiro')
            self.assertIn('Aceptable o Mejor activa Incluir',dialog.details.toPlainText())
            self.assertTrue(dialog.winspiro_button.isEnabled())
        finally:dialog.close()
        sid=import_studies([study])['session_ids'][study.uid]
        for record in db.list_maneuvers_for_session(sid):
            db.update_maneuver_status(record['id'],'accepted')
            db.set_print_selected(sid,record['phase'],record['id'])
        for record in db.list_respiratory_measurements(sid):db.include_respiratory_measurement(record['id'],True)
        before=db.list_respiratory_measurements(sid)
        with patch.object(QThread,'start'),patch('usb.core.find',side_effect=AssertionError('Import should not enumerate USB')):
            w=MainWindow()
            try:
                w.load_study(sid);w.show_summary()
                self.assertIn('Winspiro',w.summary_reference_note.text())
                self.assertEqual(w.predicted_values['fvc'],5.)
                self.assertEqual(w.summary_table.item(0,2).text(),'3.20')
                self.assertEqual(w.summary_table.item(0,4).text(),'-')
                expected=display_curves(json.loads(study.maneuvers[0]['processing_json']))
                self.assertEqual(w.summary_flow_volume_chart.curves[0],expected[0])
                w.svc_page.load();w.svc_page.table.selectRow(0)
                self.assertTrue(w.svc_page.adjust_reference.isEnabled())
                path=Path(self.tmp.name)/'winspiro.pdf';w.export_report_pdf(path)
                with loaded_pdf(path) as pdf:
                    text='\n'.join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
                    self.assertGreaterEqual(pdf.pageCount(),3)
                    for phrase in ('Winspiro','SVC','MVV','100.80','5.00','Informe original.'):
                        self.assertIn(phrase,text)
                self.assertEqual(db.list_respiratory_measurements(sid),before)
            finally:w._device_requested=False;w.close()


if __name__=='__main__':unittest.main()
