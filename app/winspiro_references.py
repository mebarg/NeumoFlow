"""Stored Winspiro predicted values and LIN; database formulas stay inert."""
import json
import math

KEYS=('fvc','fev1','fev1_fvc','fef2575','pef','svc','ic','erv','mvv')


def validate(source):
    refs=source.get('references',{})
    if not isinstance(refs,dict) or any(key not in (*KEYS,'duration','bev_ml','evc','ivc','vt','ve','respiratory_rate','ti','te','vt_ti','ti_ttot') for key in refs):
        raise ValueError('Referencias Winspiro inválidas')
    for ref in refs.values():
        if not isinstance(ref,dict):raise ValueError('Referencia Winspiro inválida')
        for key in ('predicted','lln'):
            value=ref.get(key)
            if value is None and key=='lln':continue
            if type(value) not in (int,float) or not math.isfinite(value) or value<=0:
                raise ValueError('Referencia numérica Winspiro inválida')
        if ref.get('zscore') is not None:raise ValueError('Winspiro: z-score no recuperado')
    return refs


def references(source_json,values,keys=KEYS,no_btps=False):
    if no_btps:return {}
    source=json.loads(source_json or '{}');stored=validate(source);out={}
    for key in keys:
        if key not in stored:continue
        ref=dict(stored[key]);value=values.get(key)
        ref['percent']=value/ref['predicted']*100 if type(value) in (int,float) and math.isfinite(value) else None
        ref['equation']='winspiro-original';ref['zscore']=None
        out[key]=ref
    return out
