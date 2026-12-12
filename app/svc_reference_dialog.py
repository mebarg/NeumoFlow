"""Optional graphical IC/ERV reference correction, independent from inclusion."""
import math
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QDoubleSpinBox,
                               QPushButton,QDialogButtonBox)
from app.charts import CurveWidget
from app.svc_reference import bounds, finite, native_values
from app.respiratory_display import volume_time_curve


class SvcReferenceDialog(QDialog):
    # Función: Valida la medición y presenta curva/nivel para repartir IC/ERV, distinguiendo
    #     volúmenes nativos del ajuste de línea CPFS.
    # Parámetros:
    #   result: Dict SVC guardado; el diálogo no lo escribe hasta que el llamador confirme.
    #   parent: QWidget o None; propietario Qt que controla la vida del objeto.
    # Devuelve: None; ValueError si la SVC no puede ajustarse.
    def __init__(self, result, parent=None):
        super().__init__(parent)
        self.low,self.high=bounds(result)
        self.native=native_values(result)
        self.setWindowTitle('Ajustar referencia IC/ERV')
        self.resize(900,560)
        layout=QVBoxLayout(self)
        help_text=QLabel('Hacé clic en la curva para ubicar el nivel espiratorio de las respiraciones normales, '
                         'o ajustá el valor. Solo cambian IC y ERV; la SVC total y la curva original se conservan.')
        help_text.setWordWrap(True);layout.addWidget(help_text)
        if self.native:
            help_text.setText('Revisá la curva y ajustá IC en el campo inferior. ERV se calcula como SVC − IC. '
                              'Se conserva la SVC del equipo, la curva original y un historial del ajuste. '
                              'Los puntos de la curva no definen exactamente los valores nativos; no se modifica su nivel gráficamente.')
        self.chart=CurveWidget('volume_time')
        curve=volume_time_curve(result['acq_curve'],(result.get('device') or {}).get('driver_id'))
        self.chart.configure_study_axes(max(1.,*(abs(p[1]) for p in curve)),max(10.,math.ceil(curve[-1][0])))
        self.chart.set_curve(curve)
        self.chart.reference_editable=not self.native
        if not self.native:self.chart.setCursor(Qt.CrossCursor)
        marker=result.get('marker_time')
        if finite(marker):self.chart.set_time_markers([(marker,'Inicio del esfuerzo')])
        layout.addWidget(self.chart,1)
        controls=QHBoxLayout();controls.addWidget(QLabel('IC (L)' if self.native else 'Nivel de referencia (L)'))
        self.level=QDoubleSpinBox();self.level.setDecimals(4);self.level.setSingleStep(.01)
        self.level.setRange(math.ceil(self.low*10000)/10000,math.floor(self.high*10000)/10000);controls.addWidget(self.level)
        self.restore=QPushButton('Valores originales del equipo' if self.native else 'Referencia automática')
        original=result.get('svc_reference_original') or result
        self.automatic=original.get('ic') if self.native else result.get('baseline_volume')
        self.restore.setEnabled(finite(self.automatic) and self.low<=self.automatic<=self.high)
        self.restore.clicked.connect(lambda:self.pick_level(self.automatic))
        controls.addWidget(self.restore);controls.addStretch();layout.addLayout(controls)
        self.values=QLabel();layout.addWidget(self.values)
        self.buttons=QDialogButtonBox(QDialogButtonBox.Save|QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Save).setText('Guardar ajuste')
        self.buttons.button(QDialogButtonBox.Cancel).setText('Cancelar')
        self.buttons.accepted.connect(self.accept);self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        reference=(result.get('svc_reference_adjustment') or {}).get('ic' if self.native else 'reference_volume',self.automatic)
        self.has_reference=finite(reference) and self.low<=reference<=self.high
        self.level.setValue(reference if self.has_reference else (self.low+self.high)/2)
        self.level.valueChanged.connect(self.update_preview)
        self.chart.referencePicked.connect(self.pick_level)
        self.update_preview(initial=True)

    # Función: Acota un volumen elegido con clic al intervalo válido y actualiza la
    #     previsualización.
    # Parámetros:
    #   value: Nivel propuesto por el gráfico en litros.
    # Devuelve: None.
    def pick_level(self, value):
        self.level.setValue(min(self.high,max(self.low,value)))
        self.update_preview()

    # Función: Muestra IC/ERV derivados del nivel y habilita Guardar solo cuando existe una
    #     referencia elegida.
    # Parámetros:
    #   initial: Bool; True permite mostrar el estado inicial sin inventar una elección nueva.
    #   _: Argumentos de la señal Qt que este callback no utiliza.
    # Devuelve: None; no persiste cambios.
    def update_preview(self,*_,initial=False):
        if not initial:self.has_reference=True
        value=self.level.value()
        self.chart.set_reference_levels([(value,'Referencia IC/ERV')] if self.has_reference and not self.native else [])
        self.values.setText(f'SVC: {self.high-self.low:.3f} L    IC: {value-self.low:.3f} L    ERV: {self.high-value:.3f} L'
                            if self.has_reference else 'Elegí el nivel de referencia para calcular IC y ERV.')
        self.buttons.button(QDialogButtonBox.Save).setEnabled(self.has_reference)

    # Función: Devuelve la elección actual del control numérico para que el llamador la valide y
    #     guarde.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Float en L: nivel CPFS o IC nativa según el perfil.
    def reference_volume(self):
        return self.level.value()
