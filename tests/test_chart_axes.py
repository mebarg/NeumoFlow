import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication
from app import db
from app.charts import CurveWidget
from app.main_window import MainWindow


class StableAxesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt=QApplication.instance() or QApplication([])

    def test_empty_axes_and_in_range_curves_never_change_the_viewport(self):
        for mode,expected in [('volume_time',(0.,10.,-5.5,5.5)),
                              ('flow_volume',(-5.5,5.5,-12.,12.))]:
            chart=CurveWidget(mode)
            try:
                chart.configure_study_axes(5.)
                self.assertEqual(chart.study_axis_limits(),expected)
                for curve in [[(0.,0.,0.)],[(0.,0.,0.),(1.,0.,0.),(2.,-3.,-4.)],
                              [(0.,0.,0.),(2.,-3.,-4.),(5.,4.,9.),(9.9,4.,0.)],[]]:
                    chart.set_curve(curve)
                    self.assertEqual(chart.study_axis_limits(),expected)
                # Rendering an empty configured plot must draw axes without min([]).
                self.assertFalse(chart.grab().isNull())
            finally:
                chart.close()

    def test_live_vt_reserves_inspiration_from_first_frame_then_fits_final_curve(self):
        with TemporaryDirectory() as tmp,patch.object(db,'DB_PATH',Path(tmp)/'test.sqlite3'),patch.object(QThread,'start'):
            w=MainWindow()
            try:
                patient=db.create_patient('Prueba','Inspiración',no_btps=True)
                study=db.create_session(patient)
                w.load_study(study)
                w.study_device_ready()
                w.start_maneuver()
                chart=w.volume_time_chart
                initial=chart.study_axis_limits()
                self.assertTrue(chart.acquisition_active)
                for curve in ([(0.,0.,0.),(1.,0.,0.)],
                              [(0.,0.,0.),(1.,-2.,-2.)],
                              [(0.,0.,0.),(1.,-3.,-3.),(3.,2.,4.)]):
                    w.update_live_curve(curve)
                    self.assertIsNone(chart.fitted_vertical_limits())
                    self.assertEqual(chart.study_axis_limits(),initial)
                    self.assertLess(initial[2],0.)
                    self.assertGreater(initial[3],0.)
                w.capture_closed()
                self.assertFalse(chart.acquisition_active)
                self.assertIsNotNone(chart.fitted_vertical_limits())
                self.assertTrue(chart.auto_vertical)
            finally:
                w.close()

    def test_overflow_expands_in_steps_without_shrinking_or_clipping_data(self):
        chart=CurveWidget('volume_time')
        flow=CurveWidget('flow_volume')
        try:
            for c in (chart,flow):
                c.configure_study_axes(5.)
                c.set_curve([(0.,0.,0.),(10.01,-7.,-13.),(11.,8.,15.)])
            time_limits=chart.study_axis_limits()
            flow_limits=flow.study_axis_limits()
            self.assertEqual(time_limits[:2],(0.,20.))
            self.assertLessEqual(time_limits[2],-7.)
            self.assertGreaterEqual(time_limits[3],8.)
            self.assertEqual(flow_limits[:2],time_limits[2:])
            self.assertEqual(flow_limits[2:],(-16.,16.))
            for c in (chart,flow):
                before=c.study_axis_limits()
                c.set_curve([(0.,0.,0.),(1.,1.,1.)])
                self.assertEqual(c.study_axis_limits(),before)
                c.set_curves([])
                self.assertEqual(c.study_axis_limits(),before)
            chart.configure_study_axes(3.)
            self.assertEqual(chart.study_axis_limits()[:2],(0.,10.))
            self.assertAlmostEqual(chart.study_axis_limits()[2],-3.3)
            self.assertAlmostEqual(chart.study_axis_limits()[3],3.3)
        finally:
            chart.close();flow.close()

    def test_study_uses_predicted_fvc_and_handles_missing_reference(self):
        with TemporaryDirectory() as tmp,patch.object(db,'DB_PATH',Path(tmp)/'test.sqlite3'),patch.object(QThread,'start'):
            w=MainWindow()
            try:
                patient=db.create_patient('Prueba','Ejes')
                study=db.create_session(patient)
                w.current_patient_id=patient
                with patch('app.main_window.gli2012_predicted',return_value={'fvc':5.6}):
                    w.load_study(study)
                self.assertAlmostEqual(w.volume_time_chart.study_axis_limits()[3],6.16)
                self.assertEqual(w.volume_time_chart.study_axis_limits()[:2],(0.,10.))
                with patch('app.main_window.gli2012_predicted',return_value=None):
                    w.load_study(study)
                self.assertAlmostEqual(w.volume_time_chart.study_axis_limits()[3],6.6)
                # Summary/print retain their own automatic view; calibration is separate.
                self.assertIsNone(w.summary_volume_time_chart.study_axis_limits())
                self.assertIsNone(w.calibration_chart.study_axis_limits())
            finally:
                w.close()

    def test_fvc_vertical_fit_uses_visible_data_and_preserves_negative_branches(self):
        from copy import deepcopy
        curves=[[(0.,0.,0.),(1.,2.8,6.1),(4.,3.7,0.),(5.,-.4,-2.2)],
                [(0.,0.,0.),(1.,3.,6.4),(4.,3.8,0.),(5.,-.6,-2.8)]]
        before=deepcopy(curves)
        for mode,coordinate in (('flow_volume',2),('volume_time',1)):
            with self.subTest(mode=mode):
                chart=CurveWidget(mode);chart.configure_study_axes(6.)
                fixed=chart.study_axis_limits();chart.auto_vertical=True
                chart.set_curves(curves)
                low,high=chart.fitted_vertical_limits()
                values=[p[coordinate] for curve in curves for p in curve]
                self.assertLess(low,min(values));self.assertGreater(high,max(values))
                self.assertLess(high-low,fixed[3]-fixed[2])
                self.assertGreater((max(values)-min(values))/(high-low),.7)
                self.assertEqual(curves,before)
                self.assertEqual(chart.study_axis_limits(),fixed)
                chart.calibration_mode=True
                self.assertIsNone(chart.fitted_vertical_limits())
                chart.close()
        chart=CurveWidget('volume_time');chart.auto_vertical=True
        chart.set_curve([(0.,0.,0.),(4.,3.7,0.)])
        self.assertEqual(chart.fitted_vertical_limits(),(0.,4.))
        chart.set_curves([]);self.assertIsNone(chart.fitted_vertical_limits());chart.close()

    def test_flow_volume_proportion_adds_space_without_flattening_or_clipping(self):
        chart=CurveWidget('flow_volume')
        self.addCleanup(chart.close)
        for limits in ((0.,2.6,0.,6.),(-.6,4.,-4.,8.),(-8.,8.,-2.,4.)):
            for width,height in ((800,320),(260,320),(480,364)):
                adjusted=chart.proportional_axis_limits(limits,width,height)
                left,right,bottom,top=adjusted
                self.assertLessEqual(left,limits[0]);self.assertGreaterEqual(right,limits[1])
                self.assertLessEqual(bottom,limits[2]);self.assertGreaterEqual(top,limits[3])
                pixels_per_litre=width/(right-left)
                pixels_per_lps=height/(top-bottom)
                self.assertAlmostEqual(pixels_per_litre,2*pixels_per_lps)
        # The wide, low-volume plot gains side margins instead of more height.
        limits=(0.,2.6,0.,6.)
        adjusted=chart.proportional_axis_limits(limits,800,320)
        self.assertLess(adjusted[0],0.)
        self.assertGreater(adjusted[1],2.6)
        self.assertEqual(adjusted[2:],limits[2:])
        chart.calibration_mode=True
        self.assertEqual(chart.proportional_axis_limits(limits,800,320),limits)
        vt=CurveWidget('volume_time');self.addCleanup(vt.close)
        self.assertEqual(vt.proportional_axis_limits(limits,800,320),limits)

    def test_pdf_keeps_graph_image_proportions_on_different_paper_widths(self):
        from PySide6.QtGui import QImage
        from app.report import SpirometryReportRenderer
        images=[QImage(520,420,QImage.Format_ARGB32)]*2
        class Painter:
            def __init__(self):self.rects=[]
            def drawImage(self,rect,image):self.rects.append(rect)
        for width in (400.,527.,600.):
            painter=Painter();renderer=SpirometryReportRenderer({'charts':images});renderer.scale=1.
            renderer._draw_charts(painter,0.,0.,width)
            for rect in painter.rects:
                self.assertAlmostEqual(rect.width()/rect.height(),520/420)
                self.assertGreaterEqual(rect.left(),0.)
                self.assertLessEqual(rect.right(),width)
                self.assertLessEqual(rect.height(),210.)


if __name__=='__main__':unittest.main()
