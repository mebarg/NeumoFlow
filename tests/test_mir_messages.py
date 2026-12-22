"""Old MiniSpir notices are hidden without dropping useful measurement feedback."""
import unittest
from app.devices.mir_messages import measurement_notice,measurement_warnings


class MirMessagesTests(unittest.TestCase):
    def test_keeps_incomplete_and_missing_tidal_profile_feedback(self):
        params={'device':{'driver_id':'mir-minispir-ii'},'warnings':[
            'MIR · MVV en validación; no constituye liberación clínica. Captura incompleta: no se informa MVV. Repetí la maniobra.']}
        original=list(params['warnings'])
        self.assertEqual(measurement_warnings(params),['Captura incompleta: no se informa MVV. Repetí la maniobra.'])
        self.assertEqual(params['warnings'],original)
        self.assertEqual(measurement_notice('MIR · SVC inspiratoria en validación; no constituye liberación clínica. Sin perfil respiratorio medido: IC, ERV y VT no informados.'),
                         'Sin perfil respiratorio medido: IC, ERV y VT no informados.')

    def test_keeps_direction_mismatch_and_unavailable_curve_feedback(self):
        mismatch='El equipo informó IVC; se había solicitado EVC. Revisá la maniobra.'
        params={'device':{'driver_id':'mir-minispir-ii'},'warnings':[mismatch,'MIR · SVC inspiratoria en validación; no constituye liberación clínica.']}
        self.assertEqual(measurement_warnings(params),[mismatch])
        self.assertEqual(measurement_notice('MIR: resultado parcial en validación; curvas finales no disponibles.'),
                         'MIR: resultado parcial; curvas finales no disponibles.')

    def test_does_not_reword_other_driver_feedback(self):
        params={'device':{'driver_id':'cpfs-d'},'warnings':['Nivel espiratorio no estable: IC y ERV no informados.']}
        self.assertEqual(measurement_warnings(params),params['warnings'])

    def test_previous_device_notices_keep_warnings_in_reports(self):
        from app.fvc_display import respiratory_validation_notices
        from app.fvc_quality import quality_text
        old = 'Curvas experimentales. Captura incompleta.'
        for driver in ('cpfs-d', 'mir-minispir-ii', 'mir-spirobank-ii'):
            params = {'device': {'driver_id': driver}, 'warnings': [old], 'validation_notice': old}
            records = [{'included': True, 'result': params}]
            expected = ['Curvas en validación. Captura incompleta.']
            self.assertEqual(respiratory_validation_notices(records), expected)
            self.assertEqual(measurement_warnings(params), expected)
            self.assertNotIn('experimental', quality_text(params).lower())
            self.assertEqual(params['validation_notice'], old)
            self.assertEqual(params['warnings'], [old])
