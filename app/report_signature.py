"""Store a self-contained signature image with the local report settings."""
import base64
import binascii

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage, QImageReader

IMAGE_SETTING = 'report_signature_png_base64'
NAME_SETTING = 'report_signature_name'
INCLUDE_SETTING = 'report_signature_pdf_default'


def read_image(path):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    image = reader.read()
    if image.isNull():
        raise ValueError('No se pudo leer la imagen de firma. Elegí una imagen PNG, JPG, BMP o WebP válida.')
    return image


def encode_image(image):
    if image.isNull():
        return ''
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    try:
        if not image.save(buffer, 'PNG'):
            raise ValueError('No se pudo guardar la imagen de firma.')
    finally:
        buffer.close()
    return base64.b64encode(bytes(data)).decode('ascii')


def decode_image(value):
    if not isinstance(value, str) or not value:
        return QImage()
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error):
        return QImage()
    return QImage.fromData(raw)
