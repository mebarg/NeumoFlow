"""CPFS/D adapter. Preserves the existing signal/metrics algorithms and raw data."""
from dataclasses import replace
import time

from app import spirometry
from app.calibration_recording import CalibrationRecording
from app.cpfs_environment import annotate_sample
from app.cpfs_signal import FlowSample, RATE
from .base import CaptureResult, DeviceSample, SpirometerDriver, DeviceDisconnectedError
from .catalog import CPFS


DESCRIPTOR = CPFS


class CPFSDriver(SpirometerDriver):
    descriptor = DESCRIPTOR

    def __init__(self):
        self.device = None
        self.threshold = None
        self.last_data = None

    def open(self):
        if self.device is not None:
            raise RuntimeError('La sesión del equipo ya está abierta')
        try:
            self.device = spirometry.open_device()
        except RuntimeError as exc:
            if str(exc)!='Dispositivo no encontrado':raise
            raise DeviceDisconnectedError('No se encontró CPFS/D USB. Conectalo por USB y volvé a abrir la pestaña de medición.') from exc

    def prepare(self, status, recorder=None):
        status('Puesta a cero: mantené el sensor en reposo')
        self.threshold = spirometry.inicializar(self.device, recorder=recorder) if recorder else spirometry.inicializar(self.device)
        self.last_data = time.monotonic()

    def zero(self, status):
        spirometry.send_bytes(self.device, b'QST\r')
        spirometry.flush(self.device)
        self.prepare(status)

    def start_capture(self, config):
        super().start_capture(config)
        self.device._cpfs_session.samples.clear()

    def read_samples(self, timeout_ms=100):
        try:
            chunk = bytes(self.device.read(spirometry.EP_IN, 128, timeout=timeout_ms))
        except spirometry.usb.core.USBTimeoutError:
            chunk = b''
        except spirometry.usb.core.USBError as exc:
            if exc.errno == 19 or getattr(exc,'backend_error_code',None) == -4:
                raise DeviceDisconnectedError('CPFS/D USB desconectado. Reconectá el equipo y presioná «Flujo cero» para volver a prepararlo.') from exc
            raise
        session = self.device._cpfs_session
        before = session.count
        if chunk:
            session.feed(chunk)
        if session.count != before:
            self.last_data = time.monotonic()
        elif time.monotonic() - self.last_data > 3:
            raise RuntimeError('No llegan muestras USB válidas; revisá la conexión y repetí Flujo cero')
        result = []
        while session.samples:
            native = session.samples.popleft()
            result.append(DeviceSample(native[0], native.base_flow * native.daily_factor,
                                       1/RATE, index=native.sample_index,
                                       raw={'seq': native[1], 'low': native[2], 'high': native[3]},
                                       metadata=getattr(native, 'signal_metadata', {}), native=native))
        return result

    def capture_sample(self, sample, first, config):
        original = sample.native
        t_s = (sample.index - first.index) / RATE
        native = FlowSample(t_s, original[1], original[2], original[3], original.base_flow)
        native.__dict__.update(original.__dict__)
        annotate_sample(native, config.environment)
        flow = spirometry.flujos_de_muestras([native])[0]
        return replace(sample, t_s=t_s, flow_lps=flow,
                       metadata=native.signal_metadata, native=native)

    def preview(self, samples, config):
        return spirometry.calcular_curva_parcial([s.native for s in samples])

    def finish_capture(self, samples, config, marker_time=None):
        native = [s.native for s in samples]
        if config.mode == 'fvc':
            params = spirometry.calcular_parametros(native, umbral_inicio=self.threshold,
                                                   environment=config.environment)
        else:
            from app.respiratory_measurements import analyze_samples
            params = analyze_samples(native, config.mode, marker_time, config.direction,
                                     config.target_seconds, config.environment)
        if params is not None:
            params['device'] = {'driver_id': self.descriptor.id, 'name': self.descriptor.name,
                                'timing': self.descriptor.timing, 'sample_rate_hz': RATE,
                                'quality_profile': self.descriptor.quality_profile,
                                'results_source': 'neumoflow-cpfs-algorithms'}
            if native:
                params['signal'] = getattr(native[0], 'signal_metadata', {})
            params['environment_description'] = ('paciente, corrección ambiental CPFS'
                if config.environment.get('mode') == 'patient' else 'jeringa, sin corrección BTPS')
        return CaptureResult(native, params)

    def is_effort(self, sample):
        return sample.native[2] > self.threshold

    def environment_for_patient(self, no_btps=False):
        return spirometry.ambiente_desde_calibracion(no_btps)

    def describe_environment(self, context):
        return spirometry.descripcion_ambiente(context)

    def calibration_date(self):
        return spirometry._cal.get('fecha')

    def create_calibration_recording(self, environment):
        return CalibrationRecording(environment)

    def capture_calibration_stroke(self, should_stop, on_sample):
        return spirometry.capturar_golpe_calibracion(self.device, should_stop=should_stop,
                                                   on_sample=on_sample)

    def close(self):
        device, self.device = self.device, None
        if device is None:
            return
        try:
            spirometry.send_bytes(device, b'QST\r')
        except Exception:
            pass
        try:
            spirometry.usb.util.release_interface(device, 0)
        finally:
            spirometry.usb.util.dispose_resources(device)
