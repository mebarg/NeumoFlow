"""Local diagnostic recordings; never changes a signal or calibration factor."""
import csv
from datetime import datetime
import json
from pathlib import Path

from app.cpfs_signal import MODEL_ID, TABLE_SHA256, GAIN_ESP, GAIN_INS
from app.paths import ensure_user_data_dir


class CalibrationRecording:
    # Función: Crea una carpeta fechada y abre CSV/JSONL para registrar la calibración sin alterar
    #     señal ni factores.
    # Parámetros:
    #   environment: Dict opcional del contexto ambiental de adquisición.
    #   root: Carpeta base opcional; None utiliza calibration-recordings dentro de los datos del
    #     usuario.
    # Devuelve: None; deja archivos abiertos hasta close; propaga errores de disco.
    def __init__(self, environment=None, root=None):
        root = Path(root) if root is not None else ensure_user_data_dir() / 'calibration-recordings'
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        self.path.mkdir()
        self.phase = 'initialization'
        self.count = 0
        self.info = {'schema': 1, 'created_at': datetime.now().isoformat(),
                     'model': MODEL_ID, 'table_sha256': TABLE_SHA256, 'sample_rate_Hz': 100,
                     'profile_gains': {'expiration': GAIN_ESP, 'inspiration': GAIN_INS},
                     'environment': environment, 'status': 'recording'}
        self._write_info()
        self.csv_file = (self.path / 'samples.csv').open('w', newline='', encoding='utf-8')
        self.writer = csv.writer(self.csv_file)
        self.writer.writerow(['phase', 'record_index', 'sample_index', 'time_s', 'seq',
                              'low_raw', 'high_raw', 'daily_factor',
                              'filtered_low_V', 'filtered_high_V', 'corrected_low_V', 'corrected_high_V',
                              'low_range', 'high_range', 'mixed', 'sticky', 'lookup', 'base_flow_Lps'])
        self.events_file = (self.path / 'events.jsonl').open('w', encoding='utf-8')

    # Función: Actualiza session.json con el estado y metadatos actuales de la grabación.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; escribe en la carpeta de esta instancia.
    def _write_info(self):
        (self.path / 'session.json').write_text(json.dumps(self.info, indent=2, ensure_ascii=False), encoding='utf-8')

    # Función: Añade al CSV una muestra cruda y todas las etapas intermedias del procesamiento.
    # Parámetros:
    #   sample: Muestra CPFS con tiempo, secuencia, canales crudos e índice/factor diario.
    #   trace: Secuencia ordenada de valores intermedios del procesador CPFS.
    # Devuelve: None; incrementa el contador de muestras.
    def sample(self, sample, trace):
        self.writer.writerow([self.phase, self.count, sample.sample_index, sample[0], sample[1],
                              sample[2], sample[3], sample.daily_factor, *trace])
        self.count += 1

    # Función: Escribe y vacía a disco una línea JSON de evento, con fase y hora actuales.
    # Parámetros:
    #   kind: Nombre del evento de diagnóstico.
    #   data: Campos adicionales del evento, serializables como JSON.
    # Devuelve: None.
    def event(self, kind, **data):
        self.events_file.write(json.dumps({'event': kind, 'at': datetime.now().isoformat(),
                                           'phase': self.phase, **data}, ensure_ascii=False) + '\n')
        self.events_file.flush()

    # Función: Registra el cero de ambos canales y los factores diarios e inicia la fase de
    #     calibración.
    # Parámetros:
    #   low: Cero del canal bajo en V.
    #   high: Cero del canal alto en V.
    #   daily_factors: Iterable de factores diarios utilizados al obtener el cero.
    # Devuelve: None; escribe un evento y actualiza session.json.
    def zero_ready(self, low, high, daily_factors):
        self.info.update(zero_low_V=low, zero_high_V=high, daily_factors=list(daily_factors))
        self.event('zero_ready', low_V=low, high_V=high)
        self.phase = 'calibration'
        self._write_info()

    # Función: Cierra los archivos de muestras/eventos y marca la grabación como finalizada o
    #     fallida.
    # Parámetros:
    #   error: Mensaje de error opcional; None indica finalización correcta.
    # Devuelve: None; guarda total de muestras, hora final y error si lo hubo.
    def close(self, error=None):
        self.csv_file.close()
        self.events_file.close()
        self.info.update(status='error' if error else 'finished', error=error, samples=self.count,
                         ended_at=datetime.now().isoformat())
        self._write_info()
