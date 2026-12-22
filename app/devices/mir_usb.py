"""Bounded USB transport for the observed MiniSpir II, without MIRUSB.dll.

Only observed FVC, slow EVC/IVC, MVV and syringe-calibration commands are implemented.
Coefficient writes require the explicit four-byte calibration transaction;
no firmware, driver replacement or USB reset is performed.
"""
import sys
import time

import usb.core
import usb.util
import usb.backend.libusb1
from .base import DeviceDisconnectedError


VID, PID, EP_IN = 0x152b, 0x0003, 0x81


# Función: Enumera MiniSpir II por VID/PID con libusb empaquetado cuando existe, sin abrir sus
#     interfaces.
# Parámetros:
#   Sin parámetros.
# Devuelve: Lista de dispositivos PyUSB coincidentes.
def find_devices(pid=PID):
    backend = None
    try:
        import libusb_package
        backend = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    except ImportError:
        pass
    options = {'backend': backend} if backend is not None else {}
    return list(usb.core.find(find_all=True, idVendor=VID, idProduct=pid, **options))


class MirBulkReadError(RuntimeError):
    """A failed transfer, retaining every byte actually received for audit."""
    # Función: Construye un error de transferencia que conserva los bytes parciales y la cantidad
    #     esperada para auditoría.
    # Parámetros:
    #   message: Descripción textual de la transferencia fallida.
    #   data: Bytes recibidos antes del fallo, conservados sin recortar.
    #   expected: Longitud total esperada del bloque en bytes.
    # Devuelve: None; inicializa los atributos data y expected.
    def __init__(self, message, data, expected):
        super().__init__(message)
        self.data = bytes(data)
        self.expected = expected


class MiniSpirUSB:
    # Función: Configura enumerador, callback de auditoría y reloj, sin abrir el equipo.
    # Parámetros:
    #   finder: Callable sin argumentos que enumera los equipos compatibles.
    #   record: Callback opcional de eventos con nombre y campos; None usa una función vacía.
    #   clock: Callable monotónico que devuelve segundos; permite comprobar plazos con un reloj
    #     inyectado.
    # Devuelve: None; queda sin interfaz reclamada.
    def __init__(self, finder=None, record=None, clock=time.monotonic, *, pid=PID, model='MIR MiniSpir II'):
        self.finder = finder if finder is not None else lambda: find_devices(pid)
        self.record = record or (lambda *args, **kwargs: None)
        self.pid, self.model = pid, model
        self.device = None
        self.claimed = self.detached = False
        self.clock = clock

    # Función: Exige un único MiniSpir, configura y reclama su interfaz y verifica extremos bulk;
    #     limpia una apertura parcial si falla.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; errores de presencia/perfil/USB se propagan; puede desacoplar temporalmente el
    #     driver del kernel en Linux.
    def open(self):
        if self.device is not None:
            raise RuntimeError('La conexión MIR ya está abierta')
        devices = self.finder()
        if not devices:
            raise DeviceDisconnectedError(f'No se encontró {self.model}. Conectalo por USB y volvé a abrir la pestaña de medición.')
        if len(devices) != 1:
            raise RuntimeError(f'Conectá un único {self.model} (USB 152b:{self.pid:04x})')
        self.device = devices[0]
        try:
            if sys.platform != 'win32':
                try:
                    if self.device.is_kernel_driver_active(0):
                        self.device.detach_kernel_driver(0)
                        self.detached = True
                except NotImplementedError:
                    pass
            try:
                configuration = self.device.get_active_configuration()
            except usb.core.USBError:
                configuration = None
            if configuration is None or configuration.bConfigurationValue != 1:
                self.device.set_configuration(1)
            configuration = self.device.get_active_configuration()
            interface = configuration[(0, 0)]
            endpoints = {e.bEndpointAddress: e.bmAttributes & 3 for e in interface}
            if endpoints.get(0x81) != 2 or endpoints.get(0x02) != 2:
                raise RuntimeError(f'La interfaz USB MIR no coincide con el perfil {self.model} observado')
            usb.util.claim_interface(self.device, 0)
            self.claimed = True
        except Exception:
            self.close()
            raise

    # Función: Envía un comando de control permitido y lo registra en auditoría.
    # Parámetros:
    #   request: Byte de petición USB; se limita a la lista observada para este perfil.
    # Devuelve: None; ValueError si el comando no está implementado.
    def command(self, request):
        if request not in (0x00, 0x1b, 0x81, 0x86, 0x1c):
            raise ValueError('Comando MIR fuera del perfil implementado')
        self.device.ctrl_transfer(0x40, request, 0, 0, None, timeout=500)
        self.record('command', request=request)

    # Función: Ejecuta únicamente la transacción observada 0x85 y cuatro bytes de coeficientes,
    #     comprobando escritura completa.
    # Parámetros:
    #   payload: bytes de longitud 4: dos enteros BE16 con signo para las correcciones.
    # Devuelve: None; ValueError para payload incorrecto o RuntimeError si no se escriben cuatro
    #     bytes.
    def write_calibration(self, payload):
        """Observed 85 + four-byte bulk transaction, only for calibration."""
        if not isinstance(payload, bytes) or len(payload) != 4:
            raise ValueError('La corrección MIR requiere dos BE16 con signo')
        self.device.ctrl_transfer(0x40, 0x85, 0, 0, None, timeout=500)
        self.record('command', request=0x85)
        written = self.device.write(0x02, payload, timeout=500)
        self.record('bulk_out', endpoint=0x02, raw_hex=payload.hex(), written=written)
        if written != 4:
            raise RuntimeError('Escritura de correcciones MIR incompleta')

    # Función: Envía una consulta permitida y devuelve hasta ocho bytes de respuesta de control,
    #     registrando el contenido crudo.
    # Parámetros:
    #   request: Byte de petición USB; se limita a la lista observada para este perfil.
    #   timeout_ms: Plazo de espera de lectura/consulta USB en milisegundos.
    # Devuelve: bytes de respuesta; errores de USB/timeout se propagan.
    def query(self, request, timeout_ms=100):
        if request not in (0x01, 0x02, 0x04, 0x08, 0xa2, 0xa3, 0x87):
            raise ValueError('Consulta MIR fuera del perfil implementado')
        data = bytes(self.device.ctrl_transfer(0xc0, request, 0, 0, 8, timeout=timeout_ms))
        self.record('query', request=request, raw_hex=data.hex())
        return data

    # Función: Descarga un bloque con buffers alineados a 64 bytes y límites globales de
    #     tiempo/lecturas, sin perder datos parciales ante errores.
    # Parámetros:
    #   length: Cantidad exacta de bytes de un bloque; entre 1 y 131072.
    # Devuelve: bytes exactos; MirBulkReadError conserva lo recibido si la descarga queda
    #     incompleta.
    def read_exact(self, length):
        if not 0 < length <= 131072:
            raise ValueError('Longitud bulk MIR fuera del límite permitido')
        data = bytearray()
        deadline = self.clock() + 5
        reads = 0
        # libusb must get a buffer aligned to the endpoint's max packet size,
        # even when a short final packet completes the requested logical block.
        while len(data) < length:
            if self.clock() >= deadline or reads >= 4096:
                raise MirBulkReadError('Descarga MIR incompleta: se agotó el plazo total de lectura', data, length)
            remaining = length - len(data)
            request_size = min(4096, ((remaining + 63) // 64) * 64)
            timeout = min(500, max(1, int((deadline - self.clock()) * 1000)))
            try:
                chunk = bytes(self.device.read(EP_IN, request_size, timeout=timeout))
            except usb.core.USBError as exc:
                raise MirBulkReadError('Descarga MIR incompleta: '+str(exc), data, length) from exc
            reads += 1
            self.record('bulk', endpoint=EP_IN, raw_hex=chunk.hex())
            if not chunk or len(chunk) > remaining:
                raise MirBulkReadError('Bloque USB MIR vacío o con longitud inesperada', bytes(data)+chunk, length)
            data.extend(chunk)
        return bytes(data)

    # Función: Libera la interfaz y recursos PyUSB y, si lo desacopló, vuelve a asociar el driver
    #     del kernel; es idempotente.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; restablece las banderas de apertura incluso en rutas de error.
    def close(self):
        device, self.device = self.device, None
        if device is None:
            return
        try:
            if self.claimed:
                usb.util.release_interface(device, 0)
        finally:
            try:
                if self.detached:
                    device.attach_kernel_driver(0)
            finally:
                self.claimed = self.detached = False
                usb.util.dispose_resources(device)
