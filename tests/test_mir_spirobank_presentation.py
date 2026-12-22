"""Presentation of the Spirobank USB replays with synthetic study metadata."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtWidgets import QApplication

from app import db
from app.devices.mir_protocol import SPIROBANK_PROFILE, decode_results
from app.devices.mir_svc import decode_result as decode_svc
from app.devices.mir_mvv import decode_result as decode_mvv
from app.session_quality import session_feedback
from test_report_sections import report_window
from test_support import loaded_pdf


def replay(name):
    path = Path(__file__).parent / 'fixtures' / f'mir_spirobank_winspiro_{name}_32.json'
    trial = json.loads(path.read_text())
    if name in ('svc', 'ivc', 'mvv'):
        stream = bytes.fromhex(trial['winspiro']['curve_hex'])
        if name in ('svc', 'ivc'):
            result = decode_svc(bytes.fromhex(trial['a2']['raw_hex']), stream, device_profile=SPIROBANK_PROFILE)
        else:
            result = decode_mvv(stream, bytes.fromhex(trial['a2']), device_profile=SPIROBANK_PROFILE)
    else:
        result = decode_results(bytes.fromhex(trial['a2']['raw_hex']),
                                bytes.fromhex(trial['a3']['raw_hex']), profile=SPIROBANK_PROFILE)
    result['device'] = dict(driver_id='mir-spirobank-ii', validation='patient-validation')
    result['validation_notice'] = 'MIR en validación'
    return result


class SpirobankPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_live_completion_and_saved_fv_start_at_zero(self):
        with TemporaryDirectory() as folder, report_window(folder, False, False, False) as (w, sid):
            w._device_study_id = sid
            w._capture_page = None
            for name in ('inspiration', 'fvc'):
                params = replay(name)
                original = [tuple(point) for point in params['mir']['drawing']['flow_volume']]
                self.assertGreater(original[0][0], 0)
                w.capture_active = True
                w.study_capture_finished([], params)
                w.capture_closed()
                w.set_fvc_table_view('full')
                self.assertFalse(w.maneuver_table.isColumnHidden(18))
                row = w.maneuver_table.currentRow()
                quality = w.maneuver_table.item(row, 17)
                self.assertIn('MIR en validación', quality.toolTip())
                self.assertNotIn('MIR en validación', quality.text())
                mid = int(w.maneuver_table.item(row, 0).text())
                for reopen in (False, True):
                    if reopen:
                        w.load_study(sid)
                    cells = self.extra_cells(w, mid)
                    self.assertEqual(cells['FIVC (L)'], '4.07' if name == 'inspiration' else '–')
                    points = [(v, q) for _, v, q in w.maneuver_curves[mid]]
                    self.assertEqual(points, [(0., 0.), *original])
                self.assertEqual([tuple(p) for p in params['mir']['drawing']['flow_volume']], original)
            w.refresh_summary_page()
            self.assertEqual(w.summary_flow_volume_chart.curves[0][0], [0., 0., 0.])

    def test_selected_details_printed_curves_and_profile(self):
        with TemporaryDirectory() as folder, report_window(folder, False, False, False) as (w, sid):
            a = db.save_maneuver(sid, replay('fvc'), [])
            b = db.save_maneuver(sid, replay('inspiration'), [])
            db.save_maneuver(sid, replay('inspiration'), [], phase='post')
            for kind in ('svc', 'mvv'):
                db.save_respiratory_measurement(sid, kind, 'pre', replay(kind), [])
            w.load_study(sid)
            w.maneuver_table.selectRow(w._row_for_maneuver(b))
            w.set_fvc_table_view('compact')
            table = w.maneuver_table
            self.assertTrue(all(table.isColumnHidden(c) for c in range(18, table.columnCount())))
            w.maneuver_details_button.click()
            self.assertTrue(all(not table.isColumnHidden(c) for c in range(18, table.columnCount())))
            self.assertEqual(self.extra_cells(w, b), {
                'FEV3 (L)': '3.72', 'FEV3/FVC (%)': '97.4', 'EVol (mL)': '66',
                'FEF25 (L/s)': '5.60', 'FEF50 (L/s)': '3.28', 'FEF75 (L/s)': '1.21',
                'FIVC (L)': '4.07', 'FIV1 (L)': '3.64', 'FIV1/FIVC (%)': '89.4',
                'PIF (L/s)': '3.88', 'FIF25 (L/s)': '2.43', 'FIF50 (L/s)': '2.86',
                'FIF75 (L/s)': '3.21', 'R50 (%)': '114.7'})
            self.assertTrue(any(q < 0 for _, _, q in w.maneuver_curves[b]))
            self.assertEqual(w.svc_page.table.item(0, 19).text(), '1.69')
            records = db.list_maneuvers_for_session(sid)
            feedback = session_feedback(records, 'pre', 40)
            self.assertIn('FEV1 60 mL', feedback['text'])
            self.assertIn('FVC 70 mL', feedback['text'])
            self.assertFalse(feedback['ready'])
            w.maneuver_table.selectRow(w._row_for_maneuver(a))
            self.assertEqual(self.extra_cells(w, a)['FIVC (L)'], '–')
            self.assertFalse(any(q < 0 for _, _, q in w.maneuver_curves[a]))
            path = Path(folder) / 'spirobank.pdf'
            w.export_report_pdf(path)
            with loaded_pdf(path) as pdf:
                texts = [pdf.getAllText(i).text() for i in range(pdf.pageCount())]
                self.assertEqual(len(texts), 3)
                self.assertIn('FVC - Espirometría', texts[0])
                self.assertNotIn('Spirobank · PRE', texts[0])
                self.assertNotIn('Spirobank · POST', texts[0])
                self.assertNotIn('FIVC', texts[0])
                self.assertNotIn('EVol', texts[0])
                self.assertIn('IRV (L)', texts[1])
                self.assertIn('86.4', texts[2])
                for text in texts:
                    self.assertIn('MIR Spirobank II New', text)
                    self.assertIn('en validación', text)

    @staticmethod
    def extra_cells(w, mid):
        table = w.maneuver_table
        row = w._row_for_maneuver(mid)
        return {table.horizontalHeaderItem(c).text(): table.item(row, c).text()
                for c in range(18, table.columnCount())}

    def test_extra_columns_follow_saved_driver_in_mixed_study(self):
        with TemporaryDirectory() as folder, report_window(folder, True, False, False) as (w, sid):
            w.set_fvc_table_view('full')
            table = w.maneuver_table
            self.assertTrue(table.isColumnHidden(18))
            other = db.list_maneuvers_for_session(sid)[0]['id']
            db.save_maneuver(sid, replay('inspiration'), [])
            w.load_study(sid)
            self.assertFalse(table.isColumnHidden(18))
            self.assertFalse(any(self.extra_cells(w, other).values()))
            w.maneuver_details_button.click()
            self.assertTrue(table.isColumnHidden(18))

    def test_spirobank_svc_saved_profile_and_review(self):
        with TemporaryDirectory() as folder, report_window(folder, False, False, False) as (w, sid):
            w.driver_id = 'mir-spirobank-ii'
            for name in ('svc', 'ivc'):
                db.save_respiratory_measurement(sid, 'svc', 'pre', replay(name), [])
            w.load_study(sid)
            page = w.svc_page
            for feature in ('EVC', 'IVC', 'perfil listo'):
                self.assertIn(feature, page.guide.text())
            self.assertEqual(page.table.horizontalHeaderItem(7).text(), 'Curva (s)')
            self.assertEqual(page.chart.study_axis_limits()[1], 25.)
            self.assertTrue(page.chart.auto_vertical)
            self.assertEqual(len(page.chart.curves), 2)
            for i, record in enumerate(page.records):
                r = record['result']
                duration = page.table.item(i, 7)
                self.assertEqual(duration.text(), f"{r['acq_curve'][-1][0]:.2f}")
                self.assertIn('respiraciones', duration.toolTip())
                self.assertIsNone(r['effort_duration'])
                review = page.table.item(i, 20)
                self.assertEqual(review.text(), r['direction'].upper() + ' · En validación')
                self.assertIn('liberación clínica', review.toolTip())
                page.table.selectRow(i)
                low, high = page.chart.fitted_vertical_limits()
                self.assertTrue(all(low <= v <= high for _, v, _ in page.chart.curves[0]))
                self.assertLess(max(abs(low), abs(high)), 6.6)
