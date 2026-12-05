"""BTPS/calibration pass-through contract and bounded read-only USB auditing."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from app.devices.mir import MiniSpirDriver
from app.devices.mir_conditions import read_conditions, result_policy
from app.devices.mir_protocol import MirProtocolError, decode_results
from test_mir_calibration import CalibrationUSB
from test_mir_driver import Clock


class MirConditionsTests(unittest.TestCase):
    def test_replay_matches_actual_device_audit_of_29_november(self):
        from collections import deque
        fixture=json.loads((Path(__file__).parent/'fixtures/mir_conditions_20261129.json').read_text())
        with TemporaryDirectory() as folder:
            usb=CalibrationUSB()
            usb.coefficients=deque(bytes.fromhex(e['raw_hex']) for e in fixture['usb_events']
                                   if e['event']=='query' and e['request']==1)
            usb.read_exact=lambda length:bytes.fromhex(fixture['conditions']['identity']['raw_hex'])
            original=usb.query
            usb.query=lambda request,**kw:bytes.fromhex(fixture['conditions']['reported_in87_raw_hex']) if request==0x87 else original(request,**kw)
            d=self.driver(folder,usb)
            try:
                self.assertEqual(read_conditions(d),fixture['conditions'])
                self.assertEqual(usb.commands,fixture['commands'])
                self.assertNotIn(0x85,usb.commands)
            finally:d.close()

    def driver(self, folder, usb):
        clock=Clock()
        d=MiniSpirDriver(transport=usb,clock=clock,sleep=clock.sleep,record_path=Path(folder)/'usb.jsonl')
        d.open();d.prepare(lambda _:None)
        return d

    def test_idle_audit_reads_signed_coefficients_and_in87_without_writes_or_fvc(self):
        with TemporaryDirectory() as folder:
            usb=CalibrationUSB();d=self.driver(folder,usb)
            try:
                result=read_conditions(d)
                self.assertEqual(result['expiration_pct'],-2.46)
                self.assertEqual(result['inspiration_pct'],-2.89)
                self.assertEqual(result['coefficients_wire_hex'],'ff0afedf')
                self.assertEqual(result['reported_in87_factor'],1.092)
                self.assertFalse(result['coefficients_written'])
                self.assertFalse(result['capture_started'])
                self.assertEqual(usb.commands,[0,0x81,0,0])
                self.assertNotIn(0x85,usb.commands)
                self.assertNotIn(0x86,usb.commands)
                events=[json.loads(line) for line in d.record_path.read_text().splitlines()]
                self.assertEqual(events[-1]['event'],'measurement_conditions_readonly')
            finally:d.close()

    def test_audit_is_rejected_during_acquisition_without_sending_a_request(self):
        with TemporaryDirectory() as folder:
            usb=CalibrationUSB();d=self.driver(folder,usb)
            d.active=True
            try:
                with self.assertRaises(RuntimeError):read_conditions(d)
                self.assertEqual(usb.commands,[0])
            finally:d.active=False;d.close()

    def test_invalid_factor_and_missing_coefficients_are_bounded_and_not_successful_audits(self):
        for bad in ('factor','coefficients'):
            with self.subTest(bad=bad), TemporaryDirectory() as folder:
                usb=CalibrationUSB();d=self.driver(folder,usb)
                if bad=='coefficients':usb.coefficients.clear()
                else:
                    old=usb.query
                    usb.query=lambda request,**kw: bytes.fromhex('870000') if request==0x87 else old(request,**kw)
                try:
                    with self.assertRaises(MirProtocolError):read_conditions(d)
                    self.assertNotIn(0x85,usb.commands)
                    self.assertNotIn('measurement_conditions_readonly',d.record_path.read_text())
                finally:d.close()

    def test_policy_is_metadata_and_never_applies_factors_to_device_results(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/mir_winspiro_stored_20261128.json').read_text())
        for trial in fixture['trials']:
            params=decode_results(bytes.fromhex(trial['a2_hex']),bytes.fromhex(trial['a3_hex']))
            policy=params['mir']['measurement_policy']
            self.assertFalse(policy['host_btps_applied'])
            self.assertFalse(policy['host_calibration_applied'])
            self.assertFalse(policy['syringe_setting_disables_device_btps'])
            self.assertEqual(params['fvc'],trial['stored_metrics']['FVC_L'])
            self.assertEqual(params['fev1'],trial['stored_metrics']['FEV1_L'])
            self.assertEqual(params['pef'],trial['stored_metrics']['PEF_Lps'])
            policy['manufacturer_expiratory_btps_factor']=999
            self.assertEqual(result_policy()['manufacturer_expiratory_btps_factor'],1.026)

    def test_patient_mode_is_explicitly_validation_without_host_btps(self):
        with TemporaryDirectory() as folder:
            d=self.driver(folder,CalibrationUSB())
            try:
                patient=d.environment_for_patient(False)
                self.assertEqual(patient['mode'],'patient')
                self.assertFalse(patient['clinical_release'])
                self.assertFalse(patient['btps_applied_by_neumoflow'])
                self.assertFalse(d.environment_for_patient(True)['syringe_setting_disables_device_btps'])
            finally:d.close()

    def test_each_a2_parameter_is_passed_through_independently(self):
        # Controlled host replay, not evidence of how firmware applies BTPS.
        # Independent ratios and times must survive even when inconsistent
        # with a changed volume: the host must not recompute device results.
        fields = {
            'fvc': (7, 100), 'fev1': (8, 100), 'pef': (9, 100),
            'fef75': (10, 100), 'fef2575': (11, 100),
            'duracion': (12, 100), 'fev1_fvc': (16, 1000),
            'fef25': (20, 100), 'fef50': (21, 100), 'bev': (22, 1000),
            'fev3': (35, 100), 'fev3_fvc': (36, 1000),
        }
        fixture=json.loads((Path(__file__).parent/'fixtures/mir_winspiro_stored_20261128.json').read_text())
        for trial in fixture['trials']:
            raw=bytes.fromhex(trial['a2_hex'])
            curve=bytes.fromhex(trial['a3_hex'])
            baseline=decode_results(raw,curve)
            for name,(word,divisor) in fields.items():
                with self.subTest(trial=trial['label'],parameter=name):
                    changed=bytearray(raw)
                    value=int.from_bytes(raw[2*word:2*word+2],'big')+1
                    changed[2*word:2*word+2]=value.to_bytes(2,'big')
                    actual=decode_results(changed,curve)
                    self.assertEqual(actual[name],value/divisor)
                    for other in fields.keys()-{name}:
                        self.assertEqual(actual[other],baseline[other])
                    self.assertEqual(actual['mir']['a3']['raw_hex'],curve.hex())
                    self.assertEqual(actual['mir']['a2']['raw_hex'],changed.hex())

if __name__=='__main__':unittest.main()
