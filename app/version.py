"""Runtime release identity: bundled build metadata or the checkout's Git tag.

Never consult the network: an installed copy keeps its own version even when
GitHub publishes a newer release. The fallback covers source archives/no Git.
"""
import json
from pathlib import Path
import re
import subprocess
import sys

FALLBACK_VERSION='1.0.16'


# Función: Comprueba el formato X.Y.Z y los límites numéricos admitidos por los instaladores.
# Parámetros:
#   value: Posible cadena de versión; rechaza otros tipos y ceros iniciales no canónicos.
# Devuelve: Bool: True solo para una versión válida de tres componentes entre 0 y 65535.
def valid_version(value):
    return (isinstance(value,str) and
            re.fullmatch(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})',value) is not None and
            all(int(part)<=65535 for part in value.split('.')))


# Función: Resuelve la versión desde metadatos del ejecutable o la última etiqueta Git, con respaldo
#     local y sin consultar Internet.
# Parámetros:
#   root: Raíz del checkout o None para resolverla desde este módulo.
#   frozen: Bool opcional que fuerza el modo empaquetado; None consulta sys.frozen.
#   metadata_file: Ruta opcional del JSON de versión empaquetado; permite comprobar distribuciones
#     aisladas.
# Devuelve: Cadena X.Y.Z; FALLBACK_VERSION si los metadatos o Git no aportan una versión válida.
def get_version(root=None,*,frozen=None,metadata_file=None):
    frozen=getattr(sys,'frozen',False) if frozen is None else frozen
    if frozen:
        path=Path(metadata_file) if metadata_file is not None else Path(__file__).with_name('_build_version.json')
        try:
            value=json.loads(path.read_text(encoding='utf-8'))['version']
            if valid_version(value):return value
        except (OSError,ValueError,KeyError,TypeError):pass
        return FALLBACK_VERSION
    root=Path(root) if root is not None else Path(__file__).resolve().parent.parent
    if (root/'.git').exists():
        try:
            tag=subprocess.check_output(['git','describe','--tags','--abbrev=0','--match','v[0-9]*'],
                                        cwd=root,stderr=subprocess.DEVNULL,text=True,timeout=1).strip()
            if tag.startswith('v') and valid_version(tag[1:]):return tag[1:]
        except (OSError,subprocess.SubprocessError):pass
    return FALLBACK_VERSION
