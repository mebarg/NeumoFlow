"""Summary plots follow included measurements and use available width."""
from tempfile import TemporaryDirectory
import unittest
from PySide6.QtWidgets import QApplication
from app import db
from test_report_sections import report_window
from test_support import layout_test_desktop


class SummaryChartsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.qt=QApplication.instance() or QApplication([])

    def test_all_four_plots_share_a_wide_row_and_wrap_without_losing_native_curves(self):
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            before=db.list_respiratory_measurements(sid)
            desktop=layout_test_desktop(w)
            try:
                w.show();w.show_summary()
                from app.reference_policy import reference_description
                self.assertEqual(w.summary_reference_note.text(),reference_description(db.get_session(sid),compact=True))
                for width,columns in ((1920,4),(1740,4),(1366,2),(780,1),(1920,4)):
                    with self.subTest(width=width):
                        w.resize(width,900);self.qt.processEvents();self.qt.processEvents()
                        self.assertEqual(w._summary_chart_keys,('fv','vt','svc','mvv'))
                        positions=[w.summary_charts_layout.getItemPosition(i)[:2] for i in range(4)]
                        self.assertEqual(positions,[(i//columns,i%columns) for i in range(4)])
                        for panel in w.summary_chart_panels.values():self.assertFalse(panel.isHidden())
                        for chart in (w.summary_flow_volume_chart,w.summary_volume_time_chart,
                                      w.summary_svc_chart,w.summary_mvv_chart):
                            self.assertGreaterEqual(chart.height(),140)
                            self.assertTrue(chart.auto_vertical)
                        self.assertGreater(w.summary_svc_chart.width(),250)
                        self.assertEqual(w.summary_scroll.horizontalScrollBar().maximum(),0)
                for kind,chart in (('svc',w.summary_svc_chart),('mvv',w.summary_mvv_chart)):
                    expected=[]
                    for phase in ('pre','post'):
                        records=[r for r in before if r['kind']==kind and r['phase']==phase and r['included']]
                        result=max(records,key=lambda r:r['result'][kind])['result']
                        expected.append([(t,-v,f) for t,v,f in result['acq_curve']])
                    self.assertEqual(chart.curves,expected)
                    self.assertEqual(chart.curve_colors,['#2563eb','#dc2626'])
                self.assertEqual(db.list_respiratory_measurements(sid),before)
            finally:w.close();desktop.close()

    def test_collapsed_report_keeps_notes_in_pdf_and_opens_without_losing_edits(self):
        with TemporaryDirectory() as folder,report_window(folder,svc=False,mvv=False) as (w,sid):
            w.show();w.show_summary();self.qt.processEvents()
            self.assertFalse(w.summary_report_toggle.isChecked())
            self.assertTrue(w.summary_report_input.isHidden())
            notes=w.summary_report_input.toPlainText()
            self.assertEqual(w._report_payload()['report_text'],notes)
            w.summary_report_toggle.click();self.qt.processEvents()
            self.assertFalse(w.summary_report_input.isHidden())
            self.assertEqual(db.get_setting('summary_report_expanded'),'1')
            w.summary_report_input.setPlainText(notes+'\nInforme revisado.')
            w.summary_report_toggle.click();self.qt.processEvents()
            self.assertTrue(w.summary_report_input.isHidden())
            self.assertEqual(db.get_setting('summary_report_expanded'),'0')
            self.assertEqual(db.get_session(sid)['notes'],notes+'\nInforme revisado.')
            self.assertEqual(w._report_payload()['report_text'],notes+'\nInforme revisado.')
            w.show_summary()
            self.assertTrue(w.summary_report_input.isHidden())

    def test_closed_report_fits_desktop_height_with_compact_open_button(self):
        for extra in (False,True):
            with self.subTest(extra=extra), TemporaryDirectory() as folder,report_window(
                    folder,svc=extra,mvv=extra) as (w,sid):
                desktop=layout_test_desktop(w)
                try:
                    w.show();w.show_summary()
                    for width,height in ((1898,997),(1920,1080),(1740,900)):
                        w.resize(width,height)
                        for _ in range(3):self.qt.processEvents()
                        self.assertEqual(w.summary_scroll.verticalScrollBar().maximum(),0)
                        self.assertLess(w.summary_report_toggle.width(),200)
                    w.summary_report_toggle.click()
                    for _ in range(3):self.qt.processEvents()
                    self.assertFalse(w.summary_report_input.isHidden())
                    w.summary_report_toggle.click()
                    for _ in range(3):self.qt.processEvents()
                    self.assertEqual(w.summary_scroll.verticalScrollBar().maximum(),0)
                finally:w.close();desktop.close()

    def test_table_uses_half_width_only_when_columns_have_room(self):
        with TemporaryDirectory() as folder,report_window(folder,svc=False,mvv=False) as (w,sid):
            desktop=layout_test_desktop(w)
            try:
                w.show();w.show_summary()
                before=w._report_payload()['summary_rows']
                for width,side_by_side in ((1920,True),(1740,True),(1366,False),
                                           (1024,False),(780,False),(1920,True)):
                    w.resize(width,900)
                    for _ in range(3):self.qt.processEvents()
                    self.assertEqual(w._summary_results_side_by_side,side_by_side)
                    ratio=w.summary_table.width()/w.summary_scroll.viewport().width()
                    if side_by_side:
                        self.assertAlmostEqual(ratio,.5,delta=.02)
                        self.assertGreaterEqual(w.summary_table.columnWidth(1),75)
                    else:self.assertGreater(ratio,.98)
                    self.assertEqual(w.summary_scroll.horizontalScrollBar().maximum(),0)
                    self.assertEqual(w._report_payload()['summary_rows'],before)
            finally:w.close();desktop.close()

    def test_exclusion_and_changing_study_clear_missing_plots(self):
        with TemporaryDirectory() as folder,report_window(folder) as (w,sid):
            for record in db.list_respiratory_measurements(sid,'mvv'):
                db.include_respiratory_measurement(record['id'],False)
            w.refresh_summary_page()
            self.assertEqual(w._summary_chart_keys,('fv','vt','svc'))
            self.assertTrue(w.summary_chart_panels['mvv'].isHidden())
            self.assertEqual(w.summary_mvv_chart.curves,[])
            self.assertTrue(w.summary_svc_chart.curves)
            self.assertEqual([p['kind'] for p in w._report_payload()['respiratory_pages']],['svc'])
            other=db.create_session(w.current_patient_id,height_cm=165.,weight_kg=60.)
            w.load_study(other)
            self.assertEqual(w._summary_chart_keys,('fv','vt'))
            for kind,chart in (('svc',w.summary_svc_chart),('mvv',w.summary_mvv_chart)):
                self.assertTrue(w.summary_chart_panels[kind].isHidden());self.assertEqual(chart.curves,[])
