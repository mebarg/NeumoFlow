"""Regression for the real 01/12 FVC rejected when A3 included inspiration."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.devices import CaptureConfig
from app.devices.mir import MiniSpirDriver
from app.devices.mir_protocol import decode_results, MirProtocolError
from app.fvc_display import display_curves
from test_mir_driver import Clock
from test_mir_validation_20261130 import RecordedUSB

FIXTURE=json.loads((Path(__file__).parent/'fixtures/mir_inspiration_20261201.json').read_text())
BULKS=[bytes.fromhex(o['raw_hex']) for o in FIXTURE['operations'] if o['kind']=='bulk']
IDENTITY,A2,A3=BULKS


class MirInspirationTests(unittest.TestCase):
    def test_real_three_segment_download_replays_through_driver_without_losing_metrics(self):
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
                params=result.params
                self.assertEqual(usb.cursor,len(usb.operations))
                for name,value in {'fvc':3.75,'fev1':2.86,'pef':7.12,'duracion':5.07,'bev':.05}.items():
                    self.assertEqual(params[name],value)
                raw=params['mir']['a3']
                self.assertEqual((raw['n_fv'],raw['n_insp'],raw['n_vt']),(75,75,51))
                words=raw['fv_raw_be16']+raw['insp_raw_be16']+raw['vt_raw_be16']
                self.assertEqual(b''.join(w.to_bytes(2,'big') for w in words),A3)
                self.assertEqual(len(A3),402)
                self.assertEqual(raw['insp_raw_be16'][:3],[0,7,18])
                self.assertEqual(raw['vt_raw_be16'][:3],[1,24,45])
                self.assertEqual(raw['inspiration_status'],'experimental-static-projection')
                fv,vt=display_curves(params)
                self.assertEqual(len(fv),151)
                self.assertEqual(fv[0],[0.,0.,0.])
                self.assertTrue(any(q<0 for _,_,q in fv[76:]))
                self.assertTrue(all(q<=0 for _,_,q in fv[76:]))
                self.assertEqual(fv[76],[0.,3.70,0.])
                self.assertAlmostEqual(fv[77][1],3.65)
                self.assertAlmostEqual(fv[77][2],-7*.0627)
                self.assertAlmostEqual(fv[-1][1],0.)
                self.assertEqual(vt[-1],[5.07,3.75,0.])
                self.assertTrue(any(s['flow_lps']<0 for s in result.samples))
            finally:driver.close()

    def test_lengths_remain_strict_and_inspiration_does_not_leak_into_vt(self):
        for bad in (A3[:-2],A3+b'\x00\x00',A3[:-1]):
            with self.subTest(length=len(bad)),self.assertRaises(MirProtocolError):
                decode_results(A2,bad)
        changed=bytearray(A2)
        changed[118:120]=bytes(2)  # Incorrectly declaring no INSP is still rejected.
        with self.assertRaises(MirProtocolError):decode_results(changed,A3)

    def test_inspiratory_projection_uses_original_step_and_does_not_change_vt(self):
        from app.devices.mir_drawing import draw_curves
        options=dict(step_l=.05,amplitude_lps=.1,fvc_l=.8,fet_s=2.,origin_l=0.)
        exp=draw_curves([10]*8,**options)
        loop=draw_curves([10]*8,inspiration_values=[0,20,10,0],**options)
        self.assertEqual(loop['volume_time'],exp['volume_time'])
        self.assertEqual(loop['flow_volume_expiration'],exp['flow_volume'])
        for (v,q),(ev,eq) in zip(loop['flow_volume_inspiration'],[(.75,0.),(.70,-2.),(.65,-1.),(.60,0.)]):
            self.assertAlmostEqual(v,ev);self.assertEqual(q,eq)
        self.assertEqual(loop['input_mapping']['vt_start'],12)
        with self.assertRaises(ValueError):draw_curves([10]*8,inspiration_values=[256],**options)


if __name__=='__main__':unittest.main()
