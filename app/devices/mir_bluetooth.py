"""Linux RFCOMM and Windows SPP acquisition for a previously paired Spirobank II New."""
import argparse
import re
import socket
import time

from .base import DeviceDisconnectedError
from .mir_protocol import MirProtocolError, SPIROBANK_PROFILE, parse_identity


def identify(address, channel=1):
    """Read just the 32-byte identity. No tests, settings or USB fallback."""
    if not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', address):
        raise ValueError('Dirección Bluetooth inválida')
    if not 1 <= channel <= 30:
        raise ValueError('Canal RFCOMM inválido')
    if not hasattr(socket, 'BTPROTO_RFCOMM'):
        raise OSError('Esta plataforma no dispone de RFCOMM en Python')
    with socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM) as port:
        port.settimeout(9)
        port.connect((address, channel))
        # On firmware 3.2 a request immediately after connect went unanswered.
        time.sleep(1.25)
        port.settimeout(5)
        port.sendall(b'\xff')
        data = bytearray()
        deadline = time.monotonic() + 5
        while len(data) < 32:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Tiempo agotado al leer la identificación MIR')
            port.settimeout(remaining)
            chunk = port.recv(32 - len(data))
            if not chunk:
                raise MirProtocolError(f'Conexión interrumpida tras {len(data)} de 32 bytes')
            data.extend(chunk)
    return parse_identity(data, SPIROBANK_PROFILE)



# Función: Devuelve la dirección del único MIR DEVICE emparejado en BlueZ o informa la ambigüedad.
def paired_address():
    import subprocess
    try:
        output = subprocess.run(['bluetoothctl', 'devices', 'Paired'], capture_output=True,
                                text=True, timeout=4, check=True).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise MirProtocolError('No se pudieron consultar los equipos emparejados en BlueZ') from exc
    matches = re.findall(r'^Device ((?:[\da-f]{2}:){5}[\da-f]{2}) MIR DEVICE[ \t]*$', output, re.I | re.M)
    if len(matches) != 1:
        raise MirProtocolError('Bluetooth requiere un único MIR DEVICE emparejado en Linux')
    return matches[0]


class SpirobankRFCOMM:
    """SPP channel 1. The device pushes records and combines A2/A3."""
    streaming = True

    # Función: Separa el búfer de lectura y la curva pendiente de cada conexión RFCOMM.
    def __init__(self):
        self.port = None
        self.pending = bytearray()
        self.curve = None
        self.mode = None

    # Función: Abre el canal serie Bluetooth del dispositivo emparejado y gestiona errores de conexión.
    def open(self):
        try:
            address = paired_address()
        except MirProtocolError as exc:
            raise DeviceDisconnectedError(str(exc)) from exc
        if not hasattr(socket, 'BTPROTO_RFCOMM'):
            raise DeviceDisconnectedError('Bluetooth no disponible. Esta instalación no admite RFCOMM.')
        self.pending.clear()
        self.curve = self.mode = None
        try:
            self.port = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            self.port.settimeout(9)
            self.port.connect((address, 1))
            time.sleep(1.25)
        except OSError as exc:
            self.close()
            raise DeviceDisconnectedError(
                'Spirobank sin conexión Bluetooth. Para medir, encendé el equipo y volvé a abrir la pestaña.'
            ) from exc

    # Función: Libera el puerto si se llegó a abrir durante el inicio de la sesión.
    def close(self):
        if self.port is not None:
            self.port.close()
            self.port = None

    # Función: Envía un código al Spirobank con un tiempo máximo de escritura.
    def _send(self, code):
        self.port.settimeout(3)
        self.port.sendall(bytes([code]))

    # Función: Lee hasta el tamaño pedido respetando el tiempo restante de la operación.
    def _receive(self, size, remaining):
        self.port.settimeout(remaining)
        return self.port.recv(size)

    # Función: Reúne un registro completo con un único plazo y conserva fragmentos si vence el tiempo.
    def read_exact(self, size, timeout=5):
        deadline = time.monotonic() + timeout
        while len(self.pending) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Tiempo agotado al leer el Spirobank por Bluetooth')
            chunk = self._receive(size - len(self.pending), remaining)
            if not chunk:
                raise DeviceDisconnectedError('Se interrumpió la conexión Bluetooth con el Spirobank')
            self.pending.extend(chunk)
        data = bytes(self.pending[:size])
        del self.pending[:size]
        return data

    # Función: Acepta solo órdenes compatibles con Bluetooth y respeta la pausa previa a la verificación.
    def command(self, code):
        if code not in (0, 0x81, 0x1b, 0x86, 0x1c):
            raise MirProtocolError('Comando no admitido por Bluetooth')
        self._send(0xff if code == 0 else code)
        if code == 0x86:
            # Reproduce the gap observed before 08 in the syringe trial.
            time.sleep(.65)

    # Función: Lee eventos, consulta las condiciones o inicia una maniobra tras validar su cabecera.
    def query(self, code, timeout_ms):
        if code == 1:
            try:
                return self.read_exact(3, timeout_ms / 1000)
            except TimeoutError:
                return b'\xff\0\0'  # idle, retain partial records
        if code == 0x87:
            self._send(code)
            return b'\x87' + self.read_exact(2)
        if code not in (2, 4, 8):
            raise MirProtocolError('Consulta no admitida por Bluetooth')
        self.mode, self.curve = code, None
        self._send(code)
        prefix = self.read_exact(3)
        if prefix[0] != 0x50:
            raise MirProtocolError('Falta la cabecera inicial del Spirobank Bluetooth')
        self.record('bluetooth_start', prefix_hex=prefix.hex())
        return self.read_exact(3)

    # Función: Valida longitud y suma de control de A2 y reserva la curva para la siguiente lectura A3.
    def download(self, code):
        if code == 0xa3 and self.curve is not None:
            curve, self.curve = self.curve, None
            return curve
        if code != 0xa2 or self.mode is None:
            raise MirProtocolError('Descarga Bluetooth fuera de secuencia')
        mode, self.mode = self.mode, None
        self._send(code)
        header = self.read_exact(3)
        size = int.from_bytes(header, 'big')
        if not 151 <= size <= 131223 or (mode != 8 and size != 151):
            raise MirProtocolError('Longitud Bluetooth MIR inválida')
        data = self.read_exact(size - 3)
        if (sum(header) + sum(data[:-2])) & 0xffff != int.from_bytes(data[-2:], 'big'):
            raise MirProtocolError('Suma de control Bluetooth MIR inválida')
        self.record('bluetooth_download', header_hex=header.hex(), checksum_hex=data[-2:].hex())
        if mode == 8:
            self.curve = data[146:-2]
        return data[:146]



def windows_spp_ports():
    """Enumerate Bluetooth serial ports without opening any of them."""
    from serial.tools.list_ports import comports
    ports = {}
    for port in comports():
        hwid = (port.hwid or '').upper()
        if (re.fullmatch(r'COM[1-9]\d*', port.device, re.I)
                and hwid.startswith('BTHENUM\\{00001101-0000-1000-8000-00805F9B34FB}')
                and '&000000000000_' not in hwid):
            ports[port.device.upper()] = hwid
    return ports


class WindowsSPP(SpirobankRFCOMM):
    """Windows maps the paired outgoing RFCOMM service to a COM port."""
    # Función: Conserva la selección de puerto y hardware para comprobarla al conectar en Windows.
    def __init__(self, selection):
        super().__init__()
        self.selection = selection

    # Función: Verifica que el puerto COM siga asociado al dispositivo elegido antes de abrirlo.
    def open(self):
        import serial
        name, _, hwid = self.selection.partition('|')
        try:
            available = hwid and windows_spp_ports().get(name) == hwid
        except OSError as exc:
            raise DeviceDisconnectedError('No se pudieron consultar los puertos Bluetooth de Windows.') from exc
        if not available:
            raise DeviceDisconnectedError('Seleccioná el puerto COM saliente de MIR DEVICE en Configuración.')
        self.pending.clear()
        self.curve = self.mode = None
        try:
            self.port = serial.Serial(name, baudrate=115200, timeout=1, write_timeout=3)
        except serial.SerialException as exc:
            raise DeviceDisconnectedError(
                f'No se pudo abrir {name}. Revisá el emparejamiento de MIR DEVICE y cerrá otras aplicaciones que usen el puerto.'
            ) from exc
        time.sleep(1.25)

    # Función: Exige que el puerto serie acepte el byte completo de la orden.
    def _send(self, code):
        if self.port.write(bytes([code])) != 1:
            raise DeviceDisconnectedError('Escritura incompleta en el puerto Bluetooth del Spirobank')

    # Función: Ajusta el plazo de lectura del puerto COM al tiempo restante del registro.
    def _receive(self, size, remaining):
        # pySerial returns b'' on timeout, unlike a disconnected RFCOMM socket.
        timeout = max(0.001, round(remaining, 3))
        if self.port.timeout != timeout:
            self.port.timeout = timeout
        data = self.port.read(size)
        if not data:
            raise TimeoutError('Tiempo agotado al leer el puerto Bluetooth del Spirobank')
        return data


# Función: Crea el controlador MIR con el puerto SPP seleccionado en Windows.
def windows_bluetooth_driver(selection):
    from .mir import SpirobankDriver
    return SpirobankDriver(transport=WindowsSPP(selection))


# Función: Crea el controlador MIR para la conexión RFCOMM de Linux.
def bluetooth_driver():
    from .mir import SpirobankDriver
    return SpirobankDriver(transport=SpirobankRFCOMM())


# Función: Consulta serie y firmware por el canal indicado y devuelve un código de error si falla.
def main():
    parser = argparse.ArgumentParser(description='Consultar un Spirobank II New emparejado por Bluetooth')
    parser.add_argument('address', help='Dirección Bluetooth de MIR DEVICE')
    parser.add_argument('--channel', type=int, default=1, help='Canal del servicio SPP')
    args = parser.parse_args()
    try:
        result = identify(args.address, args.channel)
    except (OSError, ValueError, MirProtocolError) as error:
        parser.exit(1, f'No se pudo identificar el Spirobank por Bluetooth. {error}\n')
    print(f"MIR Spirobank II New · Serie {result['serial']} · Firmware {result['firmware']}")


if __name__ == '__main__':
    main()
