"""SVC/MVV draft sections using the same included results as the study summary.

VC repeatability: ATS/ERS 2019, doi:10.1164/rccm.201908-1590ST.
MVV comparison: ATS/ERS 2005, doi:10.1183/09031936.05.00034805.
These checks do not establish visual acceptability or diagnose disease.
"""
from datetime import datetime
import math
from app.number_format import format_percent
from app.devices.mir_messages import measurement_warnings
from app.reference_values import age_years,respiratory_references
from app.respiratory_measurements import summary


def valid_value(value):
    return type(value) in (int,float) and math.isfinite(value) and value>0


def _metric(label,value,unit,reference=None):
    text=f'{label} {value:.2f} {unit}'
    ref=reference or {}
    if valid_value(ref.get('predicted')):
        text+=f" ({format_percent(value/ref['predicted']*100)}% del predicho)"
    if type(ref.get('zscore')) in (int,float) and math.isfinite(ref['zscore']):
        text+=f"; z {ref['zscore']:.2f}"
    return text


def _svc_repeatability(records,age,value):
    groups={}
    for record in records:
        result=record['result']
        native=(result.get('device') or {}).get('driver_id') in ('mir-minispir-ii','winspiro-volume')
        measured=({'svc':result['svc']} if result.get('protocol')=='svc-single-v1' else
                  {key:result[key] for key in ('evc','ivc') if native and valid_value(result.get(key))})
        if not measured:measured={result.get('direction','evc'):result['svc']}
        for direction,vc in measured.items():groups.setdefault(direction,[]).append(vc)
    lines=[];repeatable=False
    for direction,values in groups.items():
        values=sorted(values,reverse=True)
        line=f'{direction.upper()}: {len(values)} maniobras incluidas'
        if len(values)<3:line+='; se requieren al menos tres comparables'
        if age is None:line+='; edad no disponible para evaluar repetibilidad'
        if len(values)>=2:
            delta=values[0]-values[1]
            line+=f'; diferencia entre las dos mayores {delta*1000:.0f} mL'
            if age is not None:
                limit=min(.100 if age<=6 else .150,.1*values[0])
                line+=f' (límite {limit*1000:.0f} mL)'
                if delta>limit+1e-12:line+='; repetir por variabilidad'
                elif len(values)>=3 and values[0]>=value-1e-9:repeatable=True
        lines.append(line+'.')
    if any(r['result'].get('plateau') is False for r in records):repeatable=False
    return lines,repeatable


def generate_sections(patient,session,records,reference_provider=respiratory_references,*,limitations=None):
    records=[r for r in records if r.get('included') and r.get('kind') in ('svc','mvv') and r.get('phase') in ('pre','post')]
    usable=[r for r in records if valid_value(r['result'].get(r['kind']))]
    values=summary(usable)
    try:age=age_years(patient.get('birth_date'),datetime.fromisoformat(session['created_at']).date())
    except (KeyError,ValueError,TypeError):age=None
    lines=[];comparisons=[]
    for kind,label in (('svc','SVC - Capacidad vital lenta'),('mvv','MVV - Ventilación voluntaria máxima')):
        if not any(r['kind']==kind for r in records):continue
        lines+=['',label+':']
        for phase in ('pre','post'):
            def note(text):
                if limitations is None:lines.append(text)
                else:limitations.append(f'{kind.upper()} {phase.upper()}: '+text)
            selected=[r for r in usable if r['kind']==kind and r['phase']==phase]
            if not selected:
                if any(r['kind']==kind and r['phase']==phase for r in records):
                    note('sin resultados completos incluidos; las capturas incompletas no se interpretan.')
                continue
            metrics={key:values.get((phase,key)) for key in ('svc','ic','erv','vt','evc','ivc','mvv','frequency')}
            try:refs=reference_provider(patient,session,metrics) or {}
            except (KeyError,ValueError,TypeError,OverflowError,ZeroDivisionError):refs={}
            value=metrics[kind];ref=refs.get(kind) or {}
            lines.append(f"{phase.upper()}: {len(selected)} maniobras incluidas. "+_metric(kind.upper(),value,'L' if kind=='svc' else 'L/min',ref)+'.')
            if not valid_value(ref.get('predicted')):
                note(f'{kind.upper()}: sin referencia aplicable; se informa el valor medido.')
            if kind=='svc':
                extra=[_metric(name,metrics[key],'L',refs.get(key)) for key,name in
                       (('ic','IC promedio'),('erv','ERV'),('vt','VT'),('evc','EVC'),('ivc','IVC'))
                       if valid_value(metrics.get(key))]
                if extra:lines.append('; '.join(extra)+'.')
                repeat_lines,repeatable=_svc_repeatability(selected,age,value)
                for text in repeat_lines:note(text)
                if valid_value(ref.get('lln')):
                    if not repeatable:
                        note('Conclusión SVC limitada: revisar cantidad de maniobras, repetibilidad y final del esfuerzo.')
                    elif value<ref['lln']:
                        lines.append(f"SVC por debajo del límite inferior de referencia (LIN {ref['lln']:.2f} L). No confirma restricción sin medir TLC.")
                    else:
                        lines.append(f"SVC conservada respecto del límite inferior de referencia (LIN {ref['lln']:.2f} L).")
                elif valid_value(ref.get('predicted')):
                    note('La referencia SVC seleccionada aporta predicho y porcentaje, sin LIN para establecer normalidad.')
            else:
                ordered=sorted((r['result']['mvv'] for r in selected),reverse=True)
                if len(ordered)<2:note('MVV: se requieren al menos dos maniobras para comparar los resultados.')
                else:
                    variation=(ordered[0]-ordered[1])/ordered[0]*100
                    note(f'Diferencia entre las dos mayores MVV: {format_percent(variation)}%.'+
                                 (' Supera el 20%; considerar otra maniobra.' if variation>20+1e-9 else ' Variabilidad no superior al 20%.'))
                if valid_value(ref.get('predicted')):
                    note('La referencia MVV seleccionada aporta predicho y porcentaje, sin LIN para establecer normalidad.')
                # Only a known analysis interval may be reported: the duration
                # of MiniSpir's sampled curve is not its calculation window.
                best=max(selected,key=lambda r:r['result']['mvv'])['result']
                if valid_value(best.get('interval_seconds')):
                    note(f"Intervalo analizado MVV: {best['interval_seconds']:.2f} s.")
                if valid_value(metrics.get('frequency')):
                    note(f"Frecuencia durante MVV: {metrics['frequency']:.1f} min⁻¹.")
            warnings=list(dict.fromkeys(w for r in selected for w in measurement_warnings(r['result'])))
            if warnings:note('Observaciones de las maniobras: '+'; '.join(warnings))
        pre,post=values.get(('pre',kind)),values.get(('post',kind))
        if valid_value(pre) and valid_value(post):
            unit='L' if kind=='svc' else 'L/min'
            comparisons.append(f'{kind.upper()}: {post-pre:+.2f} {unit} ({format_percent((post-pre)/pre*100,signed=True)}% respecto de PRE).')
    if comparisons:
        lines+=['','Comparación PRE/POST de SVC/MVV:',*comparisons]
        target=lines if limitations is None else limitations
        target.append('Variaciones descriptivas; no constituyen por sí solas una evaluación de respuesta broncodilatadora.')
    return lines
