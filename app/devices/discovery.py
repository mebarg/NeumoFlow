"""Read-only USB enumeration; never opens interfaces or sends commands."""
from PySide6.QtCore import QThread,Signal

USB_IDS={(0x0ee5,0x0103):'cpfs-d',(0x152b,0x0003):'mir-minispir-ii'}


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

    def run(self):
        try:result=connected_spirometers()
        except Exception:return  # Enumeration failure does not prove disconnection.
        self.detected.emit(result)
