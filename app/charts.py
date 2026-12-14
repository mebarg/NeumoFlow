import math

from app.plot_markers import draw_zscore_marker

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


CURVE_COLORS = [
    "#2563eb",
    "#dc2626",
    "#ca8a04",
    "#7c3aed",
    "#0f766e",
    "#ea580c",
    "#0891b2",
    "#be123c",
    "#4d7c0f",
    "#9333ea",
    "#1d4ed8",
    "#c026d3",
    "#0369a1",
    "#b45309",
    "#15803d",
    "#db2777",
    "#4338ca",
    "#65a30d",
    "#b91c1c",
    "#0e7490",
]


class CurveWidget(QWidget):
    referencePicked = Signal(float)
    # Función: Crea el gráfico vacío y su estado de ejes, curvas, calidad, referencia y estilos sin
    #     procesar mediciones.
    # Parámetros:
    #   mode: flow_volume o volume_time; determina qué coordenadas de cada tripleta se dibujan.
    #   parent: QWidget o None; propietario Qt que controla la vida del objeto.
    # Devuelve: None.
    def __init__(self, mode, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.curves = []
        self.curve_colors = []
        self.highlighted_curve = None
        self.quality_regions = []
        self.time_markers = []
        self.reference_levels = []
        self.reference_editable = False
        self._reference_geometry = None
        self.print_mode = False
        self.calibration_mode = False
        self.auto_vertical = False
        self.acquisition_active = False
        self.predicted_curve = []
        self.predicted_curve_label = ''
        self._study_limits = None
        self._volume_step = 1.
        self.setMinimumHeight(180)

    # Función: Sustituye la selección gráfica por una sola curva o limpia la selección si está
    #     vacía.
    # Parámetros:
    #   vol_curve: Una curva de tripletas (tiempo s, volumen L, flujo L/s), o vacía para limpiar.
    # Devuelve: None; delega a set_curves y solicita repintado.
    def set_curve(self, vol_curve):
        self.set_curves([vol_curve] if vol_curve else [])

    # Función: Añade una guía teórica independiente de las maniobras solo en FV y actualiza los
    #     límites de dibujo.
    # Parámetros:
    #   points: Secuencia de pares (volumen L, flujo L/s).
    #   label: Rótulo de la guía teórica; se oculta cuando no hay puntos.
    # Devuelve: None; no incorpora la guía a la selección, colores o cálculos clínicos.
    def set_predicted_curve(self, points, label=''):
        """Separate graphical reference, excluded from maneuver colors/selection."""
        self.predicted_curve = list(points or []) if self.mode == 'flow_volume' else []
        self.predicted_curve_label = label if self.predicted_curve else ''
        self._expand_study_axes()
        self.update()

    # Función: Reúne las curvas visibles y, fuera de calibración, la guía teórica para determinar
    #     los ejes.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Lista de curvas de tripletas; no cambia los datos medidos.
    def _axis_curves(self):
        reference = ([(0., v, f) for v, f in self.predicted_curve]
                     if self.predicted_curve and not self.calibration_mode else [])
        return self.curves + ([reference] if reference else [])

    # Función: Copia la selección de curvas no vacías, expande los ejes si procede y pide repintar.
    # Parámetros:
    #   curves: Secuencia de curvas, cada una con tripletas (tiempo s, volumen L, flujo L/s).
    # Devuelve: None.
    def set_curves(self, curves):
        self.curves = [list(curve or []) for curve in curves if curve]
        self._expand_study_axes()
        self.update()

    # Función: Conserva colores por identidad de maniobra y el índice de la curva destacada,
    #     independientemente de otras curvas ocultas.
    # Parámetros:
    #   colors: Secuencia de colores Qt/hex en el orden de las curvas.
    #   highlighted: Índice opcional de la curva a resaltar; None no destaca ninguna.
    # Devuelve: None; solo afecta la presentación.
    def set_curve_styles(self, colors, highlighted=None):
        """Presentation only: keep a maneuver's color when other curves are hidden."""
        self.curve_colors = list(colors)
        self.highlighted_curve = highlighted
        self.update()

    # Función: Sustituye las zonas/etiquetas de artefactos a resaltar en la curva.
    # Parámetros:
    #   regions: Iterable opcional de dicts points/label/confirmed.
    # Devuelve: None; solicita repintado.
    def set_quality_regions(self, regions):
        self.quality_regions = list(regions or [])
        self.update()

    # Función: Normaliza y guarda marcas temporales finitas para dibujar referencias verticales.
    # Parámetros:
    #   markers: Iterable de pares (tiempo en segundos, etiqueta).
    # Devuelve: None.
    def set_time_markers(self, markers):
        self.time_markers = [(float(t), str(label)) for t, label in markers if math.isfinite(t)]
        self.update()

    # Función: Normaliza niveles de volumen finitos para el ajuste visual IC/ERV.
    # Parámetros:
    #   levels: Iterable de pares (volumen en litros, etiqueta).
    # Devuelve: None.
    def set_reference_levels(self, levels):
        self.reference_levels = [(float(v), str(label)) for v, label in levels if math.isfinite(v)]
        self.update()

    # Función: Si está habilitado el ajuste de referencia, convierte un clic dentro de los ejes a
    #     volumen y emite referencePicked.
    # Parámetros:
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: None; acepta el evento usado o delega al QWidget.
    def mousePressEvent(self, event):
        if self.reference_editable and event.button() == Qt.LeftButton and self._reference_geometry:
            bounds, minimum, span = self._reference_geometry
            if bounds.contains(event.position()):
                value = minimum + (bounds.bottom()-event.position().y())/bounds.height()*span
                self.referencePicked.emit(value)
                event.accept()
                return
        super().mousePressEvent(event)

    # Función: Reserva ambos signos de volumen/flujo antes de capturar y define pasos de crecimiento
    #     sin recortar futuras muestras.
    # Parámetros:
    #   volume_l: Volumen de referencia positivo en L; añade margen del 10 %.
    #   time_s: Extensión temporal inicial y paso de crecimiento en segundos.
    #   flow_lps: Rango absoluto inicial de flujo en L/s.
    # Devuelve: None; ValueError para escalas no finitas/no positivas.
    def configure_study_axes(self, volume_l, time_s=10., flow_lps=12.):
        """Reserve both signs before capture; grow only when data exceed bounds."""
        if not all(math.isfinite(v) and v>0 for v in (volume_l,time_s,flow_lps)):
            raise ValueError('Escalas de gráfico inválidas')
        volume=volume_l*1.1
        self._volume_step=max(1.,volume/4)
        self._time_step=time_s
        self._study_limits={'time':time_s,'volume_min':-volume,'volume_max':volume,'flow':flow_lps}
        self._expand_study_axes()
        self.update()

    # Función: Amplía solo los límites que las curvas o la guía superan, preservando un eje estable
    #     durante la adquisición.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ignora puntos no finitos y no actúa en calibración.
    def _expand_study_axes(self):
        if self._study_limits is None or self.calibration_mode:
            return
        limits=self._study_limits
        for curve in self._axis_curves():
            for t,v,f in curve:
                if not all(math.isfinite(x) for x in (t,v,f)):
                    continue
                if t>limits['time']:
                    limits['time']=math.ceil(t/self._time_step)*self._time_step
                if v>limits['volume_max']:
                    limits['volume_max']+=math.ceil((v-limits['volume_max'])/self._volume_step)*self._volume_step
                if v<limits['volume_min']:
                    limits['volume_min']-=math.ceil((limits['volume_min']-v)/self._volume_step)*self._volume_step
                if abs(f)>limits['flow']:
                    limits['flow']=math.ceil(abs(f)/2)*2

    # Función: Traduce la configuración persistente de ejes a límites XY según el tipo de gráfico.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Tupla (xmin,xmax,ymin,ymax) o None si no se fijaron ejes de estudio.
    def study_axis_limits(self):
        if self._study_limits is None:
            return None
        limits=self._study_limits
        if self.mode=='flow_volume':
            return (limits['volume_min'],limits['volume_max'],-limits['flow'],limits['flow'])
        return (0.,limits['time'],limits['volume_min'],limits['volume_max'])

    # Función: Ajusta el rango vertical común a las curvas visibles con margen y pasos legibles,
    #     manteniendo la rama inspiratoria.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Par (mínimo,máximo) del eje Y o None si auto_vertical está desactivado/no hay datos.
    def fitted_vertical_limits(self):
        """One shared vertical scale for all visible curves, including inspiration."""
        if not self.auto_vertical or self.calibration_mode:return None
        # During VT acquisition retain the configured positive/negative reserve.
        # Fitting a flat initial signal would put zero at the bottom and make
        # the entire viewport jump as soon as inspiration arrives.
        if self.mode == 'volume_time' and self.acquisition_active and self._study_limits is not None:
            return None
        coordinate=2 if self.mode=='flow_volume' else 1
        values=[point[coordinate] for curve in self._axis_curves() for point in curve
                if math.isfinite(point[coordinate])]
        if not values:return None
        low=min(0.,min(values));high=max(0.,max(values))
        step=1. if self.mode=='flow_volume' else .5
        span=max(step,high-low);padding=span*.08
        minimum=math.floor((low-padding)/step)*step if low<0 else 0.
        maximum=math.ceil((high+padding)/step)*step if high>0 else 0.
        if maximum<=minimum:maximum=minimum+step
        return minimum,maximum

    # Función: Añade espacio a los ejes FV para que 2 L/s verticales y 1 L horizontal midan lo mismo
    #     físicamente, sin deformar ni recortar la curva.
    # Parámetros:
    #   limits: Tupla (mínimo X, máximo X, mínimo Y, máximo Y) en unidades de los ejes.
    #   width: Ancho útil de la zona de dibujo en píxeles/unidades de dispositivo.
    #   height: Alto útil de la zona de dibujo en píxeles/unidades de dispositivo.
    # Devuelve: Tupla de límites ampliados; conserva limits en otros modos o geometría inválida.
    def proportional_axis_limits(self, limits, width, height):
        """Keep 2 L/s and 1 L the same physical distance (ATS/ERS 2019).

        Add empty space rather than stretching or cropping the measured loop.
        Stored study limits and curve coordinates remain unchanged.
        """
        if self.mode!='flow_volume' or self.calibration_mode or width<=0 or height<=0:
            return limits
        min_x,max_x,min_y,max_y=limits
        span_x=max_x-min_x;span_y=max_y-min_y
        if span_x<=0 or span_y<=0:return limits
        target_x=width*span_y/(2*height)
        if target_x>span_x:
            padding=(target_x-span_x)/2
            min_x-=padding;max_x+=padding
        else:
            target_y=2*height*span_x/width
            padding=(target_y-span_y)/2
            min_y-=padding;max_y+=padding
        return min_x,max_x,min_y,max_y

    # Función: Dibuja ejes, rejilla, referencias, curvas y regiones de calidad según modo
    #     pantalla/impresión y escalas configuradas.
    # Parámetros:
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: None; pinta el widget sin modificar mediciones ni resultados.
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))

        bounds = self.rect().adjusted(54, 18, -18, -38)
        border_color = "#000000" if self.print_mode else "#94a3b8"
        axis_color = "#000000" if self.print_mode else "#334155"
        grid_color = "#9ca3af" if self.print_mode else "#e2e8f0"
        painter.setPen(QPen(QColor(border_color), 1.4 if self.print_mode else 1))
        painter.drawRect(bounds)

        stable = self._study_limits is not None and not self.calibration_mode
        if not self._axis_curves() and not self.calibration_mode and not stable:
            painter.setPen(QColor("#64748b"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Sin datos")
            return

        points = [point for curve in self._axis_curves() for point in curve]
        times = [t for t, _, _ in points]
        vols = [v for _, v, _ in points]
        flows = [f for _, _, f in points]

        if self.calibration_mode:
            xs = times or [0.0, 12.0]
            ys = vols or [-3.0, 3.0]
            x_label = "Tiempo (s)"
            y_label = "Volumen (L)"
            data_min_x = 0.0
            data_max_x = 12.0
            min_y = -3.3
            max_y = 3.3
        elif stable:
            data_min_x,data_max_x,min_y,max_y = self.study_axis_limits()
            x_label = "Volumen (L)" if self.mode=='flow_volume' else "Tiempo (s)"
            y_label = "Flujo (L/s)" if self.mode=='flow_volume' else "Volumen (L)"
        elif self.mode == "flow_volume":
            xs = vols
            ys = flows
            x_label = "Volumen (L)"
            y_label = "Flujo (L/s)"
            min_y = min(0.0, min(ys))
            max_y = max(ys)
        else:
            xs = times
            ys = vols
            x_label = "Tiempo (s)"
            y_label = "Volumen (L)"
            min_y = min(0.0, min(ys))
            max_y = max(ys)

        if not self.calibration_mode and not stable:
            data_min_x = min(0.0, min(xs))
            data_max_x = max(xs) or 1.0
        fitted=self.fitted_vertical_limits()
        if fitted is not None:min_y,max_y=fitted
        data_max_y = max_y if fitted is not None else max_y or 1.0
        data_span_y = data_max_y - min_y or 1.0
        data_span_x = data_max_x - data_min_x or 1.0
        pad_x = 0.0 if self.calibration_mode or stable else data_span_x * 0.06
        pad_y = 0.0 if stable or fitted is not None else data_span_y * 0.08
        min_x = data_min_x - pad_x
        max_x = data_max_x + pad_x
        min_y -= pad_y
        max_y = data_max_y + pad_y
        min_x,max_x,min_y,max_y=self.proportional_axis_limits(
            (min_x,max_x,min_y,max_y),bounds.width(),bounds.height())
        span_x = max_x - min_x or 1.0
        span_y = max_y - min_y or 1.0

        self._reference_geometry = (QRectF(bounds), min_y, span_y)

        # Función: Proyecta una coordenada clínica XY al rectángulo de ejes activo.
        # Parámetros:
        #   x: Valor en el eje horizontal (L o s según modo).
        #   y: Valor en el eje vertical (L/s o L según modo).
        # Devuelve: QPointF en coordenadas del widget.
        def map_point(x, y):
            px = bounds.left() + ((x - min_x) / span_x) * bounds.width()
            py = bounds.bottom() - ((y - min_y) / span_y) * bounds.height()
            return QPointF(px, py)

        painter.setPen(QPen(QColor(grid_color), 1))
        zero_y = map_point(0, 0).y()
        painter.drawLine(bounds.left(), zero_y, bounds.right(), zero_y)
        zero_x = map_point(0, 0).x()
        painter.drawLine(zero_x, bounds.top(), zero_x, bounds.bottom())
        if self.calibration_mode:
            painter.setPen(QPen(QColor("#ef4444"), 1, Qt.DashLine))
            for target_s in (1, 3, 6, 10):
                for target_v in (-3, 3):
                    painter.drawLine(map_point(0, 0), map_point(target_s, target_v))
            painter.setPen(QPen(QColor(grid_color), 1))
        if self.mode == "volume_time" or self.calibration_mode:
            first_second = max(0, math.ceil(min_x))
            last_second = math.floor(max_x)
            tick_step = max(1,math.ceil(span_x/10)) if stable else 1
            for second in range(first_second, last_second + 1, tick_step):
                x = map_point(second, 0).x()
                if second != 0:
                    painter.drawLine(x, bounds.top(), x, bounds.bottom())
                painter.setPen(QColor(axis_color))
                painter.drawText(QRectF(x - 14, bounds.bottom() + 4, 28, 16), Qt.AlignCenter, str(second))
                painter.setPen(QPen(QColor(grid_color), 1))

        if stable or (self.mode=='flow_volume' and not self.calibration_mode):
            # Ticks follow the displayed scales, including proportional margins.
            # Función: Elige una separación de marcas legible en la serie 1–2–5 por potencia de
            #     diez.
            # Parámetros:
            #   span: Amplitud visible del eje que debe repartirse en aproximadamente seis
            #     intervalos.
            # Devuelve: Paso numérico positivo para las etiquetas del eje.
            def nice_step(span):
                raw=span/6
                power=10**math.floor(math.log10(raw))
                return next(n*power for n in (1,2,5,10) if n*power>=raw)
            y_step=nice_step(span_y)
            for i in range(math.ceil(min_y/y_step),math.floor(max_y/y_step)+1):
                value=i*y_step
                py=map_point(0,value).y()
                painter.setPen(QPen(QColor(grid_color),1))
                painter.drawLine(bounds.left(),py,bounds.right(),py)
                painter.setPen(QColor(axis_color))
                painter.drawText(QRectF(20,py-8,30,16),Qt.AlignRight | Qt.AlignVCenter,f'{value:g}')
            if self.mode=='flow_volume':
                x_step=nice_step(span_x)
                for i in range(math.ceil(min_x/x_step),math.floor(max_x/x_step)+1):
                    value=i*x_step
                    px=map_point(value,0).x()
                    painter.setPen(QPen(QColor(grid_color),1))
                    painter.drawLine(px,bounds.top(),px,bounds.bottom())
                    painter.setPen(QColor(axis_color))
                    painter.drawText(QRectF(px-18,bounds.bottom()+4,36,16),Qt.AlignCenter,f'{value:g}')

        if self.mode == 'volume_time':
            for value, label in self.reference_levels:
                if min_y <= value <= max_y:
                    y = map_point(0, value).y()
                    painter.setPen(QPen(QColor('#b45309'), 1.2, Qt.DashLine))
                    painter.drawLine(QPointF(bounds.left(), y), QPointF(bounds.right(), y))
                    painter.drawText(QRectF(bounds.left()+5, max(bounds.top()+3, y-21), 230, 20), Qt.AlignLeft, label)
            for t, label in self.time_markers:
                if min_x <= t <= max_x:
                    x = map_point(t, 0).x()
                    painter.setPen(QPen(QColor('#0f766e'), 1.2, Qt.DashLine))
                    painter.drawLine(QPointF(x, bounds.top()), QPointF(x, bounds.bottom()))
                    painter.drawText(QRectF(min(x+5, bounds.right()-115), bounds.top()+4, 112, 20), Qt.AlignLeft, label)

        if self.predicted_curve and not self.calibration_mode:
            painter.save()
            painter.setClipRect(bounds)
            path = QPainterPath()
            for i, (volume, flow) in enumerate(self.predicted_curve):
                point = map_point(volume, flow)
                if i == 0:path.moveTo(point)
                else:path.lineTo(point)
            painter.setPen(QPen(QColor('#64748b' if not self.print_mode else '#606060'), 1.6, Qt.DashLine))
            painter.drawPath(path)
            painter.restore()
            painter.save()
            font = QFont(painter.font());font.setPointSizeF(8.)
            painter.setFont(font);painter.setPen(QColor('#606060'))
            painter.drawText(QRectF(bounds.left()+4, 0, bounds.width()-8, 16),
                             Qt.AlignRight | Qt.AlignVCenter, self.predicted_curve_label)
            painter.restore()

        for idx, curve in enumerate(self.curves):
            if self.mode == "flow_volume":
                curve_xs = [v for _, v, _ in curve]
                curve_ys = [f for _, _, f in curve]
            else:
                curve_xs = [t for t, _, _ in curve]
                curve_ys = [v for _, v, _ in curve]
            path = QPainterPath()
            first = map_point(curve_xs[0], curve_ys[0])
            path.moveTo(first)
            for x, y in zip(curve_xs[1:], curve_ys[1:]):
                path.lineTo(map_point(x, y))
            emphasized = idx == (self.highlighted_curve if self.highlighted_curve is not None else len(self.curves) - 1)
            color = QColor(self.curve_colors[idx] if idx < len(self.curve_colors) else CURVE_COLORS[idx % len(CURVE_COLORS)])
            painter.setPen(QPen(color, 2.5 if emphasized else 1.6))
            painter.drawPath(path)

        if not self.print_mode:
            painter.save()
            painter.setClipRect(bounds)
            for index, region in enumerate(self.quality_regions):
                points = region['points']
                color = QColor('#b91c1c' if region.get('confirmed') else '#b45309')
                overlay = QPainterPath()
                for i, (t, v, flow) in enumerate(points):
                    point = map_point(v, flow) if self.mode == 'flow_volume' else map_point(t, v)
                    if i == 0:
                        overlay.moveTo(point)
                    else:
                        overlay.lineTo(point)
                if self.mode == 'volume_time':
                    shade = QColor(color)
                    shade.setAlpha(28)
                    left, right = map_point(points[0][0], 0).x(), map_point(points[-1][0], 0).x()
                    painter.fillRect(QRectF(left, bounds.top(), max(2., right-left), bounds.height()), shade)
                painter.setPen(QPen(color, 4, Qt.DashLine))
                painter.drawPath(overlay)
                text_rect = QRectF(bounds.left()+5, bounds.top()+4+index*18, bounds.width()-10, 17)
                painter.fillRect(text_rect, QColor(255, 255, 255, 225))
                painter.setPen(color)
                painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, region['label'])
            painter.restore()

        painter.setPen(QColor(axis_color))
        if self.mode!='flow_volume' or self.calibration_mode:
            painter.drawText(8, bounds.top() + 4, f"{data_max_y:.2f}")
        painter.drawText(QRectF(bounds.left(), self.height() - 18, bounds.width(), 18), Qt.AlignCenter, x_label)

        painter.save()
        painter.translate(16, bounds.center().y())
        painter.rotate(-90)
        fm = QFontMetrics(painter.font())
        painter.drawText(QRectF(-bounds.height() / 2, -10, bounds.height(), fm.height()), Qt.AlignCenter, y_label)
        painter.restore()


class ZScoreWidget(QWidget):
    # Función: Inicializa el gráfico compacto de z-scores con umbral LIN y filas vacías.
    # Parámetros:
    #   parent: QWidget o None; propietario Qt que controla la vida del objeto.
    # Devuelve: None.
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.threshold_label = "LLN"
        self.setMinimumHeight(150)
        self.setMaximumHeight(170)

    # Función: Sustituye las filas del gráfico de z-scores y solicita redibujado.
    # Parámetros:
    #   rows: Filas de z-score con etiqueta y valores PRE/POST opcionales.
    # Devuelve: None.
    def set_rows(self, rows):
        self.rows = list(rows or [])
        self.update()

    # Función: Dibuja escala, área de referencia, umbral y marcadores PRE/POST de cada parámetro.
    # Parámetros:
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: None; usa estilos compartidos para distinguir fases también en gris.
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#ffffff"))

        title_rect = QRectF(8, 4, self.width() - 16, 22)
        font = QFont(painter.font())
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#111827"))
        painter.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, "Z-score")

        if not self.rows:
            font.setBold(False)
            painter.setFont(font)
            painter.setPen(QColor("#64748b"))
            painter.drawText(self.rect(), Qt.AlignCenter, "Sin datos")
            return

        label_w = 86
        left = label_w + 10
        right = self.width() - 18
        top = 42
        bottom = self.height() - 30
        chart_w = max(1, right - left)
        row_h = max(18, (bottom - top) / len(self.rows))
        axis_min = -5.0
        axis_max = 2.0

        # Función: Limita un z-score al eje visible y obtiene su posición horizontal.
        # Parámetros:
        #   value: z-score numérico a representar.
        # Devuelve: Coordenada X del widget.
        def map_x(value):
            bounded = max(axis_min, min(axis_max, value))
            return left + ((bounded - axis_min) / (axis_max - axis_min)) * chart_w

        normal_x = map_x(-1.645)
        painter.fillRect(QRectF(normal_x, top, right - normal_x, row_h * len(self.rows)), QColor("#dcfce7"))

        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QPen(QColor("#d1d5db"), 1))
        for tick in range(-5, 3):
            tx = map_x(tick)
            painter.drawLine(QPointF(tx, top), QPointF(tx, top + row_h * len(self.rows)))
            painter.setPen(QColor("#475569"))
            painter.drawText(QRectF(tx - 12, top - 18, 24, 16), Qt.AlignCenter, str(tick))
            painter.setPen(QPen(QColor("#d1d5db"), 1))

        painter.setPen(QPen(QColor("#dc2626"), 1.4))
        painter.drawLine(QPointF(normal_x, top), QPointF(normal_x, top + row_h * len(self.rows)))
        painter.setPen(QColor("#dc2626"))
        painter.drawText(QRectF(normal_x + 4, top - 18, 90, 16), Qt.AlignLeft | Qt.AlignVCenter, self.threshold_label)

        zero_x = map_x(0)
        painter.setPen(QPen(QColor("#111827"), 1.2))
        painter.drawLine(QPointF(zero_x, top), QPointF(zero_x, top + row_h * len(self.rows)))

        for row_idx, (label, pre, post) in enumerate(self.rows):
            y = top + row_idx * row_h
            cy = y + row_h / 2
            painter.setPen(QColor("#111827"))
            painter.drawText(QRectF(8, y, label_w - 8, row_h), Qt.AlignLeft | Qt.AlignVCenter, label)
            painter.setPen(QPen(QColor("#cbd5e1"), 1))
            painter.drawLine(QPointF(left, cy), QPointF(right, cy))
            if pre is not None:
                draw_zscore_marker(painter, map_x(pre), cy, 4, 'pre')
            if post is not None:
                draw_zscore_marker(painter, map_x(post), cy, 4, 'post')

        legend_y = self.height() - 20
        draw_zscore_marker(painter, left + 4, legend_y + 5, 4, 'pre')
        draw_zscore_marker(painter, left + 62, legend_y + 5, 4, 'post')
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QColor("#374151"))
        painter.drawText(QRectF(left + 12, legend_y, 42, 16), Qt.AlignLeft | Qt.AlignVCenter, "PRE")
        painter.drawText(QRectF(left + 70, legend_y, 48, 16), Qt.AlignLeft | Qt.AlignVCenter, "POST")
