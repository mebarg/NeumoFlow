from copy import deepcopy
import json
import unittest

from app.interpretation import generate_report
from app.cpfs_environment import measurement_environment
from app.reference_values import gli2012_for_maneuver
from app.breeze_references import references as breeze_references

PATIENT={'no_btps':False,'birth_date':'1970-01-01','sex':'F','ethnicity':'caucasian'}
SESSION={'created_at':'2026-10-24T10:00:00','height_cm':165.}


def refs(patient,session,values):
    return {'fvc':{'lln':3.,'predicted':5.},'fev1':{'lln':2.,'predicted':4.},
            'fev1_fvc':{'lln':.7,'predicted':.8}}


def records(fvc=4.,fev1=3.,phase='pre'):
    env=measurement_environment('patient',22.,764.,86.,30.)
    processing={'inicio_aceptable':True,'fev1_tiempo_cubierto':True,'meseta_eofe':True,'environment':env}
    return [{'review_status':'accepted','phase':phase,'fvc':fvc,'fev1':fev1,
             'quality_errors_json':'[]','processing_json':json.dumps(processing)} for i in range(3)]


class InterpretationTests(unittest.TestCase):
    def report(self,rows,**kwargs):
        return generate_report(PATIENT,SESSION,rows,references=refs,**kwargs)

    def test_patterns_and_exact_lower_limit(self):
        for fvc,fev1,expected in [(4,3,'dentro de los límites'),(4,2.8,'dentro de los límites'),
                                  (4,2,'alteración ventilatoria obstructiva'),
                                  (2.5,2.3,'FVC reducida con cociente'),
                                  (2.5,1,'no se confirma un patrón mixto')]:
            with self.subTest(fvc=fvc,fev1=fev1):
                self.assertIn(expected,self.report(records(fvc,fev1)))
        self.assertIn('confirmar restricción',self.report(records(2.5,2.3)))

    def test_quality_missing_curves_and_environment_limit_but_do_not_suppress_pattern(self):
        for kind in ('quality','environment','legacy','short','nonfinite'):
            rows=records(4,2)
            if kind=='quality':rows[0]['quality_errors_json']='["BEV alto"]'
            elif kind=='environment':
                p=json.loads(rows[0]['processing_json']);p['environment']={};rows[0]['processing_json']=json.dumps(p)
            elif kind=='legacy':rows[0]['processing_json']=None
            elif kind=='short':rows=rows[:1]
            else:rows[0]['fvc']=float('nan')
            text=self.report(rows)
            self.assertNotIn('Interpretación del patrón no emitida',text)
            self.assertIn('Hallazgos compatibles con alteración ventilatoria obstructiva',text)
            self.assertIn('Interpretación orientativa del patrón (calidad limitada)',text)
            self.assertIn('Limitaciones del estudio:',text)
        text=generate_report(PATIENT,SESSION,records(),references=lambda *a:None)
        self.assertIn('referencias GLI incompletas',text)
        self.assertIn('Interpretación del patrón no emitida',text)
        self.assertNotIn('Hallazgos compatibles',text)

    def test_single_maneuver_classifies_patterns_with_explicit_quality_limitations(self):
        for fvc,fev1,pattern in ((4.,2.,'alteración ventilatoria obstructiva'),
                                (4.,3.,'dentro de los límites'),
                                (2.5,2.3,'FVC reducida con cociente')):
            rows=records(fvc,fev1)[:1]
            rows[0]['processing_json']=None
            before=deepcopy(rows)
            text=self.report(rows)
            self.assertIn(pattern,text)
            self.assertIn('no cumple el mínimo de tres maniobras',text)
            self.assertIn('Repetibilidad no evaluable con una sola maniobra',text)
            self.assertIn('Aceptabilidad no acreditada',text)
            self.assertEqual(rows,before)

    def test_missing_or_incoherent_values_and_missing_normal_limits_still_block(self):
        for fvc,fev1 in ((None,2.),(4.,None),(0.,2.),(float('nan'),2.),(2.,3.)):
            text=self.report(records(fvc,fev1)[:1])
            self.assertIn('Interpretación del patrón no emitida',text)
            self.assertNotIn('Hallazgos compatibles',text)
        missing=refs(None,None,None)
        missing['fev1_fvc'].pop('lln')
        text=generate_report(PATIENT,SESSION,records(),references=lambda *args:missing)
        self.assertIn('faltan referencias válidas con límite inferior',text)
        self.assertNotIn('Hallazgos compatibles',text)

    def test_known_acceptability_failure_is_distinguished_from_unknown_quality(self):
        rows=records(4.,2.)
        params=json.loads(rows[0]['processing_json'])
        params['inicio_aceptable']=False
        rows[0]['processing_json']=json.dumps(params)
        text=self.report(rows)
        self.assertIn('criterios de aceptabilidad no cumplidos',text)
        self.assertIn('alteración ventilatoria obstructiva',text)

    def test_repeatability_and_child_age_rule(self):
        rows=records()
        rows[1]['fvc']=3.6
        rows[2]['fvc']=3.55
        self.assertIn('FVC no repetible',self.report(rows))
        self.assertIn('Estudio que no cumple criterios de repetibilidad',self.report(rows))
        self.assertIn('Interpretación orientativa del patrón',self.report(rows))
        small=records(1.,.8)
        small[1]['fvc']=small[2]['fvc']=.88
        adult=self.report(small)
        child=generate_report({**PATIENT,'birth_date':'2021-01-01'},SESSION,small,references=refs)
        self.assertNotIn('FVC no repetible',adult)
        self.assertIn('FVC no repetible',child)

    def test_response_is_strictly_greater_than_ten_percent_predicted(self):
        text=self.report(records()+records(4.,3.4,'post'))
        self.assertIn('Sin respuesta broncodilatadora significativa',text)
        text=self.report(records()+records(4.,3.4001,'post'))
        self.assertIn('Respuesta broncodilatadora significativa según',text)
        self.assertIn('no establece por sí sola asma ni EPOC',text)

    def test_response_with_quality_or_environment_mismatch_is_compared_with_notes_below(self):
        post=records(4.,3.6,'post')
        post[0]['quality_errors_json']='["Tos"]'
        text=self.report(records()+post)
        result,notes=text.split('LIMITACIONES Y OBSERVACIONES')
        self.assertIn('Respuesta broncodilatadora significativa',result)
        self.assertIn('Aceptabilidad no acreditada',notes)
        self.assertNotIn('alertas de calidad',result)
        post=records(4.,3.6,'post')
        for row in post:
            p=json.loads(row['processing_json']);p['environment']['conditions']['temperature_C']=24.
            row['processing_json']=json.dumps(p)
        text=self.report(records()+post)
        result,notes=text.split('LIMITACIONES Y OBSERVACIONES')
        self.assertIn('Respuesta broncodilatadora significativa',result)
        self.assertIn('condiciones de adquisición PRE/POST no coinciden',notes)

    def test_single_pre_and_post_have_simple_interpretation_before_all_limitations(self):
        for post_fev1,expected in ((2.6,'Respuesta broncodilatadora significativa'),
                                   (2.3,'Sin respuesta broncodilatadora significativa')):
            rows=records(4.,2.)[:1]+records(4.,post_fev1,'post')[:1]
            for r in rows:r['processing_json']=None
            before=deepcopy(rows)
            text=self.report(rows)
            result,notes=text.split('LIMITACIONES Y OBSERVACIONES')
            self.assertTrue(result.startswith('INTERPRETACIÓN'))
            self.assertIn('PRE: Hallazgos compatibles con alteración ventilatoria obstructiva',result)
            self.assertIn(expected,result)
            self.assertNotIn('menos de tres',result)
            self.assertNotIn('Aceptabilidad',result)
            self.assertNotIn('repetibilidad',result)
            self.assertIn('no cumple el mínimo de tres',notes)
            self.assertIn('Repetibilidad no evaluable',notes)
            self.assertIn('Aceptabilidad no acreditada',notes)
            self.assertEqual(rows,before)

    def test_response_uses_available_metrics_without_requiring_all_pattern_limits(self):
        incomplete=refs(None,None,None)
        incomplete['fev1_fvc'].pop('lln')
        rows=records(4.,2.)[:1]+records(4.,2.6,'post')[:1]
        text=generate_report(PATIENT,SESSION,rows,references=lambda *args:incomplete)
        result=text.split('LIMITACIONES Y OBSERVACIONES')[0]
        self.assertIn('Interpretación del patrón no emitida',result)
        self.assertIn('Respuesta broncodilatadora significativa',result)
        # Missing FEV1 cannot turn a positive FVC response into "not evaluated".
        text=self.report(records(4.,2.)[:1]+records(4.6,None,'post')[:1])
        self.assertIn('Respuesta broncodilatadora significativa',text)
        self.assertIn('Respuesta no evaluable en FEV1',text)
        text=self.report(records(4.,2.)[:1]+records(4.,None,'post')[:1])
        self.assertIn('No se observa respuesta significativa en FVC',text)
        self.assertNotIn('Sin respuesta broncodilatadora significativa',text)

    def test_response_does_not_use_excluded_post_or_incoherent_values(self):
        text=self.report(records(4.,2.)[:1])
        self.assertIn('falta una fase POST incluida',text)
        post=records(4.,3.,'post')[:1]
        post[0]['review_status']='excluded'
        self.assertIn('falta una fase POST incluida',self.report(records(4.,2.)[:1]+post))
        text=self.report(records(4.,2.)[:1]+records(2.,3.,'post')[:1])
        self.assertIn('valores POST incoherentes',text)
        self.assertNotIn('Respuesta broncodilatadora significativa',text)
        text=self.report(records(4.,3.,'post')[:1])
        self.assertIn('falta una fase PRE incluida',text)

    def test_breeze_exported_residuals_classify_low_fvc_without_replacing_historical_limits(self):
        source={'origin':'breeze','predicted':{'fvc':3.50,'fev1':2.73,'fev1_fvc':.79},
                'standard_deviation':{'fvc':.43,'fev1':.3667,'fev1_fvc':.06}}
        session={**SESSION,'source_json':json.dumps(source)}
        rows=records(2.51,2.07)+records(2.41,1.99,'post')
        patient={**PATIENT,'sex':''}
        before=deepcopy((rows,session,patient))
        text=generate_report(patient,session,rows)
        result,notes=text.split('LIMITACIONES Y OBSERVACIONES')
        self.assertIn('FVC reducida con cociente FEV1/FVC conservado',result)
        self.assertIn('Sin respuesta broncodilatadora significativa',result)
        self.assertNotIn('Interpretación del patrón no emitida',result)
        self.assertNotIn('alteración ventilatoria obstructiva',result)
        self.assertIn('residuos estandarizados calculados',notes)
        self.assertIn('no se recuperó el LIN histórico',notes)
        refs=gli2012_for_maneuver(patient,session,{'fvc':2.51,'fev1':2.07,'fev1_fvc':2.07/2.51})
        self.assertIsNone(refs['fvc']['lln'])
        self.assertEqual(refs['fvc']['predicted'],3.50)
        self.assertEqual((rows,session,patient),before)
        # No normality decision from percentages alone or an invalid export.
        source['standard_deviation']['fev1_fvc']=0.
        text=generate_report(patient,{**session,'source_json':json.dumps(source)},rows)
        self.assertIn('Interpretación del patrón no emitida',text)

    def test_breeze_residual_cutoff_is_strict_and_requires_traceable_method(self):
        source=json.dumps({'origin':'breeze','predicted':{'fvc':4.,'fev1':3.,'fev1_fvc':.8},
                           'standard_deviation':{'fvc':.5,'fev1':.5,'fev1_fvc':.05}})
        for ratio,low in ((.8-1.645*.05,False),(.8-1.645001*.05,True)):
            values={'fvc':4.,'fev1':ratio*4.,'fev1_fvc':ratio}
            references=breeze_references(source,values)
            text=generate_report(PATIENT,SESSION,records(4.,ratio*4.),references=lambda *args:references)
            self.assertEqual('alteración ventilatoria obstructiva' in text,low)
            references['fev1_fvc']['zscore_method']=None
            text=generate_report(PATIENT,SESSION,records(4.,ratio*4.),references=lambda *args:references)
            self.assertIn('Interpretación del patrón no emitida',text)

    def test_syringe_empty_and_excluded_maneuvers(self):
        self.assertIn('no corresponde una interpretación clínica',
                      generate_report({**PATIENT,'no_btps':True},SESSION,records(),references=refs))
        excluded=records()
        for row in excluded:row['review_status']='excluded'
        self.assertIn('No hay maniobras seleccionadas',self.report(excluded))
        original=deepcopy(excluded)
        self.report(excluded)
        self.assertEqual(excluded,original)


if __name__=='__main__':unittest.main()
