import os
import sys
from pathlib import Path


APP_NAME = "Espirometro"


# Función: Resuelve la carpeta persistente del usuario según Windows, XDG o el directorio personal;
#     no crea carpetas.
# Parámetros:
#   Sin parámetros.
# Devuelve: Path de datos independiente del directorio donde está instalada la aplicación.
def user_data_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_NAME

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        return Path(xdg_data_home) / "espirometro"

    return Path.home() / ".local" / "share" / "espirometro"


# Función: Crea, si hace falta, la carpeta persistente y sus directorios padre.
# Parámetros:
#   Sin parámetros.
# Devuelve: Path de la carpeta; los errores de permisos/escritura se propagan.
def ensure_user_data_dir() -> Path:
    path = user_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path
