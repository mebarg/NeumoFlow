import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import unittest

from PySide6.QtGui import QColor, QImage, QPainter, QPalette
from PySide6.QtWidgets import QApplication
from app.report import SpirometryReportRenderer


class HeaderPrintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def test_patient_identification_has_two_columns_and_a_larger_bold_datetime(self):
        class RecordingPainter(QPainter):
            def drawText(self,*args):
                calls.append((args[0],args[-1],self.font().pointSizeF(),self.font().bold()))
                return super().drawText(*args)
        calls=[];image=QImage(800,250,QImage.Format_ARGB32);image.fill(0xffffffff)
        painter=RecordingPainter(image)
        renderer=SpirometryReportRenderer({'patient':{'first_name':'Paciente','last_name':'Prueba','dni':'TEST'},
            'session':{'weight_kg':75.,'height_cm':175.},'age':'47 años','sex':'Masculino',
            'study_datetime':'03/12/2026 14:00','birth_date':'01/01/1979','reference_label':'GLI-2012'})
        renderer.scale=1.
        try:renderer._draw_patient_block(painter,10,10,780)
        finally:painter.end()
        by_text={text:(rect,size,bold) for rect,text,size,bold in calls}
        date=by_text['03/12/2026 14:00']
        self.assertTrue(date[2]);self.assertGreater(date[1],by_text['Paciente Prueba'][1])
        self.assertEqual(date[0].center().y(),by_text['Paciente:'][0].center().y())
        self.assertGreater(date[0].left(),by_text['Sexo:'][0].left())
        self.assertNotIn('Fecha Nac.:',by_text);self.assertNotIn('Ref.:',by_text)
        for left,right in (('Paciente:','Sexo:'),('DNI:','Peso:'),('Edad:','Altura:')):
            self.assertEqual(by_text[left][0].y(),by_text[right][0].y())
            self.assertEqual(by_text[left][0].x(),by_text['Paciente:'][0].x())
            self.assertEqual(by_text[right][0].x(),by_text['Sexo:'][0].x())
            self.assertGreater(by_text[right][0].x(),by_text[left][0].x())

    def test_header_default_prints_dark_in_dark_theme_and_keeps_explicit_color(self):
        previous=self.qt.palette()
        dark=QPalette(previous)
        dark.setColor(QPalette.Text,QColor('#ffffff'))
        dark.setColor(QPalette.WindowText,QColor('#ffffff'))
        self.qt.setPalette(dark)
        try:
            image=QImage(800,150,QImage.Format_ARGB32)
            image.fill(0xffffffff)
            painter=QPainter(image)
            renderer=SpirometryReportRenderer({'title':'Informe',
                'header_html':'<p style="font-size:24pt;font-weight:700">ENCABEZADO</p>'
                              '<p><span style="color:#b91c1c">Texto con color configurado</span></p>'})
            renderer.scale=1.
            renderer._draw_header(painter,10,10,780)
            painter.end()
            pixels=[image.pixelColor(x,y) for y in range(image.height()) for x in range(image.width())]
            self.assertGreater(sum(c.red()<80 and c.green()<80 and c.blue()<80 for c in pixels),100)
            self.assertGreater(sum(c.red()>120 and c.green()<80 and c.blue()<80 for c in pixels),20)
        finally:
            self.qt.setPalette(previous)

    def test_equipment_labels_use_capture_metadata_and_never_guess_a_missing_model(self):
        from app.report_metadata import equipment_label
        self.assertEqual(equipment_label([{'device':{'driver_id':'cpfs-d'}}]),'CPFS/D')
        self.assertEqual(equipment_label([{'device':{'driver_id':'mir-minispir-ii','name':'MIR · en validación'}}]),'MIR MiniSpir II')
        legacy = {'device': {'driver_id': 'mir-spirobank-ii', 'name': 'MIR Spirobank II'}}
        self.assertEqual(equipment_label([legacy]), 'MIR Spirobank II New')
        self.assertEqual(equipment_label([{}]),'No registrado')
        self.assertEqual(equipment_label([{'device':{'driver_id':'cpfs-d'}},{'device':{'driver_id':'mir-minispir-ii'}}]),'CPFS/D / MIR MiniSpir II')


if __name__=='__main__':unittest.main()
