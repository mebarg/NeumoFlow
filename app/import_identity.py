"""Candidate detection and explicit patient choices; never merge personal records."""
import json
import unicodedata


# Función: Normaliza texto para búsqueda de coincidencias mediante casefold, eliminación de acentos
#     y espacios redundantes.
# Parámetros:
#   text: Cadena o ausencia que se trata como vacía.
# Devuelve: Cadena de comparación; texto original y ficha no se modifican.
def normal(text):
    value=unicodedata.normalize('NFKD',(text or '').casefold())
    return ' '.join(''.join(c for c in value if not unicodedata.combining(c)).split())


# Función: Serializa los campos de identidad utilizados para detectar decisiones de importación
#     obsoletas.
# Parámetros:
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
# Devuelve: Cadena JSON canónica con UUID, DNI, apellido, nombre, nacimiento y sexo.
def identity(patient):
    return json.dumps({k:patient.get(k) or '' for k in ('transfer_uid','dni','last_name','first_name','birth_date','sex')},sort_keys=True)


# Función: Detecta documentos repetidos asociados a identidades incompatibles dentro de los archivos
#     seleccionados.
# Parámetros:
#   studies: Estudios entrantes con registro patient y UUID de transferencia.
# Devuelve: Dict UUID de origen→mensaje de conflicto; no fusiona fichas.
def batch_conflicts(studies):
    """A document shared by different incoming identities also needs review."""
    documents={};conflicts={}
    for study in studies:
        p=study.patient
        if p['dni']:documents.setdefault(p['dni'],{})[p['transfer_uid']]=p
    for group in documents.values():
        if len(group)<2:continue
        people=list(group.values());first=people[0]
        if any(any(normal(p[k])!=normal(first[k]) for k in ('last_name','first_name')) or
               any(p[k] and first[k] and p[k]!=first[k] for k in ('birth_date','sex')) for p in people[1:]):
            for uid in group:
                conflicts[uid]='El mismo DNI/ID aparece en los archivos seleccionados con datos de personas diferentes. Revisá la ficha de destino o creá una nueva con el DNI correcto.'
    return conflicts


class PatientIndex:
    # Función: Lee las fichas y vínculos una vez y crea índices de UUID, DNI, nombre y nacimiento
    #     para revisar un lote eficientemente.
    # Parámetros:
    #   conn: Conexión SQLite activa; el llamador administra su contexto/confirmación.
    # Devuelve: None; consultas sin escribir registros.
    def __init__(self,conn):
        self.patients=[dict(p) for p in conn.execute('SELECT * FROM patients')]
        self.by_uid={p['transfer_uid']:p for p in self.patients}
        self.by_dni={p['dni']:p for p in self.patients if p['dni']}
        self.by_name={};self.by_birth={};self.by_first_birth={};self.by_normal_dni={}
        for p in self.patients:
            self.by_name.setdefault((normal(p['last_name']),normal(p['first_name'])),[]).append(p)
            if p['birth_date']:self.by_birth.setdefault((p['birth_date'],normal(p['last_name'])),[]).append(p)
            if p['birth_date']:self.by_first_birth.setdefault((p['birth_date'],normal(p['first_name'])),[]).append(p)
            if p['dni']:self.by_normal_dni.setdefault(''.join(c for c in normal(p['dni']) if c.isalnum()),[]).append(p)
        self.links={r['source_uid']:dict(r) for r in conn.execute('SELECT * FROM import_patient_links')}

    # Función: Evalúa coincidencias y vínculos previos, distingue coincidencia segura de candidatos
    #     que requieren decisión humana.
    # Parámetros:
    #   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
    # Devuelve: Dict required/candidates/match_id; match_id=None cuando no hay asociación segura.
    def review(self,patient):
        uid=patient['transfer_uid'];linked=self.links.get(uid)
        direct=self.by_uid.get(uid)
        if linked and direct and identity(direct)==identity(patient):
            return {'required':False,'candidates':[],'match_id':direct['id']}
        if linked and linked['identity_json']==identity(patient):
            return {'required':False,'candidates':[],'match_id':linked['patient_id']}
        by_dni=self.by_dni.get(patient['dni']) if patient['dni'] else None
        candidates={p['id']:p for p in self.by_name.get((normal(patient['last_name']),normal(patient['first_name'])),[])}
        candidates.update({p['id']:p for p in self.by_birth.get((patient['birth_date'],normal(patient['last_name'])),[])})
        candidates.update({p['id']:p for p in self.by_first_birth.get((patient['birth_date'],normal(patient['first_name'])),[])})
        if patient['dni']:
            candidates.update({p['id']:p for p in self.by_normal_dni.get(''.join(c for c in normal(patient['dni']) if c.isalnum()),[])})
        if direct:candidates[direct['id']]=direct
        if by_dni:candidates[by_dni['id']]=by_dni
        conflict=bool(direct and by_dni and direct['id']!=by_dni['id']) or bool(direct and (direct['dni'] or '')!=(patient['dni'] or ''))
        # A stable UID keeps existing compatibility for renamed personal records.
        compatible=direct or (by_dni and normal(by_dni['last_name'])==normal(patient['last_name']) and
            normal(by_dni['first_name'])==normal(patient['first_name']) and
            not (by_dni['sex'] and patient['sex'] and by_dni['sex']!=patient['sex']) and
            not (by_dni['birth_date'] and patient['birth_date'] and by_dni['birth_date']!=patient['birth_date']))
        required=bool(conflict or linked or (candidates and not compatible))
        return {'required':required,'candidates':list(candidates.values()),'match_id':
                (direct or by_dni)['id'] if compatible and not conflict else None}


# Función: Construye una etiqueta legible de una ficha candidata con nombre, documento y nacimiento.
# Parámetros:
#   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
# Devuelve: Texto para el selector de destino de importación.
def patient_label(patient):
    birth=patient['birth_date'] or 'sin fecha de nacimiento'
    if patient['birth_date']:
        from datetime import date
        birth=date.fromisoformat(birth).strftime('%d/%m/%Y')
    return f"{patient['last_name']}, {patient['first_name']} · DNI/ID: {patient['dni'] or 'sin DNI'} · {birth}"
