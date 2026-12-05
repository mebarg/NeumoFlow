"""Qt orchestration for registered spirometer drivers; no USB/protocol logic."""
import traceback
from copy import deepcopy
from queue import Queue, Empty
from threading import Event

from PySide6.QtCore import QObject, Signal, Slot

from app.devices import CaptureConfig, DEFAULT_DRIVER, create_driver
from app.devices.base import DeviceDisconnectedError


class StudySessionWorker(QObject):
    """One driver connection per study, with driver-defined samples and clock."""
    status = Signal(str)
    ready = Signal()
    capture_started = Signal()
    effort_marked = Signal(float)
    progress = Signal(object)
    finished = Signal(object, object)
    capture_closed = Signal()
    failed = Signal(str)
    disconnected = Signal(str)
    closed = Signal()

    def __init__(self, driver_id=DEFAULT_DRIVER, driver_factory=None):
        super().__init__()
        self.driver_id = driver_id
        self.driver_factory = driver_factory
        self.commands = Queue()
        self.shutdown_requested = Event()
        self.stop_requested = Event()
        self.environment = None

    def start_capture(self, environment, mode='fvc', direction='evc', target_seconds=12):
        config = CaptureConfig(deepcopy(environment), mode, direction, target_seconds)
        self.environment = config.environment
        self.stop_requested.clear()
        self.commands.put(('capture', config))

    def mark_effort(self):
        self.commands.put(('mark', None))

    def stop(self):
        self.stop_requested.set()

    def zero(self):
        self.commands.put(('zero', None))

    def shutdown(self):
        self.shutdown_requested.set()
        self.stop_requested.set()

    @Slot()
    def run(self):
        driver = None
        samples = None
        try:
            driver = self.driver_factory() if self.driver_factory else create_driver(self.driver_id)
            driver.open()
            driver.prepare(self.status.emit)
            config, first, marker_time = None, None, None
            elapsed = last_preview = 0.
            self.status.emit('Listo')
            self.ready.emit()
            while not self.shutdown_requested.is_set():
                try:
                    command, payload = self.commands.get_nowait()
                except Empty:
                    command = None
                if command == 'zero' and samples is None:
                    driver.zero(self.status.emit)
                    self.status.emit('Listo')
                    self.ready.emit()
                elif command == 'capture' and samples is None:
                    driver.start_capture(payload)
                    config = payload
                    samples, first, marker_time = [], None, None
                    elapsed = last_preview = 0.
                    self.status.emit('Capturando')
                    self.capture_started.emit()
                elif command == 'mark' and samples is not None and config.mode != 'fvc' and marker_time is None:
                    marker_time = elapsed
                    self.effort_marked.emit(marker_time)
                    self.status.emit('Esfuerzo lento' if config.mode == 'svc' else 'Intervalo MVV en curso')

                if samples is not None and self.stop_requested.is_set():
                    result = driver.finalize_capture(samples, config, marker_time)
                    self.finished.emit(result.samples, result.params)
                    self.capture_closed.emit()
                    samples = None

                # Always drain idle data. Filtering/parser continuity belongs to
                # the driver; no reset/re-zero is implied by an effort boundary.
                for original in driver.read_samples(timeout_ms=100):
                    if samples is None:
                        continue
                    if first is None:
                        first = original
                    sample = driver.capture_sample(original, first, config)
                    if sample.t_s < 0 or (samples and sample.t_s <= samples[-1].t_s):
                        raise ValueError('El controlador entregó tiempos de muestra no crecientes')
                    samples.append(sample)
                    elapsed = sample.end_s
                    if elapsed - last_preview >= .05 - 1e-9:
                        self.progress.emit(driver.preview(samples, config))
                        last_preview = elapsed
                    limit = 30 if config.mode == 'fvc' else 60
                    if elapsed >= limit - 1e-7 or (config.mode == 'mvv' and marker_time is not None
                            and elapsed >= marker_time + config.target_seconds - 1e-7):
                        self.stop_requested.set()
                        break
                if samples is not None and driver.capture_complete:
                    self.stop_requested.set()
        except DeviceDisconnectedError as exc:
            message = str(exc)
            if samples is not None:
                message += ' La captura en curso quedó incompleta; repetila.'
            self.disconnected.emit(message)
        except Exception:
            self.failed.emit(traceback.format_exc())
        finally:
            if driver is not None:
                try:
                    driver.close()
                except Exception:
                    pass
            self.closed.emit()


class MeasurementWorker(QObject):
    """Compatibility one-effort worker, using the same driver contract."""
    status = Signal(str)
    progress = Signal(object)
    maneuver_detected = Signal()
    finished = Signal(object, object)
    failed = Signal(str)

    def __init__(self, environment=None, driver_id=DEFAULT_DRIVER, driver_factory=None):
        super().__init__()
        self._stop_requested = False
        self.environment = deepcopy(environment)
        self.driver_id, self.driver_factory = driver_id, driver_factory

    @Slot()
    def stop(self):
        self._stop_requested = True

    @Slot()
    def run(self):
        driver = None
        try:
            driver = self.driver_factory() if self.driver_factory else create_driver(self.driver_id)
            environment = self.environment if self.environment is not None else driver.environment_for_patient(True)
            config = CaptureConfig(environment)
            driver.open()
            driver.prepare(self.status.emit)
            driver.start_capture(config)
            self.status.emit('Esperando maniobra')
            samples, first, seen, last_preview = [], None, False, 0.
            while not self._stop_requested:
                for original in driver.read_samples(timeout_ms=100):
                    if first is None:
                        first = original
                    sample = driver.capture_sample(original, first, config)
                    if samples and sample.t_s <= samples[-1].t_s:
                        raise ValueError('El controlador entregó tiempos de muestra no crecientes')
                    samples.append(sample)
                    if not seen and driver.is_effort(sample):
                        seen = True
                        self.maneuver_detected.emit()
                    if sample.end_s - last_preview >= .05 - 1e-9:
                        self.progress.emit(driver.preview(samples, config))
                        last_preview = sample.end_s
                    if sample.end_s >= 30 - 1e-7:
                        self._stop_requested = True
                        break
                if driver.capture_complete:
                    self._stop_requested = True
            result = driver.finalize_capture(samples, config, None)
            self.finished.emit(result.samples, result.params)
        except Exception:
            self.failed.emit(traceback.format_exc())
        finally:
            if driver is not None:
                try:
                    driver.close()
                except Exception:
                    pass


class CalibrationSessionWorker(QObject):
    status = Signal(str)
    progress = Signal(object)
    stroke_finished = Signal(object)
    ready = Signal()
    closed = Signal()
    failed = Signal(str)
    recording_saved = Signal(str)
    calibration_info = Signal(object)
    calibration_applied = Signal(object)

    def __init__(self, environment=None, driver_id=DEFAULT_DRIVER, driver_factory=None):
        super().__init__()
        self._shutdown = False
        self._apply_requested = Event()
        self.environment = deepcopy(environment)
        self.driver_id, self.driver_factory = driver_id, driver_factory

    @Slot()
    def shutdown(self):
        self._shutdown = True

    def apply_calibration(self):
        self._apply_requested.set()

    @Slot()
    def run(self):
        driver = recording = None
        error = None
        try:
            driver = self.driver_factory() if self.driver_factory else create_driver(self.driver_id)
            if driver.descriptor.calibration_profile not in ('cpfs', 'mir-verification'):
                raise ValueError('El controlador no admite este procedimiento de calibración')
            driver.open()
            recording = driver.create_calibration_recording(self.environment)
            print(f'Registro de calibración: {recording.path}', flush=True)
            driver.prepare(self.status.emit, recorder=recording)
            info = driver.begin_calibration(self.environment)
            if info is not None:
                self.calibration_info.emit(info)
            self.status.emit('Calibracion lista')
            self.ready.emit()
            while not self._shutdown:
                if self._apply_requested.is_set():
                    applied = driver.apply_device_calibration()
                    self.calibration_applied.emit(applied)
                    break
                self.status.emit('Captura continua activa')
                stroke = driver.capture_calibration_stroke(lambda: self._shutdown or self._apply_requested.is_set(), self.progress.emit)
                self.stroke_finished.emit(stroke)
                if (stroke and driver.descriptor.calibration_profile == 'mir-verification'
                        and driver.verification is not None and driver.verification.verification_complete()):
                    self.status.emit('Verificación completada · captura finalizada automáticamente')
                    break
                if not self._shutdown:
                    self.status.emit('Calibracion lista')
        except Exception:
            error = traceback.format_exc()
            if recording is not None:
                try:
                    recording.event('error', traceback=error)
                except OSError:
                    pass
            self.failed.emit(error)
        finally:
            if driver is not None:
                try:
                    driver.end_calibration()
                except Exception:
                    error = traceback.format_exc()
                    self.failed.emit(error)
            if recording is not None:
                try:
                    recording.close(error)
                    self.recording_saved.emit(str(recording.path))
                except Exception:
                    self.failed.emit(traceback.format_exc())
            if driver is not None:
                try:
                    driver.close()
                except Exception:
                    self.failed.emit(traceback.format_exc())
            self.closed.emit()
