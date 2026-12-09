"""Whole percentages on screen/PDF, preserving measured values and thresholds."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from app.number_format import format_percent


class PercentageFormattingTests(unittest.TestCase):
    def test_nearest_integer_including_halves_negative_changes_and_missing_values(self):
        for value,expected in ((68.49,'68'),(68.5,'69'),(69.5,'70'),(99.999,'100'),
                               (-2.49,'-2'),(-2.5,'-3'),(-.1,'0'),(0,'0'),
                               (None,'–'),(float('nan'),'–'),(float('inf'),'–')):
            with self.subTest(value=value):self.assertEqual(format_percent(value),expected)
        self.assertEqual(format_percent(2.5,signed=True),'+3')
        self.assertEqual(format_percent(-.1,signed=True),'+0')

    def test_ui_and_pdf_share_whole_percentages_without_changing_saved_data(self):
        from PySide6.QtWidgets import QApplication
        from app import db
        from test_report_sections import report_window
        from test_support import loaded_pdf
        from app.history import display_value
        from app.main_window import MainWindow
        qt=QApplication.instance() or QApplication([])
        self.assertEqual(display_value('fev1_fvc',.685),'69')
        self.assertEqual(MainWindow._fmt_summary_value('fev1_fvc',.685),'69%')
        self.assertEqual(MainWindow._fmt_reference({'fvc':{'percent':68.5}},'fvc','percent'),'69')
        self.assertEqual(MainWindow._fmt_reference({'fvc':{'zscore':-1.685}},'fvc','zscore'),'-1.69')
        with TemporaryDirectory() as folder,report_window(folder) as (window,sid):
            def saved():
                return (dict(db.get_patient(window.current_patient_id)),dict(db.get_session(sid)),
                        [dict(m) for m in db.list_maneuvers_for_session(sid)],db.list_respiratory_measurements(sid))
            before=saved()
            self.assertEqual(before[2][0]['fvc'],3.123456789)
            window.refresh_summary_page()
            for page in (window.svc_page,window.mvv_page):
                page.load()
                column=9 if page.kind=='svc' else 8
                for row in range(page.table.rowCount()):
                    value=page.table.item(row,column).text()
                    if value!='–':self.assertRegex(value,r'^\d+$')
            for row in range(window.summary_table.rowCount()):
                for col in (3,6,8):
                    value=window.summary_table.item(row,col).text()
                    if value!='-':self.assertRegex(value,r'^[+-]?\d+$')
            self.assertEqual(window.summary_table.item(0,2).text(),'3.12')
            self.assertEqual(window.summary_table.item(2,2).text(),'77%')
            payload=window._report_payload()
            for row in payload['summary_rows']:
                for col in (3,6,8):
                    if row[col]!='-':self.assertRegex(row[col],r'^[+-]?\d+$')
            path=Path(folder)/'percentages.pdf';window.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                self.assertEqual(pdf.pageCount(),3)
                text='\n'.join(pdf.getAllText(page).text() for page in range(pdf.pageCount()))
            self.assertIn('77%',text)
            self.assertNotRegex(text,r'\d+[.,]\d+\s*%')
            self.assertEqual(saved(),before)


if __name__=='__main__':unittest.main()
