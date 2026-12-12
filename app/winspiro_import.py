"""Read-only Winspiro Jet database conversion; never execute stored formulas.

Dates are OLE days since 1899-12-30. IDs/units come from the original
ParametersList catalog. Unknown curve encodings are retained without drawing.
Winspiro's Acceptable or explicit Best selection maps to Include. Other
quality/rank fields remain independent of this initial inclusion decision.
"""
import base64
from collections import defaultdict
from datetime import datetime,timedelta
import hashlib
import math
import os
from pathlib import Path
import shutil
import struct
import tempfile
from types import MethodType


PARAMETERS={1:'fvc',2:'fev1',3:'pef',5:'fef2575',6:'duration',10:'fev1_fvc',
            16:'bev_ml',23:'evc',24:'ivc',25:'ic',26:'svc',27:'erv',28:'vt',
            29:'ve',30:'respiratory_rate',31:'ti',32:'te',33:'vt_ti',34:'ti_ttot',35:'mvv'}
CATALOG={1:'FVC',2:'FEV1',3:'PEF',5:'FEF2575',6:'FET',10:'FEV1/FVC',16:'EVol',
         23:'EVC',24:'IVC',25:'IC',26:'VC',27:'ERV',28:'TV',29:'VE',30:'RR',
         31:'tI',32:'tE',33:'TV/tI',34:'tI/ttot',35:'MVV'}
TABLES=('Subjects','Visits','Sessions','Trials','TrialsParameters','TrialsCurves',
        'SessionPredicted','ParametersList_ENG','Devices','DevicesType')
REVIEW='Importado de Winspiro: Aceptable o Mejor activa Incluir. Las demás maniobras quedan sin incluir y pueden revisarse manualmente.'


# Función: Lee un campo largo Jet respetando su longitud declarada y sus páginas
#     compartidas/encadenadas, sin incorporar bytes de otro campo.
# Parámetros:
#   table: Objeto tabla Jet de access-parser con acceso a páginas y versión.
#   descriptor: Descriptor binario LVAL del campo largo.
#   return_raw: Bool; True conserva bytes crudos de curvas, False decodifica texto.
# Devuelve: bytes si return_raw, o texto Jet decodificado; ValueError para cabecera, cadena o
#     longitud incorrectas.
def _exact_memo(table,descriptor,return_raw=False):
    """Honor Jet's declared LVAL length, including shared overflow pages.

    access-parser 0.0.6 returns the complete overflow record for LVAL1,
    which can contain bytes beyond this field. Bound it to the Jet header.
    Comparison against MDB Tools identified one such curve in the supplied DB.
    """
    if len(descriptor)<12:raise ValueError('Descriptor de campo largo Winspiro incompleto')
    flags,pointer,_=struct.unpack_from('<III',descriptor)
    length=flags&0x3fffffff
    if length>128*1024*1024:raise ValueError('Campo largo Winspiro demasiado grande')
    if not length:return b'' if return_raw else ''
    if flags&0x80000000:
        raw=descriptor[12:12+length]
    elif flags&0x40000000:
        raw=(table._get_overflow_record(pointer) or b'')[:length]
    else:
        parts=[];seen=set();remaining=length
        while pointer and remaining:
            if pointer in seen:raise ValueError('Cadena circular en campo Winspiro')
            seen.add(pointer)
            record=table._get_overflow_record(pointer)
            if not record or len(record)<4:raise ValueError('Campo largo Winspiro incompleto')
            pointer=struct.unpack_from('<I',record)[0]
            data=record[4:4+remaining]
            if not data:raise ValueError('Campo largo Winspiro vacío')
            parts.append(data);remaining-=len(data)
        raw=b''.join(parts)
    if len(raw)!=length:raise ValueError('Longitud de campo largo Winspiro incompleta')
    if return_raw:return raw
    from access_parser.utils import parse_type,TYPE_TEXT
    return parse_type(TYPE_TEXT,raw,len(raw),version=table.version)


# Función: Lee una tabla con el lector LVAL acotado y corrige BYTE sin signo sin alterar enteros Jet
#     con signo.
# Parámetros:
#   database: AccessParser sobre la copia de lectura.
#   name: Nombre de tabla original que se solicita.
# Devuelve: Dict columna→lista de valores.
def _read_table(database,name):
    table=database.get_table(name)
    table._parse_memo=MethodType(_exact_memo,table)
    columns=table.parse()
    # Jet BYTE is unsigned; access-parser 0.0.6 uses signed struct 'b'.
    # Restore the original 0..255 code without changing signed Integer/Long.
    for column in getattr(table,'columns',{}).values():
        if column.type==2 and column.col_name_str in columns:
            columns[column.col_name_str]=[v&255 if type(v) is int else v for v in columns[column.col_name_str]]
    return columns


# Función: Convierte únicamente números finitos int/float; rechaza booleanos y otros tipos sin
#     adivinar su significado.
# Parámetros:
#   value: Dato original de una celda Jet que debe validarse antes de convertir.
# Devuelve: Float o None.
def number(value):
    return float(value) if type(value) in (int,float) and math.isfinite(value) else None


# Función: Conserva una medición/referencia original únicamente si es numérica, finita y positiva.
# Parámetros:
#   value: Dato original de una celda Jet que debe validarse antes de convertir.
# Devuelve: Float positivo o None.
def positive(value):
    value=number(value)
    return value if value is not None and value>0 else None


# Función: Exige enteros Jet reales para IDs/códigos, sin aceptar booleanos ni redondear floats.
# Parámetros:
#   value: Dato original de una celda Jet que debe validarse antes de convertir.
# Devuelve: Entero original; ValueError en otro caso.
def integer(value):
    if type(value) is not int:raise ValueError('Identificador o código Winspiro inválido')
    return value


# Función: Convierte fecha OLE y fracción diaria Winspiro a fecha/hora ISO con precisión de
#     segundos.
# Parámetros:
#   day: Número entero de días desde 1899-12-30.
#   time: Fracción de día entre 0 inclusive y 1 exclusivo; por defecto medianoche.
# Devuelve: Cadena ISO; ValueError para tipos o fracción horaria fuera de rango.
def stamp(day,time=0):
    day=integer(day);time=number(time)
    if time is None or not 0<=time<1:raise ValueError('Hora Winspiro inválida')
    return (datetime(1899,12,30)+timedelta(days=day,seconds=round(time*86400))).isoformat(timespec='seconds')


# Función: Proyecta estructuras Jet a JSON seguro, preservando blobs como base64 y rechazando floats
#     no finitos.
# Parámetros:
#   value: Dato original de una celda Jet que debe validarse antes de convertir.
# Devuelve: Estructura serializable sin ejecutar expresiones de la base.
def safe(value):
    if isinstance(value,bytes):return {'base64':base64.b64encode(value).decode('ascii')}
    if isinstance(value,dict):return {k:safe(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [safe(v) for v in value]
    if type(value) is float and not math.isfinite(value):raise ValueError('Dato Winspiro no finito')
    return value


# Función: Indexa filas por un identificador entero único y rechaza claves duplicadas.
# Parámetros:
#   rows: Filas originales representadas como dicts.
#   key: Nombre de columna identificadora que vincula las filas.
# Devuelve: Dict ID→fila; ValueError ante identidad inválida o repetida.
def _index(rows,key):
    result={}
    for row in rows:
        identifier=integer(row[key])
        if identifier in result:raise ValueError('Identificadores Winspiro duplicados en '+key)
        result[identifier]=row
    return result


# Función: Agrupa filas por una clave entera, preservando todas las relaciones uno-a-muchos.
# Parámetros:
#   rows: Filas originales representadas como dicts.
#   key: Nombre de columna identificadora que vincula las filas.
# Devuelve: defaultdict/list por ID; ValueError si la clave no es entera.
def _group(rows,key):
    result=defaultdict(list)
    for row in rows:result[integer(row[key])].append(row)
    return result


# Función: Verifica índices y escalas de la curva FVC guardada y aplica la proyección MIR
#     conservando BEV/FET/FVC originales.
# Parámetros:
#   curves: Filas TrialsCurves de una única maniobra.
#   metrics: Resultados originales con fvc L, duration s y bev_ml mL; no se recalculan desde la
#     curva.
# Devuelve: Dict de coordenadas FV/VT y modelo; ValueError si la codificación no está reconocida.
def fvc_drawing(curves,metrics):
    from app.devices.mir_drawing import draw_curves
    if len(curves)!=1:raise ValueError('curva FVC ausente o múltiple')
    row=curves[0];raw=row['CurvePoints']
    if not isinstance(raw,bytes):raise ValueError('codificación FVC no reconocida')
    start,insp,vt=(integer(row[k]) for k in ('EXPStart','INSPStart','VTStart'))
    if not (start==0 and 3<=insp<=vt<=len(raw)):raise ValueError('índices FVC no reconocidos')
    # The trailing VT storage has no independent time channel. The established
    # Winspiro drawing model uses the measured FET/FVC and BYTE FV segments.
    if metrics.get('bev_ml') is None:raise ValueError('origen EVol no disponible')
    drawing=draw_curves(list(raw[:insp]),step_l=row['Step'],amplitude_lps=row['AmpliFlusso'],
        fvc_l=metrics['fvc'],fet_s=metrics['duration'],origin_l=metrics['bev_ml']/1000,
        inspiration_values=list(raw[insp:vt]))
    return {'flow_volume':[[0.,0.],*drawing['flow_volume']],
            'volume_time':([[0.,0.]] if drawing['volume_time'][0][1]>0 else [])+drawing['volume_time'],
            'model':drawing['model'],'time_source':'Winspiro stored FV projection and measured FET/FVC'}


# Función: Decodifica el stream de volumen SVC/MVV guardado en TrialsCurves y comprueba su intervalo
#     frente a Step.
# Parámetros:
#   curves: Filas TrialsCurves de una única maniobra.
# Devuelve: Lista de tripletas (tiempo s, volumen nativo L, 0); ValueError para formato o índices
#     desconocidos.
def volume_curve(curves):
    if len(curves)!=1:raise ValueError('curva de volumen ausente o múltiple')
    row=curves[0];raw=row['CurvePoints']
    if (not isinstance(raw,bytes) or len(raw)<6 or len(raw)%3 or raw[0]!=0x40 or
            integer(row['EXPStart'])!=3 or integer(row['INSPStart'])!=0 or integer(row['VTStart'])!=0):
        raise ValueError('codificación de volumen no reconocida')
    interval=int.from_bytes(raw[1:3],'big')/1000
    if not 0<interval<=1 or abs(interval-row['Step'])>1e-8:
        raise ValueError('intervalo de volumen no reconocido')
    points=[[0.,0.,0.]]
    for i in range(3,len(raw),3):
        if raw[i]!=0x20:raise ValueError('registro de volumen no reconocido')
        points.append([len(points)*interval,(int.from_bytes(raw[i+1:i+3],'big')-5000)/100,0.])
    return points


# Función: Recupera predicho y LIN originales por parámetro; ante múltiples predichos divergentes no
#     selecciona uno automáticamente.
# Parámetros:
#   rows: Filas originales representadas como dicts.
#   parameter_rows: Filas de parámetros de maniobras como respaldo de SessionPredicted.
#   warnings: Lista mutable que acumula observaciones de importación.
# Devuelve: Dict de referencias con zscore=None; agrega avisos cuando hay ambigüedad.
def _references(rows,parameter_rows,warnings):
    refs={}
    stored=_index(rows,'ID_Parameter')
    params=_group(parameter_rows,'ID_Parameter')
    for identifier,key in PARAMETERS.items():
        row=stored.get(identifier,{})
        predicted=positive(row.get('PredictedValue'))
        if predicted is None:
            candidates={v for p in params.get(identifier,[]) if (v:=positive(p.get('PredictedValue'))) is not None}
            if len(candidates)==1:predicted=candidates.pop()
            elif len(candidates)>1:warnings.append(f'{key.upper()}: predichos distintos entre maniobras; no se elige uno automáticamente.')
        lln=positive(row.get('LLNvalue')) if predicted else None
        divisor=100 if key=='fev1_fvc' else 1
        if predicted:
            refs[key]={'predicted':predicted/divisor,'lln':lln/divisor if lln is not None else None,
                       'zscore':None,'equation':'winspiro-original'}
    return refs


# Función: Relaciona sujetos, visitas, sesiones, maniobras, curvas y referencias para convertir una
#     base Winspiro a estudios sin ejecutar sus fórmulas.
# Parámetros:
#   tables: Dict nombre de tabla→lista de filas ya leídas del catálogo Jet.
#   filename: Nombre del archivo fuente para procedencia y avisos.
#   sha256: Hash de la copia fuente que identifica los datos originales.
#   progress: Callback de progreso o None; recibe etapa, avance, total y descripción.
#   cancelled: Callback sin argumentos que informa si se solicitó cancelar.
# Devuelve: Tupla (Study validados, errores de sesiones omitidas), con progreso y cancelación.
def convert_tables(tables,filename,sha256,progress=None,cancelled=None):
    """Conversion separated from Jet reader for synthetic, reproducible tests."""
    from app.study_transfer import Study,validate,_json,_checkpoint
    subjects=_index(tables['Subjects'],'ID_Subject');visits=_index(tables['Visits'],'ID_Visit')
    sessions=_index(tables['Sessions'],'ID_Session')
    trials=_group(tables['Trials'],'ID_Session');parameters=_group(tables['TrialsParameters'],'ID_Trial')
    curves=_group(tables['TrialsCurves'],'ID_Trial');predicted=_group(tables['SessionPredicted'],'ID_Session')
    devices=_index(tables.get('Devices',[]),'ID_Device');models=_index(tables.get('DevicesType',[]),'ID_DeviceType')
    catalog=_index(tables['ParametersList_ENG'],'ID_Parameter')
    for identifier,label in CATALOG.items():
        if identifier not in catalog or catalog[identifier].get('ParameterName')!=label:
            raise ValueError('Catálogo de parámetros Winspiro no compatible')
    # Reject broken relationships rather than silently dropping orphaned data.
    trial_ids=_index(tables['Trials'],'ID_Trial')
    if any(key not in sessions for key in trials) or any(key not in trial_ids for key in parameters) or any(key not in trial_ids for key in curves):
        raise ValueError('La base Winspiro contiene relaciones de maniobras incompletas')
    studies=[];errors=[]
    for index,(sid,session) in enumerate(sessions.items()):
        _checkpoint(progress,cancelled,'Preparando estudios Winspiro',index,len(sessions),filename)
        if not trials[sid]:continue
        try:
            visit=visits[integer(session['ID_Visit'])];subject=subjects[integer(visit['ID_Subject'])]
            when=stamp(session['SessionDate'],session['SessionTime'])
            # OLE day precision in the native schema is seconds, not microseconds.
            birthday=stamp(subject['BirthDate'])[:10] if subject.get('BirthDate') else ''
            code=(subject.get('SubjectCode') or '').strip() or None
            identity=[code,birthday,subject.get('SubjectSurname'),subject.get('SubjectName')]
            if not code:identity.append(subject['ID_Subject'])
            patient_uid='winspiro:'+hashlib.sha256(_json(identity).encode()).hexdigest()
            uid=patient_uid+':'+str(sid)+':'+when
            warnings=[REVIEW,'El campo DNI/ID conserva SubjectCode de Winspiro; comprobar su correspondencia con el documento.']
            # Native sex enumeration verified with the known male in the supplied
            # database (0), and its two-value catalog; raw code remains retained.
            sex={0:'M',1:'F'}.get(subject.get('Sex'),'')
            if not sex:warnings.append('Sexo Winspiro no reconocido: revisar la ficha.')
            patient=dict(transfer_uid=patient_uid,last_name=subject.get('SubjectSurname') or '(sin apellido)',
                first_name=subject.get('SubjectName') or '',dni=code,birth_date=birthday,sex=sex,ethnicity='',
                height_cm=positive(visit.get('HEIGHT')),weight_kg=positive(visit.get('WEIGHT')),created_at=when,no_btps=0)
            source={'origin':'winspiro','reader':'winspiro-wdb-v1','sha256':sha256,'subject':safe(subject),
                    'visit':safe(visit),'session':safe(session),'session_predicted':safe(predicted[sid]),
                    'references':_references(predicted[sid],[p for t in trials[sid] for p in parameters[t['ID_Trial']]],warnings),
                    'omitted_trials':[]}
            notes='\n\n'.join(dict.fromkeys(s for s in (visit.get('MedicalReport'),session.get('SessionNote')) if isinstance(s,str) and s.strip()))
            target=dict(transfer_uid=uid,created_at=when,calibration_date=None,height_cm=patient['height_cm'],
                        weight_kg=patient['weight_kg'],notes=notes,source_json=None)
            maneuvers=[];respiratory=[]
            for trial in sorted(trials[sid],key=lambda t:(t['TrialDate'],t['TrialTime'],t['ID_Trial'])):
                tid=trial['ID_Trial'];kind={0:'fvc',1:'svc',2:'mvv'}.get(trial['ID_TrialType'])
                if kind is None or trial.get('PrePost') not in (0,1) or trial.get('PStep',0) not in (0,1):
                    source['omitted_trials'].append(safe(trial))
                    warnings.append('Se omiten pruebas de otro tipo o etapas de provocación no compatibles con PRE/POST.')
                    continue
                time=stamp(trial['TrialDate'],trial['TrialTime']);phase='pre' if trial['PrePost']==0 else 'post'
                marked=lambda key:type(trial.get(key)) is int and trial[key]==1
                best_field={'fvc':'BestTrialID','svc':'VCBestTrialID','mvv':'MVVBestTrialID'}[kind]
                best_id=session.get(best_field)
                included=int(marked('Acceptable') or marked('BestChoosen') or
                             (type(best_id) is int and best_id==tid))
                rawparams=_index(parameters[tid],'ID_Parameter')
                metrics={key:number(rawparams.get(identifier,{}).get('MeasuredValue')) for identifier,key in PARAMETERS.items()}
                for key in ('evc','ivc','ic','svc','erv','vt','mvv','ve','respiratory_rate','ti','te','vt_ti','ti_ttot'):
                    metrics[key]=positive(metrics[key])
                if metrics['fev1_fvc'] is not None:metrics['fev1_fvc']/=100
                device=devices.get(trial.get('ID_Device'),{})
                model=models.get(device.get('ID_DeviceType'),{}).get('DeviceTypeName')
                provenance={'origin':'winspiro','original_trial':safe(trial),'original_parameters':safe(parameters[tid]),
                            'original_curves':safe(curves[tid]),'device':{'model':'MIR '+model if model else 'MIR (Winspiro)',
                                'serial':device.get('DeviceSerial'),'firmware':device.get('DeviceSwVersion')},
                            'environment':{'source':'Winspiro','host_btps_applied':False,
                                'temperature_C':trial.get('TrialTemperature'),'calibration_original':trial.get('CalibDateTime')}}
                curve_warnings=[]
                if kind=='fvc':
                    params={**provenance,**{k:metrics[k] for k in ('fvc','fev1','pef','fef2575','fev1_fvc')},
                            'duracion':metrics['duration'],'bev':None if metrics['bev_ml'] is None else metrics['bev_ml']/1000,
                            'acq_curve':[],'vol_curve':[]}
                    try:params['winspiro_drawing']=fvc_drawing(curves[tid],metrics)
                    except (ValueError,KeyError,TypeError,OverflowError) as exc:curve_warnings.append('Curva FVC no disponible: '+str(exc))
                    quality='Calidad original Winspiro: '+str(trial.get('QualityCode') or 'sin código')
                    params['validation_notice']=' · '.join([quality,*curve_warnings])
                    maneuvers.append(dict(created_at=time,accepted=included,review_status='accepted' if included else 'pending',phase=phase,print_selected=0,
                        **{k:params[k] for k in ('fvc','fev1','pef','fef2575','fev1_fvc')},duration=params['duracion'],
                        bev=params['bev'],eofe_ok=None,quality_errors_json=_json([quality,*curve_warnings]),
                        samples_json='[]',processing_json=_json(params)))
                else:
                    try:curve=volume_curve(curves[tid])
                    except (ValueError,KeyError,TypeError,OverflowError) as exc:
                        curve=[];curve_warnings.append('Curva '+kind.upper()+' no disponible: '+str(exc))
                    # The source sign is the native MIR volume convention.
                    provenance['device']['driver_id']='winspiro-volume'
                    result={**provenance,'measurement_type':kind,'algorithm':'winspiro-wdb-v1',
                            **{k:metrics[k] for k in ('svc','evc','ivc','ic','erv','vt','ve','respiratory_rate','ti','te','vt_ti','ti_ttot','mvv')},
                            'acq_curve':curve,'duration':curve[-1][0] if curve else 0.,
                            'curve_duration_s':curve[-1][0] if curve else None,'marker_time':None,
                            'interval_seconds':None,'frequency':None,'mvv_estimate':None,'warnings':curve_warnings,
                            'direction':'both' if metrics['evc'] and metrics['ivc'] else 'ivc' if metrics['ivc'] else 'evc'}
                    respiratory.append(dict(kind=kind,phase=phase,created_at=time,included=included,result_json=_json(result),samples_json='[]'))
                if curve_warnings:warnings.extend(curve_warnings)
            if not maneuvers and not respiratory:
                errors.append((filename,f'Sesión Winspiro {sid}: sin pruebas FVC/SVC/MVV compatibles.'));continue
            target['source_json']=_json(source)
            studies.append(validate(Study(patient,target,maneuvers,filename,list(dict.fromkeys(warnings)),respiratory=respiratory)))
        except (ValueError,KeyError,TypeError,OverflowError) as exc:
            errors.append((filename,f'Sesión Winspiro {sid} omitida: {exc}'))
    return studies,errors


# Función: Rechaza una base bloqueada/excesiva, crea una copia temporal de solo lectura, verifica
#     hash antes/después y lee tablas compatibles.
# Parámetros:
#   path: Ruta del archivo que se lee o escribe; se acepta str o Path según el llamador.
#   progress: Callback de progreso o None; recibe etapa, avance, total y descripción.
#   cancelled: Callback sin argumentos que informa si se solicitó cancelar.
# Devuelve: Tupla (estudios, errores); TransferError si cambió el original o no puede interpretarse.
def read_winspiro(path,progress=None,cancelled=None):
    from app.study_transfer import TransferError,TransferCancelled,_checkpoint
    from access_parser import AccessParser
    from construct import ConstructError
    path=Path(path)
    if path.stat().st_size>512*1024*1024:raise TransferError('Base Winspiro demasiado grande (máximo 512 MiB).')
    if path.with_suffix('.ldb').exists() or path.with_suffix('.laccdb').exists():
        raise TransferError('Cerrá Winspiro y elegí una copia de la base sin archivo de bloqueo.')
    # Función: Calcula SHA256 por bloques de 1 MiB para comprobar que el origen permanece idéntico
    #     durante la lectura.
    # Parámetros:
    #   file: Path del archivo a leer, sin modificarlo.
    # Devuelve: Hash hexadecimal.
    def digest(file):
        checksum=hashlib.sha256()
        with file.open('rb') as stream:
            for block in iter(lambda:stream.read(1024*1024),b''):
                checksum.update(block)
        return checksum.hexdigest()
    original=digest(path)
    with tempfile.TemporaryDirectory(prefix='neumoflow-winspiro-') as folder:
        snapshot=Path(folder)/'snapshot.wdb';shutil.copyfile(path,snapshot)
        if digest(snapshot)!=original or digest(path)!=original:raise TransferError('La base cambió durante la lectura. Repetí con Winspiro cerrado.')
        with snapshot.open('rb') as stream:header=stream.read(24)
        if header[4:20]!=b'Standard Jet DB\x00':raise TransferError('El archivo no es una base Winspiro Jet compatible.')
        if os.name!='nt':snapshot.chmod(0o400)
        try:
            database=AccessParser(str(snapshot));tables={}
            for index,name in enumerate(TABLES):
                _checkpoint(progress,cancelled,'Leyendo base Winspiro',index,len(TABLES),name)
                if name not in database.catalog:raise ValueError('Falta la tabla Winspiro '+name)
                columns=_read_table(database,name)
                counts={len(v) for v in columns.values()}
                if len(counts)>1 or any(n>2000000 for n in counts):raise ValueError('Tabla Winspiro incompleta o demasiado grande')
                tables[name]=[dict(zip(columns,values)) for values in zip(*columns.values())]
        except TransferCancelled:
            raise
        except (ValueError,KeyError,IndexError,TypeError,AttributeError,ConstructError,RuntimeError,struct.error) as exc:
            raise TransferError('No se pudo leer la base Winspiro: '+str(exc)) from exc
        if digest(path)!=original:raise TransferError('La base original cambió; repetí con una copia cerrada.')
        return convert_tables(tables,path.name,original,progress,cancelled)
