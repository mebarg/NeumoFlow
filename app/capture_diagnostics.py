"""Local failed-CPFS capture evidence without patient or study identifiers."""
from datetime import datetime
import json
import logging
from app.paths import ensure_user_data_dir
from app.spirometry import flujos_de_muestras


def record_failed_fvc(samples, threshold, environment):
    """Guarda la señal cruda y procesada de una captura FVC sin parámetros.

    samples son las muestras nativas CPFS, threshold es el umbral crudo y
    environment contiene las condiciones aplicadas durante la captura.
    Devuelve la ruta del JSON local o None si no pudo guardarlo.
    """
    try:
        flows=flujos_de_muestras(samples)
        peak=max(range(len(flows)),key=flows.__getitem__) if flows else None
        start=peak
        if start is not None:
            while start > 0 and flows[start-1] > 0:
                start-=1
        raw_peak=max((s[2] for s in samples[start:peak+1]),default=None) if peak is not None else None
        reason=('no_samples' if not samples else 'no_positive_flow' if max(flows)<=0
                else 'raw_expiration_below_threshold')
        payload=dict(schema=1,driver_id='cpfs-d',reason=reason,threshold_raw=threshold,
                     peak_index=peak,expiration_start_index=start,
                     processed_peak_lps=max(flows,default=None),
                     raw_low_at_peak=samples[peak][2] if peak is not None else None,
                     raw_low_max_before_peak=raw_peak,
                     environment=environment,
                     signal=getattr(samples[0],'signal_metadata',{}) if samples else {},
                     columns=['time_s','seq','low_raw','high_raw','base_flow_lps',
                              'daily_factor','environment_factor'],
                     samples=[[*s,s.base_flow,s.daily_factor,getattr(s,'environment_factor',1.)]
                              for s in samples])
        root=ensure_user_data_dir()/'capture-diagnostics'
        root.mkdir(parents=True,exist_ok=True)
        path=root/('fvc-rejected-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.json')
        path.write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False),encoding='utf-8')
        print(f'Captura FVC sin parámetros: {reason}. Registro técnico: {path}',flush=True)
        return path
    except (OSError,ValueError,TypeError,AttributeError):
        logging.getLogger(__name__).exception('No se pudo registrar la captura FVC sin parámetros')
        return None
