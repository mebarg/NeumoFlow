"""Reviewed LOINC mappings for the NeumoFlow HL7 file profile.

Source for each mapping: https://loinc.org/<code> (reviewed 2026-12-10).
Only exact concepts are mapped. Generic codes retain phase in OBX-4.
LOINC is copyright Regenstrief Institute, Inc.; https://loinc.org/license/
"""

# (local observation identifier, phase or None): LOINC identifier.
# None denotes a phase-neutral concept, not an unknown patient phase.
LOINC = {
    ('FVC','pre'): '19876-2', ('FVC','post'): '19874-7',
    ('FVC.PRED',None): '19869-7',
    ('FVC.PCT','pre'): '19871-3', ('FVC.PCT','post'): '19873-9',
    ('FEV1','pre'): '20157-4', ('FEV1','post'): '20155-8',
    ('FEV1.PRED',None): '20149-1', ('FEV1.PCT',None): '20152-5',
    ('FEV1_FVC',None): '19926-5', ('FEV1_FVC','post'): '69970-2',
    ('FEV1_FVC.PRED',None): '19925-7',
    ('FEF2575','pre'): '69972-8', ('FEF2575','post'): '69973-6',
    ('FEF2575.PRED',None): '69971-0',
    ('PEF',None): '33452-4',
    ('SVC',None): '19866-3',
    ('IC',None): '19852-3', ('IC.PCT',None): '19855-6',
    ('ERV',None): '19924-0',
    ('MVV','pre'): '20163-2', ('MVV','post'): '20160-8',
    ('FREQUENCY',None): '19841-6',
    ('HEIGHT',None): '8302-2', ('WEIGHT',None): '29463-7',
    ('REPORT',None): '18759-1',
    ('RESPIRATORY',None): '81458-2',
}

# Official Long Common Names, retained alongside every reviewed identifier.
NAMES = {
    '19876-2':'Forced vital capacity [Volume] Respiratory system by Spirometry --pre bronchodilation',
    '19874-7':'Forced vital capacity [Volume] Respiratory system by Spirometry --post bronchodilation',
    '19869-7':'Forced vital capacity [Volume] Respiratory system Predicted',
    '19871-3':'FVC pre bronchodilation measured/predicted',
    '19873-9':'FVC post bronchodilation measured/predicted',
    '20157-4':'FEV1 --pre bronchodilation', '20155-8':'FEV1 --post bronchodilation',
    '20149-1':'FEV1 Predicted', '20152-5':'FEV1 measured/predicted',
    '19926-5':'FEV1/FVC', '69970-2':'FEV1/FVC --post bronchodilation',
    '19925-7':'FEV1/FVC Predicted',
    '69972-8':'FEF 25-75% --pre bronchodilation',
    '69973-6':'FEF 25-75% --post bronchodilation', '69971-0':'FEF 25-75% Predicted',
    '33452-4':'Maximum expiratory gas flow Respiratory system airway',
    '19866-3':'Vital capacity [Volume] Respiratory system by Spirometry',
    '19852-3':'Inspiratory capacity by Spirometry',
    '19855-6':'Inspiratory capacity measured/predicted by Spirometry',
    '19924-0':'Expiratory reserve',
    '20163-2':'Maximum voluntary ventilation --pre bronchodilator',
    '20160-8':'Maximum voluntary ventilation --post bronchodilator',
    '19841-6':'Respiratory rate by Spirometry --at maximum voluntary ventilation',
    '8302-2':'Body height', '29463-7':'Body weight',
    '18759-1':'Spirometry study', '81458-2':'Pulmonary function test panel',
}


# Función: Busca una correspondencia LOINC verificada específica de fase y, si no existe, una
#     genérica del mismo concepto.
# Parámetros:
#   local_code: Identificador local de observación, incluidos sufijos PRED/PCT/LLN/Z cuando proceda.
#   phase: Fase del estudio: pre o post.
# Devuelve: Código LOINC como texto o None; nunca asigna un código medido a un predicho distinto.
def loinc_code(local_code, phase=None):
    return LOINC.get((local_code,phase), LOINC.get((local_code,None)))
