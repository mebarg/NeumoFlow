"""Demografía de BreezeSuite 6.4.1 y recuperación de importaciones anteriores."""
import base64
from contextlib import closing
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sqlite3

from app.breeze_cow import read_cow_bytes

MIGRATION = 'breeze_demographics_v1'
SEX = {1: 'M', 2: 'F'}
# Categorías del catálogo de Breeze. El código 5 no se pudo identificar.
ETHNICITY = {1: 'caucasian', 2: 'breeze_black', 3: 'hispanic'}


# Función: Deriva la clave estable de Breeze a partir de la identidad original del paciente.
def patient_uid(cow):
    identity = cow.visit.get('PatientGUID') or cow.patient['PatientIDNum']
    return 'breeze:' + hashlib.sha256(identity.encode()).hexdigest()


# Función: Lee sexo y etnia solo en fichas COW 6.4.1 que no sean pruebas de jeringa.
def demographics(cow):
    if cow.version != '6.4.1' or cow.patient.get('SyringeFlag'):
        return '', ''
    return (SEX.get(cow.patient.get('SexListID'), ''),
            ETHNICITY.get(cow.patient.get('RaceListID'), ''))


# Función: Comprueba el hash del COW y su vínculo con la visita y el paciente antes de leer los datos.
def _verified_values(row):
    source = json.loads(row['source_json'])
    if not isinstance(source, dict) or source.get('origin') != 'breeze':
        return None
    encoded = source['original_cow_base64']
    if not isinstance(encoded, str) or len(encoded) > 90 * 1024 * 1024:
        return None
    raw = base64.b64decode(encoded, validate=True)
    if hashlib.sha256(raw).hexdigest() != source['sha256']:
        return None
    cow = read_cow_bytes(raw)
    uid = patient_uid(cow)
    if (uid != row['transfer_uid']
            or row['session_uid'] != uid + ':' + cow.visit['VisitDateTime']
            or cow.patient['PatientIDNum'].strip() != (row['dni'] or '')):
        return None
    return demographics(cow)


# Función: Propone completar campos vacíos con valores concordantes y descarta conflictos de sexo.
def _candidate(patient, rows):
    sexes, ethnicities = set(), set()
    for row in rows:
        try:
            values = _verified_values(row)
        except (ValueError, TypeError, KeyError, OverflowError):
            return None
        if values is None:
            return None
        if values[0]:
            sexes.add(values[0])
        if values[1]:
            ethnicities.add(values[1])
    sex, ethnicity = patient['sex'], patient['ethnicity']
    if len(sexes) > 1 or (sex and sexes and sex not in sexes):
        return None
    new_sex = sex or next(iter(sexes), sex)
    new_ethnicity = ethnicity or (ethnicities.pop() if len(ethnicities) == 1 else ethnicity)
    if (new_sex, new_ethnicity) != (sex, ethnicity):
        return new_sex, new_ethnicity, patient['id']
    return None


def pending_updates(conn, progress=None):
    """Cuenta fichas, no visitas. Lee los COW de un paciente a la vez."""
    patients = conn.execute("""
        SELECT p.id, p.sex, p.ethnicity FROM patients p
        WHERE p.transfer_uid LIKE 'breeze:%' AND p.no_btps = 0
          AND (coalesce(p.sex,'') = '' OR coalesce(p.ethnicity,'') = '')
          AND EXISTS (SELECT 1 FROM sessions s WHERE s.patient_id=p.id
                      AND s.transfer_uid LIKE 'breeze:%')
    """).fetchall()
    updates = []
    total = len(patients)
    if progress and total:
        progress('review', 0, total, 0)
    for index, patient in enumerate(patients, 1):
        rows = conn.execute("""
            SELECT p.dni, p.transfer_uid, s.transfer_uid AS session_uid, s.source_json
            FROM patients p JOIN sessions s ON s.patient_id=p.id
            WHERE p.id=? AND s.transfer_uid LIKE 'breeze:%'
        """, (patient['id'],))
        update = _candidate(patient, rows)
        if update:
            updates.append(update)
        if progress:
            progress('review', index, total, len(updates))
    return updates


def migrate(conn, path, progress=None):
    """Una vez por base, con respaldo anterior y marca en la misma transacción."""
    if conn.execute('SELECT 1 FROM app_settings WHERE key=?', (MIGRATION,)).fetchone():
        return
    conn.execute('INSERT INTO app_settings(key,value) VALUES (?,?)', (MIGRATION, '1'))
    updates = pending_updates(conn, progress)
    if not updates:
        return
    folder = Path(path).parent / 'backups'
    folder.mkdir(mode=0o700, exist_ok=True)
    backup = folder / datetime.now().strftime('antes-datos-breeze-%Y%m%d-%H%M%S-%f.sqlite3')
    backup.touch(mode=0o600, exist_ok=False)
    count = len(updates)

    # Función: Informa el progreso del respaldo de SQLite durante la reparación.
    def copied(status, remaining, total):
        if progress:
            progress('backup', total - remaining, total, count)

    if progress:
        progress('backup', 0, 0, count)
    with closing(sqlite3.connect(path)) as reader, closing(sqlite3.connect(backup)) as dest:
        reader.backup(dest, pages=256, progress=copied)
    for offset in range(0, count, 100):
        batch = updates[offset:offset + 100]
        conn.executemany('UPDATE patients SET sex=?, ethnicity=? WHERE id=?', batch)
        if progress:
            progress('save', offset + len(batch), count, count)
    if progress:
        progress('commit', 0, 0, count)
