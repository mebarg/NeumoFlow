from pathlib import Path

from app.plot_markers import draw_zscore_marker

from PySide6.QtCore import QSizeF, QRectF, Qt
from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QFont, QFontMetrics, QImage, QPainter, QPalette, QPen, QTextDocument


class SpirometryReportRenderer:
    # Función: Conserva el payload del estudio e inicializa el estado del pie de página; no genera
    #     archivos por sí mismo.
    # Parámetros:
    #   payload: Dict con paciente/estudio, apariencia, tablas, imágenes de gráficos, informe, pie y
    #     firma opcional.
    # Devuelve: None.
    def __init__(self, payload):
        self.payload = payload
        self._active_footer=None
        self._footer_height=0.

    # Función: Compone FVC y las páginas SVC/MVV disponibles, reservando márgenes/pies y dejando
    #     informe/firma al final de la última prueba.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   page_rect: QRectF de la página pintable que entrega el QPdfWriter/QPrinter.
    # Devuelve: None; pinta sobre un dispositivo con soporte de páginas cuando es necesario.
    def render(self, painter, page_rect):
        self.painter = painter
        self.page_rect = page_rect
        self.scale = page_rect.width() / 595.0
        self.left_margin = self._mm(self.payload.get("margin_left_mm", 12))
        self.top_margin = self._mm(self.payload.get("margin_top_mm", 6))
        self.right_margin = self._mm(self.payload.get("margin_right_mm", 12))
        self.bottom_margin = self._mm(self.payload.get("margin_bottom_mm", 12))
        self._prepare_page_footer(painter,self.payload.get('report_footer'))
        x, y, width, bottom = self._page_content_rect()

        painter.save()
        painter.setPen(QColor("#111827"))
        has_fvc=self.payload.get('has_fvc',True) or not self.payload.get('respiratory_pages')
        if has_fvc:
            y = self._draw_study_heading(painter,x,y,width)+self._u(16)
            y = self._draw_test_title(painter,x,y,width,'FVC - Espirometría')
            y = self._draw_summary_table(painter, x, y, width,
                rows=self.payload.get('fvc_summary_rows'),red_cells=self.payload.get('fvc_summary_red_cells'))
            y = self._draw_zscore_chart(painter, x, y + self._mm(2), width)
            y = self._draw_charts(painter, x, y + self._mm(2), width, bottom)
            if not self.payload.get('respiratory_pages'):
                if self.payload.get('report_text','').strip():
                    self._draw_report_text(painter, x, y + self._mm(3), width, bottom)
                else:self._draw_signature(painter,x,y,width,bottom)
            self._draw_page_footer(painter)
        painter.restore()
        self._draw_respiratory_pages(painter,has_fvc)

    # Función: Agrega una página por prueba respiratoria incluida con encabezado, tabla, leyenda y
    #     curva; coloca el informe solo tras la última.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   has_page: Bool; indica si ya se pintó una página FVC para decidir el primer salto.
    # Devuelve: None; usa newPage del dispositivo y no duplica páginas PRE/POST.
    def _draw_respiratory_pages(self,painter,has_page):
        pages=self.payload.get('respiratory_pages',[])
        for page_index,entry in enumerate(pages):
            last=page_index==len(pages)-1
            if has_page:
                device=painter.device()
                if not hasattr(device,'newPage') or not device.newPage():break
            has_page=True
            painter.save()
            self._prepare_page_footer(painter,entry.get('footer'))
            x,y,width,bottom=self._page_content_rect()
            painter.setPen(QColor('#111827'))
            y=self._draw_study_heading(painter,x,y,width)+self._u(16)
            title='SVC - Capacidad vital lenta' if entry['kind']=='svc' else 'MVV - Ventilación voluntaria máxima'
            y=self._draw_test_title(painter,x,y,width,title)
            y=self._draw_summary_table(painter,x,y,width,headers=entry['summary_headers'],
                rows=entry['summary_rows'],red_cells=entry['summary_red_cells'],first_column_ratio=.23)+self._u(12)
            painter.setFont(QFont(painter.font().family(),9))
            for index,legend in enumerate(entry['legend']):
                painter.setPen(QPen(QColor(legend['color']),self._u(2)))
                lx=x+index*self._u(75)
                painter.drawLine(lx,y+self._u(7),lx+self._u(15),y+self._u(7))
                painter.setPen(QColor('#111827'))
                painter.drawText(QRectF(lx+self._u(20),y,self._u(50),self._u(16)),Qt.AlignLeft,legend['label'])
            y+=self._u(20)
            note='Se muestra la curva de mayor '+entry['kind'].upper()+' por fase entre las maniobras incluidas.'
            if 'Spirobank' in (entry.get('footer') or {}).get('equipment', ''):
                note += ' Espiración hacia arriba e inspiración hacia abajo.'
            painter.setFont(QFont(painter.font().family(),8))
            note_height=painter.boundingRect(QRectF(x,0,width,self._u(200)),Qt.TextWordWrap,note).height()
            image=entry['image']
            box = self._signature_box(x, width, bottom)
            report_height=0.
            if last and self.payload.get('report_text','').strip():
                lines=self._wrap_text_lines(self.payload['report_text'].splitlines(),painter.fontMetrics(),box.left() - x - self._mm(4))
                report_height=min(self._u(150),self._u(25)+len(lines)*painter.fontMetrics().lineSpacing()*1.02)
            if last:
                report_height = max(report_height, box.height())
            available=bottom-y-note_height-self._u(18)
            # Leave room for the report after the final test, while keeping
            # its curve readable. Long reports continue without truncation.
            height=min(width*image.height()/image.width(),max(self._u(100),available-report_height))
            height=min(height,available)
            painter.drawImage(QRectF(x,y,width,height),image)
            y+=height+self._u(10)
            painter.drawText(QRectF(x,y,width,note_height),Qt.TextWordWrap,note)
            y+=note_height+self._u(8)
            if last:
                if self.payload.get('report_text','').strip():self._draw_report_text(painter,x,y,width,bottom)
                else:self._draw_signature(painter,x,y,width,bottom)
            self._draw_page_footer(painter)
            painter.restore()

    # Función: Mide las referencias ajustadas al ancho y reserva altura para el pie antes de dibujar
    #     el contenido.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   footer: Dict references/equipment/software, o None para no reservar pie.
    # Devuelve: None; actualiza el estado de pie de esta página.
    def _prepare_page_footer(self,painter,footer):
        self._active_footer=footer
        self._footer_height=0.
        if not footer:return
        painter.save()
        painter.setFont(QFont(painter.font().family(),7))
        width=self.page_rect.width()-self.left_margin-self.right_margin
        self._footer_lines=self._wrap_text_lines(footer['references'].splitlines(),painter.fontMetrics(),width)
        self._footer_line_height=painter.fontMetrics().lineSpacing()*1.05
        self._footer_height=self._u(6)+(len(self._footer_lines)+1)*self._footer_line_height
        painter.restore()

    # Función: Dibuja separador, referencias pequeñas, equipo y versión dentro de los márgenes de la
    #     página activa.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    # Devuelve: None; restaura el estado del painter al terminar.
    def _draw_page_footer(self,painter):
        if not self._active_footer:return
        footer=self._active_footer
        x=self.page_rect.x()+self.left_margin
        width=self.page_rect.width()-self.left_margin-self.right_margin
        top=self.page_rect.bottom()-self.bottom_margin-self._footer_height
        painter.save()
        painter.setPen(QPen(QColor('#cbd5e1'),self._u(.4)))
        painter.drawLine(x,top,x+width,top)
        painter.setPen(QColor('#64748b'));painter.setFont(QFont(painter.font().family(),7))
        y=top+self._u(4)
        for line in self._footer_lines:
            painter.drawText(QRectF(x,y,width,self._footer_line_height),Qt.AlignLeft|Qt.AlignVCenter,line)
            y+=self._footer_line_height
        software_width=painter.fontMetrics().horizontalAdvance(footer['software'])+self._u(12)
        right_inset=self._mm(2)
        painter.drawText(QRectF(x,y,width-software_width-right_inset,self._footer_line_height),Qt.AlignLeft|Qt.AlignVCenter,'Equipo: '+footer['equipment'])
        painter.drawText(QRectF(x+width-software_width-right_inset,y,software_width,self._footer_line_height),Qt.AlignRight|Qt.AlignVCenter,footer['software'])
        painter.restore()

    # Función: Calcula el rectángulo útil descontando márgenes y espacio de pie.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Tupla (x,y,ancho,borde inferior) en unidades del dispositivo.
    def _page_content_rect(self):
        x = self.page_rect.x() + self.left_margin
        y = self.page_rect.y() + self.top_margin
        width = self.page_rect.width() - self.left_margin - self.right_margin
        bottom = self.page_rect.bottom() - self.bottom_margin
        if self._footer_height:bottom-=self._footer_height+self._u(10)
        return x, y, width, bottom

    # Función: Renderiza logo y encabezado HTML con colores de impresión independientes del tema, o
    #     el título de respaldo si no hay HTML.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    # Devuelve: Coordenada Y inmediatamente posterior al encabezado.
    def _draw_header(self, painter, x, y, width):
        logo_path = self.payload.get("header_logo_path") or ""
        header_html = self.payload.get("header_html") or ""
        logo_w = self._u(58) if logo_path else 0
        gap = self._u(12) if logo_path else 0
        html_scale = self.scale * 0.75
        min_header_h = self._u(28)
        max_header_h = self._u(96)
        doc = None
        doc_width = max(1.0, (width - logo_w - gap) / html_scale)
        header_h = min_header_h
        if header_html:
            doc = QTextDocument()
            doc.setDocumentMargin(0)
            doc.setDefaultStyleSheet(
                "p, h1, h2, h3, h4, h5, h6 { margin-top: 0; margin-bottom: 0; }"
            )
            doc.setHtml(header_html)
            doc.setTextWidth(doc_width)
            header_h = min(max_header_h, max(min_header_h, doc.size().height() * html_scale))

        if logo_path and Path(logo_path).exists():
            image = QImage(logo_path)
            if not image.isNull():
                scaled = image.size()
                scaled.scale(QSizeF(logo_w, header_h).toSize(), Qt.KeepAspectRatio)
                image_rect = QRectF(x, y + (header_h - scaled.height()) / 2, scaled.width(), scaled.height())
                painter.drawImage(image_rect, image)

        if doc is not None:
            doc_height = header_h / html_scale
            painter.save()
            painter.translate(x + logo_w + gap, y)
            painter.scale(html_scale, html_scale)
            # QTextDocument otherwise inherits the dark desktop's light text.
            # Set the print default independently; preserve explicit rich-text colors.
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette.setColor(QPalette.Text, QColor('#111827'))
            context.clip = QRectF(0, 0, doc_width, doc_height)
            painter.setClipRect(context.clip)
            doc.documentLayout().draw(painter, context)
            painter.restore()
        else:
            painter.setFont(QFont(painter.font().family(), 16, QFont.Bold))
            painter.drawText(QRectF(x + logo_w + gap, y, width - logo_w - gap, self._u(28)), Qt.AlignCenter, self.payload["title"])
        return y + header_h

    # Función: Dibuja encabezado institucional e identificación con la separación adicional de 5 mm
    #     compartida por FVC/SVC/MVV.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    # Devuelve: Coordenada Y al terminar el bloque del paciente.
    def _draw_study_heading(self,painter,x,y,width):
        y=self._draw_header(painter,x,y,width)
        return self._draw_patient_block(painter,x,y+self._u(6)+self._mm(5),width)

    # Función: Dibuja el nombre de la prueba en negrita antes de sus datos.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    #   title: Texto del título del bloque.
    # Devuelve: Nueva coordenada Y, incluida la separación posterior al título.
    def _draw_test_title(self,painter,x,y,width,title):
        painter.setFont(QFont(painter.font().family(),12,QFont.Bold))
        painter.drawText(QRectF(x,y,width,self._u(22)),Qt.AlignLeft,title)
        return y+self._u(30)

    # Función: Dibuja paciente/DNI/edad en una columna, sexo/peso/talla en otra y fecha/hora mayor
    #     en negrita a la derecha.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    # Devuelve: Coordenada Y al terminar las tres filas de identificación.
    def _draw_patient_block(self, painter, x, y, width):
        patient = self.payload["patient"]
        session = self.payload["session"]
        family = painter.font().family()
        line_h = self._u(16)
        painter.setPen(QColor('#111827'))
        painter.setFont(QFont(family,11,QFont.Bold))
        painter.drawText(QRectF(x+width*.75-self._mm(2),y,width*.25,line_h),Qt.AlignRight|Qt.AlignVCenter,self.payload['study_datetime'])
        columns = [
            [
                ("Paciente", f"{patient['first_name']} {patient['last_name']}"),
                ("DNI", patient["dni"] or "-"),
                ("Edad", self.payload["age"]),
            ],
            [
                ("Sexo", self.payload["sex"]),
                ("Peso", f"{self._fmt_value(session['weight_kg'])} kg"),
                ("Altura", f"{self._fmt_value(session['height_cm'])} cm"),
            ],
        ]
        col_widths = [width*.47,width*.23]
        col_x = [x,x+width*.50]
        max_rows = max(len(column) for column in columns)
        for col, items in enumerate(columns):
            for row, (label, value) in enumerate(items):
                rect = QRectF(col_x[col], y + row * line_h, col_widths[col], line_h)
                if label:
                    painter.setFont(QFont(family, 9, QFont.Bold))
                    label_width = self._u(58 if col == 0 else 46)
                    painter.drawText(QRectF(rect.x(), rect.y(), label_width, rect.height()), Qt.AlignLeft | Qt.AlignVCenter, f"{label}:")
                    painter.setFont(QFont(family, 9))
                    painter.drawText(rect.adjusted(label_width, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, value)
                else:
                    painter.setFont(QFont(family, 9))
                    painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, value)
        return y + max_rows * line_h

    # Función: Pinta encabezados y valores ya formateados, respetando las celdas marcadas en rojo y
    #     el ancho opcional de la primera columna.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    #   headers: Lista opcional de encabezados; None usa los del payload.
    #   rows: Matriz opcional de textos; None usa el sumario del payload.
    #   red_cells: Matriz opcional de bool para el resaltado; no recalcula normalidad.
    #   first_column_ratio: Fracción opcional del ancho para la columna de parámetro; el resto se
    #     reparte por igual.
    # Devuelve: Coordenada Y al terminar la tabla.
    def _draw_summary_table(self, painter, x, y, width,headers=None,rows=None,red_cells=None,first_column_ratio=None):
        headers = self.payload['summary_headers'] if headers is None else headers
        rows = self.payload['summary_rows'] if rows is None else rows
        red_cells = self.payload.get('summary_red_cells',[]) if red_cells is None else red_cells
        row_h = self._u(22)
        col_count = len(headers)
        col_widths=([width*first_column_ratio]+[width*(1-first_column_ratio)/(col_count-1)]*(col_count-1)
                    if first_column_ratio is not None else [width/col_count]*col_count)
        col_positions=[x+sum(col_widths[:i]) for i in range(col_count)]
        family = painter.font().family()
        painter.setFont(QFont(family, 8, QFont.Bold))
        painter.setPen(QPen(QColor("#000000"), 1))
        painter.fillRect(QRectF(x, y, width, row_h), QColor("#000000"))
        for col, header in enumerate(headers):
            rect = QRectF(col_positions[col], y, col_widths[col], row_h)
            painter.drawRect(rect)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(rect.adjusted(4, 0, -4, 0), Qt.AlignCenter, header)
            painter.setPen(QPen(QColor("#000000"), 1))
        for row_idx, row in enumerate(rows, start=1):
            if row_idx % 2 == 0:
                painter.fillRect(QRectF(x, y + row_idx * row_h, width, row_h), QColor("#f3f4f6"))
            for col, value in enumerate(row):
                rect = QRectF(col_positions[col], y + row_idx * row_h, col_widths[col], row_h)
                painter.setPen(QPen(QColor("#000000"), 1))
                painter.drawRect(rect)
                marked = (row_idx-1 < len(red_cells) and col < len(red_cells[row_idx-1])
                          and red_cells[row_idx-1][col])
                painter.setPen(QColor("#b91c1c" if marked else "#000000"))
                painter.setFont(QFont(family, 8, QFont.Bold if col == 0 else QFont.Normal))
                align = Qt.AlignLeft | Qt.AlignVCenter if col == 0 else Qt.AlignCenter
                painter.drawText(rect.adjusted(self._u(6), 0, -self._u(4), 0), align, value)
        return y + (len(rows) + 1) * row_h

    # Función: Pinta el gráfico de z-scores del informe con umbral, área de referencia y leyenda
    #     PRE/POST.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    # Devuelve: Nueva coordenada Y, o la misma si no hay filas.
    def _draw_zscore_chart(self, painter, x, y, width):
        rows = self.payload["zscore_rows"]
        if not rows:
            return y
        label_w = self._u(72)
        chart_x = x + label_w
        chart_w = width - label_w
        row_h = self._u(15)
        axis_min = -5.0
        axis_max = 2.0

        # Función: Proyecta un z-score sobre la escala horizontal del gráfico impreso.
        # Parámetros:
        #   value: z-score numérico en la escala del cierre.
        # Devuelve: Coordenada X del dispositivo.
        def map_x(value):
            return chart_x + ((value - axis_min) / (axis_max - axis_min)) * chart_w

        family = painter.font().family()
        painter.setFont(QFont(family, 9, QFont.Bold))
        painter.setPen(QColor("#111827"))
        painter.drawText(QRectF(x, y, width, self._u(16)), Qt.AlignLeft | Qt.AlignVCenter, "Z-score")
        y += self._u(18)

        normal_x = map_x(-1.645)
        painter.fillRect(QRectF(normal_x, y, chart_x + chart_w - normal_x, row_h * len(rows)), QColor("#dcfce7"))
        painter.setPen(QPen(QColor("#9ca3af"), 1))
        for tick in range(-5, 3):
            tx = map_x(tick)
            painter.drawLine(tx, y, tx, y + row_h * len(rows))
            painter.drawText(QRectF(tx - self._u(10), y - self._u(14), self._u(20), self._u(12)), Qt.AlignCenter, str(tick))
        painter.setPen(QPen(QColor("#dc2626"), 1.2))
        painter.drawLine(normal_x, y, normal_x, y + row_h * len(rows))
        painter.setPen(QPen(QColor("#111827"), 1.2))
        zero_x = map_x(0)
        painter.drawLine(zero_x, y, zero_x, y + row_h * len(rows))

        for row_idx, (label, pre, post) in enumerate(rows):
            cy = y + row_idx * row_h + row_h / 2
            painter.setPen(QColor("#111827"))
            painter.setFont(QFont(family, 8))
            painter.drawText(QRectF(x, y + row_idx * row_h, label_w - self._u(8), row_h), Qt.AlignLeft | Qt.AlignVCenter, label)
            painter.setPen(QPen(QColor("#d1d5db"), 1))
            painter.drawLine(chart_x, cy, chart_x + chart_w, cy)
            if pre is not None:
                draw_zscore_marker(painter, map_x(pre), cy, self._u(3), 'pre')
            if post is not None:
                draw_zscore_marker(painter, map_x(post), cy, self._u(3), 'post')
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QColor("#374151"))
        legend_y = y + row_h * len(rows) + self._u(4)
        draw_zscore_marker(painter, chart_x + self._u(3), legend_y + self._u(3), self._u(3), 'pre')
        draw_zscore_marker(painter, chart_x + self._u(43), legend_y + self._u(3), self._u(3), 'post')
        painter.setBrush(Qt.NoBrush)
        painter.drawText(QRectF(chart_x + self._u(10), legend_y - self._u(4), self._u(28), self._u(12)), Qt.AlignLeft, "PRE")
        painter.drawText(QRectF(chart_x + self._u(50), legend_y - self._u(4), self._u(34), self._u(12)), Qt.AlignLeft, "POST")
        painter.setPen(QColor("#dc2626"))
        painter.drawText(
            QRectF(normal_x + self._u(4), y - self._u(14), self._u(80), self._u(12)),
            Qt.AlignLeft,
            self.payload.get("zscore_threshold_label", "LLN"),
        )
        return legend_y + self._u(12)

    # Función: Coloca las imágenes FV/VT lado a lado escalándolas proporcionalmente dentro de sus
    #     rectángulos, sin deformarlas.
    # Parámetros:
    #   painter: QPainter activo; las coordenadas pertenecen a su dispositivo de dibujo.
    #   x: Origen horizontal de dibujo en unidades del dispositivo.
    #   y: Origen vertical actual en unidades del dispositivo.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    #   bottom: Límite útil de página para reservar la firma. Se omite al dibujar gráficos aislados.
    # Devuelve: Coordenada Y al terminar la fila de gráficos.
    def _draw_charts(self, painter, x, y, width, bottom=None):
        gap = self._u(16)
        chart_h = self._u(210)
        if bottom is not None and not self.payload.get('respiratory_pages'):
            # Dejar sitio para la firma incluso en papel corto o con un encabezado alto.
            limit = self._signature_box(x, width, bottom).top() - self._mm(3) - y
            chart_h = min(chart_h, max(self._u(150), limit))
        chart_w = (width - gap) / 2
        for idx, image in enumerate(self.payload["charts"]):
            rect = QRectF(x + idx * (chart_w + gap), y, chart_w, chart_h)
            scale=min(rect.width()/image.width(),rect.height()/image.height())
            image_rect=QRectF(0,0,image.width()*scale,image.height()*scale)
            image_rect.moveCenter(rect.center())
            painter.drawImage(image_rect, image)
        return y + chart_h

    def _signature_box(self, x, width, bottom):
        """Reserva el mismo espacio para firmar a mano o incluir una imagen."""
        height = self._mm(28)
        return QRectF(x + width * .70, bottom - height, width * .30, height)

    def _draw_report_text(self, painter, x, y, width, bottom):
        """Usa el ancho completo en continuaciones y coloca la firma junto al último bloque."""
        family = painter.font().family()
        title_font = QFont(family, 9, QFont.Bold)
        body_font = QFont(family, 8)
        painter.setFont(body_font)
        fm = painter.fontMetrics()
        line_height = fm.lineSpacing() * 1.02
        title_height = self._u(17)
        # Mantener los saltos de párrafo permite reajustar la última hoja sin perder texto.
        paragraphs = [' '.join(p.split()) for p in self.payload['report_text'].splitlines()]
        rows = []
        for number, paragraph in enumerate(paragraphs):
            offset = 0
            for line in self._wrap_text_lines([paragraph], fm, width):
                rows.append((line, number, offset))
                offset += len(line)
                if paragraph.startswith(' ', offset):
                    offset += 1
        start = 0
        continuation = False
        while start < len(rows):
            capacity = max(0, int((bottom - y - title_height) / line_height))
            remaining = len(rows) - start
            lines = [row[0] for row in rows[start:start + capacity]]
            last = remaining <= capacity
            if last:
                box = self._signature_box(x, width, bottom)
                # Reajustar sólo las líneas que llegan a la altura del recuadro.
                above = max(0, int((box.top() - self._mm(1) - y - title_height) / line_height))
                last = y <= box.top() + 0.01
                if last and above < remaining:
                    _, number, offset = rows[start + above]
                    tail = [paragraphs[number][offset:]] + paragraphs[number + 1:]
                    narrow = self._wrap_text_lines(tail, fm, box.left() - x - self._mm(4))
                    last = above + len(narrow) <= capacity
                    if last:
                        lines = lines[:above] + narrow
                if not last:
                    # La firma debe acompañar texto, nunca quedar sola en una hoja nueva.
                    lines = lines[:-min(2, remaining)]
            if lines:
                self._draw_report_lines(painter, x, y, width, lines, title_font, body_font, line_height)
                if last:
                    self._draw_signature(painter, x, y, width, bottom)
                    return
                start += len(lines)
            elif continuation:
                # Con márgenes extremos, otra hoja idéntica tampoco permitiría avanzar.
                raise ValueError('No hay espacio para el informe y la firma. Revisá los márgenes de página.')
            continuation = True
            device = painter.device()
            if not hasattr(device, 'newPage'):
                return
            self._draw_page_footer(painter)
            if not device.newPage():
                return
            x, y, width, bottom = self._page_content_rect()
            painter.setPen(QColor('#111827'))
            y = self._draw_header(painter, x, y, width) + self._mm(5)
            if bottom - y < max(title_height + 2 * line_height, self._signature_box(x, width, bottom).height()):
                raise ValueError('No hay espacio para el informe. Revisá los márgenes de página.')

    def _draw_signature(self, painter, x, y, width, bottom):
        """Enmarca el área inferior derecha y centra la firma opcional sin deformarla."""
        box = self._signature_box(x, width, bottom)
        if y > box.top() + 0.01:
            device = painter.device()
            if not hasattr(device, 'newPage'):
                return
            self._draw_page_footer(painter)
            if not device.newPage():
                return
            x, y, width, bottom = self._page_content_rect()
            self._draw_header(painter, x, y, width)
            box = self._signature_box(x, width, bottom)
        painter.save()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor('#94a3b8'), self._u(.6)))
        painter.drawRect(box)
        image = self.payload.get('signature_image')
        if isinstance(image, QImage) and not image.isNull():
            padding = self._mm(2)
            size = QSizeF(image.size())
            size.scale(box.width() - 2 * padding, box.height() - 2 * padding, Qt.KeepAspectRatio)
            rect = QRectF(0, 0, size.width(), size.height())
            rect.moveCenter(box.center())
            painter.drawImage(rect, image)
        painter.restore()

    def _draw_report_lines(self, painter, x, y, width, lines, title_font, body_font, line_height):
        """Dibuja el título y las líneas que ya se midieron para esta página."""
        painter.setPen(QColor('#000000'))
        painter.setFont(title_font)
        painter.drawText(QRectF(x, y, width, self._u(15)), Qt.AlignLeft | Qt.AlignVCenter, 'Informe')
        y += self._u(17)
        painter.setFont(body_font)
        for line in lines:
            painter.drawText(QRectF(x, y, width, line_height), Qt.AlignLeft | Qt.AlignVCenter, line)
            y += line_height

    # Función: Divide párrafos según el ancho real de las palabras con la fuente activa, conservando
    #     párrafos vacíos.
    # Parámetros:
    #   paragraphs: Iterable de párrafos de texto.
    #   fm: QFontMetrics de la fuente usada al dibujar.
    #   width: Ancho disponible para el bloque, después de márgenes, en unidades del dispositivo.
    # Devuelve: Lista de líneas, con al menos una cadena vacía para texto sin contenido.
    def _wrap_text_lines(self, paragraphs, fm, width):
        lines = []
        for paragraph in paragraphs:
            if not paragraph.strip():
                lines.append("")
                continue
            current = ""
            for word in paragraph.split():
                candidate = word if not current else f"{current} {word}"
                if fm.horizontalAdvance(candidate) <= width:
                    current = candidate
                else:
                    if current:
                        lines.append(current)
                    # Una cadena sin espacios tampoco puede invadir el recuadro de la firma.
                    current = word
                    if fm.horizontalAdvance(word) > width:
                        current = ""
                        for char in word:
                            if current and fm.horizontalAdvance(current + char) > width:
                                lines.append(current)
                                current = ""
                            current += char
            if current:
                lines.append(current)
        return lines or [""]

    # Función: Formatea un dato antropométrico a un decimal o representa su ausencia.
    # Parámetros:
    #   value: Número que se formatea o convierte a unidades del dispositivo según el método.
    # Devuelve: Cadena numérica o guion.
    @staticmethod
    def _fmt_value(value):
        return "-" if value is None else f"{value:.1f}"

    # Función: Escala puntos del diseño base A4 a las unidades del dispositivo actual.
    # Parámetros:
    #   value: Número que se formatea o convierte a unidades del dispositivo según el método.
    # Devuelve: Número multiplicado por self.scale.
    def _u(self, value):
        return value * self.scale

    # Función: Convierte milímetros a puntos y después a la escala del dispositivo.
    # Parámetros:
    #   value: Longitud física en milímetros.
    # Devuelve: Longitud en unidades de dibujo.
    def _mm(self, value):
        return self._u(value * 72.0 / 25.4)
