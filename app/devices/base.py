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
    can_adjust_calibration: bool = False

    # Función: Valida identidad, modos y frecuencia del descriptor inmutable y normaliza sus modos a
    #     frozenset.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ValueError para una identidad o capacidad incoherente.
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

    # Función: Valida modo/dirección/duración y copia el contexto ambiental para evitar cambios
    #     externos durante la captura.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ValueError para combinaciones no admitidas.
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

    # Función: Rechaza tiempos/flujos/volúmenes no finitos e intervalos no positivos en la frontera
    #     de adquisición.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ValueError si la muestra viola el contrato.
    def __post_init__(self):
        if not math.isfinite(self.t_s) or not math.isfinite(self.flow_lps):
            raise ValueError('Muestra con tiempo o flujo no finito')
        if self.interval_s is not None and (not math.isfinite(self.interval_s) or self.interval_s <= 0):
            raise ValueError('Intervalo de muestra inválido')
        if self.volume_l is not None and not math.isfinite(self.volume_l):
            raise ValueError('Volumen de muestra no finito')

    # Función: Obtiene el final temporal de una muestra puntual o de un intervalo conocido.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Tiempo en segundos: t_s más interval_s, o t_s si no hay intervalo.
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

    # Función: Expone por defecto que el equipo no ha indicado finalización autónoma; los drivers
    #     pueden sobrescribirlo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Bool False en la implementación base.
    @property
    def capture_complete(self):
        """A device may finish without emitting another physiological sample."""
        return False

    # Función: Define la proyección opcional de curvas guardadas; la base delega a las curvas ya
    #     almacenadas.
    # Parámetros:
    #   params: Dict de resultados y procedencia guardados; no se modifica ni se abre USB.
    # Devuelve: None en la base, o DisplayCurves en un driver que implemente la proyección.
    def render_saved_curves(self, params) -> Optional[DisplayCurves]:
        """Pure optional presentation, including legacy payloads; never opens USB.

        Return None to use saved curves. Scalar results, source payloads and
        stored records are not modified when a presentation model is updated.
        """
        return None

    # Función: Contrato abstracto para abrir el transporte en el hilo de adquisición, nunca al
    #     construir el driver.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Sin implementación base; el driver concreto debe abrir sus recursos o lanzar una
    #     excepción.
    @abstractmethod
    def open(self): ...

    # Función: Contrato abstracto de preparación del instrumento después de open, con avisos y
    #     registro opcional.
    # Parámetros:
    #   status: Callback que recibe mensajes de estado para la interfaz.
    #   recorder: Grabador diagnóstico opcional; None desactiva el registro de auditoría.
    # Devuelve: Sin implementación base; el driver concreto debe dejar el instrumento listo o
    #     fallar.
    @abstractmethod
    def prepare(self, status: Callable[[str], None], recorder=None): ...

    # Función: Define una lectura acotada de muestras normalizadas; un timeout sin datos no es por
    #     sí solo desconexión.
    # Parámetros:
    #   timeout_ms: Plazo de espera de lectura/consulta USB en milisegundos.
    # Devuelve: Secuencia de DeviceSample; [] significa reposo/timeout y los fallos de transporte se
    #     propagan.
    @abstractmethod
    def read_samples(self, timeout_ms: int = 100) -> Sequence[DeviceSample]:
        """Bounded read; [] is normal idle/timeout, transport errors raise."""

    # Función: Comprueba que el descriptor permita adquisición en vivo y el modo solicitado.
    # Parámetros:
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: None; ValueError si el modo no está soportado.
    def start_capture(self, config: CaptureConfig):
        if not self.descriptor.live or config.mode not in self.descriptor.modes:
            raise ValueError('El controlador no admite esta medición en vivo')

    # Función: Crea una copia de la muestra con tiempo relativo al inicio de la maniobra.
    # Parámetros:
    #   sample: DeviceSample con tiempo s y flujo L/s, más datos nativos del controlador.
    #   first: Primera DeviceSample de la captura; fija el origen temporal.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: DeviceSample con t_s relativo; conserva los demás campos.
    def capture_sample(self, sample: DeviceSample, first: DeviceSample,
                       config: CaptureConfig) -> DeviceSample:
        return replace(sample, t_s=sample.t_s - first.t_s)

    # Función: Contrato abstracto de curva provisional para mostrar durante la adquisición.
    # Parámetros:
    #   samples: Secuencia de DeviceSample de una captura, ordenada por tiempo.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: Curva de tripletas (tiempo s, volumen L, flujo L/s), definida por el driver
    #     concreto.
    @abstractmethod
    def preview(self, samples: Sequence[DeviceSample], config: CaptureConfig) -> Curve: ...

    # Función: Contrato abstracto que calcula o recupera resultados y curvas al cerrar una captura.
    # Parámetros:
    #   samples: Secuencia de DeviceSample de una captura, ordenada por tiempo.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    #   marker_time: Inicio de esfuerzo marcado, en segundos relativos, o None si no existe marca.
    # Devuelve: CaptureResult con muestras serializables y params o None; debe declarar procedencia
    #     sin inventar aceptabilidad.
    @abstractmethod
    def finish_capture(self, samples: Sequence[DeviceSample], config: CaptureConfig,
                       marker_time: Optional[float]) -> CaptureResult:
        """Return normalized curves/results with processing provenance.

        A driver may adapt the shared engine or supply device-computed results;
        it must identify their origin and must not invent quality acceptance.
        """

    # Función: Usa por defecto flujo espiratorio positivo como detección de esfuerzo.
    # Parámetros:
    #   sample: DeviceSample con tiempo s y flujo L/s, más datos nativos del controlador.
    # Devuelve: Bool; el driver puede aplicar su umbral específico.
    def is_effort(self, sample: DeviceSample):
        return sample.flow_lps > 0

    # Función: Valida CaptureResult, fija identidad/ambiente, comprueba curvas y serialización JSON
    #     sin NaN antes de emitir el resultado.
    # Parámetros:
    #   samples: Secuencia de DeviceSample de una captura, ordenada por tiempo.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    #   marker_time: Inicio de esfuerzo marcado, en segundos relativos, o None si no existe marca.
    # Devuelve: CaptureResult con params copiados; TypeError/ValueError ante un resultado
    #     incompatible.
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

    # Función: Declara la operación opcional de puesta a cero.
    # Parámetros:
    #   status: Callback que recibe mensajes de estado para la interfaz.
    # Devuelve: No devuelve en la base: lanza NotImplementedError.
    def zero(self, status):
        raise NotImplementedError('Este equipo no admite puesta a cero desde NeumoFlow')

    # Función: Exige que cada driver defina su política ambiental de paciente/jeringa.
    # Parámetros:
    #   no_btps: Bool; solicita el contexto sin BTPS para jeringa.
    # Devuelve: No devuelve en la base: lanza NotImplementedError.
    def environment_for_patient(self, no_btps=False):
        raise NotImplementedError('El controlador debe definir su corrección ambiental')

    # Función: Devuelve una descripción del contexto o un texto por defecto basado en el nombre del
    #     equipo.
    # Parámetros:
    #   context: Dict del contexto ambiental y de la política de corrección del controlador.
    # Devuelve: Cadena legible para la interfaz y el informe.
    def describe_environment(self, context):
        return context.get('description') or self.descriptor.name + ' · condiciones del controlador'

    # Función: Declara que la interfaz base no conoce una fecha de calibración.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; el driver concreto puede devolver su fecha ISO.
    def calibration_date(self):
        return None

    # Función: Declara la creación opcional de un grabador del procedimiento de calibración.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: No devuelve en la base: lanza NotImplementedError.
    def create_calibration_recording(self, environment):
        raise NotImplementedError('Calibración no disponible para este controlador')

    # Función: Punto de extensión para inicializar una verificación después de preparar el equipo.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: None en la implementación base; no realiza operaciones.
    def begin_calibration(self, environment):
        """Optional driver-specific session initialization after prepare."""
        return None

    # Función: Punto de extensión para detener una calibración antes de liberar el transporte,
    #     incluso tras errores.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la implementación base no realiza operaciones.
    def end_calibration(self):
        """Stop the procedure before releasing transport, also after failure."""
        pass

    # Función: Declara la operación opcional que escribe correcciones en el instrumento.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: No devuelve en la base: lanza NotImplementedError.
    def apply_device_calibration(self):
        raise NotImplementedError('Este controlador no aplica correcciones en el equipo')

    # Función: Declara la lectura de un golpe de jeringa con interrupción y avance.
    # Parámetros:
    #   should_stop: Callback sin argumentos; True solicita interrumpir la captura acotada.
    #   on_sample: Callback de avance que recibe la curva/muestra parcial de calibración.
    # Devuelve: No devuelve en la base: lanza NotImplementedError.
    def capture_calibration_stroke(self, should_stop, on_sample):
        raise NotImplementedError('Calibración no disponible para este controlador')

    # Función: Contrato abstracto de cierre idempotente, también después de una apertura o
    #     preparación parcial.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; el driver concreto libera recursos.
    @abstractmethod
    def close(self):
        """Idempotent; release resources even after partial open/prepare failures."""
