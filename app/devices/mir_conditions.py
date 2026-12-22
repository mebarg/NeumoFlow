"""Read-only audit of MiniSpir II conditions; never writes calibration or starts FVC.

A2/Winspiro storage agreement establishes host pass-through, not an isolated
firmware response to a changed coefficient. IN87 remains separately identified.
"""
from copy import deepcopy
from .mir_protocol import MirProtocolError, parse_record

POLICY = {
    'version': 'mir-device-results-pass-through-v1',
    'metrics_source': 'device-a2',
    'host_btps_applied': False,
    'host_calibration_applied': False,
    'calibration_source': 'device-stored-coefficients',
    'btps_source': 'device',
    'manufacturer_expiratory_btps_factor': 1.026,
    'manufacturer_inspiratory_btps': 'device-temperature-dependent',
    'reference': 'MIR MiniSpir User Manual rev1.9 pp5-6',
    'in87_semantics': 'reported-factor-not-assigned-to-a-direction',
    'syringe_setting_disables_device_btps': False,
}


# Función: Proporciona una copia independiente de la política de resultados nativos y correcciones
#     internas MIR.
# Parámetros:
#   Sin parámetros.
# Devuelve: Dict que el llamador puede adjuntar sin modificar POLICY.
def result_policy(profile='minispir-ii-1.9-observed'):
    policy = deepcopy(POLICY)
    if profile == 'spirobank-ii-3.2-observed':
        policy.pop('manufacturer_expiratory_btps_factor')
        policy.pop('manufacturer_inspiratory_btps')
        policy['reference'] = 'Spirobank II New 3.2: lectura USB observada; corrección interna pendiente de validación'
    return policy


# Función: Audita coeficientes e IN87 de una sesión preparada en reposo, verificando identidad antes
#     y después, sin iniciar medición ni escribir calibración.
# Parámetros:
#   driver: Instancia MiniSpirDriver abierta/preparada que aporta transporte, reloj e identidad.
# Devuelve: Dict con identidad, coeficientes, factor informado y política; registra la lectura o
#     lanza error.
def read_conditions(driver):
    """Use the identity/81/87 read sequence already observed in verification."""
    if not driver.prepared or driver.active or (driver.verification is not None and driver.verification.active):
        raise RuntimeError('La lectura MIR requiere una sesión preparada e inactiva')
    from .mir_calibration import MirSyringeVerification
    serial = driver.identity['serial']
    # Reuse only the bounded reader. Do not call start()/write_checked().
    probe = MirSyringeVerification(driver, {})
    coefficients = probe.read_coefficients()
    driver.prepare(lambda _: None)
    if driver.identity['serial'] != serial:
        raise MirProtocolError('Cambió la identidad MIR durante la lectura de condiciones')
    raw = driver.transport.query(0x87, timeout_ms=500)
    tag, word = parse_record(raw)
    if tag != 0x87 or not 500 <= word <= 2000:
        raise MirProtocolError('Factor informado por IN87 fuera del perfil observado')
    driver.prepare(lambda _: None)
    if driver.identity['serial'] != serial:
        raise MirProtocolError('Cambió la identidad MIR durante la lectura de condiciones')
    result = {
        'identity': deepcopy(driver.identity),
        'expiration_raw': coefficients[0xfe],
        'inspiration_raw': coefficients[0xfd],
        'expiration_pct': coefficients[0xfe]/100,
        'inspiration_pct': coefficients[0xfd]/100,
        'coefficients_wire_hex': probe.wire(coefficients).hex(),
        'reported_in87_raw_hex': raw.hex(),
        'reported_in87_factor': word/1000,
        'coefficients_written': False,
        'capture_started': False,
        'policy': result_policy(driver.identity['profile']),
    }
    driver._record('measurement_conditions_readonly', **result)
    return result
