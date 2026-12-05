"""Winspiro final FV compared with independent stored bytes and video pixels.

This tests visible raster agreement, not exact TeeChart calls or USB decoding.
The fixture retains plot-only green pixels and excludes patient UI data.
"""
import json
import math
from pathlib import Path
import unittest

from app.devices.mir_drawing import draw_curves


FIXTURE = json.loads((Path(__file__).parent/'fixtures/mir_winspiro_video_20261202.json').read_text())


class WinspiroVideoTests(unittest.TestCase):
    def test_final_inspiration_agrees_with_visible_video_trace_at_pixel_resolution(self):
        self.check_video(FIXTURE, (79,81,41), 77, (3.95,3.97), -.1)

    def test_exaggerated_inspiration_agrees_with_visible_trace_and_keeps_clipped_points(self):
        fixture = json.loads((Path(__file__).parent/'fixtures/mir_winspiro_exaggerated_video_20261202.json').read_text())
        self.check_video(fixture, (58,76,37), 57, (2.9,3.74), -.9)

    def check_video(self, fixture, counts, expected_visible, volumes, endpoint):
        stored, metrics, raster = (fixture[key] for key in ('stored', 'metrics', 'raster'))
        data = bytes.fromhex(stored['CurvePoints'])
        first, last = int(stored['INSPStart']), int(stored['VTStart'])
        self.assertEqual((first, last-first, len(data)-last), counts)
        drawing = draw_curves(list(data[:first]), inspiration_values=list(data[first:last]),
                              step_l=float(stored['Step']), amplitude_lps=float(stored['AmpliFlusso']),
                              fvc_l=metrics['FVC_L'], fet_s=metrics['FET_s'], origin_l=metrics['EVol_mL']/1000)
        green = [(x, y) for y, x1, x2 in raster['green_pixel_runs_y_x1_x2'] for x in range(x1, x2+1)]
        for branch in ('flow_volume_expiration', 'flow_volume_inspiration'):
            visible = 0
            for volume, flow in drawing[branch]:
                x = raster['axis_x_zero_px'] + volume*(raster['axis_x_max_px']-raster['axis_x_zero_px'])/raster['axis_volume_max_L']
                y = raster['axis_y_zero_px'] - flow*(raster['axis_y_zero_px']-raster['axis_y_max_px'])/raster['axis_flow_max_Lps']
                if not raster['comparison_x_min_px'] <= x <= raster['comparison_x_max_px'] or flow == 0:
                    continue  # Cropped endpoints and the zero axis are not independent pixel evidence.
                visible += 1
                distance = min(math.hypot(x-gx, y-gy) for gx, gy in green)
                self.assertLessEqual(distance, raster['distance_tolerance_px'], (branch, volume, flow, distance))
            self.assertEqual(visible, expected_visible)
        # Stored FIVC is a measured scalar; the sampled drawing endpoint is
        # quantized by the original 0.05 L step and must not replace it.
        self.assertEqual(metrics['FIVC_L'], volumes[1])
        self.assertEqual(metrics['FVC_L'], volumes[0])
        self.assertAlmostEqual(drawing['flow_volume_inspiration'][-1][0], endpoint)


if __name__ == '__main__':
    unittest.main()
