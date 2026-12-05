"""Acquisition boundary: seconds, L/s, optional litres; positive is expiration.

Implementations own transport, framing, signal conversion, clock, calibration
and environmental correction. The study worker never interprets raw channels.
Creating a driver must not open hardware; open/close run on the worker thread.
"""
from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass, field, replace
import math
import json
import re
from typing import Any, Callable, Mapping, Optional, Sequence


Curve = list[tuple[float, float, float]]  # seconds, litres, L/s


class DeviceDisconnectedError(RuntimeError):
    """A formerly connected instrument is no longer available to the host."""


@dataclass(frozen=True)
class DriverDescriptor:
    id: str
    name: str
    modes: frozenset[str] = frozenset({'fvc'})
    can_zero: bool = False
    calibration_profile: Optional[str] = None
    timing: str = 'device'
    sample_rate_hz: Optional[float] = None
    live: bool = True
    quality_profile: Optional[str] = None

    def __post_init__(self):
        if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]*', self.id) or not self.name.strip():
            raise ValueError('Identidad de controlador inválida')
        object.__setattr__(self, 'modes', frozenset(self.modes))
        if not self.modes or not self.modes <= {'fvc', 'svc', 'mvv'}:
            raise ValueError('Modos de medición inválidos')
        if self.sample_rate_hz is not None and (not math.isfinite(self.sample_rate_hz) or self.sample_rate_hz <= 0):
            raise ValueError('Frecuencia de muestreo inválida')


@dataclass(frozen=True)
class CaptureConfig:
    environment: Mapping[str, Any]
    mode: str = 'fvc'
    direction: str = 'evc'
    target_seconds: int = 12

    def __post_init__(self):
        if (self.mode not in ('fvc', 'svc', 'mvv') or self.direction not in ('evc', 'ivc', 'auto')
                or (self.direction=='auto' and self.mode!='svc')
                or self.target_seconds not in (12, 15)):
            raise ValueError('Configuración de captura inválida')
        object.__setattr__(self, 'environment', deepcopy(self.environment))


@dataclass(frozen=True)
class DeviceSample:
    t_s: float
    flow_lps: float
    # Duration of the measured interval, when supplied by a validated clock.
    # None means a point sample; it must not acquire an invented 10 ms interval.
    interval_s: Optional[float] = None
    volume_l: Optional[float] = None
    index: Optional[int] = None
    raw: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    native: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if not math.isfinite(self.t_s) or not math.isfinite(self.flow_lps):
            raise ValueError('Muestra con tiempo o flujo no finito')
        if self.interval_s is not None and (not math.isfinite(self.interval_s) or self.interval_s <= 0):
            raise ValueError('Intervalo de muestra inválido')
        if self.volume_l is not None and not math.isfinite(self.volume_l):
            raise ValueError('Volumen de muestra no finito')

    @property
    def end_s(self):
        return self.t_s + (self.interval_s or 0.)


@dataclass
class CaptureResult:
    # Existing CPFS tuples remain intact; other drivers can export JSON records.
    samples: Sequence[Any]
    params: Optional[dict]


@dataclass(frozen=True)
class DisplayCurves:
    # Projection coordinates: (litres,L/s) and (seconds,litres), respectively.
    # There is no invented time for FV or invented flow for VT endpoints.
    flow_volume: Sequence[tuple[float, float]]
    volume_time: Sequence[tuple[float, float]]
    model: str


class SpirometerDriver(ABC):
    descriptor: DriverDescriptor

    @property
    def capture_complete(self):
        """A device may finish without emitting another physiological sample."""
        return False

    def render_saved_curves(self, params) -> Optional[DisplayCurves]:
        """Pure optional presentation, including legacy payloads; never opens USB.

        Return None to use saved curves. Scalar results, source payloads and
        stored records are not modified when a presentation model is updated.
        """
        return None

    @abstractmethod
    def open(self): ...

    @abstractmethod
    def prepare(self, status: Callable[[str], None], recorder=None): ...

    @abstractmethod
    def read_samples(self, timeout_ms: int = 100) -> Sequence[DeviceSample]:
        """Bounded read; [] is normal idle/timeout, transport errors raise."""

    def start_capture(self, config: CaptureConfig):
        if not self.descriptor.live or config.mode not in self.descriptor.modes:
            raise ValueError('El controlador no admite esta medición en vivo')

    def capture_sample(self, sample: DeviceSample, first: DeviceSample,
                       config: CaptureConfig) -> DeviceSample:
        return replace(sample, t_s=sample.t_s - first.t_s)

    @abstractmethod
    def preview(self, samples: Sequence[DeviceSample], config: CaptureConfig) -> Curve: ...

    @abstractmethod
    def finish_capture(self, samples: Sequence[DeviceSample], config: CaptureConfig,
                       marker_time: Optional[float]) -> CaptureResult:
        """Return normalized curves/results with processing provenance.

        A driver may adapt the shared engine or supply device-computed results;
        it must identify their origin and must not invent quality acceptance.
        """

    def is_effort(self, sample: DeviceSample):
        return sample.flow_lps > 0

    def finalize_capture(self, samples, config, marker_time=None):
        """Validate the interchange boundary and stamp identity in one place."""
        result = self.finish_capture(samples, config, marker_time)
        if not isinstance(result, CaptureResult):
            raise TypeError('El controlador debe devolver CaptureResult')
        if result.params is None:
            return result
        params = deepcopy(result.params)
        device = dict(params.get('device') or {})
        if device.get('driver_id', self.descriptor.id) != self.descriptor.id:
            raise ValueError('La procedencia del resultado no coincide con el controlador')
        device.update(driver_id=self.descriptor.id, name=self.descriptor.name,
                      timing=self.descriptor.timing, sample_rate_hz=self.descriptor.sample_rate_hz,
                      quality_profile=self.descriptor.quality_profile)
        device.setdefault('results_source', 'driver-unspecified')
        params['device'] = device
        if params.get('quality_version') is not None and self.descriptor.quality_profile != 'neumoflow-fvc-100hz-v1':
            raise ValueError('El controlador no admite el esquema de calidad automática declarado')
        params.setdefault('environment', deepcopy(config.environment))
        params.setdefault('environment_description', self.describe_environment(config.environment))
        for key in ('vol_curve', 'acq_curve'):
            previous = -math.inf
            for point in params.get(key, []):
                if (len(point) != 3 or not all(math.isfinite(value) for value in point)
                        or point[0] < previous):
                    raise ValueError('Curva del controlador con tiempos o valores inválidos')
                previous = point[0]
        # Fail inside the worker, rather than in a UI/database callback later.
        json.dumps({'params': params, 'samples': result.samples}, allow_nan=False)
        return CaptureResult(result.samples, params)

    def zero(self, status):
        raise NotImplementedError('Este equipo no admite puesta a cero desde NeumoFlow')

    def environment_for_patient(self, no_btps=False):
        raise NotImplementedError('El controlador debe definir su corrección ambiental')

    def describe_environment(self, context):
        return context.get('description') or self.descriptor.name + ' · condiciones del controlador'

    def calibration_date(self):
        return None

    def create_calibration_recording(self, environment):
        raise NotImplementedError('Calibración no disponible para este controlador')

    def begin_calibration(self, environment):
        """Optional driver-specific session initialization after prepare."""
        return None

    def end_calibration(self):
        """Stop the procedure before releasing transport, also after failure."""
        pass

    def apply_device_calibration(self):
        raise NotImplementedError('Este controlador no aplica correcciones en el equipo')

    def capture_calibration_stroke(self, should_stop, on_sample):
        raise NotImplementedError('Calibración no disponible para este controlador')

    @abstractmethod
    def close(self):
        """Idempotent; release resources even after partial open/prepare failures."""
