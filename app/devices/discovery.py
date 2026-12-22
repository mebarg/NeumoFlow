"""Read-only USB enumeration; never opens interfaces or sends commands."""
from PySide6.QtCore import QThread,Signal

USB_IDS={(0x0ee5,0x0103):'cpfs-d',(0x152b,0x0003):'mir-minispir-ii',(0x152b,0x0001):'mir-spirobank-ii'}


# Función: Enumera solo VID/PID USB compatibles, con backend empaquetado si está disponible, sin
#     reclamar interfaces ni enviar comandos.
# Parámetros:
#   Sin parámetros.
# Devuelve: Tupla ordenada de IDs de drivers encontrados; puede contener IDs repetidos si hay varios
#     equipos iguales.
def connected_spirometers():
    import usb.core
    import usb.backend.libusb1
    options={}
    try:
        import libusb_package
        backend=usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
        if backend is not None:options['backend']=backend
    except (ImportError,OSError):pass
    found=[]
    for device in usb.core.find(find_all=True,**options) or []:
        driver=USB_IDS.get((device.idVendor,device.idProduct))
        if driver:found.append(driver)
    return tuple(sorted(found))


class USBDiscoveryThread(QThread):
    detected=Signal(object)

    # Función: Ejecuta la enumeración en segundo plano y emite detected; un error de enumeración no
    #     prueba que el equipo esté desconectado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ante error no emite resultado.
    def run(self):
        try:result=connected_spirometers()
        except Exception:return  # Enumeration failure does not prove disconnection.
        self.detected.emit(result)
