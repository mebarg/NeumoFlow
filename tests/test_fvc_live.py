import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.fvc_live import capture_cue
from app.spirometry import calcular_curva_parcial
from test_spirometry_metrics import samples


def curve(flows):
    return calcular_curva_parcial(samples(flows))


class FvcLiveTests(unittest.TestCase):
    def test_rest_and_inspiration_never_count_as_six_seconds_or_plateau(self):
        for flows in ([0.]*1000,[-2.]*700+[0.]*200,
                      [0.]*800+[-2.]*100+[3.]*50,[.001]*800):
            self.assertEqual(capture_cue(curve(flows)),'Capturando')

    def test_six_seconds_is_distinct_from_plateau(self):
        self.assertEqual(capture_cue(curve([2.]*599)),'Capturando')
        self.assertIn('6 s de espiración',capture_cue(curve([2.]*600)))
        self.assertIn('Meseta detectada',capture_cue(curve([2.]*200+[0.]*100)))
        self.assertEqual(capture_cue(curve([2.]*200+[0.]*98)),'Capturando')

    def test_plateau_threshold_and_resumed_flow_revoke_green(self):
        self.assertIn('Meseta detectada',capture_cue(curve([3.]*200+[.025]*100)))
        self.assertEqual(capture_cue(curve([3.]*200+[.026]*100)),'Capturando')
        self.assertEqual(capture_cue(curve([3.]*200+[0.]*100+[2.]*10)),'Capturando')
        self.assertEqual(capture_cue(curve([3.]*200+[-2.]*100+[0.]*100)),'Capturando')

    def test_fifteen_seconds_without_plateau_uses_expiration_not_capture_time(self):
        self.assertIn('6 s de espiración',capture_cue(curve([1.]*1499)))
        self.assertIn('15 s de espiración',capture_cue(curve([1.]*1500)))
        self.assertIn('15 s de espiración',capture_cue(curve([0.]*800+[-2.]*200+[1.]*1500)))
        self.assertNotIn('15 s de espiración',capture_cue(curve([0.]*800+[-2.]*200+[1.]*500)))
        self.assertNotIn('15 s de espiración',capture_cue(curve([1.]*1500+[-2.]*100)))

    def test_time_cue_matches_final_back_extrapolated_t0_with_slow_start(self):
        from app.spirometry import calcular_parametros
        data=samples([0.]*200+[-2.]*100+[.1]*50+[5.]*10+[1.]*1488)
        params=calcular_parametros(data)
        elapsed=data[-1][0]+.01-params['inicio_idx']*.01-params['t_zero']
        self.assertLess(elapsed,15.)
        self.assertNotIn('15 s de espiración',capture_cue(calcular_curva_parcial(data)))
        data=samples([0.]*200+[-2.]*100+[.1]*50+[5.]*10+[1.]*1500)
        self.assertIn('15 s de espiración',capture_cue(calcular_curva_parcial(data)))

    def test_status_changes_color_during_capture_and_resets_for_next_capture(self):
        from PySide6.QtWidgets import QApplication
        from test_report_sections import report_window
        qt=QApplication.instance() or QApplication([])
        from app.cpfs_environment import measurement_environment
        with TemporaryDirectory() as folder,report_window(folder,False,False,False) as (w,sid), \
                patch.object(w,'measurement_environment',return_value=measurement_environment()), \
                patch.object(w,'show_calibration_notice'),patch('app.main_window.QApplication.beep') as beep:
            w.study_device_ready();w.start_maneuver()
            w.update_live_curve(curve([2.]*600))
            self.assertEqual(w.status_label.property('state'),'working')
            w.update_live_curve(curve([2.]*600+[0.]*100))
            self.assertEqual(w.status_label.property('state'),'eofe')
            w.update_live_curve(curve([2.]*600+[0.]*110))
            beep.assert_called_once()
            self.assertTrue(w.capture_active)
            w.capture_closed();w.start_maneuver()
            self.assertEqual(w.status_label.property('state'),'recording')
            w.update_live_curve(curve([0.]*100))
            self.assertEqual(w.status_label.property('state'),'recording')
            w.update_live_curve(curve([1.]*1500))
            self.assertEqual(w.status_label.property('state'),'eofe')
            self.assertIn('15 s de espiración',w.status_label.text())
            w.update_live_curve(curve([1.]*1505))
            self.assertEqual(beep.call_count,2)
            self.assertTrue(w.capture_active)
            w.capture_closed()
