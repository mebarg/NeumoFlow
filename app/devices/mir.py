"""MiniSpir II 1.9 FVC/SVC/MVV driver, backed by recorded USB sequences.

Device A2 metrics are authoritative; the host clock and reconstructed curves
remain provisional. Patient acquisition is a validation build, not a clinical release.
"""
import json
from pathlib import Path
import time
from datetime import datetime, timezone
from uuid import uuid4
from usb.core import USBError

from app.paths import ensure_user_data_dir
from .base import CaptureResult, DeviceSample, DisplayCurves, SpirometerDriver
from .catalog import MIR, SPIROBANK
from .mir_protocol import (MirProtocolError, decode_flow, decode_results, decode_step,
                           parse_identity, parse_record, decode_metrics_only,
                           PROFILE, SPIROBANK_PROFILE, RESULT_LAYOUTS)
from .mir_usb import MiniSpirUSB, MirBulkReadError


class MiniSpirDriver(SpirometerDriver):
    descriptor = MIR
    protocol_profile = PROFILE
    usb_pid = 0x0003
    recording_prefix = 'minispir'
    native_fvc_end = False
    native_svc_end = False
    native_verification_end = False

    # Función: Inicializa el estado MIR, relojes y registro opcional sin abrir USB ni archivos.
    # Parámetros:
    #   transport: Transporte MiniSpirUSB o doble de prueba compatible; None crea el transporte al
    #     abrir.
    #   clock: Callable monotónico sin argumentos que devuelve segundos.
    #   sleep: Callable que espera la cantidad de segundos solicitada; inyectable para pruebas.
    #   record_path: Ruta JSONL opcional del registro de auditoría; debe ser un archivo nuevo.
    # Devuelve: None; todas las banderas de captura/verificación quedan en reposo.
    def __init__(self, transport=None, clock=time.monotonic, sleep=time.sleep, record_path=None):
        self.transport = transport
        self.clock, self.sleep = clock, sleep
        self.record_path = Path(record_path) if record_path is not None else None
        self.log = None
        self.identity = None
        self.active = self.ended = self.completed = False
        self.prepared = False
        self.start_time = self.next_poll = self.step = None
        self.volume = self.index = 0
        self.verification = None
        self.measurement_conditions = None
        self.requires_reconnect = False
        self.last_download = {}
        self.capture_mode = 'fvc'
        self.volume_stream = bytearray()
        self.volume_interval = None
        self.svc_profile_ready = False
        self.svc_profile_ready_at = None
        self._status = lambda _: None
        self.mvv_device_completed = False

    # Función: Informa si el driver llegó al fin nativo o al límite de seguridad de la captura.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Bool del estado completed.
    @property
    def capture_complete(self):
        return self.completed

    # Función: Escribe un evento JSONL con reloj monotónico y fuerza su vaciado cuando hay registro
    #     abierto.
    # Parámetros:
    #   event: Nombre textual del evento de auditoría.
    #   data: Campos JSON del evento; allow_nan=False rechaza números no finitos.
    # Devuelve: None; no realiza nada si log es None.
    def _record(self, event, **data):
        if self.log is not None:
            self.log.write(json.dumps(dict(event=event, host_monotonic_s=self.clock(), **data),
                                      allow_nan=False) + '\n')
            self.log.flush()

    # Función: Crea un registro JSONL exclusivo y abre el transporte MIR, conservando auditoría de
    #     toda la sesión.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; RuntimeError si ya está abierto y errores de archivo/USB se propagan.
    def open(self):
        if self.log is not None:
            raise RuntimeError('La sesión MIR ya está abierta')
        if self.record_path is None:
            directory = ensure_user_data_dir() / 'mir-captures'
            directory.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            self.record_path = directory / f'{self.recording_prefix}-{stamp}-{uuid4().hex[:8]}.jsonl'
        self.log = self.record_path.open('x', encoding='utf-8')
        self._record('session', schema_version=1, driver_id=self.descriptor.id,
                     status='validation-build')
        if self.transport is None:
            self.transport = MiniSpirUSB(record=self._record, pid=self.usb_pid, model=self.descriptor.name)
        else:
            self.transport.record = self._record
        self.transport.open()

    # Función: Solicita identidad MIR, valida el perfil y deja la sesión preparada, conservando el
    #     callback de estado original.
    # Parámetros:
    #   status: Callback que recibe mensajes de estado para la interfaz.
    #   recorder: Grabador diagnóstico opcional; None desactiva el registro de auditoría.
    # Devuelve: None; exige sesión abierta y propaga errores de protocolo/transporte.
    def prepare(self, status, recorder=None):
        if self.log is None:
            raise RuntimeError('Primero abrí la sesión MIR')
        # Internal identity audits use no-op status callbacks; preserve the
        # worker callback separately for the device's tidal-profile event.
        if not self.prepared:
            self._status = status
        status(f'Identificando {self.descriptor.name}')
        self.transport.command(0x00)
        self.identity = parse_identity(self.transport.read_exact(32), self.protocol_profile)
        if getattr(self.transport, 'streaming', False):
            self.identity['transport'] = 'bluetooth'
        self.prepared = True
        self._record('identity', **self.identity)
        status('MIR preparado')

    # Función: Describe el modo paciente/jeringa MIR sin aplicar BTPS ni factores CPFS en el
    #     anfitrión.
    # Parámetros:
    #   no_btps: Bool; indica una medición de jeringa/sin corrección BTPS, no un paciente clínico.
    # Devuelve: Dict de política ambiental; el modo jeringa no garantiza desactivar las correcciones
    #     internas del equipo.
    def environment_for_patient(self, no_btps=False):
        if not no_btps:
            return {'mode': 'patient', 'model': 'mir-device-patient-validation-v1',
                    'status': 'patient-validation', 'clinical_release': False,
                    'btps_applied_by_neumoflow': False,
                    'device_corrections': 'device-managed-no-host-reapplication',
                    'description': 'MIR · paciente; BTPS y correcciones del equipo, sin reaplicación en NeumoFlow'}
        return {'mode': 'syringe', 'model': 'mir-device-bench-unvalidated',
                'status': 'experimental', 'btps_applied_by_neumoflow': False,
                'device_corrections': 'device-managed-no-host-reapplication',
                'syringe_setting_disables_device_btps': False,
                'description': 'MIR · jeringa; correcciones internas conservadas, sin BTPS adicional'}

    # Función: Valida modo/estado, relee condiciones e identidad y emite el inicio FVC/SVC/MVV;
    #     limpia solo el estado de esta maniobra.
    # Parámetros:
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: None; errores impiden iniciar o dejan el cierre de limpieza a close. MIR MVV no
    #     admite 15 s.
    def start_capture(self, config):
        super().start_capture(config)
        if config.mode == 'mvv' and config.target_seconds != 12:
            raise ValueError('MIR MVV usa finalización automática del equipo; no admite intervalo de 15 s')
        if not self.prepared or self.active:
            raise RuntimeError('La sesión MIR no está preparada o ya tiene una captura activa')
        if self.requires_reconnect:
            raise RuntimeError('La última descarga MIR quedó incompleta. Desconectá y reconectá el equipo antes de otra maniobra.')
        patient = config.environment.get('mode') == 'patient'
        if dict(config.environment) != self.environment_for_patient(not patient):
            raise ValueError('Configuración MIR fuera de los modos soportados')
        self.measurement_conditions = None
        if self.completed:
            # Each recorded FVC begins with 00/identity before 08. Repeat that
            # sequence after downloading a trial, rather than assuming CPFS-like
            # continuous acquisition across MIR efforts.
            previous_serial = self.identity['serial']
            self.prepare(lambda _: None)
            if self.identity['serial'] != previous_serial:
                raise MirProtocolError('Cambió la identidad MIR entre maniobras')
        if patient:
            from .mir_conditions import read_conditions
            # Read while idle before EACH FVC; no calibration writes. A failed
            # audit prevents start, so no stale conditions can be attached.
            self.measurement_conditions = dict(read_conditions(self),
                read_at_utc=datetime.now(timezone.utc).isoformat(),
                scope='before-this-'+config.mode)
        # Mark active before I/O so failure cleanup sends the observed stop.
        self.active, self.ended, self.completed = True, False, False
        self.start_time = self.clock()
        self.next_poll = self.start_time
        self.volume = self.index = 0
        self.capture_mode = config.mode
        self.volume_stream = bytearray()
        self.svc_profile_ready = False
        self.svc_profile_ready_at = None
        self.mvv_device_completed = False
        if config.mode in ('svc','mvv'):
            from .mir_svc import decode_interval
            header = self.transport.query(0x04 if config.mode == 'mvv' else 0x02, timeout_ms=500)
            self.volume_interval = decode_interval(header)
            if config.mode == 'mvv' and self.volume_interval != .02:
                raise MirProtocolError('Intervalo MVV MIR fuera del perfil observado de 20 ms')
            self.volume_stream.extend(header)
            self._record('capture_started', mode=config.mode, direction=config.direction,
                         environment=dict(config.environment), interval_s=self.volume_interval)
        else:
            self.step = decode_step(self.transport.query(0x08, timeout_ms=500))
            self._record('capture_started', environment=dict(config.environment), step_l=self.step)

    # Función: Regula las consultas de estado/flujo a unos 15 ms de reloj anfitrión, respetando el
    #     plazo de lectura.
    # Parámetros:
    #   timeout_ms: Plazo de espera de lectura/consulta USB en milisegundos.
    # Devuelve: Tupla (tag, palabra BE16) de la siguiente respuesta de control.
    def _poll(self, timeout_ms):
        now = self.clock()
        delay = self.next_poll - now
        if delay > 0 and not getattr(self.transport, 'streaming', False):
            self.sleep(min(delay, max(timeout_ms, 1) / 1000))
        self.next_poll = self.clock() + .015
        return parse_record(self.transport.query(0x01, timeout_ms=max(timeout_ms, 1)))

    # Función: Interpreta registros vivos según modo, distingue estados de muestras y conserva el
    #     reloj de volumen SVC/MVV o de entrega FVC.
    # Parámetros:
    #   timeout_ms: Plazo de espera de lectura/consulta USB en milisegundos.
    # Devuelve: Lista con cero o una DeviceSample; excepción para registros inesperados o perfil
    #     incoherente.
    def read_samples(self, timeout_ms=100):
        if not self.active or self.completed:
            self.sleep(min(max(timeout_ms, 1) / 1000, .02))
            return []
        # A host watchdog limits bench acquisition even when no pulses arrive.
        # It is not a physiological clock and never creates artificial samples.
        if self.clock() - self.start_time >= (60 if self.capture_mode == 'svc' else 30):
            self.completed = True
            return []
        tag, word = self._poll(timeout_ms)
        observed_at = self.clock()
        if tag == 0xff or tag == 0x06:
            return []  # Neither is a zero-flow sample or a validated sensor time.
        if tag == 0x04:
            if self.capture_mode == 'fvc' and self.native_fvc_end and word == 0:
                self.ended = self.completed = True
                self._record('fvc_device_end')
                return []
            if self.capture_mode == 'svc' and self.native_svc_end and word == 0:
                self.ended = self.completed = True
                self._record('svc_device_end')
                return []
            if self.capture_mode == 'mvv' and word == 0:
                self.ended = self.completed = self.mvv_device_completed = True
                self._record('mvv_device_end',n_volumes=self.index,host_elapsed_s=observed_at-self.start_time)
                return []
            raise MirProtocolError('MIR respondió fin 04 antes de solicitar la parada; '
                                   'no se descargan resultados de una captura anterior')
        if self.capture_mode in ('svc','mvv'):
            from .mir_svc import decode_volume, decode_interval
            raw = bytes([tag]) + word.to_bytes(2, 'big')
            if self.capture_mode == 'svc' and tag == 0x01 and word == 0:
                if not self.svc_profile_ready:
                    self.svc_profile_ready = True
                    self.svc_profile_ready_at = self.index
                    self._record('svc_profile_ready', sample_index=self.index)
                    self._status('MIR SVC · perfil listo')
                return []
            if tag == 0x40:
                if decode_interval(raw) != self.volume_interval:
                    raise MirProtocolError('El intervalo de volumen MIR cambió durante la captura')
                return []
            if tag != 0x20:
                raise MirProtocolError(f'Registro fuera del perfil {self.capture_mode.upper()} MIR: {tag:02x}')
            volume = decode_volume(word)
            # Interface sign is expiration-positive. This derivative is only
            # a transport descriptor, never a measured flow or SVC algorithm.
            flow = -(volume-self.volume)/self.volume_interval
            self.volume = volume
            self.volume_stream.extend(raw)
            self.index += 1
            return [DeviceSample(self.index*self.volume_interval, flow, volume_l=volume,
                    index=self.index-1, raw={'tag': tag, 'word_be16': word},
                    metadata={'time_source': 'device-40-interval-ms',
                              'volume_source': 'device-20-absolute-volume',
                              'flow_source': 'derived-negative-volume-difference-not-measured',
                              'host_delivery_s': observed_at-self.start_time})]
        if tag == 0x30:
            step = decode_step(bytes([tag]) + word.to_bytes(2, 'big'))
            if step != self.step:
                raise MirProtocolError('El incremento de volumen MIR cambió durante la captura')
            return []
        if tag != 0x10:
            raise MirProtocolError(f'Registro MIR fuera del perfil FVC: {tag:02x} {word:04x}')
        flow = decode_flow(word)
        self.volume += self.step if flow > 0 else -self.step if flow < 0 else 0
        sample = DeviceSample(observed_at - self.start_time, flow, volume_l=self.volume,
                              index=self.index, raw={'tag': tag, 'word_be16': word},
                              metadata={'time_source': 'host-monotonic-delivery',
                                        'volume_source': 'signed-pulse-count-experimental'})
        self.index += 1
        return [sample]

    # Función: Conserva el primer intervalo del reloj nativo SVC/MVV; para FVC usa tiempo relativo a
    #     la primera muestra.
    # Parámetros:
    #   sample: DeviceSample con tiempo s y flujo L/s, más datos nativos del controlador.
    #   first: Primera DeviceSample de la captura; fija el origen temporal.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: DeviceSample original en SVC/MVV o copia con tiempo relativo en FVC.
    def capture_sample(self, sample, first, config):
        if config.mode in ('svc','mvv'):
            return sample  # Keep the device's first interval after the origin.
        return super().capture_sample(sample, first, config)

    # Función: Ejecuta la validación común y declara el reloj/frecuencia nativos de los modos de
    #     volumen.
    # Parámetros:
    #   samples: Secuencia de DeviceSample de la captura; conserva crudos y marcas temporales
    #     nativas.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    #   marker_time: Inicio de esfuerzo marcado, en segundos relativos, o None si no existe marca.
    # Devuelve: CaptureResult validado; no sustituye las métricas calculadas por el instrumento.
    def finalize_capture(self, samples, config, marker_time=None):
        result = super().finalize_capture(samples, config, marker_time)
        if config.mode in ('svc','mvv') and result.params is not None:
            result.params['device'].update(timing='device-40-interval-ms',
                                          sample_rate_hz=1/self.volume_interval)
        return result

    # Función: Construye la proyección provisional; en FVC estima dV/Q solo para dibujar y en
    #     SVC/MVV conserva volúmenes nativos.
    # Parámetros:
    #   samples: Secuencia de DeviceSample de la captura; conserva crudos y marcas temporales
    #     nativas.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    # Devuelve: Lista (tiempo s, volumen L, flujo L/s); [] sin muestras. No inventa duración para
    #     flujo cero.
    def preview(self, samples, config):
        """Provisional pulse-time projection, independent of USB delivery pace.

        Each nonzero flow record advances one signed volume step. Estimate
        that interval as abs(dV/Q); these are display coordinates, never a
        sensor clock, a replacement for raw samples or A2 scalar results.
        Zero flow has no known duration and must not fabricate an interval.
        """
        if not samples:
            return []
        if config is not None and config.mode in ('svc','mvv'):
            return [(0.,0.,0.), *((s.t_s,s.volume_l,0.) for s in samples)]
        curve = [(0., 0., 0.)]
        elapsed = previous_volume = 0.
        for sample in samples:
            volume, flow = sample.volume_l, sample.flow_lps
            if flow:
                elapsed += abs((volume - previous_volume) / flow)
            curve.append((elapsed, volume, flow))
            previous_volume = volume
        return curve

    # Función: Reconstruye la presentación FV/VT desde A2/A3 solo si perfil y métricas coinciden con
    #     los originales; añade anclas visuales sin alterar datos.
    # Parámetros:
    #   params: Dict de resultados FVC guardados con bloques A2/A3 y procedencia MIR.
    # Devuelve: DisplayCurves o None si no corresponde; errores de payload inválido pueden
    #     propagarse.
    def render_saved_curves(self, params):
        mir = params.get('mir') or {}
        a2 = bytes.fromhex(mir['a2']['raw_hex'])
        a3 = bytes.fromhex(mir['a3']['raw_hex'])
        if mir.get('profile') != self.protocol_profile:
            return None
        decoded = decode_results(a2, a3, profile=self.protocol_profile)
        # Do not redraw from a mismatched payload after result edits/imports.
        for key in ('fvc', 'fev1', 'pef', 'duracion', 'bev'):
            if params.get(key) != decoded[key]:
                return None
        drawing = decoded['mir'].get('drawing')
        if drawing is None:
            return None
        # A visible origin is a presentation anchor, not another measured
        # sample or a change to EVol/T0. Keep the native-coordinate model
        # intact for comparison with recorded TeeChart calls.
        vt = drawing['volume_time']
        if vt[0][0] == 0. and vt[0][1] > 0.:
            vt = [[0., 0.], *vt]
        fv = drawing['flow_volume']
        model = drawing['model'] + '+vt-origin-anchor-v1'
        if self.protocol_profile == SPIROBANK_PROFILE or drawing.get('flow_volume_inspiration'):
            # Spirobank A3 starts one volume step after zero, including
            # expiration-only trials. Anchor only the display, once.
            fv = [[0., 0.], *fv]
            model += '+fv-origin-anchor-v1'
        return DisplayCurves(fv, vt, model)

    # Función: Solicita parada y espera la confirmación 0x04 con plazo y número de consultas
    #     limitados, conservando volúmenes finales en cola.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; RuntimeError/MirProtocolError si no se confirma o llega un registro
    #     inesperado.
    def _stop_and_ack(self):
        if self.ended:
            return
        self.transport.command(0x1b)
        deadline = self.clock() + 2
        # Also bound by count when an injected clock or USB backend misbehaves.
        for _ in range(150):
            if self.clock() >= deadline:
                break
            tag, word = self._poll(100)
            if tag == 0x04:
                self.ended = True
                return
            allowed = ((0xff,0x06,0x01,0x20,0x40) if self.capture_mode=='svc' else
                       (0xff,0x06,0x20,0x40) if self.capture_mode=='mvv' else (0xff,0x06,0x10,0x30))
            if tag not in allowed or (self.capture_mode=='svc' and tag==0x01 and word):
                raise MirProtocolError('Respuesta inesperada al detener MIR')
            if self.capture_mode in ('svc','mvv') and tag == 0x20:
                # A queued final volume is part of the native slow curve.
                self.volume_stream.extend(bytes([tag])+word.to_bytes(2,'big'))
        raise RuntimeError('MIR no confirmó la parada (04); se conserva el registro, sin guardar resultados antiguos')

    # Función: Lee la longitud BE32 de un bloque y lo descarga exactamente, reiniciando metadatos
    #     para no heredar información de otra descarga.
    # Parámetros:
    #   command: Consulta A2/A3 que solicita el bloque.
    #   expected: Longitud exacta opcional en bytes; None acepta tamaños válidos dentro del límite.
    # Devuelve: bytes; errores de longitud o transporte conservan last_download.
    def _download(self, command, expected=None):
        # Reset before I/O: a failed A3 header must not inherit A2 provenance.
        self.last_download = {'command': command}
        if getattr(self.transport, 'streaming', False):
            block = self.transport.download(command)
            self.last_download.update(transport='bluetooth', announced_bytes=len(block))
            if not block or (expected is not None and len(block) != expected):
                raise MirProtocolError('Longitud de bloque Bluetooth MIR inválida')
            return block
        header = self.transport.query(command, timeout_ms=500)
        self.last_download['header_hex'] = header.hex()
        if len(header) != 4:
            raise MirProtocolError('La longitud de descarga MIR debe ser BE32 de cuatro bytes')
        length = int.from_bytes(header, 'big')
        self.last_download['announced_bytes'] = length
        if (expected is not None and length != expected) or length == 0 or length > 131072:
            raise MirProtocolError(f'Longitud de descarga MIR no admitida: {length}')
        return self.transport.read_exact(length)

    # Función: Detiene, descarga y decodifica resultados por modo; conserva A2 y bytes parciales
    #     cuando falla A3 y exige reconexión si la transferencia quedó incompleta.
    # Parámetros:
    #   samples: Secuencia de DeviceSample de la captura; conserva crudos y marcas temporales
    #     nativas.
    #   config: CaptureConfig validado: ambiente, modo FVC/SVC/MVV, dirección y duración objetivo.
    #   marker_time: Inicio de esfuerzo marcado, en segundos relativos, o None si no existe marca.
    # Devuelve: CaptureResult con registros serializables y params, o params=None si no hubo
    #     esfuerzo.
    def finish_capture(self, samples, config, marker_time=None):
        if not self.active:
            raise RuntimeError('No hay captura MIR activa')
        self._stop_and_ack()
        self.active = False
        self.completed = True
        records = [{'t_s': s.t_s, 'flow_lps': s.flow_lps, 'volume_l': s.volume_l,
                    'index': s.index, 'raw': dict(s.raw), 'metadata': dict(s.metadata)} for s in samples]
        if not any((s.flow_lps != 0 if config.mode in ('svc','mvv') else s.flow_lps > 0) for s in samples):
            self._record('capture_empty')
            return CaptureResult(records, None)
        if config.mode in ('svc','mvv'):
            from copy import deepcopy
            a2 = b''
            if config.mode == 'mvv':
                from .mir_mvv import decode_result
                # Completion is signalled by the device, not by a fixed sample
                # count: the physical NeumoFlow trial has 541 vs Winspiro's 500.
                full = self.mvv_device_completed
                if full:a2 = self._download(0xa2,expected=RESULT_LAYOUTS[self.protocol_profile][0])
                reason = None if full else 'missing-native-end'
                if (full and self.identity.get('transport') == 'bluetooth'
                        and a2[6:8] == a2[134:136] == bytes(2)):
                    reason = 'no-native-result'
                params = decode_result(bytes(self.volume_stream), a2 if reason is None else None,
                                       reason, device_profile=self.protocol_profile)
                params['mir']['device_ended_automatically'] = self.mvv_device_completed
            else:
                from .mir_svc import decode_result
                a2 = self._download(0xa2, expected=RESULT_LAYOUTS[self.protocol_profile][0])
                params = decode_result(a2, bytes(self.volume_stream), None if config.direction=='auto' else config.direction,
                                       device_profile=self.protocol_profile)
                params['mir']['live_profile_ready_event'] = {
                    'seen':self.svc_profile_ready, 'after_volume_records':self.svc_profile_ready_at,
                    'raw_hex':'010000' if self.svc_profile_ready else None}
            params['environment'] = deepcopy(config.environment)
            params['environment_description'] = self.describe_environment(config.environment)
            params['device'] = dict(self.identity, driver_id=self.descriptor.id,
                results_source='mir-'+config.mode+'-a2-device-results' if params[config.mode] is not None else 'mir-mvv-incomplete-volume-stream',
                recording_file=self.record_path.name,
                validation='patient-validation' if self.measurement_conditions is not None else 'bench-only',
                clinical_release=False)
            if self.measurement_conditions is not None:
                params['mir']['measurement_conditions'] = deepcopy(self.measurement_conditions)
                params['environment']['measurement_conditions'] = deepcopy(self.measurement_conditions)
            self._record('capture_finished',mode=config.mode,a2_hex=a2.hex(),
                         volume_stream_hex=self.volume_stream.hex(),metrics={config.mode:params[config.mode]})
            return CaptureResult(records, params)
        a2 = self._download(0xa2, expected=RESULT_LAYOUTS[self.protocol_profile][0])
        a3 = b''
        try:
            # An odd A3 announcement is not proof that its data are unusable.
            # Consume the bounded transfer before interpreting its layout.
            a3 = self._download(0xa3)
        except (MirProtocolError, MirBulkReadError, USBError) as exc:
            a3 = exc.data if isinstance(exc, MirBulkReadError) else b''
            self.requires_reconnect = True
            params = decode_metrics_only(a2, a3, str(exc), self.last_download, profile=self.protocol_profile)
        else:
            try:
                params = decode_results(a2, a3, profile=self.protocol_profile)
            except MirProtocolError as exc:
                # A2 is a separate, completed result block. Keep its metrics;
                # never trim, pad or shift A3 to make an unknown format fit.
                params = decode_metrics_only(a2, a3, str(exc), self.last_download, profile=self.protocol_profile)
        if params['mir'].get('curve_status') == 'unavailable':
            params['mir']['requires_reconnect'] = self.requires_reconnect
            self._record('curve_download_unavailable', download=dict(self.last_download),
                         received_bytes=len(a3), requires_reconnect=self.requires_reconnect,
                         reason=params['mir']['drawing_unavailable'])
        # Retain the original host-delivery timestamps for saved acquisition
        # evidence. The live dV/Q projection must not replace those samples.
        params['acq_curve'] = [(s.t_s, s.volume_l, s.flow_lps) for s in samples]
        params['mir']['live_preview'] = {
            'model': 'signed-pulse-dv-over-q-v1',
            'time_source': 'estimated-from-volume-step-and-flow',
            'status': 'provisional-display-only',
            'zero_flow_duration': 'unknown-not-invented',
            'host_delivery_curve': 'acq_curve',
            'final_curve_source': 'device-a2-a3',
        }
        params['device'] = dict(self.identity, driver_id=self.descriptor.id,
                                results_source='mir-a2-device-results',
                                recording_file=self.record_path.name,
                                curve_status='experimental', validation='bench-only')
        params['environment'] = dict(config.environment)
        if self.measurement_conditions is not None:
            from copy import deepcopy
            params['mir']['measurement_conditions'] = deepcopy(self.measurement_conditions)
            params['environment']['measurement_conditions'] = deepcopy(self.measurement_conditions)
            params['device']['validation'] = 'patient-validation'
            params['device']['clinical_release'] = False
            params['validation_notice'] = ('MIR · FVC con paciente en versión de validación. '
                'No constituye liberación clínica. Calidad y tramo inspiratorio pendientes de validación completa.')
            if 'drawing_unavailable' in params['mir']:
                params['validation_notice'] += ' Curva final no disponible para este formato; se conservan métricas y datos originales.'
        if params['mir'].get('curve_status') == 'unavailable':
            params['validation_notice'] += ' Valores A2 conservados; curvas finales no disponibles. Repetí la maniobra.'
        params['mir']['supported_scope'] = {
            'mode': 'fvc', 'profile': self.protocol_profile,
            'metrics_source': 'device-a2', 'final_curves': 'unavailable' if params['mir'].get('curve_status') == 'unavailable' else 'expiratory-fv-vt',
            'inspiratory_curve': params['mir']['a3']['inspiration_status'],
            't0': 'not-recomputed-by-host', 'bev': 'device-a2-word22',
            'clinical_release': False,
        }
        params['environment_description'] = self.describe_environment(config.environment)
        if self.measurement_conditions is not None:
            conditions = self.measurement_conditions
            params['environment_description'] += (
                f" · Serie {self.identity['serial']} · correcciones leídas: "
                f"esp {conditions['expiration_pct']:+.2f} %, ins {conditions['inspiration_pct']:+.2f} %")
        self._record('capture_finished', a2_hex=a2.hex(), a3_hex=a3.hex(),
                     metrics={key: params[key] for key in ('fvc', 'fev1', 'pef', 'duracion')})
        return CaptureResult(records, params)

    # Función: Reutiliza el JSONL del driver como fachada de registro de verificación.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: VerificationRecording; el archivo sigue siendo propiedad del driver.
    def create_calibration_recording(self, environment):
        from .mir_calibration import VerificationRecording
        return VerificationRecording(self, environment)

    # Función: Crea la sesión de jeringa MIR y comienza verificación o ajuste según el ambiente
    #     solicitado.
    # Parámetros:
    #   environment: Dict del contexto ambiental; se conserva con la medición para trazabilidad.
    # Devuelve: Dict de identidad, coeficientes y estado inicial del procedimiento.
    def begin_calibration(self, environment):
        if self.descriptor.calibration_profile != 'mir-verification':
            raise NotImplementedError('Calibración pendiente de validación para este equipo')
        from .mir_calibration import MirSyringeVerification
        self.verification = MirSyringeVerification(self, environment)
        return self.verification.start()

    # Función: Captura un golpe completo mediante la sesión de verificación activa.
    # Parámetros:
    #   should_stop: Callback sin argumentos; True solicita interrumpir la captura acotada.
    #   on_sample: Callback de avance que recibe la curva/muestra parcial de calibración.
    # Devuelve: Dict del golpe o None si se interrumpe antes de su marcador final.
    def capture_calibration_stroke(self, should_stop, on_sample):
        return self.verification.capture(should_stop, on_sample)

    # Función: Detiene la verificación/ajuste y restaura coeficientes originales cuando el ajuste no
    #     fue confirmado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; los errores de restauración se propagan.
    def end_calibration(self):
        if self.verification is not None:
            self.verification.stop()

    # Función: Exige una sesión de ajuste existente y aplica la propuesta validada con lectura de
    #     comprobación.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict de propuesta aplicada; RuntimeError si no existe sesión.
    def apply_device_calibration(self):
        if self.verification is None:
            raise RuntimeError('No hay una sesión de calibración MIR')
        return self.verification.apply()

    # Función: Detiene verificación/captura, libera transporte y cierra siempre el JSONL, también
    #     tras inicialización parcial.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; restablece estado preparado/activo y log; algunos errores de limpieza pueden
    #     propagarse.
    def close(self):
        try:
            if self.transport is not None:
                try:
                    try:
                        self.end_calibration()
                    finally:
                        if self.active and not self.ended:
                            self.transport.command(0x1b)
                finally:
                    self.active = False
                    self.prepared = False
                    self.transport.close()
        finally:
            if self.log is not None:
                try:
                    self._record('session_closed')
                finally:
                    self.log.close()
                    self.log = None


class SpirobankDriver(MiniSpirDriver):
    """Spirobank II New 3.2 FVC profile observed on USB 152b:0001."""

    descriptor = SPIROBANK
    protocol_profile = SPIROBANK_PROFILE
    usb_pid = 0x0001
    recording_prefix = 'spirobank'
    native_fvc_end = True
    native_svc_end = True
    native_verification_end = True
