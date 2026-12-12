"""NeumoFlow's display identity; independent of existing user data paths."""
from pathlib import Path
from PySide6.QtGui import QIcon

APP_NAME = "NeumoFlow"
ASSET_DIR = Path(__file__).resolve().parent / "data" / "brand"


# Función: Construye el icono de NeumoFlow desde el recurso incluido, sin usar rutas de datos del
#     paciente.
# Parámetros:
#   Sin parámetros.
# Devuelve: QIcon; Qt puede devolver un icono nulo si falta el recurso.
def app_icon():
    return QIcon(str(ASSET_DIR / "neumoflow.ico"))
