"""Diagnóstico de solo lectura y preparación explícita del CPFS/D en Windows."""
import base64
import json
import os
import re
from pathlib import Path
import sys

HARDWARE_ID = r'USB\VID_0EE5&PID_0103'
DRIVER_WARNING = (
    'Se cambiará el controlador USB del CPFS/D a WinUSB para usarlo con NeumoFlow. '
    'Breeze podría dejar de reconocer el equipo con este controlador. '
    'Para volver a usarlo con Breeze puede ser necesario restaurar su controlador '
    'desde el Administrador de dispositivos o su instalador. '
    'No se elimina Breeze, su paquete de controlador ni sus estudios.\n\n'
    'Cerrá Breeze y cualquier otra aplicación que use el espirómetro. '
    'Windows pedirá permiso de administrador. ¿Querés continuar?'
)

DIAGNOSTIC_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$pattern = '^USB\\VID_0EE5&PID_0103(?:\\|&)'
$devices = @(Get-CimInstance Win32_PnPEntity | Where-Object {
    $_.DeviceID -match $pattern -and $_.Present -eq $true
})
$drivers = @(Get-CimInstance Win32_PnPSignedDriver | Where-Object {
    $_.DeviceID -match $pattern
})
$rows = @($devices | ForEach-Object {
    $device = $_
    $driver = $drivers | Where-Object { $_.DeviceID -eq $device.DeviceID } | Select-Object -First 1
    [PSCustomObject]@{
        name = $device.Name; device_id = $device.DeviceID
        service = $device.Service; error_code = $device.ConfigManagerErrorCode
        inf = $driver.InfName; provider = $driver.DriverProviderName
        driver_version = $driver.DriverVersion
    }
})
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""


# Función: Identifica fallos de apertura USB que justifican consultar el controlador de Windows.
# Parámetros: trace: traceback del worker, sin modificarlo ni ejecutar su contenido.
# Devuelve: bool. Los errores de dispositivo ocupado conservan el aviso de uso exclusivo.
def needs_diagnosis(trace):
    if 'resource busy' in trace.lower() or ('USBError' in trace and '[Errno 16]' in trace):
        return False
    return ('usb' in trace.lower() and any(value in trace for value in (
        'NotImplementedError', 'USBError', 'NoBackendError', 'Dispositivo no encontrado')))


# Función: Construye una ejecución PowerShell con argumentos separados y sin interpolación de shell.
# Parámetros: script: instrucciones PowerShell propias de la aplicación.
# Devuelve: lista de argumentos; usa UTF-16LE requerido por EncodedCommand y ruta del sistema.
def powershell_command(script):
    executable = str(Path(os.environ.get('SystemRoot', r'C:\Windows')) /
                     'System32/WindowsPowerShell/v1.0/powershell.exe')
    encoded = base64.b64encode(script.encode('utf-16-le')).decode('ascii')
    return [executable, '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded]


# Función: Valida y clasifica la respuesta JSON de CIM sin abrir interfaces ni instalar controladores.
# Parámetros: output: texto UTF-8 producido por el diagnóstico PowerShell.
# Devuelve: dict con status y devices; ValueError si la consulta devolvió datos inesperados.
def parse_diagnosis(output):
    rows = json.loads(output.lstrip('\ufeff'))
    if not isinstance(rows, list):
        raise ValueError('La consulta USB no devolvió una lista de dispositivos.')
    for row in rows:
        if (not isinstance(row, dict) or
                not re.match(r'^USB\\VID_0EE5&PID_0103(?:\\|&)', str(row.get('device_id', '')), re.I) or
                type(row.get('error_code')) is not int or
                row.get('service') is not None and not isinstance(row['service'], str)):
            raise ValueError('La consulta USB devolvió un dispositivo o estado inesperado.')
    if not rows:
        status = 'missing'
    elif len(rows) > 1:
        status = 'multiple'
    elif (rows[0].get('service') or '').lower() != 'winusb':
        status = 'incompatible'
    elif rows[0]['error_code'] != 0:
        status = 'device_error'
    else:
        status = 'compatible'
    return {'status': status, 'devices': rows}


# Función: Explica el diagnóstico real sin atribuir a Breeze cualquier fallo de USB.
# Parámetros: result: dict clasificado por parse_diagnosis, o status unknown y error de consulta.
# Devuelve: texto legible con servicio, INF y versión; no incluye datos de pacientes.
def diagnosis_text(result):
    messages = {
        'missing': 'Windows no detecta el CPFS/D conectado. Revisá el cable y la asignación USB si usás una máquina virtual.',
        'multiple': 'Hay más de un CPFS/D conectado. Dejá uno solo antes de configurar el controlador.',
        'incompatible': 'CPFS/D detectado con un controlador distinto de WinUSB. Puede ser el utilizado por Breeze. NeumoFlow necesita configurar la conexión USB para poder medir y calibrar.',
        'device_error': 'El CPFS/D usa WinUSB, pero Windows informa un problema del dispositivo. Reconectá el equipo; puede requerir reiniciar Windows. No se confirma un conflicto con Breeze.',
        'compatible': 'Windows informa WinUSB activo y sin errores. No se detectó un controlador incompatible. Cerrá Breeze y otras instancias de NeumoFlow. Si continúa, el diagnóstico permite investigar la biblioteca USB o la conexión.',
        'unknown': 'No se pudo consultar el controlador de Windows. No se confirma que el problema sea Breeze y no se cambiará el controlador.',
    }
    lines = [messages[result['status']]]
    if result.get('error'):
        lines.append('Detalle de consulta: ' + result['error'])
    for row in result.get('devices', []):
        lines.append('\n'.join(f'{label}: {row.get(key) if row.get(key) is not None else "—"}'
                               for key, label in (('name', 'Equipo'), ('service', 'Servicio'),
                               ('error_code', 'Código de Windows'), ('inf', 'Controlador INF'),
                               ('provider', 'Proveedor'), ('driver_version', 'Versión'),
                               ('device_id', 'Identificador USB'))))
    return '\n\n'.join(lines)


# Función: Localiza exclusivamente el helper y paquete distribuidos con NeumoFlow.
# Parámetros: ninguno; usa la ubicación del ejecutable instalado o del árbol de fuentes.
# Devuelve: tupla (script, paquete) o None si falta la instalación completa.
def repair_files():
    if getattr(sys, 'frozen', False):
        folder = Path(sys.executable).resolve().parent / 'usb-setup'
        package = folder / 'package'
    else:
        folder = Path(__file__).resolve().parent.parent / 'packaging'
        package = folder / 'windows-usb/package'
    script = folder / 'setup-usb-windows.ps1'
    return (script, package) if script.is_file() and (package / 'manifest.json').is_file() else None


# Función: Prepara el lanzamiento elevado del helper validado; no lo ejecuta por sí misma.
# Parámetros: ninguno; las rutas provienen de repair_files, nunca de texto recibido del dispositivo.
# Devuelve: argumentos PowerShell para iniciar el helper con UAC y esperar su código de salida.
def repair_command():
    files = repair_files()
    if files is None:
        raise FileNotFoundError('Falta el paquete USB. Instalá NeumoFlow con el instalador completo.')
    script, package = files
    # Start-Process receives a single, quoted Windows command line. Apostrophes
    # are doubled for the surrounding PowerShell literal; paths cannot contain ".
    arguments = f'-NoProfile -ExecutionPolicy Bypass -File "{script}" -Package "{package}" -ConfigureConnected'
    quoted = arguments.replace("'", "''")
    executable = powershell_command('')[0].replace("'", "''")
    return powershell_command(
        "$ErrorActionPreference='Stop'; try { "
        f"$p=Start-Process -FilePath '{executable}' -ArgumentList '{quoted}' "
        "-Verb RunAs -WindowStyle Hidden -Wait -PassThru; exit $p.ExitCode } catch { "
        "if ($_.Exception.NativeErrorCode -eq 1223 -or "
        "$_.Exception.InnerException.NativeErrorCode -eq 1223) { exit 1223 }; exit 1 }")
