"""Public NeumoFlow releases. No application database or device access."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from app.version import valid_version

API = 'https://api.github.com/repos/mebarg/NeumoFlow/releases/latest'
BASE = 'https://github.com/mebarg/NeumoFlow/releases/download'
MAX_SIZE = 512 * 1024 * 1024


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    filename: str
    size: int
    digest: str


# Función: Valida una versión estable y extrae los metadatos del instalador de la plataforma.
def parse_release(data, platform=sys.platform):
    if not isinstance(data, dict) or data.get('draft') is not False or data.get('prerelease') is not False:
        raise ValueError('No hay una versión estable disponible.')
    tag = data.get('tag_name')
    if not isinstance(tag, str) or not tag.startswith('v') or not valid_version(tag[1:]):
        raise ValueError('Etiqueta de versión inválida.')
    version = tag[1:]
    if platform == 'win32':
        name = f'NeumoFlowSetup-{version}.exe'
    elif platform == 'linux':
        name = f'neumoflow_{version}_mint21_amd64.deb'
    else:
        raise ValueError('Sistema incompatible.')
    asset, = [a for a in data['assets'] if a.get('name') == name]
    size = asset.get('size')
    digest = asset.get('digest') or ''
    if type(size) is not int or not 0 < size <= MAX_SIZE or not re.fullmatch('sha256:[a-f0-9]{64}', digest):
        raise ValueError('Instalador sin datos de verificación.')
    return Release(version, str(data.get('body') or '')[:12000], name, size, digest[7:])


# Función: Compara por componentes numéricos dos versiones previamente validadas.
def newer(version, installed):
    return tuple(map(int, version.split('.'))) > tuple(map(int, installed.split('.')))


class GithubRedirect(HTTPRedirectHandler):
    # Función: Restringe las redirecciones de descarga a los destinos HTTPS admitidos.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if url.scheme != 'https' or url.netloc not in ('github.com', 'release-assets.githubusercontent.com',
                                                      'objects.githubusercontent.com'):
            raise ValueError('Redirección inesperada.')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


# Función: Abre una petición con la política de redirecciones y el plazo del actualizador.
def _open(url):
    return build_opener(GithubRedirect()).open(Request(url, headers={'User-Agent': 'NeumoFlow'}), timeout=15)


# Función: Consulta la última publicación de GitHub y valida la respuesta antes de utilizarla.
def latest():
    with _open(API) as response:
        raw = response.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError('Respuesta demasiado grande.')
    data = json.loads(raw)
    release = parse_release(data)
    # Persist only the public fields needed to show and verify this installer.
    return dict(tag_name='v'+release.version, body=release.notes, draft=False, prerelease=False,
                assets=[dict(name=release.filename, size=release.size, digest='sha256:'+release.digest)])


# Función: Comprueba tamaño y SHA-256 del instalador y rechaza enlaces simbólicos.
def verified(path, release):
    if path.is_symlink() or path.stat().st_size != release.size:
        return False
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(262144), b''):
            digest.update(chunk)
    return digest.hexdigest() == release.digest


# Función: Descarga por bloques con progreso y cancelación y verifica el archivo antes de publicarlo localmente.
def download(release, folder, progress, cancelled):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # A new private directory avoids replacing a previous download.
    target = Path(tempfile.mkdtemp(prefix='NeumoFlow-', dir=folder)) / release.filename
    partial = target.with_suffix('.part')
    try:
        with _open(f'{BASE}/v{release.version}/{release.filename}') as response, partial.open('xb') as out:
            while not cancelled.is_set():
                chunk = response.read(262144)
                if not chunk:
                    break
                if out.tell() + len(chunk) > release.size:
                    raise ValueError('Tamaño inesperado.')
                out.write(chunk)
                progress(out.tell() * 100 // release.size)
        if cancelled.is_set() or not verified(partial, release):
            raise ValueError('Descarga incompleta o SHA-256 incorrecto.')
        partial.rename(target)
        return target
    except Exception:
        partial.unlink(missing_ok=True)
        target.parent.rmdir()
        raise
