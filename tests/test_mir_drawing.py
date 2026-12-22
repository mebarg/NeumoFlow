"""Native drawing transcription and pure rendering of recorded MIR payloads."""
from copy import deepcopy
import json
import math
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.devices.mir_drawing import MODEL, draw_curves
from app.devices.mir_protocol import decode_results
from app.fvc_display import display_curves

FIXTURES = Path(__file__).parent / 'fixtures'
REAL = json.loads((FIXTURES / 'mir_neumoflow_20261128.json').read_text())
OLD = json.loads((FIXTURES / 'mir_minispir_ii_19.json').read_text())


def result(trial):
    params = decode_results(bytes.fromhex(trial['a2_hex']), bytes.fromhex(trial['a3_hex']))
    params['device'] = {'driver_id': 'mir-minispir-ii', 'quality_profile': None}
    return params


class MirDrawingTests(unittest.TestCase):
    def test_actual_patient_vt_starts_visibly_at_zero_without_changing_native_points(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/mir_vt_origin_20261201.json').read_text())
        params=result(fixture)
        before=deepcopy(params)
        native=params['mir']['drawing']['volume_time']
        self.assertEqual(params['bev'],.05)
        self.assertEqual(native[0],[0.,.05])
        fv,vt=display_curves(params)
        self.assertEqual(vt[0],[0.,0.,0.])
        self.assertEqual([point[:2] for point in vt[1:]],native)
        self.assertEqual(vt[-1],[3.4,3.7,0.])
        self.assertEqual(params,before)
        # No extra duplicate when the device already starts at zero EVol.
        a2=bytearray.fromhex(fixture['a2_hex']);a2[44:46]=bytes(2)
        zero=result(dict(a2_hex=a2.hex(),a3_hex=fixture['a3_hex']))
        self.assertEqual(len(display_curves(zero)[1]),len(zero['mir']['drawing']['volume_time']))

    def test_optional_driver_presentation_failure_keeps_stored_study_readable(self):
        from app.devices import DisplayCurves
        params = result(REAL['trials'][0])
        for output in (None, DisplayCurves([3], [[0., 0.]], 'bad'),
                       DisplayCurves([[0., math.nan]], [[0., 0.]], 'bad'),
                       DisplayCurves([[0., 1.]], [[1., 0.], [0., 1.]], 'bad')):
            driver = SimpleNamespace(render_saved_curves=lambda _: output)
            with patch('app.devices.create_driver', return_value=driver):
                self.assertEqual(display_curves(params)[0], params['vol_curve'])
        with patch('app.devices.create_driver', side_effect=RuntimeError('plugin unavailable')):
            self.assertEqual(display_curves(params)[0], params['vol_curve'])

    def test_native_origin_crop_guard_and_measured_endpoint_are_separate_steps(self):
        drawn = draw_curves([10] * 8, step_l=.05, amplitude_lps=.1,
                            fvc_l=.8, fet_s=2., origin_l=.2)
        self.assertEqual(drawn['effective_step_l'], .1)
        self.assertEqual(drawn['first_stored_index'], 2)
        self.assertEqual(drawn['volume_time'][0], [0., .2])
        self.assertAlmostEqual(drawn['volume_time'][1][0], .1)
        self.assertAlmostEqual(drawn['volume_time'][1][1], .3)
        self.assertEqual(drawn['stop'], 'end_of_points')
        self.assertAlmostEqual(drawn['last_integrated_time_s'], .6)
        self.assertEqual(drawn['volume_time'][-1], [2., .8])
        self.assertEqual(drawn['point_sources'][-1], 'device_measured_endpoint')
        # FV consumes every raw value independently of the VT crop.
        self.assertEqual(len(drawn['flow_volume']), 8)
        self.assertAlmostEqual(drawn['flow_volume'][0][0], .1)
        self.assertEqual(drawn['flow_volume'][-1], [.8, 1.])

    def test_measured_limits_clip_integration_without_stretching_previous_points(self):
        drawn = draw_curves([10] * 8, step_l=.1, amplitude_lps=.1,
                            fvc_l=.8, fet_s=.15, origin_l=0.)
        self.assertEqual(drawn['volume_time'], [[0., 0.], [.1, .1], [.15, .8]])
        self.assertEqual(drawn['stop'], 'measured_coordinate_limit')
        drawn = draw_curves([10] * 8, step_l=.1, amplitude_lps=.1,
                            fvc_l=.15, fet_s=1., origin_l=0.)
        self.assertEqual(drawn['volume_time'], [[0., 0.], [.1, .1], [1., .15]])
        self.assertEqual(drawn['step_correction_l'], 0.)

    def test_zero_flow_points_remain_fv_points_without_invented_intervals(self):
        drawn = draw_curves([10, 0, 10, 0, 10], step_l=.1, amplitude_lps=.1,
                            fvc_l=.5, fet_s=1., origin_l=0.)
        self.assertEqual(drawn['flow_volume'][1], [.2, 0.])
        self.assertEqual(drawn['last_integrated_time_s'], .2)
        self.assertEqual(drawn['point_sources'], ['origin_a2_evol', 'dv_over_q', 'dv_over_q', 'device_measured_endpoint'])

    def test_native_short_span_guard_compares_end_with_first_index(self):
        drawn = draw_curves([10] * 4, step_l=.1, amplitude_lps=.1,
                            fvc_l=.4, fet_s=1., origin_l=.2)
        self.assertEqual(drawn['first_stored_index'], 2)
        self.assertEqual(drawn['stop'], 'native_short_span_guard')
        self.assertEqual(drawn['volume_time'], [[0., .2], [1., .4]])

    def test_unsupported_input_does_not_invent_a_curve(self):
        options = dict(step_l=.05, amplitude_lps=.1, fvc_l=.3, fet_s=1., origin_l=0.)
        for values, updates in (([1, 2], {}), ([1, 256, 3], {}), ([1, 2, 3], {'origin_l': .4}),
                                ([1, 2, 3], {'fet_s': 0}), ([1, 2, 3], {'step_l': math.nan})):
            with self.assertRaises(ValueError):
                draw_curves(values, **{**options, **updates})

    def test_seven_recorded_trials_keep_original_metrics_and_both_reconstructions(self):
        trials = list(REAL['trials']) + [
            dict(a2_hex=t['a2']['raw_hex'], a3_hex=t['a3']['raw_hex']) for t in OLD['trials']]
        for trial in trials:
            with self.subTest(a2=trial['a2_hex'][:30]):
                params = result(trial)
                before = deepcopy(params)
                with patch('usb.core.find', side_effect=AssertionError('No USB during rendering')):
                    fv, vt = display_curves(params)
                drawn = params['mir']['drawing']
                self.assertEqual(drawn['model'], MODEL)
                self.assertEqual(vt[-1], [params['duracion'], params['fvc'], 0.])
                self.assertEqual(vt[0], [0., 0., 0.])
                if params['bev'] > 0:
                    self.assertEqual(vt[1], [0., params['bev'], 0.])
                self.assertTrue(all(a[0] <= b[0] for a, b in zip(vt, vt[1:])))
                self.assertTrue(all(math.isfinite(x) for p in fv + vt for x in p))
                self.assertTrue(all(p[1] > 0 and p[2] >= 0 for p in fv))
                self.assertEqual(params, before)
                self.assertNotEqual(params['vol_curve'][-1][0], params['duracion'])
                self.assertEqual(params['mir']['a2']['raw_hex'], trial['a2_hex'])
                self.assertEqual(params['mir']['a3']['raw_hex'], trial['a3_hex'])
                self.assertEqual(drawn['input_mapping']['native_format_dispatch'], 'not_fully_resolved')
                self.assertNotIn('quality_version', params)
                for key, value in trial.get('expected_metrics', {}).items():
                    self.assertEqual(params[key], value)

    def test_recorded_neumoflow_trials_preserve_native_origin_crop(self):
        for trial, first in zip(REAL['trials'], (2, 2, 4, 4)):
            drawn = result(trial)['mir']['drawing']
            self.assertEqual(drawn['first_stored_index'], first)

    def test_legacy_payloads_redraw_without_changing_saved_curves_or_results(self):
        params = result(REAL['trials'][1])
        del params['mir']['drawing']
        # Original signed live acquisition is kept, but not used as the saved
        # expiratory FV display after the device's completed download exists.
        params['acq_curve'] = [[0., -3., -1.], [2., 0., 1.]]
        before = deepcopy(params)
        fv, vt = display_curves(params)
        self.assertGreater(fv[0][1], 0)
        self.assertEqual(vt[-1], [6.01, 3.05, 0.])
        self.assertEqual(params, before)
        params['mir']['drawing'] = {'model': MODEL, 'volume_time': [[999., 999.]]}
        self.assertEqual(display_curves(params), (fv, vt))  # Ignore forged cache.

    def test_mismatched_or_missing_payloads_fall_back_without_recalculating_metrics(self):
        for change in ('metric', 'corrupt', 'profile', 'flags'):
            params = result(REAL['trials'][1])
            if change == 'metric': params['fvc'] += .2
            elif change == 'corrupt': params['mir']['a3']['raw_hex'] = 'bad'
            elif change == 'profile': params['mir']['profile'] = 'unknown-model'
            else:
                raw = bytearray.fromhex(params['mir']['a2']['raw_hex'])
                raw[7] = 0x48
                params['mir']['a2']['raw_hex'] = raw.hex()
            before = deepcopy(params)
            fv, vt = display_curves(params)
            self.assertEqual(fv, params['vol_curve'])
            self.assertNotEqual(vt[-1][0], params['duracion'])
            self.assertEqual(params, before)


class MirDrawingUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt = QApplication.instance() or QApplication([])

    def test_saved_legacy_and_new_capture_use_same_projections_without_database_edits(self):
        from app import db
        from app.main_window import MainWindow
        from app.study_transfer import export_studies, read_package
        from PySide6.QtCore import QThread, Qt
        with TemporaryDirectory() as tmp, patch.object(db, 'DB_PATH', Path(tmp) / 'study.db'), \
             patch.object(QThread, 'start'), patch('usb.core.find', side_effect=AssertionError('No USB')):
            db.init_db()
            patient = db.create_patient('Jeringa', 'MIR', no_btps=True)
            study = db.create_session(patient, height_cm=175., weight_kg=75.)
            params = result(REAL['trials'][1])
            del params['mir']['drawing']
            self.assertNotIn('experimental', params['validation_notice'].lower())
            params['validation_notice'] = 'MIR: prueba de jeringa experimental; curvas y correcciones pendientes de validación. No es un estudio clínico.'
            maneuver = db.save_maneuver(study, params, [{'saved': 'raw'}])
            db.set_print_selected(study, 'pre', maneuver)
            before = [dict(row) for row in db.list_maneuvers_for_session(study)]
            window = MainWindow()
            try:
                window.load_study(study)
                fv, vt = display_curves(params)
                self.assertEqual(window.flow_volume_chart.curves, [fv])
                self.assertEqual(window.volume_time_chart.curves, [vt])
                self.assertEqual(window.summary_volume_time_chart.curves, [vt])
                self.assertEqual(window.summary_flow_volume_chart.curves, [fv])
                for field in ('reference_note', 'fvc_reference_note'):
                    note = window._report_payload()[field]
                    self.assertNotIn('experimental', note.lower())
                    self.assertIn('No es un estudio clínico.', note)
                self.assertEqual([dict(row) for row in db.list_maneuvers_for_session(study)], before)
                from test_support import loaded_pdf
                path = Path(tmp) / 'legacy.pdf'
                window.export_report_pdf(path)
                with loaded_pdf(path) as pdf:
                    text = ' '.join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
                    self.assertIn('FVC', text)
                    self.assertNotIn('experimental', text.lower())
                package = Path(tmp) / 'legacy.espiro'
                export_studies(package, [study])
                exported = json.loads(read_package(package)[0].maneuvers[0]['processing_json'])
                self.assertEqual(exported, json.loads(json.dumps(params)))
                self.assertEqual(display_curves(exported), (fv, vt))
                window.measurement_finished([], result(REAL['trials'][2]))
                self.assertIn(display_curves(result(REAL['trials'][2]))[1], window.volume_time_chart.curves)
                from test_mir_inspiration import A2, A3
                loop=decode_results(A2,A3)
                loop['device']={'driver_id':'mir-minispir-ii','quality_profile':None}
                window.measurement_finished([],loop)
                loop_fv,loop_vt=display_curves(loop)
                self.assertTrue(any(point[2]<0 for point in loop_fv))
                self.assertIn(loop_fv,window.flow_volume_chart.curves)
                latest=max(db.list_maneuvers_for_session(study),key=lambda r:r['id'])
                window.maneuver_table.item(window._row_for_maneuver(latest['id']),3).setCheckState(Qt.Checked)
                self.assertIn(loop_fv,window.summary_flow_volume_chart.curves)
                window.load_study(study)
                self.assertIn(loop_fv,window.flow_volume_chart.curves)
            finally:
                window._device_requested = False
                window.close()
