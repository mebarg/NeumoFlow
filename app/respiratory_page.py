"""Guided SVC and MVV collection using the study's existing USB stream."""
import math

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,
                              QPushButton,QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QMessageBox,QApplication,QDialog,QStyle)
from app import db
from app.number_format import format_percent
from app.charts import CurveWidget, CURVE_COLORS
from app.ui_theme import role,PhaseSelector
from app.respiratory_measurements import tidal_baseline, estimate_svc_start
from app.respiratory_display import volume_time_curve, volume_sign,volume_guidance_curve
from app.devices.mir_messages import display_notice, measurement_notice, measurement_warnings


# Función: Comprueba el controlador guardado en el resultado, independiente del equipo actual.
def _spirobank(result):
    return (result.get('device') or {}).get('driver_id') == 'mir-spirobank-ii'


class RespiratoryPage(QWidget):
    # Función: Construye la pestaña SVC/MVV con selección de fase, controles, tabla y gráfico y
    #     conecta sus acciones al propietario.
    # Parámetros:
    #   window: MainWindow propietario de conexión, estudio actual, worker y sumario.
    #   kind: Tipo de pestaña: svc o mvv.
    # Devuelve: None; no inicia hardware por sí misma.
    def __init__(self, window, kind):
        super().__init__()
        self.window,self.kind=window,kind
        self.loading=False
        self.live_curve=[]
        self.marked=False
        self.mark_time=None
        self.baseline_cued=False
        self.plateau_cued=False
        self.device_profile_ready=False
        self.records=[]
        layout=QVBoxLayout(self)
        self.patient_label=window._patient_study_link()
        self.patient_data=role(QLabel(), 'muted')
        header=QHBoxLayout()
        header.addLayout(window._patient_heading(self.patient_label,self.patient_data),1)
        layout.addLayout(header)
        controls=QHBoxLayout()
        controls.addWidget(role(QLabel('Fase del estudio'),'muted'))
        self.phase=PhaseSelector();self.phase.addItem('PRE','pre');self.phase.addItem('POST','post')
        controls.addWidget(self.phase)
        self.phase.currentIndexChanged.connect(lambda _:window.set_study_phase(self.phase.currentData()))
        self.option=QComboBox()
        self.option.setProperty("referenceSelector",True)
        if kind=='svc':
            self.option.addItem('Capacidad vital espiratoria (EVC)', 'evc')
            self.option.addItem('Capacidad vital inspiratoria (IVC)', 'ivc')
        else:
            self.option.addItem('Intervalo de 12 segundos',12);self.option.addItem('Intervalo de 15 segundos',15)
        controls.addWidget(self.option);controls.addStretch()
        self.status=role(QLabel('Preparando conexión…'),'muted');controls.addWidget(self.status)
        layout.addLayout(controls)
        self.guide=QLabel(('Respiración tranquila → inspiración y espiración máximas lentas → finalizar. '
                          'IC y ERV requieren al menos tres respiraciones con nivel espiratorio estable.') if kind=='svc' else
                         ('Respiración preparatoria → comenzar intervalo → respirar profunda y rápidamente hasta la parada automática. '
                          'Finalizá antes con Espacio si es necesario. MVV puede causar mareo o fatiga; requiere supervisión.'))
        self.guide.setWordWrap(True);layout.addWidget(self.guide)
        self.option.currentIndexChanged.connect(self.update_guide)
        self.update_guide()
        self.chart=CurveWidget('volume_time');self.chart.configure_study_axes(6.,30. if kind=='svc' else 20.)
        self.table=QTableWidget(0,21 if kind=='svc' else 11)
        window._set_light_result_palette(self.table)
        self.table.setHorizontalHeaderLabels(['Hora','Fase','Incluir','SVC (L)','IC (L)','ERV (L)','VT (L)','Duración (s)','Predicho','% teo','z',
                                            'VE (L/min)','FR (min⁻¹)','TI (s)','TE (s)','VT/TI (L/s)','TI/Ttot','EVC (L)','IVC (L)','IRV (L)','Revisión'] if kind=='svc' else
                                            ['Hora','Fase','Incluir','MVV (L/min)','VT (L)','FR (min⁻¹)','Intervalo (s)','Predicho','% teo','z','Revisión'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(self.table.columnCount()-1,QHeaderView.Stretch)
        self.table.verticalHeader().hide();self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemChanged.connect(self.include_changed)
        self.table.itemSelectionChanged.connect(self.show_curves)
        layout.addWidget(self.table,1)
        self.chart_panel=window._chart_panel('Volumen / tiempo',self.chart,'Volumen en L · tiempo en s · espiración ↑ · inspiración ↓')
        layout.addWidget(self.chart_panel,1)
        self.repeatability=role(QLabel(),'muted');self.repeatability.setWordWrap(True);layout.addWidget(self.repeatability)
        buttons=QHBoxLayout()
        self.start=role(QPushButton('Iniciar maniobra'),'primary');self.start.clicked.connect(self.toggle)
        self.mark=QPushButton('Comenzar esfuerzo lento' if kind=='svc' else 'Comenzar intervalo MVV');self.mark.clicked.connect(self.mark_effort)
        self.mark.setVisible(kind == 'mvv')
        self.adjust_reference=QPushButton('Ajustar IC/ERV')
        self.adjust_reference.setVisible(kind=='svc')
        self.adjust_reference.clicked.connect(self.edit_reference)
        buttons.addWidget(self.adjust_reference)
        self.zero=QPushButton('Flujo cero');self.zero.clicked.connect(window.repeat_zero)
        self.remove=role(window._make_button('Borrar excluidas',QStyle.SP_TrashIcon),'danger')
        self.remove.clicked.connect(self.delete_excluded)
        self.start.setToolTip('Barra espaciadora: iniciar o finalizar la maniobra')
        buttons.addWidget(self.start);buttons.addWidget(self.mark);buttons.addWidget(self.zero)
        buttons.addWidget(self.remove)
        header.addLayout(buttons)
        self.shortcut=QShortcut(QKeySequence(Qt.Key_Space),self);self.shortcut.setAutoRepeat(False)
        self.shortcut.activated.connect(lambda:self.toggle() if self.start.isEnabled() else None)
        self.sync()

    # Función: Redacta las instrucciones según prueba y equipo, diferenciando finalización MVV
    #     nativa y marca de intervalo CPFS.
    # Parámetros:
    #   _: Argumentos de la señal Qt que este callback no utiliza.
    # Devuelve: None; modifica la guía de la pantalla.
    def update_guide(self,*_):
        if self.kind=='mvv':
            if self.window.driver_id in ('mir-minispir-ii','mir-spirobank-ii'):
                self.guide.setText('MIR · MVV. Iniciá la captura y respirá profunda y continuamente. El equipo finaliza automáticamente. Espacio interrumpe y guarda la curva incompleta, sin resultado MVV. Requiere supervisión.')
            else:
                self.guide.setText('Respiración preparatoria → comenzar intervalo → respirar profunda y rápidamente hasta la parada automática. Finalizá antes con Espacio si es necesario. MVV puede causar mareo o fatiga; requiere supervisión.')
            return
        if self.kind!='svc':return
        if self.window.driver_id == 'mir-spirobank-ii':
            self.guide.setText(
                'Esperá cuatro respiraciones consecutivas estables y «perfil listo». '
                'Hacé una maniobra lenta y completa. '
                '<b>EVC</b> inspirá al máximo y luego espirá a fondo. '
                '<b>IVC</b> espirá a fondo y luego inspirá al máximo. '
                'Final automático o con Espacio.')
            return
        self.guide.setText(('MIR · SVC. ' if self.window.driver_id in ('mir-minispir-ii','mir-spirobank-ii') else '')+
                           'Esperá cuatro respiraciones consecutivas estables'+
                           (' y «perfil listo» del equipo' if self.window.driver_id in ('mir-minispir-ii','mir-spirobank-ii') else '')+
                           ' → inspiración máxima y espiración lenta completa '+
                           '→ volver a respirar normalmente → finalizar con Espacio. '+
                           'Una sola SVC. '+('Los resultados son los calculados por el equipo.' if self.window.driver_id in ('mir-minispir-ii','mir-spirobank-ii') else
                           'El recorrido se detecta automáticamente. IC y ERV requieren la base estable.'))

    # Función: Solicita el protocolo SVC único con estimación automática de dirección.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Cadena auto.
    def svc_direction(self):
        return 'auto'

    # Función: Sincroniza opciones, disponibilidad de captura/ajuste y atajos con conexión, estudio,
    #     datos seleccionados y captura en curso.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ajustar una SVC guardada no depende de estar conectado.
    def sync(self):
        w=self.window
        mir_mvv=self.kind=='mvv' and w.driver_id in ('mir-minispir-ii','mir-spirobank-ii')
        if self.kind=='svc':
            self.option.hide()
            compact = w.driver_id == 'mir-spirobank-ii' or any(_spirobank(r['result']) for r in self.records)
            self.layout().setStretchFactor(self.chart_panel, 3 if compact else 1)
        self.mark.setVisible(self.kind=='mvv' and not mir_mvv)
        if self.kind=='mvv':
            native_records=bool(self.records) and all(
                (r['result'].get('device') or {}).get('driver_id') in ('mir-minispir-ii','mir-spirobank-ii','winspiro-volume')
                for r in self.records)
            for column in (4,5):
                self.table.setColumnHidden(column,mir_mvv or native_records)
            self.option.model().item(1).setEnabled(not mir_mvv)
            self.option.setItemText(0,'Automática del equipo' if mir_mvv else 'Intervalo de 12 segundos')
            if mir_mvv and self.option.currentData()!=12:self.option.setCurrentIndex(0)
        active=w.capture_active and getattr(w,'_capture_page',None) is self
        self.start.setText('Finalizar maniobra' if active else 'Iniciar maniobra')
        self.start.setEnabled(active or (not w.capture_active and w.device_ready and w.supports_measurement(self.kind)))
        self.mark.setEnabled(active and not self.marked)
        descriptor = w.selected_driver()
        self.zero.setEnabled(bool(descriptor and descriptor.can_zero) and not w.capture_active
                             and (w.device_ready or w.worker is None))
        self.phase.setEnabled(not w.capture_active);self.option.setEnabled(not w.capture_active)
        self.remove.setEnabled(not w.capture_active and any(not r['included'] for r in self.records))
        row=self.table.currentRow()
        self.adjust_reference.setEnabled(self.kind=='svc' and not w.capture_active and 0<=row<len(self.records) and self.records[row]['result'].get('svc') is not None)
        if w.capture_active:
            tip='Finalizá la maniobra para revisar los valores guardados.'
        elif not 0<=row<len(self.records):
            tip='Seleccioná una curva SVC guardada para ajustar IC/ERV. No requiere conectar el espirómetro.'
        elif self.records[row]['result'].get('svc') is None:
            tip='La captura no tiene una SVC válida para ajustar.'
        else:
            tip='Revisar y ajustar IC/ERV de la curva guardada. Disponible sin conectar el espirómetro.'
        self.adjust_reference.setToolTip(tip)
        self.update_guide()
        self.shortcut.setEnabled(w.stack.currentWidget() is self if hasattr(w,'stack') else False)

    # Función: Solicita iniciar la captura de esta prueba o detenerla si es la página que está
    #     adquiriendo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la adquisición real queda en el worker.
    def toggle(self):
        if self.window.capture_active:
            if self.window._capture_page is self:
                self.window.worker.stop();self.start.setEnabled(False)
                self.status.setText('Finalizando…')
        else:
            self.window.start_additional_capture(self)

    # Función: Marca una sola vez el comienzo de la ventana MVV cuando esta página está capturando.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; encola mark_effort y actualiza controles, sin recalcular un resultado nativo.
    def mark_effort(self):
        if self.kind == 'mvv' and self.window._capture_page is self and self.window.capture_active and not self.marked:
            self.window.worker.mark_effort();self.marked=True;self.mark.setEnabled(False)
            self.status.setText('Esfuerzo lento en curso' if self.kind=='svc' else 'Intervalo MVV en curso')

    # Función: Actualiza curva y guía de respiraciones estables/inicio/meseta, respetando la fuente
    #     temporal de cada controlador.
    # Parámetros:
    #   curve: Curva viva de tripletas (tiempo s, volumen nativo L, flujo L/s).
    # Devuelve: None; los avisos acústicos son orientación, no certificación de calidad.
    def progress(self,curve):
        self.live_curve=curve
        self.chart.set_curve(volume_time_curve(curve,self.window.driver_id))
        if self.kind=='mvv' and self.window.driver_id in ('mir-minispir-ii','mir-spirobank-ii'):
            self.status.setText(f'MIR MVV · curva {curve[-1][0]:.1f} s · finalización automática' if curve else 'MIR MVV')
            return
        if self.kind == 'svc' and self.window.driver_id in ('mir-minispir-ii','mir-spirobank-ii'):
            guidance=volume_guidance_curve(curve,self.window.driver_id)
            onset=estimate_svc_start(guidance,'auto')
            if onset:
                self.marked=True;self.mark_time=onset['time']
                self.status.setText('MIR SVC · esfuerzo lento · '+('perfil listo' if self.device_profile_ready else 'perfil del equipo pendiente'))
                return
            baseline=tidal_baseline(guidance)
            ready=baseline['baseline_stable'] and self.device_profile_ready
            if ready and not self.baseline_cued:QApplication.beep();self.baseline_cued=True
            elif not ready:self.baseline_cued=False
            stage=('perfil listo · comenzá el esfuerzo lento' if ready else
                   'perfil listo · seguí respirando hasta estabilizar' if self.device_profile_ready else
                   'esperando perfil listo del equipo')
            self.status.setText(f'MIR SVC · {baseline["stable_tidal_breaths"]}/4 respiraciones consecutivas estables · '+stage)
            return
        elapsed=curve[-1][0] if curve else 0.
        if self.kind == 'svc':
            onset = estimate_svc_start(curve, self.svc_direction())
            self.mark_time = onset['time'] if onset else None
            self.marked = onset is not None
            self.chart.set_time_markers([(self.mark_time, 'Inicio estimado')] if onset else [])
        if not self.marked and self.kind=='svc':
            baseline=tidal_baseline(curve)
            prepared=baseline['baseline_stable']
            if prepared and not self.baseline_cued:
                QApplication.beep();self.baseline_cued=True
            elif not prepared:self.baseline_cued=False
            self.status.setText(f'{elapsed:.1f} s · {baseline["stable_tidal_breaths"]}/4 respiraciones consecutivas estables · '+
                                ('realizá la inspiración y espiración completas' if prepared else 'seguí respirando normalmente hasta estabilizar'))
        elif self.kind=='mvv' and self.mark_time is not None:
            remaining=max(0.,self.option.currentData()-(elapsed-self.mark_time))
            self.status.setText(f'Intervalo MVV · faltan {remaining:.1f} s')
        else:
            self.status.setText(f'{elapsed:.1f} s · '+('inicio estimado' if self.marked else 'preparación'))
            if self.kind=='svc' and self.mark_time is not None and not self.plateau_cued:
                from app.respiratory_measurements import analyze_curve
                result=analyze_curve(curve,'svc',self.mark_time,self.svc_direction())
                if result.get('plateau'):
                    QApplication.beep();QApplication.beep();self.plateau_cued=True
                    self.status.setText('Meseta detectada · volver a respiración tranquila y finalizar')

    # Función: Consulta mediciones de la prueba, referencias y cabeceras; rellena tabla sin disparar
    #     escrituras de sus casillas y actualiza curvas/repetibilidad.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no consulta ni requiere hardware para revisar registros guardados.
    def load(self):
        w=self.window
        if w.current_session_id is None:return
        patient=db.get_patient(w.current_patient_id)
        self.patient_label.setText(f'{patient["first_name"]} {patient["last_name"]}')
        session=db.get_session(w.current_session_id)
        self.patient_data.setText(w._patient_header_details(patient, session))
        self.records=db.list_respiratory_measurements(w.current_session_id,self.kind)
        from app.reference_policy import EQUATIONS
        from app.reference_values import respiratory_references
        self.loading=True
        self.table.setRowCount(len(self.records))
        if self.kind == 'svc':
            sources = {_spirobank(record['result']) for record in self.records}
            title = 'Curva (s)' if sources == {True} else 'Curva/esfuerzo (s)' if True in sources else 'Duración (s)'
            self.table.horizontalHeaderItem(7).setText(title)
            for column,key in enumerate(('ve','respiratory_rate','ti','te','vt_ti','ti_ttot','evc','ivc','irv'),11):
                self.table.setColumnHidden(column,not any(r['result'].get(key) is not None for r in self.records))
        else:
            native=any((r['result'].get('device') or {}).get('driver_id') in ('mir-minispir-ii','mir-spirobank-ii','winspiro-volume') for r in self.records)
            self.table.horizontalHeaderItem(6).setText('Curva/intervalo (s)' if native else 'Intervalo (s)')
        # Función: Representa una magnitud respiratoria en la tabla sin cambiar el número
        #     almacenado.
        # Parámetros:
        #   value: Número clínico o None.
        # Devuelve: Texto con dos decimales o «–» si está ausente.
        def fmt(value):return '–' if value is None else f'{value:.2f}'
        for row,record in enumerate(self.records):
            r=record['result']
            values=[record['created_at'][11:19],record['phase'].upper(),'']
            spirobank_svc = self.kind == 'svc' and _spirobank(r)
            if self.kind=='svc':
                values += [fmt(r.get(k)) for k in ('svc','ic','erv','vt')]
                values.append(fmt(r.get('duration' if spirobank_svc else 'effort_duration')))
            else:values += [fmt(r.get(k)) for k in ('mvv','vt','frequency')]+[fmt(r.get('interval_seconds') if r.get('interval_seconds') is not None else r.get('curve_duration_s'))]
            refs=respiratory_references(patient,session,r)
            ref=refs.get(self.kind) or {}
            values += [format_percent(ref.get(k)) if k=='percent' else fmt(ref.get(k)) for k in ('predicted','percent','zscore')]
            if self.kind=='svc':
                values += [fmt(r.get(k)) for k in ('ve','respiratory_rate','ti','te','vt_ti','ti_ttot','evc','ivc','irv')]
            direction = r.get('direction','').upper() if self.kind=='svc' and r.get('protocol')!='svc-single-v1' else ''
            warnings = measurement_warnings(r)
            if spirobank_svc:
                # Keep specific alerts visible and put the full validation text in the tooltip.
                alerts = list(dict.fromkeys(msg for warning in warnings if (msg := measurement_notice(warning))))
                review = ' · '.join(filter(None, [direction, 'En validación', *alerts]))
            else:
                review = (direction+' · ' if direction else '') + ('; '.join(warnings) or ('Incluida' if record['included'] else 'No incluida'))
            values.append(review)
            for col,value in enumerate(values):
                item=QTableWidgetItem(value);item.setData(Qt.UserRole,record['id'])
                if col==2:
                    item.setFlags(item.flags()|Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked if record['included'] else Qt.Unchecked)
                if spirobank_svc and col == 7:
                    item.setToolTip('Duración de la curva completa, incluidas las respiraciones iniciales.')
                if spirobank_svc and col == self.table.columnCount()-1:
                    item.setToolTip('\n'.join(dict.fromkeys([*warnings, display_notice(r.get('validation_notice')) or review])))
                if self.kind=='mvv' and col==3 and r.get('mvv_estimate') is not None and r.get('mvv') is None:
                    item.setToolTip(f"Estimación provisional: {r['mvv_estimate']:.2f} L/min; intervalo incompleto, no se informa como MVV.")
                if col in (3,4,5):
                    metric=self.kind if col==3 else ('ic' if col==4 else 'erv') if self.kind=='svc' else None
                    detail=refs.get(metric) or {}
                    if detail:
                        item.setToolTip(EQUATIONS[detail['equation']]+f". Predicho: {fmt(detail.get('predicted'))}; %: {format_percent(detail.get('percent'))}; z: {fmt(detail.get('zscore'))}. "+detail.get('note',''))
                self.table.setItem(row,col,item)
                if self.kind=='mvv' and col==6 and r.get('curve_duration_s') is not None:
                    item.setToolTip('Duración de la curva muestreada del equipo; no se supone que sea su ventana de cálculo MVV.')
        self.loading=False
        self.show_curves();self.update_repeatability();self.sync()

    # Función: Refleja estados de captura y detecta el evento de perfil respiratorio MIR listo para
    #     actualizar la guía.
    # Parámetros:
    #   text: Mensaje de estado emitido por el driver/worker.
    # Devuelve: None.
    def driver_status(self, text):
        self.status.setText(text)
        if text == 'Capturando':
            self.device_profile_ready = False
        elif text.startswith('MIR SVC · perfil listo') and not self.device_profile_ready:
            self.device_profile_ready = True
            self.progress(self.live_curve)

    # Función: Valida que exista resultado principal antes de incluir la medición, persiste la
    #     casilla y refresca el sumario.
    # Parámetros:
    #   item: QTableWidgetItem de la casilla modificada, con ID de medición en UserRole.
    # Devuelve: None; revierte la vista si el operador intenta incluir una captura incompleta.
    def include_changed(self,item):
        if self.loading or item.column()!=2:return
        record=next(r for r in self.records if r['id']==item.data(Qt.UserRole))
        if item.checkState()==Qt.Checked and record['result'].get(self.kind) is None:
            QMessageBox.information(self,'Medición incompleta','Esta captura no tiene un resultado válido para incluir en el sumario.')
            self.load();return
        db.include_respiratory_measurement(item.data(Qt.UserRole),item.checkState()==Qt.Checked)
        self.load();self.window.refresh_summary_page()

    # Función: Abre el ajuste de una SVC seleccionada guardada, aplica solo si se acepta y comprueba
    #     que la medición no haya cambiado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; muestra errores de validación y refresca tabla/sumario tras guardar.
    def edit_reference(self):
        row=self.table.currentRow()
        if self.kind!='svc' or self.window.capture_active or not 0<=row<len(self.records):return
        record=self.records[row]
        from app.svc_reference_dialog import SvcReferenceDialog
        try:
            dialog=SvcReferenceDialog(record['result'],self)
        except ValueError as exc:
            QMessageBox.information(self,'Referencia IC/ERV',str(exc));return
        try:
            if dialog.exec()==QDialog.Accepted:
                db.adjust_svc_reference(record['id'],record['result'],dialog.reference_volume())
                self.load()
                selected=next(i for i,r in enumerate(self.records) if r['id']==record['id'])
                self.table.selectRow(selected)
                self.window.refresh_summary_page()
        except ValueError as exc:
            QMessageBox.warning(self,'Referencia IC/ERV',str(exc))
        finally:dialog.deleteLater()

    # Función: Muestra la curva seleccionada o todas, con signos visuales uniformes, marcas de
    #     inicio y niveles IC/ERV.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no cambia las coordenadas originales guardadas.
    def show_curves(self):
        row=self.table.currentRow()
        records=self.records if row<0 or row>=len(self.records) else [self.records[row]]
        self.chart.set_curves([volume_time_curve(r['result'].get('acq_curve',[]),
                              (r['result'].get('device') or {}).get('driver_id')) for r in records])
        if self.kind == 'svc':
            # Fit only saved Spirobank curves. Keep a stable range during live acquisition.
            fit = bool(self.chart.curves) and all(_spirobank(r['result']) for r in records)
            self.chart.auto_vertical = fit
            seconds = 30.
            if fit:
                end = max(curve[-1][0] for curve in self.chart.curves)
                seconds = max(5., 5. * math.ceil((end + .5) / 5.))
            self.chart.configure_study_axes(6., seconds)
        self.chart.set_time_markers([(r['result']['marker_time'],
                                     'Inicio estimado' if r['result'].get('marker_source') == 'automatic' else 'Inicio marcado')
                                    for r in records if r['result'].get('marker_time') is not None])
        levels=[]
        for r in records:
            reference=(r['result'].get('svc_reference_adjustment') or {}).get('reference_volume',r['result'].get('baseline_volume'))
            if type(reference) in (int,float):
                sign=volume_sign((r['result'].get('device') or {}).get('driver_id'))
                levels.append((sign*reference,'Referencia IC/ERV'))
        self.chart.set_reference_levels(levels if self.kind=='svc' else [])
        if hasattr(self,'adjust_reference'):self.sync()

    # Función: Resume incluidas y diferencias por fase/grupo, respetando EVC/IVC nativos y el
    #     protocolo único.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; actualiza texto orientativo sin cambiar inclusión.
    def update_repeatability(self):
        lines=[]
        for phase in ('pre','post'):
            key='svc' if self.kind=='svc' else 'mvv'
            records=[r for r in self.records if r['phase']==phase]
            groups={}
            if self.kind=='svc':
                for record in records:
                    result=record['result']
                    if result.get('protocol')=='svc-single-v1':
                        if result.get('svc') is not None:
                            group=groups.setdefault('svc',[])
                            if record['included']:group.append(result['svc'])
                        continue
                    native=(result.get('device') or {}).get('driver_id') in ('mir-minispir-ii','mir-spirobank-ii','winspiro-volume')
                    for direction in ('evc','ivc'):
                        value=result.get(direction) if native else result.get('svc') if result.get('direction','evc')==direction else None
                        if value is not None:
                            group=groups.setdefault(direction,[])
                            if record['included']:group.append(value)
                if not groups:groups['svc' if self.window.driver_id=='cpfs-d' else self.option.currentData()]=[]
            else:
                groups['']=[r['result'][key] for r in records if r['included'] and r['result'].get(key) is not None]
            for direction,raw_values in groups.items():
                values=sorted(raw_values,reverse=True)
                label=f'{phase.upper()} {direction.upper()}'.strip()
                text=f'{label}: {len(values)} incluidas (mínimo '+('3)' if self.kind=='svc' else '2)')
                if len(values)>=2:
                    delta=values[0]-values[1]
                    if self.kind=='svc':
                        from app.reference_values import age_years
                        from datetime import datetime
                        patient=db.get_patient(self.window.current_patient_id);session=db.get_session(self.window.current_session_id)
                        age=age_years(patient['birth_date'],datetime.fromisoformat(session['created_at']).date())
                        limit=min(.100 if age is not None and age<=6 else .150,.1*values[0]) if age is not None else None
                        text+=f' · diferencia {delta:.3f} L'+(f' · límite {limit:.3f} L' if limit is not None else ' · revisar edad')
                    else:text+=f' · diferencia {format_percent(delta/values[0]*100)}%'
                lines.append(text)
        self.repeatability.setText(' | '.join(lines)+' · Incluir exige revisar curvas y esfuerzo; no certifica calidad ATS/ERS.')

    # Función: Pide confirmación y borra solo las mediciones excluidas del tipo actual si no hay
    #     captura activa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; actualiza la tabla, el sumario y el número borrado.
    def delete_excluded(self):
        if self.window.capture_active or self.window.current_session_id is None:return
        if not any(not r['included'] for r in db.list_respiratory_measurements(self.window.current_session_id,self.kind)):return
        if QMessageBox.question(self,'Borrar maniobras','¿Desea borrar todas las maniobras no seleccionadas?',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:return
        deleted=db.delete_excluded_respiratory_measurements(self.window.current_session_id,self.kind)
        self.load();self.window.refresh_summary_page()
        self.status.setText(f'Maniobras borradas: {deleted}')
