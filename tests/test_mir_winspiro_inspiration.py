"""Winspiro 01/12 recording: initial inspiration, no final stored INSP branch."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.fvc_display import display_curves
from test_mir_driver import Clock
from test_mir_validation_20261130 import RecordedUSB

FIXTURE=json.loads((Path(__file__).parent/'fixtures/mir_winspiro_initial_inspiration_20261201.json').read_text())


class WinspiroInspirationTests(unittest.TestCase):
    def test_final_inspiration_matches_winspiro_bytes_indices_and_static_projection(self):
        from test_mir_validation_20261130 import replay
        fixture=json.loads((Path(__file__).parent/'fixtures/mir_winspiro_final_inspiration_20261201.json').read_text())
        with TemporaryDirectory() as folder:
            result,preview=replay(folder,fixture)
        params=result.params
        stored=fixture['winspiro']['curves'][0]['stored']
        raw=params['mir']['a3']
        self.assertEqual((raw['n_fv'],raw['n_insp'],raw['n_vt']),(77,84,38))
        self.assertEqual(bytes(raw['fv_raw_be16']+raw['insp_raw_be16']+raw['vt_raw_be16']).hex(),stored['curve_hex'])
        self.assertEqual(int(stored['INSPStart']),77)
        self.assertEqual(int(stored['VTStart']),161)
        mapping={'fvc':('FVC_L',1),'fev1':('FEV1_L',1),'pef':('PEF_Lps',1),
                 'duracion':('FET_s',1),'fef25':('FEF25_Lps',1),'fef50':('FEF50_Lps',1),
                 'fef75':('FEF75_Lps',1),'fef2575':('FEF2575_Lps',1),'fev3':('FEV3_L',1),
                 'fev1_fvc':('FEV1_FVC_pct',100),'fev3_fvc':('FEV3_FVC_pct',100),'bev':('EVol_mL',1000)}
        for key,(source,divisor) in mapping.items():
            self.assertAlmostEqual(params[key],fixture['winspiro']['stored_parameters'][source]/divisor)
        # Independent inputs are Winspiro's stored bytes/indices/scales.
        # Formula comes from static native analysis, not new AddXY capture.
        data=bytes.fromhex(stored['curve_hex'])
        step=float(stored['step']);amplitude=float(stored['ampliFlusso'])
        inspiration=data[int(stored['INSPStart']):int(stored['VTStart'])]
        projected=params['mir']['drawing']['flow_volume_inspiration']
        self.assertEqual(len(projected),84)
        for i,(point,value) in enumerate(zip(projected,inspiration)):
            self.assertAlmostEqual(point[0],3.85-(i+1)*step,places=12)
            self.assertAlmostEqual(point[1],-value*amplitude,places=12)
        self.assertAlmostEqual(projected[-1][0],-.35)
        self.assertLess(min(point[1] for point in projected),0.)
        fv,vt=display_curves(params)
        self.assertEqual(len(fv),162)  # Origin anchor + 77 EXP + 84 INSP.
        self.assertEqual(vt[-1],[3.75,3.85,0.])
        self.assertEqual(params['mir']['a2']['raw_hex'],fixture['trial']['a2']['raw_hex'])
        self.assertEqual(params['mir']['a3']['raw_hex'],fixture['trial']['a3']['raw_hex'])

    def test_exact_recorded_exchange_matches_storage_without_inventing_final_inspiration(self):
        with TemporaryDirectory() as folder:
            usb=RecordedUSB(FIXTURE['operations'])
            clock=Clock()
            driver=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,
                                 record_path=Path(folder)/'replay.jsonl')
            try:
                driver.open();driver.prepare(lambda _:None)
                config=CaptureConfig(driver.environment_for_patient(True))
                driver.start_capture(config)
                samples=[]
                while usb.operations[usb.cursor]['kind']=='query':
                    for sample in driver.read_samples():
                        samples.append(driver.capture_sample(sample,samples[0] if samples else sample,config))
                result=driver.finalize_capture(samples,config)
                self.assertEqual(usb.cursor,len(usb.operations))
            finally:driver.close()
        params=result.params
        mapping={'fvc':('FVC_L',1),'fev1':('FEV1_L',1),'pef':('PEF_Lps',1),
                 'duracion':('FET_s',1),'fef25':('FEF25_Lps',1),'fef50':('FEF50_Lps',1),
                 'fef75':('FEF75_Lps',1),'fef2575':('FEF2575_Lps',1),'fev3':('FEV3_L',1),
                 'fev1_fvc':('FEV1_FVC_pct',100),'fev3_fvc':('FEV3_FVC_pct',100),'bev':('EVol_mL',1000)}
        for key,(stored,divisor) in mapping.items():
            with self.subTest(key=key):
                self.assertAlmostEqual(params[key],FIXTURE['winspiro']['stored_parameters'][stored]/divisor)
        for block in ('a2','a3'):
            self.assertEqual(params['mir'][block]['raw_hex'],FIXTURE['trial'][block]['raw_hex'])
        raw=params['mir']['a3']
        self.assertEqual((raw['n_fv'],raw['n_insp'],raw['n_vt']),(79,0,46))
        stored=FIXTURE['winspiro']['curves'][0]['stored']
        self.assertEqual(bytes(raw['fv_raw_be16']+raw['vt_raw_be16']).hex(),stored['curve_hex'])
        self.assertEqual(stored['INSPStart'],stored['VTStart'])
        self.assertEqual(params['mir']['drawing']['flow_volume_inspiration'],[])
        fv,vt=display_curves(params)
        self.assertTrue(all(q>=0 for _,_,q in fv))
        self.assertEqual(vt[-1],[4.59,3.95,0.])
        signs=[-1 if s['flow_lps']<0 else 1 if s['flow_lps']>0 else 0 for s in result.samples]
        self.assertEqual(signs,[-1]*109+[1]*131)


if __name__=='__main__':unittest.main()
