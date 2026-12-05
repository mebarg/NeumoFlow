"""Driver registry. New implementations register here or via installed entry points."""
from importlib import metadata
from .base import CaptureConfig, CaptureResult, DeviceSample, DisplayCurves, DriverDescriptor, SpirometerDriver
from .catalog import CPFS, MIR

DEFAULT_DRIVER = 'cpfs-d'
SETTING = 'spirometer_driver'
_drivers = {}
_plugins_loaded = False
plugin_errors = {}


def register_driver(descriptor, factory):
    if not isinstance(descriptor, DriverDescriptor) or not descriptor.id or not callable(factory):
        raise ValueError('Registro de controlador inválido')
    if descriptor.id in _drivers:
        raise ValueError(f'Controlador duplicado: {descriptor.id}')
    _drivers[descriptor.id] = (descriptor, factory)


def _cpfs_factory():
    from .cpfs import CPFSDriver
    return CPFSDriver()


def _mir_factory():
    from .mir import MiniSpirDriver
    return MiniSpirDriver()


def _load_plugins():
    global _plugins_loaded
    if _plugins_loaded:
        return
    _plugins_loaded = True
    # Installed, trusted Python packages only; no network/discovery of hardware.
    for point in metadata.entry_points(group='neumoflow.spirometers'):
        try:
            driver_type = point.load()
            register_driver(driver_type.descriptor, driver_type)
        except Exception as exc:
            plugin_errors[point.name] = str(exc)


def available_drivers():
    _load_plugins()
    return tuple(item[0] for item in _drivers.values())


def driver_descriptor(driver_id=DEFAULT_DRIVER):
    _load_plugins()
    if driver_id not in _drivers:
        raise ValueError(f'Controlador no disponible: {driver_id}')
    return _drivers[driver_id][0]


def create_driver(driver_id=DEFAULT_DRIVER):
    driver_descriptor(driver_id)
    driver = _drivers[driver_id][1]()
    if not isinstance(driver, SpirometerDriver) or driver.descriptor != _drivers[driver_id][0]:
        raise TypeError('El controlador no cumple la interfaz de adquisición registrada')
    return driver


# Keep registry discovery free of CPFS imports and device initialization.
register_driver(CPFS, _cpfs_factory)
register_driver(MIR, _mir_factory)
