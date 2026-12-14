"""Device-derived MIR prompts against original Winspiro rows and native branches."""
from copy import deepcopy
import json
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.devices.mir_quality import evaluate, annotate, annotate_for_study, PROFILE
from app.devices.mir_protocol import decode_results
from app.fvc_quality import quality_text, assessment
from app.fvc_display import validation_notices

FIXTURE = json.loads((Path(__file__).parent/'fixtures/mir_winspiro_stored_20261128.json').read_text())


def params_for(trial):
    params = decode_results(bytes.fromhex(trial['a2_hex']), bytes.fromhex(trial['a3_hex']))
    params['device'] = {'driver_id': 'mir-minispir-ii', 'quality_profile': None}
    return params


class MirQualityTests(unittest.TestCase):
    def test_three_original_winspiro_quality_codes_match_device_words(self):
        for trial in FIXTURE['trials']:
            with self.subTest(trial=trial['label']):
                params = params_for(trial)
                before = deepcopy(params)
                output = annotate(params, 26)
                quality = output.pop('mir_quality')
                self.assertEqual(params, before)
                self.assertEqual(output, before)  # No metric, curve, source or calibration edits.
                stored = trial['stored_quality']
                self.assertEqual(quality['record_quality'], stored['RecordQuality'])
                self.assertEqual(quality['quality_code'], stored['QualityCode'])
                self.assertEqual(quality['qstandard'], int(stored['QStandard']))
                self.assertIsNone(quality['clinical_grade'])

    def test_start_and_cough_bits_generate_independent_native_prompts(self):
        good = 0x3000 | 0xc0 | 0x20 | 0x10 | 0x8
        self.assertEqual(evaluate(good, 26)['quality_code'], 'NNNN')
        for mask in (0x80, 0x40, 0xc0):
            self.assertEqual(evaluate(good & ~mask, 26)['quality_code'], 'YNNN')
        self.assertEqual(evaluate(good & ~0x20, 26)['quality_code'], 'NYNN')
        self.assertEqual(evaluate(good & ~0x8, 26)['quality_code'], 'NNNY')

    def test_native_age_boundary_and_alternate_expiration_flags(self):
        base = 0x3000 | 0xe0 | 0x8
        self.assertEqual(evaluate(base | 0x10, 14)['quality_code'], 'NNNN')
        self.assertEqual(evaluate(base | 0x10, 13)['quality_code'], 'NNYN')
        self.assertEqual(evaluate(base | 0x8000, 13)['quality_code'], 'NNNN')
        self.assertEqual(evaluate(base | 0x8000, 14)['quality_code'], 'NNYN')
        for age in (13, 14):
            self.assertEqual(evaluate(base | 0x800, age)['quality_code'], 'NNNN')

    def test_unknown_age_or_family_never_produces_a_pass(self):
        for age in (None, -1, float('nan'), True, '26'):
            q = evaluate(0x3fe8, age)
            self.assertEqual(q['status'], 'unknown')
            self.assertNotIn('quality_code', q)
        self.assertEqual(evaluate(0, 26)['status'], 'unknown')
        for bad in (True, -1, 65536, '3fe8'):
            with self.assertRaises(ValueError): evaluate(bad, 26)

    def test_bev_and_cough_are_reported_as_information_without_changing_values(self):
        params = params_for(FIXTURE['trials'][0])
        a2 = bytearray.fromhex(params['mir']['a2']['raw_hex'])
        word = int.from_bytes(a2[10:12], 'big') & ~0x20
        a2[10:12] = word.to_bytes(2, 'big')
        params['mir']['a2']['raw_hex'] = a2.hex()
        before = deepcopy(params)
        message = quality_text(annotate(params, 26))
        self.assertNotIn('Volumen extrapolado', message)
        self.assertNotIn('mL', message)
        self.assertIn('sin toser', message)
        self.assertNotIn('Operador:', message)
        self.assertEqual(params, before)

    def test_context_uses_study_date_and_does_not_cross_cpfs_or_breeze(self):
        params = params_for(FIXTURE['trials'][0])
        old = {'birth_date':'2012-11-29'}
        for day, age in [('2026-11-28',13), ('2026-11-29',14)]:
            self.assertEqual(annotate_for_study(params,old,{'created_at':day+'T10:00:00'})['mir_quality']['age_years'],age)
        cpfs = {'device':{'driver_id':'cpfs'}, 'fvc':3.}
        self.assertIs(annotate(cpfs,26),cpfs)
        missing = annotate_for_study(params,{'birth_date':''},{'created_at':'bad'})
        self.assertEqual(missing['mir_quality']['status'],'unknown')

    def test_cache_is_rebuilt_from_original_a2_and_missing_sources_are_unknown(self):
        params = params_for(FIXTURE['trials'][0])
        params['mir_quality'] = {'profile':PROFILE,'status':'no_warnings','warnings':[]}
        self.assertEqual(annotate(params,26)['mir_quality']['quality_code'],'NNYY')
        params['mir']['a2']['raw_hex']='bad'
        self.assertEqual(annotate(params,26)['mir_quality']['status'],'unknown')

    def test_feedback_visible_in_table_summary_and_report_without_ats_grading(self):
        params = annotate(params_for(FIXTURE['trials'][0]),26)
        text = quality_text(params)
        self.assertIn('Espirá durante más tiempo',text)
        self.assertIn('Expulsá todo el aire',text)
        self.assertNotIn(params['validation_notice'],text)
        self.assertTrue(all(state['state']=='unknown' for state in assessment(params).values()))
        rows=[{'review_status':'accepted','processing_json':json.dumps(params)}]
        notices=validation_notices(rows)
        self.assertTrue(any('Expulsá todo el aire' in n for n in notices))
        self.assertEqual(validation_notices([{**rows[0],'review_status':'rejected'}]),[])
        original = params_for(FIXTURE['trials'][0])
        legacy_rows = [{'review_status':'accepted','processing_json':json.dumps(original)}]
        before = deepcopy(legacy_rows)
        notices = validation_notices(legacy_rows, {'birth_date':'2000-11-27'},
                                    {'created_at':'2026-11-28T16:00:00'})
        self.assertTrue(any('Expulsá todo el aire' in n for n in notices))
        self.assertEqual(legacy_rows, before)


class MirQualityUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.qt=QApplication.instance() or QApplication([])

    def test_capture_persists_prompts_and_reopen_and_export_keep_them(self):
        from app import db
        from app.main_window import MainWindow
        from app.study_transfer import export_studies,read_package
        from PySide6.QtCore import QThread
        with TemporaryDirectory() as tmp, patch.object(db,'DB_PATH',Path(tmp)/'study.db'), patch.object(QThread,'start'), patch('usb.core.find',return_value=None):
            db.init_db()
            patient=db.create_patient('Jeringa','MIR',birth_date='2000-11-27',no_btps=True)
            study=db.create_session(patient,height_cm=175.,weight_kg=75.)
            window=MainWindow()
            try:
                window.load_study(study)
                raw=params_for(FIXTURE['trials'][0]); before=deepcopy(raw)
                window.measurement_finished([],raw)
                record=db.list_maneuvers_for_session(study)[0]
                saved=json.loads(record['processing_json'])
                self.assertEqual(raw,before)
                self.assertEqual(saved['mir_quality']['quality_code'],'NNYY')
                self.assertEqual(saved['mir']['a2'],before['mir']['a2'])
                window.load_study(study)
                items=[window.maneuver_table.item(r,17).text() for r in range(window.maneuver_table.rowCount()) if window.maneuver_table.item(r,17)]
                self.assertTrue(any('Expulsá todo el aire' in t for t in items))
                pkg=Path(tmp)/'mir.espiro';export_studies(pkg,[study])
                exported=json.loads(read_package(pkg)[0].maneuvers[0]['processing_json'])
                self.assertEqual(exported['mir_quality'],saved['mir_quality'])
            finally:
                window._device_requested=False
                window.close()

if __name__=='__main__':unittest.main()
