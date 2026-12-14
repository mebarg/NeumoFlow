import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.capture_diagnostics import record_failed_fvc
from app.cpfs_signal import FlowSample
from app import spirometry


class CaptureDiagnosticsTests(unittest.TestCase):
    def test_failed_capture_preserves_raw_signal_for_exact_replay(self):
        samples=[FlowSample(i*.01,i%128,1000,0,2.) for i in range(200)]
        with TemporaryDirectory() as folder,patch('app.capture_diagnostics.ensure_user_data_dir',return_value=Path(folder)):
            path=record_failed_fvc(samples,2000,{'mode':'syringe'})
            payload=json.loads(path.read_text())
        self.assertEqual(payload['reason'],'raw_expiration_below_threshold')
        self.assertEqual(payload['threshold_raw'],2000)
        self.assertEqual(payload['raw_low_at_peak'],1000)
        self.assertEqual(payload['processed_peak_lps'],2.)
        replay=[]
        for t,seq,low,high,base,daily,environment in payload['samples']:
            sample=FlowSample(t,seq,low,high,base)
            sample.daily_factor=daily;sample.environment_factor=environment
            replay.append(sample)
        self.assertIsNone(spirometry.calcular_parametros(replay,umbral_inicio=payload['threshold_raw']))
        self.assertEqual([tuple(s) for s in replay],[tuple(s) for s in samples])

    def test_empty_capture_and_unwritable_disk_are_nonfatal(self):
        with TemporaryDirectory() as folder,patch('app.capture_diagnostics.ensure_user_data_dir',return_value=Path(folder)):
            path=record_failed_fvc([],2000,{})
            self.assertEqual(json.loads(path.read_text())['reason'],'no_samples')
        with patch('app.capture_diagnostics.ensure_user_data_dir',side_effect=OSError('disk full')), \
                self.assertLogs('app.capture_diagnostics',level='ERROR'):
            self.assertIsNone(record_failed_fvc([],2000,{}))

    def test_cpfs_driver_records_a_capture_when_metrics_cannot_be_calculated(self):
        from app.devices.cpfs import CPFSDriver
        from app.devices import CaptureConfig
        driver=CPFSDriver();driver.threshold=2000
        config=CaptureConfig(environment={'mode':'syringe'})
        with patch('app.capture_diagnostics.record_failed_fvc') as record:
            result=driver.finish_capture([],config)
            self.assertIsNone(result.params)
            record.assert_called_once_with([],2000,config.environment)
