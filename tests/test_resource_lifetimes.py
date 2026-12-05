"""File owners must close before temporary-directory cleanup on Windows."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from PySide6.QtGui import QPdfWriter,QPainter
from PySide6.QtWidgets import QApplication
from shiboken6 import delete,isValid
from test_support import loaded_pdf


class PdfLifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def test_pdf_reader_releases_file_even_with_retained_aliases_and_assertion_errors(self):
        for fail in (False,True):
            with self.subTest(assertion_error=fail),TemporaryDirectory() as folder:
                path=Path(folder)/'reader.pdf'
                writer=QPdfWriter(str(path));painter=QPainter(writer)
                painter.drawText(100,100,'Archivo temporal de prueba');painter.end();delete(writer)
                def read():
                    with loaded_pdf(path) as pdf:
                        retained.append(pdf)
                        self.assertEqual(pdf.pageCount(),1)
                        if fail:raise AssertionError('Interrupción de prueba')
                retained=[]
                if fail:
                    with self.assertRaisesRegex(AssertionError,'Interrupción'):read()
                else:read()
                # A surviving Python alias must not keep Qt's file handle alive.
                self.assertFalse(isValid(retained[0]))
                path.unlink()


if __name__=='__main__':unittest.main()
