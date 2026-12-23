"""Driver registry. New implementations register here or via installed entry points."""
from importlib import metadata
from .base import CaptureConfig, CaptureResult, DeviceSample, DisplayCurves, DriverDescriptor, SpirometerDriver
from .catalog import CPFS, MIR, SPIROBANK

DEFAULT_DRIVER = 'cpfs-d'
SETTING = 'spirometer_driver'
_drivers = {}
_plugins_loaded = False
plugin_errors = {}


# Función: Registra descriptor y fábrica sin inicializar hardware, rechazando identidades repetidas
#     o fábricas inválidas.
# Parámetros:
#   descriptor: DriverDescriptor validado con identidad y capacidades.
#   factory: Callable sin argumentos que crea una implementación SpirometerDriver.
# Devuelve: None; actualiza el registro global o lanza ValueError.
def register_driver(descriptor, factory):
    if not isinstance(descriptor, DriverDescriptor) or not descriptor.id or not callable(factory):
        raise ValueError('Registro de controlador inválido')
    if descriptor.id in _drivers:
        raise ValueError(f'Controlador duplicado: {descriptor.id}')
    _drivers[descriptor.id] = (descriptor, factory)


# Función: Importa de forma diferida y construye el adaptador CPFS.
# Parámetros:
#   Sin parámetros.
# Devuelve: CPFSDriver sin conexión abierta.
def _cpfs_factory():
    from .cpfs import CPFSDriver
    return CPFSDriver()


# Función: Importa de forma diferida y construye el adaptador MiniSpir.
# Parámetros:
#   Sin parámetros.
# Devuelve: MiniSpirDriver sin conexión abierta.
def _mir_factory():
    from .mir import MiniSpirDriver
    return MiniSpirDriver()


# Función: Carga una sola vez entry points de paquetes instalados y registra errores individuales
#     sin buscar hardware ni descargar código.
# Parámetros:
#   Sin parámetros.
# Devuelve: None; actualiza drivers y plugin_errors.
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


# Función: Asegura la carga de plugins y enumera sus descriptores junto con los incorporados.
# Parámetros:
#   Sin parámetros.
# Devuelve: Tupla de DriverDescriptor; no abre espirómetros.
def available_drivers():
    _load_plugins()
    return tuple(item[0] for item in _drivers.values())


# Función: Consulta las capacidades del driver registrado.
# Parámetros:
#   driver_id: Identificador interno del controlador del espirómetro.
# Devuelve: DriverDescriptor; ValueError si el identificador no está disponible.
def driver_descriptor(driver_id=DEFAULT_DRIVER):
    _load_plugins()
    if driver_id not in _drivers:
        raise ValueError(f'Controlador no disponible: {driver_id}')
    return _drivers[driver_id][0]


# Función: Invoca la fábrica registrada y comprueba que la instancia respete su interfaz y
#     descriptor.
# Parámetros:
#   driver_id: Identificador interno del controlador del espirómetro.
# Devuelve: SpirometerDriver sin abrir; TypeError si el plugin incumple el contrato.
def create_driver(driver_id=DEFAULT_DRIVER):
    driver_descriptor(driver_id)
    driver = _drivers[driver_id][1]()
    if not isinstance(driver, SpirometerDriver) or driver.descriptor != _drivers[driver_id][0]:
        raise TypeError('El controlador no cumple la interfaz de adquisición registrada')
    return driver


# Keep registry discovery free of CPFS imports and device initialization.
register_driver(CPFS, _cpfs_factory)
register_driver(MIR, _mir_factory)


# Función: Carga el controlador Spirobank bajo demanda para evitar dependencias circulares.
def _spirobank_factory():
    from .mir import SpirobankDriver
    return SpirobankDriver()


register_driver(SPIROBANK, _spirobank_factory)
