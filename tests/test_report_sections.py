"""Printed FVC/SVC/MVV separation, actual PDF pages and PRE/POST grouping."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread,QSize
from PySide6.QtWidgets import QApplication
from app import db
from app.main_window import MainWindow
from app.reference_policy import snapshot,RECOMMENDED,VOLUMES,ITS
from app.study_transfer import import_studies
from test_study_transfer import fixture
from test_support import loaded_pdf


@contextmanager
def report_window(folder,fvc=True,svc=True,mvv=True,post=True,paper='A4'):
    from test_mir_svc import acquire as svc_acquire,PROFILE,IVC
    from test_mir_mvv import acquire as mvv_acquire
    with patch.object(db,'DB_PATH',Path(folder)/'report.db'),patch.object(QThread,'start'),patch('usb.core.find',return_value=None):
        db.init_db()
        study=fixture();study.patient.update(first_name='Paciente',last_name='Sintético',dni='INFORME-PRUEBA')
        study.session['source_json']=json.dumps({'reference_policy':snapshot(
            {**RECOMMENDED,'svc':VOLUMES,'ic':VOLUMES,'erv':VOLUMES,'mvv':ITS},'caucasian')})
        if not fvc:study.maneuvers=[]
        import_studies([study]);pid=db.list_patients()[0]['id'];sid=db.list_sessions_for_patient(pid)[0]['id']
        db.set_setting('report_paper_size',paper)
        db.set_setting('report_header_html','<p style="font-size:15pt;font-weight:700">CENTRO DE PRUEBA</p>')
        for kind,enabled in (('svc',svc),('mvv',mvv)):
            if not enabled:continue
            if kind=='svc':
                records=[svc_acquire(Path(folder)/'svc',fixture=PROFILE,patient=True)[0],
                         svc_acquire(Path(folder)/'ivc',fixture=IVC,patient=True)[0]]
            else:records=[mvv_acquire(Path(folder)/'mvv',patient=True)]
            for phase in (('pre','post') if post else ('pre',)):
                for record in records:
                    params=deepcopy(record.params)
                    if phase=='post':params[kind]*=1.05
                    db.save_respiratory_measurement(sid,kind,phase,params,record.samples)
        window=MainWindow()
        try:
            window.load_study(sid)
            window.summary_report_input.setPlainText('Informe de espirometría de prueba.')
            yield window,sid
        finally:window._device_requested=False;window.close()


class ReportSectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def test_each_available_test_has_its_own_page_without_blank_or_duplicate_phase_pages(self):
        for fvc,svc,mvv in ((True,False,False),(True,True,False),(True,False,True),
                            (True,True,True),(False,True,False),(False,False,True),(False,True,True)):
            with self.subTest(fvc=fvc,svc=svc,mvv=mvv),TemporaryDirectory() as folder,report_window(folder,fvc,svc,mvv) as (w,sid):
                before=db.list_respiratory_measurements(sid)
                path=Path(folder)/'report.pdf';w.export_report_pdf(path)
                with loaded_pdf(path) as pdf:
                    self.assertEqual(pdf.pageCount(),sum((fvc,svc,mvv)))
                    texts=[pdf.getAllText(i).text() for i in range(pdf.pageCount())]
                    for page in range(pdf.pageCount()):
                        image=pdf.render(page,QSize(595,842))
                        dark=sum(image.pixelColor(x,y).lightness()<100 for y in range(14,43) for x in range(30,300))
                        self.assertGreater(dark,100,'El encabezado debe verse, además de existir en el texto del PDF')
                for text in texts:
                    self.assertIn('CENTRO DE PRUEBA',text)
                    self.assertIn('INFORME-PRUEBA',text)
                    self.assertIn('Paciente Sintético',text)
                    self.assertIn('PRE',text)
                report='Informe de espirometría de prueba.'
                self.assertIn(report,texts[-1])
                self.assertEqual(sum(text.count(report) for text in texts),1)
                for text in texts[:-1]:self.assertNotIn(report,text)
                index=0
                if fvc:
                    self.assertIn('FVC - Espirometría',texts[0])
                    self.assertIn('FEV1',texts[0]);self.assertNotIn('SVC (L)',texts[0]);self.assertNotIn('MVV (L/min)',texts[0])
                    index+=1
                if svc:
                    self.assertIn('Capacidad vital lenta',texts[index])
                    self.assertIn('SVC (L)',texts[index]);self.assertIn('IC (L)',texts[index])
                    self.assertIn('POST',texts[index]);self.assertNotIn('MVV (L/min)',texts[index])
                    self.assertNotIn('FEV1',texts[index]);index+=1
                if mvv:
                    self.assertIn('Ventilación voluntaria máxima',texts[index])
                    self.assertIn('MVV (L/min)',texts[index]);self.assertIn('POST',texts[index])
                    self.assertNotIn('VT',texts[index]);self.assertNotIn('FR (',texts[index])
                    self.assertNotIn('SVC (L)',texts[index]);self.assertNotIn('FEV1',texts[index])
                self.assertEqual(db.list_respiratory_measurements(sid),before)

    def test_identification_alignment_and_header_spacing_match_all_three_pdf_pages(self):
        with TemporaryDirectory() as folder,report_window(folder) as (w,_):
            from app.report import SpirometryReportRenderer
            draw_title=SpirometryReportRenderer._draw_test_title
            origins=[]
            def record_title(renderer,painter,x,y,width,title):
                origins.append((x,y,width))
                return draw_title(renderer,painter,x,y,width,title)
            path=Path(folder)/'header-layout.pdf'
            with patch.object(SpirometryReportRenderer,'_draw_test_title',record_title):w.export_report_pdf(path)
            self.assertEqual(len(origins),3)
            for origin in origins[1:]:
                for value,expected in zip(origin,origins[0]):self.assertAlmostEqual(value,expected,delta=.1)
            headings=[]
            with loaded_pdf(path) as pdf:
                self.assertEqual(pdf.pageCount(),3)
                for page in range(3):
                    text=pdf.getAllText(page).text()
                    self.assertNotIn('Fecha Nac.',text);self.assertNotIn('Ref.:',text)
                    self.assertNotIn('15/02/1980',text)
                    def bounds(label):
                        self.assertIn(label,text)
                        return pdf.getSelectionAtIndex(page,text.index(label),len(label)).boundingRectangle()
                    fields={label:bounds(label) for label in ('Paciente:','DNI:','Edad:','Sexo:','Peso:','Altura:')}
                    for left,right in (('Paciente:','Sexo:'),('DNI:','Peso:'),('Edad:','Altura:')):
                        # PDFium glyph boxes have font-dependent bearings and
                        # integer rounding on both axes (Qt 6.8 / 6.11).
                        # test_report_header checks exact drawing rectangles;
                        # these bounds describe the extracted glyphs.
                        self.assertAlmostEqual(fields[left].top(),fields[right].top(),delta=1.2)
                        self.assertAlmostEqual(fields[left].left(),fields['Paciente:'].left(),delta=1.2)
                        self.assertAlmostEqual(fields[right].left(),fields['Sexo:'].left(),delta=1.2)
                        self.assertGreater(fields[right].left(),fields[left].left()+100)
                    date=bounds(w._report_payload()['study_datetime'])
                    self.assertGreater(date.height(),fields['Paciente:'].height())
                    self.assertAlmostEqual(date.center().y(),fields['Paciente:'].center().y(),delta=2.)
                    self.assertGreater(date.left(),fields['Sexo:'].left()+80)
                    title=('FVC - Espirometría','SVC - Capacidad vital lenta','MVV - Ventilación voluntaria máxima')[page]
                    headings.append((bounds('CENTRO DE PRUEBA').top(),date.top(),fields['Paciente:'].top(),bounds(title).top()))
            for header in headings[1:]:
                for index,(value,expected) in enumerate(zip(header,headings[0])):
                    # Qt 6.8 glyph bounds for FVC/SVC/MVV differ by one point,
                    # although their drawing rectangles have the same origin.
                    self.assertAlmostEqual(value,expected,delta=1.2 if index==3 else .1)

    def test_excluded_and_incomplete_trials_do_not_generate_pages(self):
        with TemporaryDirectory() as folder,report_window(folder,svc=False,mvv=False) as (w,sid):
            from test_mir_svc import acquire,PROFILE
            result=acquire(Path(folder)/'excluded',fixture=PROFILE)[0]
            mid=db.save_respiratory_measurement(sid,'svc','pre',result.params,result.samples)
            db.include_respiratory_measurement(mid,False)
            db.save_respiratory_measurement(sid,'mvv','pre',dict(measurement_type='mvv',mvv=None,acq_curve=[]),[])
            w.refresh_summary_page();path=Path(folder)/'excluded.pdf';w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:self.assertEqual(pdf.pageCount(),1)
            self.assertEqual(w._report_payload()['respiratory_pages'],[])

    def test_missing_svc_reference_is_explicit_without_fvc_model_or_empty_reference_sentence(self):
        for source in (None,json.dumps({'reference_policy':snapshot(RECOMMENDED,'caucasian')})):
            with self.subTest(source=source),TemporaryDirectory() as folder,report_window(folder,fvc=False,mvv=False) as (w,sid):
                with db.connect() as conn:conn.execute('UPDATE sessions SET source_json=? WHERE id=?',(source,sid))
                w.load_study(sid)
                page=w._report_payload()['respiratory_pages'][0]
                self.assertEqual(page['reference_label'],'Sin referencia')
                self.assertEqual(page['reference'],'')
                path=Path(folder)/'without-reference.pdf';w.export_report_pdf(path)
                with loaded_pdf(path) as pdf:
                    self.assertEqual(pdf.pageCount(),1)
                    text=pdf.getAllText(0).text()
                    self.assertIn('sin referencia',' '.join(text.split()).lower())
                    self.assertNotIn('Referencias: .',text)
                    self.assertNotIn('GLI-2012',text)

    def test_pre_only_and_letter_legal_have_three_pages_with_complete_notes(self):
        for paper in ('A4','Letter','Legal'):
            with self.subTest(paper=paper),TemporaryDirectory() as folder,report_window(folder,post=False,paper=paper) as (w,_):
                path=Path(folder)/'report.pdf';w.export_report_pdf(path)
                with loaded_pdf(path) as pdf:
                    self.assertEqual(pdf.pageCount(),3)
                    for page in (1,2):
                        text=pdf.getAllText(page).text()
                        self.assertNotIn('liberación clínica',text)
                        self.assertIn('Equipo: MIR MiniSpir II',text)
                        self.assertIn('mayor',text)

    def test_long_report_starts_after_all_tests_and_continues_without_losing_text(self):
        with TemporaryDirectory() as folder,report_window(folder) as (w,_):
            text='INICIO-INFORME\n'+'\n'.join(f'Observación {i:03d}: descripción del estudio para comprobar la continuidad del informe.' for i in range(100))+'\nFIN-INFORME'
            w.summary_report_input.setPlainText(text)
            path=Path(folder)/'long-report.pdf';w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                self.assertGreater(pdf.pageCount(),3)
                pages=[pdf.getAllText(i).text() for i in range(pdf.pageCount())]
                for page in pages:
                    self.assertIn('Equipo:',page);self.assertIn('NeumoFlow',page)
            self.assertNotIn('INICIO-INFORME','\n'.join(pages[:2]))
            self.assertIn('INICIO-INFORME',pages[2]);self.assertIn('FIN-INFORME',pages[-1])
            combined='\n'.join(pages)
            self.assertEqual(combined.count('INICIO-INFORME'),1)
            for i in range(100):self.assertEqual(combined.count(f'Observación {i:03d}:'),1)

    def test_full_svc_table_and_final_report_fit_on_one_letter_page(self):
        with TemporaryDirectory() as folder,report_window(folder,fvc=False,mvv=False,paper='Letter') as (w,_):
            path=Path(folder)/'svc-letter.pdf';w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                self.assertEqual(pdf.pageCount(),1)
                text=pdf.getAllText(0).text()
                self.assertIn('TI/Ttot SVC',text)
                self.assertNotIn('liberación clínica',text)
                self.assertIn('Equipo: MIR MiniSpir II',text)
                self.assertIn('Informe de espirometría de prueba.',text)

    def test_small_footer_uses_stored_model_and_version_without_validation_or_usb_trace(self):
        from app import __version__
        from app.devices.mir import MiniSpirDriver
        from test_mir_patient import operations,acquire
        from test_mir_validation_20261130 import RecordedUSB
        from test_mir_driver import Clock
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            usb,clock=RecordedUSB(operations()),Clock()
            driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'fvc.jsonl')
            try:
                driver.open();driver.prepare(lambda _:None);result=acquire(driver,usb)
            finally:driver.close()
            with db.connect() as conn:conn.execute('DELETE FROM maneuvers WHERE session_id=?',(sid,))
            mid=db.save_maneuver(sid,result.params,result.samples)
            db.set_print_selected(sid,'pre',mid);w.load_study(sid)
            before=[dict(r) for r in db.list_maneuvers_for_session(sid)]
            self.assertIn('validation_notice',json.loads(before[0]['processing_json']))
            # The selected controller is CPFS, while the saved maneuvers are MIR.
            self.assertEqual(w.driver_id,'cpfs-d')
            path=Path(folder)/'footer.pdf';w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                self.assertEqual(pdf.pageCount(),3)
                for page in range(3):
                    text=pdf.getAllText(page).text()
                    for forbidden in ('en validación','liberación clínica','firmware','correcciones','C07416','BTPS'):
                        self.assertNotIn(forbidden,text)
                    for token in ('Equipo: MIR MiniSpir II','NeumoFlow '+__version__,'Referencias:'):
                        self.assertEqual(text.count(token),1)
                        rect=pdf.getSelectionAtIndex(page,text.index(token),len(token)).boundingRectangle()
                        self.assertGreater(rect.top(),pdf.pagePointSize(page).height()*.85)
                        self.assertLess(rect.bottom(),pdf.pagePointSize(page).height()-20)
                        date=w._report_payload()['study_datetime']
                        date_rect=pdf.getSelectionAtIndex(page,text.index(date),len(date)).boundingRectangle()
                        self.assertLess(rect.height(),date_rect.height())
                        right_margin=w._report_payload()['margin_right_mm']
                        right_limit=pdf.pagePointSize(page).width()-(right_margin+2)*72/25.4
                        self.assertLessEqual(date_rect.right(),right_limit+1.)
                        if token.startswith('NeumoFlow'):self.assertLessEqual(rect.right(),right_limit+1.)
                    refs=('FVC: GLI Global 2022','SVC: GLI 2021 volúmenes','MVV: ITS/Breeze')
                    self.assertIn(refs[page],text)
            self.assertEqual([dict(r) for r in db.list_maneuvers_for_session(sid)],before)
