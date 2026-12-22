"""Current display wording for device records, including older captures."""
import re

SYRINGE_NOTICE = 'MIR · Prueba con jeringa. Las curvas y correcciones están pendientes de validación. No es un estudio clínico.'


def display_notice(text):
    """Adapt historical device messages only when displaying or printing."""
    if not isinstance(text, str):
        return ''
    text = text.replace('MIR: prueba de jeringa experimental; curvas y correcciones pendientes de validación. No es un estudio clínico.', SYRINGE_NOTICE)
    return re.sub(r'\bexperimental(?:es)?\b', 'en validación', text, flags=re.IGNORECASE)


# Función: Limpia de la presentación los prefijos históricos de validación sin borrar avisos de
#     captura incompleta o resultados parciales.
# Parámetros:
#   text: Mensaje guardado con la medición, posiblemente de una versión anterior.
# Devuelve: Texto limpio o cadena vacía si el dato no es texto.
def measurement_notice(text):
    text = display_notice(text)
    for prefix in (
        'MIR · FVC con paciente en versión de validación. No constituye liberación clínica. Calidad y tramo inspiratorio pendientes de validación completa.',
        SYRINGE_NOTICE,
        'MIR · MVV en validación; no constituye liberación clínica.',
        *(f'MIR · SVC {direction} en validación; no constituye liberación clínica.'
          for direction in ('espiratoria','inspiratoria','EVC/IVC')),
    ):
        text=text.replace(prefix,'')
    return text.replace('MIR: resultado parcial en validación;','MIR: resultado parcial;').strip(' ·;')


# Función: Normaliza y elimina duplicados de avisos MIR; para otros equipos conserva sus avisos.
# Parámetros:
#   params: Dict de medición con warnings y metadatos device opcionales.
# Devuelve: Lista de mensajes para mostrar, sin modificar los resultados almacenados.
def measurement_warnings(params):
    warnings=params.get('warnings',[])
    if (params.get('device') or {}).get('driver_id')!='mir-minispir-ii':
        return [display_notice(warning) for warning in warnings]
    return list(dict.fromkeys(clean for warning in warnings if (clean:=measurement_notice(warning))))
