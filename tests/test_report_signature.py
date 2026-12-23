"""Signature image storage, per-PDF choice and final-page placement."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QSize,Qt
from PySide6.QtGui import QColor,QFont,QImage,QPainter,QPen
from PySide6.QtWidgets import QApplication,QCheckBox,QDialog,QVBoxLayout
from app import db,report_signature
from test_report_sections import report_window
from test_support import loaded_pdf


def signature_image():
    image=QImage(400,120,QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter=QPainter(image)
    painter.setPen(QPen(QColor('#c000c0'),4))
    painter.drawRect(3,3,393,113)
    painter.setPen(Qt.black);painter.setFont(QFont('Sans Serif',18))
    painter.drawText(image.rect(),Qt.AlignCenter,'FIRMA DE PRUEBA')
    painter.end()
    return image


def signature_bounds(image):
    image=image.convertToFormat(QImage.Format_RGBA8888)
    pixels=np.frombuffer(image.constBits(),dtype=np.uint8).reshape(
        image.height(),image.bytesPerLine()//4,4)[:,:image.width()]
    ys,xs=np.where((pixels[:,:,0]>150)&(pixels[:,:,1]<80)&(pixels[:,:,2]>150))
    return (int(xs.min()),int(ys.min()),int(xs.max()),int(ys.max())) if xs.size else None


class ReportSignatureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.qt=QApplication.instance() or QApplication([])

    def test_storage_preserves_transparency_and_invalid_images_stay_absent(self):
        original=signature_image()
        restored=report_signature.decode_image(report_signature.encode_image(original))
        self.assertEqual(restored.size(),original.size())
        self.assertEqual(restored.pixelColor(0,0).alpha(),0)
        for value in ('','invalid base64',None,'dGV4dA=='):
            self.assertTrue(report_signature.decode_image(value).isNull())
        with self.assertRaises(ValueError):report_signature.read_image('/no-such-signature-image.png')

    def test_upload_preview_saved_copy_and_removal(self):
        with TemporaryDirectory() as folder,report_window(folder,svc=False,mvv=False) as (w,sid):
            path=Path(folder)/'firma.png';signature_image().save(str(path))
            dialog=QDialog(w)
            dialog.selectedFiles=lambda:[str(path)]
            with patch('app.main_window.file_dialog',return_value=dialog),patch.object(QDialog,'exec',return_value=QDialog.Accepted):
                w.select_report_signature()
            self.assertFalse(w.report_signature_preview.pixmap().isNull())
            self.assertTrue(w.report_signature_default.isChecked())
            with patch('app.main_window.QMessageBox.information'):w.save_report_settings()
            path.unlink()
            self.assertFalse(report_signature.decode_image(db.get_setting(report_signature.IMAGE_SETTING)).isNull())
            self.assertEqual(db.get_setting(report_signature.NAME_SETTING),'firma.png')
            self.assertEqual(db.get_setting(report_signature.INCLUDE_SETTING),'1')
            from app.main_window import MainWindow
            reopened=MainWindow()
            try:
                self.assertFalse(reopened.report_signature_preview.pixmap().isNull())
                self.assertTrue(reopened.report_signature_default.isChecked())
            finally:reopened.close()
            w.clear_report_signature()
            with patch('app.main_window.QMessageBox.information'):w.save_report_settings()
            self.assertEqual(db.get_setting(report_signature.IMAGE_SETTING),'')
            self.assertFalse(w.report_signature_default.isEnabled())

    def test_save_dialog_can_override_default_without_changing_it(self):
        with TemporaryDirectory() as folder,report_window(folder,svc=False,mvv=False) as (w,sid):
            db.set_setting(report_signature.IMAGE_SETTING,report_signature.encode_image(signature_image()))
            db.set_setting(report_signature.INCLUDE_SETTING,'1')
            for include in (False,True):
                dialog=QDialog(w);QVBoxLayout(dialog)
                dialog.selectedFiles=lambda:[str(Path(folder)/'informe')]
                def choose(_dialog):
                    check=_dialog.findChild(QCheckBox)
                    self.assertTrue(check.isEnabled())
                    self.assertTrue(check.isChecked())
                    check.setChecked(include)
                    return QDialog.Accepted
                with patch('app.main_window.file_dialog',return_value=dialog),patch.object(QDialog,'exec',choose), \
                     patch.object(w,'export_report_pdf') as export:
                    w.save_report_pdf()
                    export.assert_called_once_with(str(Path(folder)/'informe.pdf'),include_signature=include)
                self.assertEqual(db.get_setting(report_signature.INCLUDE_SETTING),'1')

    # Evita separar la última frase y la firma cuando hay espacio en A4.
    def test_signed_paragraph_and_final_sentence_fit_on_one_a4_page(self):
        with TemporaryDirectory() as folder, report_window(folder, svc=False, mvv=False) as (w, _):
            db.set_setting(report_signature.IMAGE_SETTING, report_signature.encode_image(signature_image()))
            w.summary_report_input.setPlainText('TEXTO DE PRUEBA PARA EL INFORME. ' * 8 + '\nULTIMA FRASE DEL INFORME')
            path = Path(folder) / 'columnas.pdf'
            w.export_report_pdf(path, include_signature=True)
            with loaded_pdf(path) as pdf:
                self.assertEqual(pdf.pageCount(), 1)
                text = pdf.getAllText(0).text()
                left, top, right, bottom = signature_bounds(pdf.render(0, QSize(595,842)))
                self.assertIn('ULTIMA FRASE', text)
                last = pdf.getSelectionAtIndex(0, text.index('ULTIMA FRASE'), 12).boundingRectangle()
                self.assertLess(last.right(), left)
                first = text.index('TEXTO DE PRUEBA')
                block = pdf.getSelectionAtIndex(0, first, text.index('ULTIMA FRASE') - first).boundingRectangle()
                footer = pdf.getSelectionAtIndex(0, text.index('Equipo:'), 7).boundingRectangle()
                self.assertLess(block.top(), top)
                self.assertLess(max(bottom, last.bottom()), footer.top())
                self.assertGreater(left, 395)

    # Comprueba el recuadro manual y la firma automática sobre el pie de la última hoja.
    def test_signature_is_only_on_last_page_in_right_column_above_footer(self):
        for fvc,svc,mvv,long,blank in ((True,False,False,False,False),
                (False,True,False,False,False),(False,False,True,False,False),
                (True,True,True,True,False),(True,False,False,False,True)):
            with self.subTest(fvc=fvc,svc=svc,mvv=mvv,long=long,blank=blank),TemporaryDirectory() as folder, \
                    report_window(folder,fvc=fvc,svc=svc,mvv=mvv) as (w,sid):
                encoded=report_signature.encode_image(signature_image())
                db.set_setting(report_signature.IMAGE_SETTING,encoded)
                notes=('\n'.join(f'FIRMA-LINEA-{i:03d}' for i in range(180))+'\n' if long else '')+'FIN DEL INFORME'
                w.summary_report_input.setPlainText('' if blank else notes)
                path=Path(folder)/'firmado.pdf'
                w.export_report_pdf(path,include_signature=True)
                with loaded_pdf(path) as pdf:
                    last=pdf.pageCount()-1
                    for page in range(pdf.pageCount()):
                        bounds=signature_bounds(pdf.render(page,QSize(595,842)))
                        if page!=last:self.assertIsNone(bounds)
                        else:
                            self.assertIsNotNone(bounds)
                            left,top,right,bottom=bounds
                            self.assertAlmostEqual((left+right)/2, 34 + .85 * (595-68), delta=3.)
                            text=pdf.getAllText(page).text()
                            software=w._report_payload()['report_footer']['software']
                            footer=pdf.getSelectionAtIndex(page,text.index(software),len(software)).boundingRectangle()
                            self.assertLess(bottom,footer.top()-3)
                            self.assertLess(footer.top()-bottom, 85)
                            if not blank:
                                end=pdf.getSelectionAtIndex(page,text.index('FIN DEL INFORME'),len('FIN DEL INFORME')).boundingRectangle()
                                self.assertLess(end.right(),left)
                    if long:
                        complete='\n'.join(pdf.getAllText(page).text() for page in range(pdf.pageCount()))
                        for i in range(180):self.assertIn(f'FIRMA-LINEA-{i:03d}',complete)
                path=Path(folder)/'sin-firma.pdf'
                w.export_report_pdf(path,include_signature=False)
                with loaded_pdf(path) as pdf:
                    for page in range(pdf.pageCount()):
                        rendered = pdf.render(page, QSize(595,842))
                        self.assertIsNone(signature_bounds(rendered))
                        if page == pdf.pageCount()-1:
                            # Con o sin imagen, el centro de la firma coincide con el recuadro.
                            mid = round((top + bottom) / 2)
                            # El PDF puede tener fondo transparente. Simular papel blanco.
                            image = QImage(rendered.size(), QImage.Format_RGBA8888)
                            image.fill(Qt.white)
                            painter = QPainter(image)
                            painter.drawImage(0, 0, rendered)
                            painter.end()
                            rgb = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(842,595,4)[:,:,:3]
                            self.assertLess(rgb[mid,400:407].min(), 245)
                            self.assertLess(rgb[mid,557:565].min(), 245)
                            self.assertTrue((rgb[mid-34:mid+34,409:556] > 250).all())
                    self.assertEqual(pdf.pageCount(), last + 1)
