from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.interpretation import generate_report
from test_interpretation import PATIENT,SESSION


def row(kind,value,phase='pre',**result):
    return dict(kind=kind,phase=phase,included=True,result={kind:value,**result})


def refs(*args):
    return {'svc':{'predicted':5.,'lln':3.,'zscore':-1.},
            'mvv':{'predicted':120.,'lln':None,'zscore':None}}


class RespiratoryInterpretationTests(unittest.TestCase):
    def report(self,rows,patient=PATIENT,provider=refs):
        return generate_report(patient,SESSION,[],respiratory_records=rows,
                               respiratory_reference_provider=provider)

    def test_cpfs_single_protocol_compares_svc_without_operator_direction_groups(self):
        rows=[row('svc',4.-i*.03,protocol='svc-single-v1',direction=direction)
              for i,direction in enumerate(('evc','ivc','evc'))]
        text=self.report(rows)
        self.assertIn('SVC: 3 maniobras incluidas',text)
        self.assertIn('SVC conservada',text)
        self.assertNotIn('EVC: 2',text);self.assertNotIn('IVC: 1',text)

    def test_svc_lower_limit_repeatability_and_no_restriction_diagnosis(self):
        for value,expected in ((3.,'SVC conservada'),(2.9,'No confirma restricción sin medir TLC')):
            text=self.report([row('svc',value),row('svc',value-.05),row('svc',value-.1)])
            self.assertIn(expected,text)
            self.assertIn('SVC - Capacidad vital lenta',text)
            self.assertNotIn('No hay maniobras seleccionadas',text)
            self.assertNotIn('GLI-2012 configurada',text)
        text=self.report([row('svc',3.)])
        self.assertIn('Conclusión SVC limitada',text)
        self.assertNotIn('SVC conservada',text)

    def test_directions_not_pooled_and_child_or_small_vc_limits(self):
        rows=[row('svc',4.,direction='evc'),row('svc',3.95,direction='evc'),row('svc',4.,direction='ivc')]
        self.assertIn('Conclusión SVC limitada',self.report(rows))
        rows=[row('svc',2.),row('svc',1.88),row('svc',1.87)]
        self.assertIn('SVC por debajo',self.report(rows))
        self.assertIn('Conclusión SVC limitada',self.report(rows,patient={**PATIENT,'birth_date':'2021-01-01'}))
        self.assertIn('repetir por variabilidad',self.report([row('svc',1.),row('svc',.89),row('svc',.88)]))

    def test_native_direction_values_and_mean_ic_match_summary_without_mutation(self):
        rows=[row('svc',4.,ivc=4.,direction='evc',ic=2.,erv=1.,vt=.5,device={'driver_id':'mir-minispir-ii'}),
              row('svc',3.95,ivc=3.95,direction='evc',ic=3.,device={'driver_id':'mir-minispir-ii'}),
              row('svc',3.9,ivc=3.9,direction='evc',ic=4.,device={'driver_id':'mir-minispir-ii'})]
        before=deepcopy(rows);text=self.report(rows)
        self.assertIn('IVC: 3 maniobras',text);self.assertNotIn('EVC: 3',text)
        self.assertIn('IC promedio 3.00 L',text);self.assertIn('ERV 1.00 L',text)
        self.assertEqual(rows,before)
        rows[0]['result']['plateau']=False
        self.assertIn('Conclusión SVC limitada',self.report(rows))

    def test_mvv_twenty_percent_boundary_no_arbitrary_normality_or_curve_interval(self):
        for other,expected in ((80.,'no superior al 20%'),(79.99,'Supera el 20%')):
            text=self.report([row('mvv',100.,curve_duration_s=10.82),row('mvv',other)])
            self.assertIn(expected,text)
            self.assertIn('83% del predicho',text)
            self.assertIn('sin LIN para establecer normalidad',text)
            self.assertNotIn('Intervalo analizado',text)
            self.assertNotIn('Frecuencia durante',text)
            self.assertNotIn('VT ',text)
        text=self.report([row('mvv',100.,interval_seconds=12.,frequency=70.)])
        self.assertIn('al menos dos maniobras',text)
        self.assertIn('Intervalo analizado MVV: 12.00 s',text)
        self.assertIn('70.0 min⁻¹',text)

    def test_exclusion_incomplete_values_and_no_reference(self):
        rows=[row('mvv',100.),{**row('mvv',900.),'included':False},row('mvv',None,mvv_estimate=500.)]
        text=self.report(rows,provider=lambda *args:{})
        self.assertIn('MVV 100.00 L/min',text);self.assertNotIn('900.00',text);self.assertNotIn('500.00',text)
        self.assertIn('sin referencia aplicable',text)
        self.assertIn('sin resultados completos incluidos',self.report([row('mvv',None)]))
        for invalid in (float('nan'),float('inf'),-2.,True):
            self.assertNotIn('MVV 100',self.report([row('mvv',invalid)]))
        text=self.report([row('svc',4.)],provider=lambda *args:{'svc':{'predicted':5.}})
        self.assertIn('sin LIN para establecer normalidad',text)
        self.assertNotIn('SVC conservada',text)

    def test_pre_post_changes_descriptive_and_syringe_not_interpreted(self):
        rows=[row('svc',4.),row('svc',4.4,'post'),row('mvv',100.),row('mvv',110.,'post')]
        text=self.report(rows)
        self.assertIn('SVC: +0.40 L (+10% respecto de PRE)',text)
        self.assertIn('MVV: +10.00 L/min (+10% respecto de PRE)',text)
        self.assertIn('Variaciones descriptivas',text)
        self.assertNotIn('Respuesta significativa según',text)
        self.assertNotIn('MVV 100',self.report(rows,patient={**PATIENT,'no_btps':True}))

    def test_saved_reference_policy_and_inclusion_are_applied_again_each_time(self):
        import json
        from app.reference_policy import snapshot,RECOMMENDED,VOLUMES,ITS
        from app.reference_values import respiratory_references
        session={**SESSION,'source_json':json.dumps({'reference_policy':snapshot(
            {**RECOMMENDED,'svc':VOLUMES,'ic':VOLUMES,'erv':VOLUMES,'mvv':ITS},'caucasian')})}
        rows=[row('svc',4.),row('mvv',100.)]
        expected=respiratory_references(PATIENT,session,{'svc':4.,'mvv':100.})
        text=generate_report(PATIENT,session,[],respiratory_records=rows)
        for kind,value in (('svc',4.),('mvv',100.)):
            from app.number_format import format_percent
            self.assertIn(f"{format_percent(value/expected[kind]['predicted']*100)}% del predicho",text)
        self.assertIn('SVC: GLI 2021 volúmenes',text)
        self.assertNotIn('FEV1:',text)
        rows[1]['included']=False
        self.assertNotIn('MVV - Ventilación',generate_report(PATIENT,session,[],respiratory_records=rows))


class AutomaticReportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_edit_accept_cancel_and_pdf_keep_all_sections_and_existing_notes(self):
        from PySide6.QtWidgets import QDialog,QTextEdit
        from test_report_sections import report_window
        from test_support import loaded_pdf
        from app import db
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            before=w.summary_report_input.toPlainText()
            def cancel(dialog):
                draft=dialog.findChild(QTextEdit).toPlainText()
                self.assertIn('SVC - Capacidad vital lenta',draft)
                self.assertIn('MVV - Ventilación voluntaria máxima',draft)
                self.assertNotIn('únicamente FVC',draft)
                return QDialog.Rejected
            with patch.object(QDialog,'exec',cancel):w.preview_auto_report()
            self.assertEqual(w.summary_report_input.toPlainText(),before)
            def accept(dialog):
                editor=dialog.findChild(QTextEdit)
                editor.setPlainText(editor.toPlainText()+'\nRevisado por el operador.')
                return QDialog.Accepted
            with patch.object(QDialog,'exec',accept):w.preview_auto_report()
            text=w.summary_report_input.toPlainText()
            self.assertTrue(text.startswith(before+'\n\n'))
            self.assertTrue(text.endswith('Revisado por el operador.'))
            path=Path(folder)/'automatic.pdf';w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                pages=[pdf.getAllText(i).text() for i in range(pdf.pageCount())]
            report='\n'.join(pages[2:])
            self.assertIn('SVC - Capacidad vital lenta',report)
            self.assertIn('MVV - Ventilación voluntaria máxima',report)
            self.assertIn('Revisado por el operador.',report)
            self.assertNotIn('BORRADOR DE', '\n'.join(pages[:2]))
            self.assertEqual(db.get_session(sid)['notes'],text)


if __name__=='__main__':unittest.main()
