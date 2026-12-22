import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime

from app.paths import ensure_user_data_dir
from app import breeze_demographics


DB_PATH = ensure_user_data_dir() / "espirometro.sqlite3"


# Función: Abre SQLite con filas accesibles por nombre, confirma al salir correctamente y cierra
#     siempre la conexión.
# Parámetros:
#   Sin parámetros.
# Devuelve: Context manager que entrega sqlite3.Connection; errores SQL se propagan.
@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# Función: Crea tablas, índices y columnas faltantes y asigna UUID de transferencia a registros
#     antiguos sin borrarlos.
# Parámetros:
#   repair_breeze: Habilita la revisión de archivos COW solo por solicitud expresa.
#   progress: Función opcional que recibe etapa, avance, total y fichas para actualizar.
# Devuelve: None; persiste las migraciones del esquema local.
def init_db(*, repair_breeze=False, progress=None):
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS patients (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                last_name TEXT NOT NULL,
                first_name TEXT NOT NULL,
                dni TEXT UNIQUE,
                birth_date TEXT,
                sex TEXT,
                ethnicity TEXT,
                height_cm REAL,
                weight_kg REAL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id INTEGER NOT NULL REFERENCES patients(id),
                created_at TEXT NOT NULL,
                calibration_date TEXT,
                height_cm REAL,
                weight_kg REAL,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS maneuvers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL REFERENCES sessions(id),
                created_at TEXT NOT NULL,
                accepted INTEGER NOT NULL DEFAULT 0,
                review_status TEXT NOT NULL DEFAULT 'pending',
                phase TEXT NOT NULL DEFAULT 'pre',
                print_selected INTEGER NOT NULL DEFAULT 0,
                pef REAL,
                fvc REAL,
                fev1 REAL,
                fev1_fvc REAL,
                fef2575 REAL,
                duration REAL,
                bev REAL,
                eofe_ok INTEGER,
                quality_errors_json TEXT,
                samples_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(patients)")}
        if "dni" not in columns:
            conn.execute("ALTER TABLE patients ADD COLUMN dni TEXT")
        if "ethnicity" not in columns:
            conn.execute("ALTER TABLE patients ADD COLUMN ethnicity TEXT")
        if "no_btps" not in columns:
            conn.execute("ALTER TABLE patients ADD COLUMN no_btps INTEGER NOT NULL DEFAULT 0")
        session_columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)")}
        if "height_cm" not in session_columns:
            conn.execute("ALTER TABLE sessions ADD COLUMN height_cm REAL")
        if "weight_kg" not in session_columns:
            conn.execute("ALTER TABLE sessions ADD COLUMN weight_kg REAL")
        maneuver_columns = {row["name"] for row in conn.execute("PRAGMA table_info(maneuvers)")}
        if "review_status" not in maneuver_columns:
            conn.execute("ALTER TABLE maneuvers ADD COLUMN review_status TEXT NOT NULL DEFAULT 'pending'")
            conn.execute("UPDATE maneuvers SET review_status = 'accepted' WHERE accepted = 1")
        if "phase" not in maneuver_columns:
            conn.execute("ALTER TABLE maneuvers ADD COLUMN phase TEXT NOT NULL DEFAULT 'pre'")
        if "quality_errors_json" not in maneuver_columns:
            conn.execute("ALTER TABLE maneuvers ADD COLUMN quality_errors_json TEXT")
        if "print_selected" not in maneuver_columns:
            conn.execute("ALTER TABLE maneuvers ADD COLUMN print_selected INTEGER NOT NULL DEFAULT 0")
        if "processing_json" not in maneuver_columns:
            conn.execute("ALTER TABLE maneuvers ADD COLUMN processing_json TEXT")
        for table in ('patients', 'sessions'):
            existing = {row['name'] for row in conn.execute(f'PRAGMA table_info({table})')}
            if 'transfer_uid' not in existing:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN transfer_uid TEXT')
            if table == 'sessions' and 'source_json' not in existing:
                conn.execute('ALTER TABLE sessions ADD COLUMN source_json TEXT')
            for row in conn.execute(f'SELECT id FROM {table} WHERE transfer_uid IS NULL').fetchall():
                conn.execute(f'UPDATE {table} SET transfer_uid = ? WHERE id = ?', (str(uuid.uuid4()), row['id']))
            conn.execute(f'CREATE UNIQUE INDEX IF NOT EXISTS idx_{table}_transfer_uid ON {table}(transfer_uid)')
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_patients_dni_unique ON patients(dni)")
        conn.execute('CREATE INDEX IF NOT EXISTS idx_sessions_patient_date ON sessions(patient_id, created_at)')
        conn.execute("""CREATE TABLE IF NOT EXISTS respiratory_measurements (
            id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id),
            kind TEXT NOT NULL CHECK(kind IN ('svc','mvv')), phase TEXT NOT NULL CHECK(phase IN ('pre','post')),
            created_at TEXT NOT NULL, included INTEGER NOT NULL DEFAULT 0 CHECK(included IN (0,1)),
            result_json TEXT NOT NULL, samples_json TEXT NOT NULL)""")
        conn.execute('CREATE INDEX IF NOT EXISTS idx_maneuvers_session ON maneuvers(session_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_respiratory_session ON respiratory_measurements(session_id)')
        conn.execute('''CREATE TABLE IF NOT EXISTS import_patient_links (
            source_uid TEXT PRIMARY KEY, identity_json TEXT NOT NULL,
            patient_id INTEGER NOT NULL REFERENCES patients(id), created_at TEXT NOT NULL)''')
        if repair_breeze:
            breeze_demographics.migrate(conn, DB_PATH, progress)


# Función: Inserta una ficha y le asigna un UUID estable de transferencia.
# Parámetros:
#   last_name: Apellido del paciente como texto.
#   first_name: Nombre del paciente como texto.
#   dni: DNI/identificador de paciente como texto; puede estar vacío.
#   birth_date: Fecha de nacimiento ISO YYYY-MM-DD; cadena vacía si no está disponible.
#   sex: Código de sexo utilizado por las ecuaciones: M o F; sin valor si falta.
#   ethnicity: Clave de población declarada; no se infiere un grupo ausente.
#   height_cm: Talla de pie en centímetros.
#   weight_kg: Peso en kilogramos o None cuando no se conoce.
#   no_btps: Bool; indica una medición de jeringa/sin corrección BTPS, no un paciente clínico.
# Devuelve: ID entero de la ficha nueva; restricciones SQLite (por ejemplo DNI duplicado) se
#     propagan.
def create_patient(last_name, first_name, dni="", birth_date="", sex="", ethnicity="", height_cm=None, weight_kg=None, no_btps=False):
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO patients(last_name, first_name, dni, birth_date, sex, ethnicity, height_cm, weight_kg, created_at, no_btps)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                last_name,
                first_name,
                dni,
                birth_date,
                sex,
                ethnicity,
                height_cm,
                weight_kg,
                datetime.now().isoformat(timespec="seconds"),
                int(bool(no_btps)),
            ),
        )
        conn.execute('UPDATE patients SET transfer_uid = ? WHERE id = ?', (str(uuid.uuid4()), cur.lastrowid))
        return cur.lastrowid


# Función: Consulta las fichas con la fecha de su último estudio y las ordena por apellido, nombre e
#     ID.
# Parámetros:
#   Sin parámetros.
# Devuelve: Lista de sqlite3.Row; no carga curvas ni modifica datos.
def list_patients():
    with connect() as conn:
        return conn.execute(
            """
            SELECT
                p.*,
                MAX(s.created_at) AS last_spirometry_at
            FROM patients p
            LEFT JOIN sessions s ON s.patient_id = p.id
            GROUP BY p.id
            ORDER BY p.last_name, p.first_name, p.id
            """
        ).fetchall()


# Función: Consulta una ficha por su clave interna.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
# Devuelve: sqlite3.Row o None si no existe.
def get_patient(patient_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM patients WHERE id = ?", (patient_id,)).fetchone()


# Función: Busca una ficha por coincidencia exacta de DNI.
# Parámetros:
#   dni: DNI/identificador de paciente como texto; puede estar vacío.
# Devuelve: sqlite3.Row o None.
def get_patient_by_dni(dni):
    with connect() as conn:
        return conn.execute("SELECT * FROM patients WHERE dni = ?", (dni,)).fetchone()


# Función: Actualiza identificación, etnia y modo sin BTPS de una ficha existente.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
#   last_name: Apellido del paciente como texto.
#   first_name: Nombre del paciente como texto.
#   dni: DNI/identificador de paciente como texto; puede estar vacío.
#   birth_date: Fecha de nacimiento ISO YYYY-MM-DD; cadena vacía si no está disponible.
#   sex: Código de sexo utilizado por las ecuaciones: M o F; sin valor si falta.
#   ethnicity: Clave de población declarada; no se infiere un grupo ausente.
#   no_btps: Bool; indica una medición de jeringa/sin corrección BTPS, no un paciente clínico.
# Devuelve: None; guarda cambios sin sobrescribir las curvas ni los estudios.
def update_patient(patient_id, last_name, first_name, dni, birth_date, sex, ethnicity, no_btps=False):
    with connect() as conn:
        conn.execute(
            """
            UPDATE patients
            SET last_name = ?, first_name = ?, dni = ?, birth_date = ?, sex = ?, ethnicity = ?, no_btps = ?
            WHERE id = ?
            """,
            (last_name, first_name, dni, birth_date, sex, ethnicity, int(bool(no_btps)), patient_id),
        )


# Función: Guarda talla y peso actuales de la ficha para estudios posteriores.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
#   height_cm: Talla de pie en centímetros.
#   weight_kg: Peso en kilogramos o None cuando no se conoce.
# Devuelve: None; no reescribe la antropometría histórica de cada estudio.
def update_patient_anthropometrics(patient_id, height_cm, weight_kg):
    with connect() as conn:
        conn.execute(
            "UPDATE patients SET height_cm = ?, weight_kg = ? WHERE id = ?",
            (height_cm, weight_kg, patient_id),
        )


# Función: Modifica solo la etnia declarada de una ficha.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
#   ethnicity: Clave de población declarada; no se infiere un grupo ausente.
# Devuelve: None; mantiene el resto de datos del paciente.
def update_patient_ethnicity(patient_id, ethnicity):
    with connect() as conn:
        conn.execute(
            "UPDATE patients SET ethnicity = ? WHERE id = ?",
            (ethnicity, patient_id),
        )


# Función: Recupera un ajuste de aplicación sin interpretarlo.
# Parámetros:
#   key: Clave de texto del ajuste en app_settings.
#   default: Valor de respaldo si no existe la clave de ajuste.
# Devuelve: Valor guardado o default si no hay fila para la clave.
def get_setting(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else default


# Función: Inserta o reemplaza el valor de un ajuste por su clave.
# Parámetros:
#   key: Clave de texto del ajuste en app_settings.
#   value: Valor serializable como texto del ajuste; lo guarda sin interpretarlo.
# Devuelve: None; operación persistente confirmada por connect.
def set_setting(key, value):
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO app_settings(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


# Función: Lista estudios de una ficha de más reciente a más antiguo, contando maniobras FVC y
#     respiratorias.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
# Devuelve: Lista de sqlite3.Row, incluida la columna maneuver_count.
def list_sessions_for_patient(patient_id):
    with connect() as conn:
        return conn.execute(
            """
            SELECT s.*, COUNT(m.id) + (SELECT COUNT(*) FROM respiratory_measurements r WHERE r.session_id=s.id) AS maneuver_count
            FROM sessions s
            LEFT JOIN maneuvers m ON m.session_id = s.id
            WHERE s.patient_id = ?
            GROUP BY s.id
            ORDER BY s.created_at DESC
            """,
            (patient_id,),
        ).fetchall()


# Función: Consulta el registro completo de un estudio por su ID.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
# Devuelve: sqlite3.Row o None.
def get_session(session_id):
    with connect() as conn:
        return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()


# Función: Guarda el texto libre del informe asociado al estudio.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
#   notes: Texto libre del informe del estudio, conservando saltos de línea.
# Devuelve: None; conserva mediciones y referencias.
def update_session_notes(session_id, notes):
    with connect() as conn:
        conn.execute(
            "UPDATE sessions SET notes = ? WHERE id = ?",
            (notes, session_id),
        )


# Función: Recupera todas las maniobras FVC, incluidas y excluidas, en orden de adquisición.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
# Devuelve: Lista de sqlite3.Row con resultados, muestras y JSON de procesamiento.
def list_maneuvers_for_session(session_id):
    with connect() as conn:
        return conn.execute(
            """
            SELECT *
            FROM maneuvers
            WHERE session_id = ?
            ORDER BY created_at ASC, id ASC
            """,
            (session_id,),
        ).fetchall()


# Función: Crea un estudio con su antropometría y congela la selección de ecuaciones y etnia,
#     asignando UUID de transferencia.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
#   calibration_date: Fecha/hora ISO de la calibración asociada o None.
#   height_cm: Talla de pie en centímetros.
#   weight_kg: Peso en kilogramos o None cuando no se conoce.
#   notes: Texto libre del informe del estudio, conservando saltos de línea.
# Devuelve: ID entero del estudio nuevo.
def create_session(patient_id, calibration_date=None, height_cm=None, weight_kg=None, notes=""):
    from app.reference_policy import configured_selection, snapshot, SETTING
    patient = get_patient(patient_id)
    policy = snapshot(configured_selection(get_setting(SETTING)), patient["ethnicity"])
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO sessions(patient_id, created_at, calibration_date, height_cm, weight_kg, notes, source_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                patient_id,
                datetime.now().isoformat(timespec="seconds"),
                calibration_date,
                height_cm,
                weight_kg,
                notes,
                json.dumps({"origin": "native", "reference_policy": policy}),
            ),
        )
        conn.execute('UPDATE sessions SET transfer_uid = ? WHERE id = ?', (str(uuid.uuid4()), cur.lastrowid))
        return cur.lastrowid


# Función: Consulta el avance PRE→POST persistido o detecta cualquier medición POST ya almacenada.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
# Devuelve: Bool; False si el estudio no existe o sigue en PRE.
def post_phase_started(session_id):
    with connect() as conn:
        session = conn.execute('SELECT source_json FROM sessions WHERE id=?', (session_id,)).fetchone()
        if session is None:
            return False
        workflow = json.loads(session['source_json'] or '{}').get('workflow', {})
        if isinstance(workflow, dict) and workflow.get('post_started') is True:
            return True
        return conn.execute("""SELECT 1 FROM maneuvers WHERE session_id=? AND phase='post'
            UNION ALL SELECT 1 FROM respiratory_measurements WHERE session_id=? AND phase='post' LIMIT 1""",
            (session_id, session_id)).fetchone() is not None


# Función: Persiste el inicio de POST sin modificar las referencias de origen; repetirlo no duplica
#     el cambio.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
# Devuelve: None; ValueError si el estudio no existe.
def begin_post_phase(session_id):
    """Persist the one-way acquisition stage without changing original references."""
    with connect() as conn:
        session = conn.execute('SELECT source_json FROM sessions WHERE id=?', (session_id,)).fetchone()
        if session is None:
            raise ValueError('Estudio no encontrado')
        source = json.loads(session['source_json'] or '{}')
        workflow = source.get('workflow', {})
        workflow = dict(workflow) if isinstance(workflow, dict) else {}
        if workflow.get('post_started') is True:
            return
        workflow['post_started'] = True
        source['workflow'] = workflow
        conn.execute('UPDATE sessions SET source_json=? WHERE id=?',
                     (json.dumps(source, ensure_ascii=False), session_id))


# Función: Inserta resultados FVC, calidad y muestras en JSON, junto con fase y estado de inclusión.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
#   params: Dict de resultados y procedencia FVC; contiene volúmenes L, flujos L/s y calidad.
#   samples: Secuencia de muestras de adquisición que se serializa o procesa sin cambiar el
#     original.
#   review_status: Estado de revisión: pending, accepted, excluded o rejected.
#   phase: Fase del estudio: pre o post.
# Devuelve: ID entero de la maniobra creada.
def save_maneuver(session_id, params, samples, review_status="accepted", phase="pre"):
    accepted = review_status == "accepted"
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO maneuvers(
                session_id, created_at, accepted, review_status, phase, pef, fvc, fev1, fev1_fvc,
                fef2575, duration, bev, eofe_ok, quality_errors_json, samples_json, processing_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                datetime.now().isoformat(timespec="seconds"),
                int(accepted),
                review_status,
                phase,
                params.get("pef"),
                params.get("fvc"),
                params.get("fev1"),
                params.get("fev1_fvc"),
                params.get("fef2575"),
                params.get("duracion"),
                params.get("bev"),
                int(params.get("meseta_eofe", False)),
                json.dumps(params.get("calidad_errores", [])),
                json.dumps(samples),
                json.dumps(params),
            ),
        )
        return cur.lastrowid


# Función: Valida y guarda el estado de revisión, sincronizando el indicador accepted.
# Parámetros:
#   maneuver_id: Identificador entero de la maniobra FVC almacenada.
#   review_status: Estado de revisión: pending, accepted, excluded o rejected.
# Devuelve: None; ValueError para un estado desconocido.
def update_maneuver_status(maneuver_id, review_status):
    if review_status not in {"pending", "accepted", "excluded", "rejected"}:
        raise ValueError(f"Estado de maniobra invalido: {review_status}")
    with connect() as conn:
        conn.execute(
            """
            UPDATE maneuvers
            SET accepted = ?, review_status = ?
            WHERE id = ?
            """,
            (int(review_status == "accepted"), review_status, maneuver_id),
        )


# Función: Desmarca la curva de impresión de una fase y selecciona la maniobra indicada, si la hay.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
#   phase: Fase del estudio: pre o post.
#   maneuver_id: ID de la curva elegida o None para dejar la fase sin selección.
# Devuelve: None; modifica únicamente la selección de impresión.
def set_print_selected(session_id, phase, maneuver_id):
    with connect() as conn:
        conn.execute(
            "UPDATE maneuvers SET print_selected = 0 WHERE session_id = ? AND phase = ?",
            (session_id, phase),
        )
        if maneuver_id is not None:
            conn.execute("UPDATE maneuvers SET print_selected = 1 WHERE id = ?", (maneuver_id,))


# Función: Elimina definitivamente una maniobra FVC por ID.
# Parámetros:
#   maneuver_id: Identificador entero de la maniobra FVC almacenada.
# Devuelve: None; esta función no muestra confirmación de interfaz.
def delete_maneuver(maneuver_id):
    with connect() as conn:
        conn.execute("DELETE FROM maneuvers WHERE id = ?", (maneuver_id,))


# Función: Elimina todas las FVC del estudio cuyo estado no sea accepted.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
# Devuelve: Número entero de filas borradas.
def delete_excluded_maneuvers(session_id):
    with connect() as conn:
        cur = conn.execute(
            """
            DELETE FROM maneuvers
            WHERE session_id = ? AND review_status != 'accepted'
            """,
            (session_id,),
        )
        return cur.rowcount


# Función: Recupera maniobras recientes junto con el nombre del paciente, sin filtrar por inclusión.
# Parámetros:
#   limit: Máximo de filas solicitado a SQLite; por defecto 50.
# Devuelve: Lista de filas en orden temporal descendente.
def list_recent_maneuvers(limit=50):
    with connect() as conn:
        return conn.execute(
            """
            SELECT m.*, p.last_name, p.first_name
            FROM maneuvers m
            JOIN sessions s ON s.id = m.session_id
            JOIN patients p ON p.id = s.patient_id
            ORDER BY m.created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()


# Función: Consulta SVC/MVV del estudio y deserializa su result_json, conservando también las
#     columnas originales.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
#   kind: Tipo respiratorio: svc o mvv; None solo donde se permite consultar ambos.
# Devuelve: Lista de dicts con result como dict de resultados.
def list_respiratory_measurements(session_id, kind=None):
    with connect() as conn:
        rows=conn.execute('SELECT * FROM respiratory_measurements WHERE session_id=? ORDER BY id', (session_id,)).fetchall()
    return [{**dict(row),'result':json.loads(row['result_json'])} for row in rows if kind is None or row['kind']==kind]


# Función: Valida tipo/fase, guarda resultados y muestras sin NaN e incluye por defecto una medición
#     con valor principal positivo.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
#   kind: Tipo respiratorio: svc o mvv; None solo donde se permite consultar ambos.
#   phase: Fase del estudio: pre o post.
#   result: Dict completo SVC/MVV, con measurement_type concordante con kind.
#   samples: Secuencia de muestras de adquisición que se serializa o procesa sin cambiar el
#     original.
# Devuelve: ID entero nuevo; ValueError para tipo/fase inconsistentes o JSON inválido.
def save_respiratory_measurement(session_id, kind, phase, result, samples):
    if kind not in ('svc','mvv') or phase not in ('pre','post') or result.get('measurement_type')!=kind:
        raise ValueError('Tipo de medición inválido')
    value=result.get(kind)
    included=type(value) in (int,float) and value>0
    with connect() as conn:
        return conn.execute('INSERT INTO respiratory_measurements(session_id,kind,phase,created_at,included,result_json,samples_json) VALUES (?,?,?,?,?,?,?)',
            (session_id,kind,phase,datetime.now().isoformat(timespec='seconds'),int(included),json.dumps(result,allow_nan=False),json.dumps(samples,allow_nan=False))).lastrowid


# Función: Cambia el indicador de inclusión de una medición respiratoria.
# Parámetros:
#   measurement_id: Identificador entero de la medición SVC/MVV almacenada.
#   included: Bool; indica si la medición participa del resumen y del informe.
# Devuelve: None; convierte el indicador recibido a 0/1.
def include_respiratory_measurement(measurement_id, included):
    with connect() as conn:
        conn.execute('UPDATE respiratory_measurements SET included=? WHERE id=?',(int(bool(included)),measurement_id))


# Función: Elimina definitivamente una medición SVC/MVV por ID.
# Parámetros:
#   measurement_id: Identificador entero de la medición SVC/MVV almacenada.
# Devuelve: None; la confirmación corresponde a la interfaz llamadora.
def delete_respiratory_measurement(measurement_id):
    with connect() as conn:
        conn.execute('DELETE FROM respiratory_measurements WHERE id=?',(measurement_id,))


# Función: Borra solo las SVC o MVV excluidas del estudio, conservando las incluidas.
# Parámetros:
#   session_id: Identificador entero del estudio en SQLite.
#   kind: Tipo respiratorio: svc o mvv; None solo donde se permite consultar ambos.
# Devuelve: Cantidad de filas eliminadas; ValueError si kind no es svc/mvv.
def delete_excluded_respiratory_measurements(session_id, kind):
    if kind not in ('svc','mvv'):
        raise ValueError('Tipo de medición inválido')
    with connect() as conn:
        return conn.execute('DELETE FROM respiratory_measurements WHERE session_id=? AND kind=? AND included=0',
                            (session_id,kind)).rowcount


# Función: Aplica decisiones de calidad CPFS con protección frente a cambios concurrentes, sin
#     reescribir valores ni curvas.
# Parámetros:
#   maneuver_id: Identificador entero de la maniobra FVC almacenada.
#   expected_params: Copia de los resultados al abrir la revisión; detecta escrituras sobre una
#     versión obsoleta.
#   decisions: Dict de decisiones del operador, validado por el módulo de calidad correspondiente.
# Devuelve: None; ValueError si falta la maniobra o cambió la evaluación esperada.
def review_maneuver_quality(maneuver_id, expected_params, decisions):
    """Persist only operator quality decisions; do not rewrite measured values/curves."""
    from app.fvc_quality import apply_decisions, validate_quality
    validate_quality(expected_params)
    with connect() as conn:
        row = conn.execute('SELECT processing_json FROM maneuvers WHERE id=?', (maneuver_id,)).fetchone()
        if row is None:
            raise ValueError('Maniobra no encontrada')
        stored = json.loads(row['processing_json'] or '{}')
        from app.fvc_quality import annotate
        current = stored if stored.get('quality_version') == 1 else annotate(stored)
        if current != json.loads(json.dumps(expected_params)):
            raise ValueError('La evaluación cambió. Volvé a abrir la revisión de calidad.')
        updated = apply_decisions(current, decisions, datetime.now().isoformat(timespec='seconds'))
        conn.execute('UPDATE maneuvers SET processing_json=?, quality_errors_json=? WHERE id=?',
                     (json.dumps(updated), json.dumps(updated['calidad_errores']), maneuver_id))


# Función: Guarda la adjudicación MIR ligada a los resultados originales, rechazando una copia de
#     revisión obsoleta.
# Parámetros:
#   maneuver_id: Identificador entero de la maniobra FVC almacenada.
#   expected_params: Copia de los resultados al abrir la revisión; detecta escrituras sobre una
#     versión obsoleta.
#   decisions: Dict de decisiones del operador, validado por el módulo de calidad correspondiente.
# Devuelve: None; ValueError si el registro cambió o la decisión no es válida.
def review_mir_maneuver_quality(maneuver_id, expected_params, decisions):
    """Save MIR adjudication with original-data binding and stale-write protection."""
    from app.devices.mir_review import apply_review
    with connect() as conn:
        row = conn.execute('SELECT processing_json FROM maneuvers WHERE id=?', (maneuver_id,)).fetchone()
        if row is None:
            raise ValueError('Maniobra no encontrada')
        stored = json.loads(row['processing_json'] or '{}')
        if stored != json.loads(json.dumps(expected_params)):
            raise ValueError('La evaluación cambió. Volvé a abrir la revisión de calidad.')
        updated = apply_review(stored, decisions, datetime.now().isoformat(timespec='microseconds'))
        conn.execute('UPDATE maneuvers SET processing_json=? WHERE id=?', (json.dumps(updated), maneuver_id))


# Función: Recalcula IC/ERV desde el nivel de referencia elegido y guarda solo el JSON resultante,
#     comprobando su versión.
# Parámetros:
#   measurement_id: Identificador entero de la medición SVC/MVV almacenada.
#   expected_result: Copia de la medición SVC al abrir el ajuste; se compara antes de escribir.
#   reference: Ajuste propuesto del nivel respiratorio para recalcular IC/ERV, validado por
#     svc_reference.
# Devuelve: None; ValueError si no hay SVC, el ajuste es inválido o la copia quedó obsoleta.
def adjust_svc_reference(measurement_id, expected_result, reference):
    from app.svc_reference import adjust
    with connect() as conn:
        row=conn.execute('SELECT kind,result_json FROM respiratory_measurements WHERE id=?',(measurement_id,)).fetchone()
        if row is None or row['kind']!='svc':raise ValueError('Medición SVC no encontrada')
        stored=json.loads(row['result_json'])
        if stored!=json.loads(json.dumps(expected_result)):
            raise ValueError('La medición cambió. Volvé a abrir el ajuste IC/ERV.')
        updated=adjust(stored,reference,datetime.now().isoformat(timespec='microseconds'))
        conn.execute('UPDATE respiratory_measurements SET result_json=? WHERE id=?',(json.dumps(updated,allow_nan=False),measurement_id))
