"""Published flow anchors and display-only integration with disposable studies."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest

from PySide6.QtWidgets import QApplication
from app import db
from app.charts import CurveWidget
from app.predicted_curve import eccs_flows, flow_volume_reference, LABEL
from test_report_sections import report_window


class PredictedCurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def test_published_equations_units_sex_and_young_adult_rule(self):
        # Independently evaluated Office Medic ECCS formula examples.
        for sex, height, expected in (
                ('M', 180., (9.482, 8.198, 5.232, 2.318)),
                ('F', 165., (6.765, 5.913, 4.2025, 1.8425))):
            for actual, value in zip(eccs_flows(sex, 40., height), expected):
                self.assertAlmostEqual(actual, value)
            self.assertEqual(eccs_flows(sex, 18., height), eccs_flows(sex, 25., height))
        for sex, age, height in (('M', 17.9, 180.), ('M', 70.1, 180.),
                ('M', 40., 154.9), ('F', 40., 180.1), ('', 40., 165.),
                ('M', float('nan'), 180.)):
            self.assertIsNone(eccs_flows(sex, age, height))

    def test_reference_uses_study_date_fvc_and_no_inspiratory_or_time_inference(self):
        patient = dict(birth_date='1980-01-01', sex='M', no_btps=0)
        session = dict(created_at='2020-01-01T10:00:00', height_cm=180.)
        predicted = dict(fvc=5., fev1=4.)
        before = deepcopy((patient, session, predicted))
        points = flow_volume_reference(patient, session, predicted)
        self.assertEqual([v for v, _ in points], [0., .5, 1.25, 2.5, 3.75, 5.])
        self.assertEqual(points[-1], (5., 0.))
        self.assertTrue(all(flow >= 0. for _, flow in points))
        self.assertEqual((patient, session, predicted), before)
        for change, refs in ((dict(no_btps=1), predicted), (dict(sex=''), predicted),
                             (dict(birth_date='bad date'), predicted), ({}, {})):
            self.assertEqual(flow_volume_reference({**patient, **change}, session, refs), [])
        chart = CurveWidget('flow_volume');chart.auto_vertical = True
        self.addCleanup(chart.close)
        measured = [(0., 0., 0.), (1., 3., 4.), (2., -.5, -2.)]
        chart.set_curve(measured);chart.set_predicted_curve(points, LABEL)
        low, high = chart.fitted_vertical_limits()
        self.assertLess(low, -2.)
        self.assertGreater(high, max(f for _, f in points))
        self.assertEqual(chart.curves, [measured])
        self.assertFalse(chart.grab().isNull())
        chart.set_curves([])
        self.assertFalse(chart.grab().isNull())

    def test_fvc_summary_and_pdf_share_reference_without_changing_saved_results_or_tables(self):
        with TemporaryDirectory() as folder, report_window(folder, svc=False, mvv=False) as (w, sid):
            before = [dict(row) for row in db.list_maneuvers_for_session(sid)]
            w.refresh_summary_page()
            expected = w.flow_volume_chart.predicted_curve
            self.assertTrue(expected)
            self.assertEqual(expected, w.summary_flow_volume_chart.predicted_curve)
            self.assertEqual(expected[-1][0], w.predicted_values['fvc'])
            self.assertIn('pef', w.predicted_values)
            self.assertEqual(w.summary_table.item(4, 1).text(),f"{w.predicted_values['pef']:.2f}")
            self.assertNotEqual(w.summary_table.item(4, 3).text(), '-')
            payload = w._report_payload()
            self.assertEqual(len(payload['charts']), 2)
            self.assertFalse(payload['charts'][0].isNull())
            self.assertEqual(before, [dict(row) for row in db.list_maneuvers_for_session(sid)])
            # Invalid demographics clear the previous reference on refresh.
            pid = w.current_patient_id
            with db.connect() as conn:
                conn.execute("UPDATE patients SET sex = '' WHERE id = ?", (pid,))
            w.refresh_study_summary();w.refresh_summary_page()
            self.assertEqual(w.flow_volume_chart.predicted_curve, [])
            self.assertEqual(w.summary_flow_volume_chart.predicted_curve, [])
