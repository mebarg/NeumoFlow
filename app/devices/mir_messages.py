"""Current display wording for MiniSpir records, including older captures."""


# Función: Limpia de la presentación los prefijos históricos de validación sin borrar avisos de
#     captura incompleta o resultados parciales.
# Parámetros:
#   text: Mensaje guardado con la medición, posiblemente de una versión anterior.
# Devuelve: Texto limpio o cadena vacía si el dato no es texto.
def measurement_notice(text):
    if not isinstance(text,str):return ''
    for prefix in (
        'MIR · FVC con paciente en versión de validación. No constituye liberación clínica. Calidad y tramo inspiratorio pendientes de validación completa.',
        'MIR: prueba de jeringa experimental; curvas y correcciones pendientes de validación. No es un estudio clínico.',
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
    if (params.get('device') or {}).get('driver_id')!='mir-minispir-ii':return warnings
    return list(dict.fromkeys(clean for warning in warnings if (clean:=measurement_notice(warning))))
