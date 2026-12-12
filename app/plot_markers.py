"""Phase markers shared by the screen and printed z-score charts."""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPen


# Función: Dibuja PRE como punto azul y POST como aro rojo, reconocibles también en escala de
#     grises; restaura el painter.
# Parámetros:
#   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
#   x: Centro horizontal en unidades del dispositivo.
#   y: Centro vertical en unidades del dispositivo.
#   radius: Radio base del marcador; POST se amplía para distinguir coincidencias.
#   phase: Fase del estudio: pre o post.
# Devuelve: None; modifica los píxeles del dispositivo del painter.
def draw_zscore_marker(painter, x, y, radius, phase):
    painter.save()
    color = QColor('#2563eb' if phase == 'pre' else '#dc2626')
    if phase == 'pre':
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
    else:
        # A larger open ring also remains visible when PRE and POST coincide.
        radius *= 1.4
        painter.setPen(QPen(color, radius * .32))
        painter.setBrush(Qt.NoBrush)
    painter.drawEllipse(QPointF(x, y), radius, radius)
    painter.restore()
