"""Folder preview and versioned study export, using the shared light theme."""
from datetime import datetime
from time import monotonic

from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QCheckBox,
    QTextEdit, QFileDialog, QMessageBox, QProgressBar)
from app import study_transfer as transfer
from app.ui_theme import apply_theme, file_dialog, role
from app.ui_icons import set_button_icon
from PySide6.QtWidgets import QStyle


class Task(QThread):
    result = Signal(object)
    failure = Signal(str)
    progress = Signal(str, int, int, str)
    cancelled = Signal()

    # Función: Conserva el callable y la política de progreso de una operación de transferencia en
    #     QThread.
    # Parámetros:
    #   function: Callable de trabajo; recibe progress/cancelled solo cuando reporting=True.
    #   parent: QWidget o None; propietario Qt que controla la vida del objeto.
    #   reporting: Bool; indica que el trabajo acepta callbacks de avance y cancelación.
    # Devuelve: None; no ejecuta el trabajo hasta start/run.
    def __init__(self, function, parent, reporting=False):
        super().__init__(parent)
        self.function = function
        self.reporting = reporting
        self.last_progress = 0
        self.last_stage = None

    # Función: Emite avance al cambiar de etapa, terminar o transcurrir al menos 0,1 s para no
    #     saturar la interfaz.
    # Parámetros:
    #   stage: Nombre de la etapa de lectura/importación.
    #   done: Cantidad de elementos completados.
    #   total: Total previsto; cero indica progreso indeterminado.
    #   name: Archivo o estudio que se está procesando.
    # Devuelve: None; actualiza el reloj de última emisión.
    def report(self, stage, done, total, name):
        now = monotonic()
        if stage != self.last_stage or done == total or now-self.last_progress >= .1:
            self.progress.emit(stage, done, total, name)
            self.last_stage, self.last_progress = stage, now

    # Función: Ejecuta el callable y traduce resultado, cancelación o excepción a señales Qt.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no propaga excepciones al hilo gráfico.
    def run(self):
        try:
            result = self.function(self.report, self.isInterruptionRequested) if self.reporting else self.function()
            self.result.emit(result)
        except transfer.TransferCancelled:
            self.cancelled.emit()
        except Exception as exc:
            self.failure.emit(str(exc))


class TransferDialog(QDialog):
    # Función: Construye la selección de estudios para importar/exportar, con vista previa, revisión
    #     de identidades y progreso cancelable.
    # Parámetros:
    #   parent: QWidget o None; propietario Qt que controla la vida del objeto.
    #   exporting: Bool; True exporta paquetes .espiro, False prepara importación.
    # Devuelve: None; en exportación consulta candidatos al abrir.
    def __init__(self, parent=None, exporting=False):
        super().__init__(parent)
        self.exporting = exporting
        self.changed = False
        self.task = None
        self.items = []
        self.patient_choices = {}
        self.rendering = False
        self.cancel_render = False
        self.fill_timer = QTimer(self)
        self.fill_timer.timeout.connect(self.fill_batch)
        self.setWindowTitle('Exportar estudios' if exporting else 'Importar estudios')
        self.resize(1060, 660)
        apply_theme(self)
        layout = QVBoxLayout(self)
        intro = QLabel('Elegí los estudios que querés guardar en un archivo .espiro. Incluye pacientes, '
                       'resultados, curvas e informes para volver a importarlos en esta aplicación.' if exporting else
                       'Elegí una base Winspiro (.wdb/.wsp) o una carpeta con bases Winspiro, COW de Breeze (6.2 / 6.4.1) o paquetes .espiro. '
                       'Revisá la lista y seleccioná los estudios antes de importar. Se leen los archivos de esa carpeta, sin subcarpetas.')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        tools = QHBoxLayout()
        self.folder_button = QPushButton('Elegir carpeta…')
        set_button_icon(self.folder_button, QStyle.SP_DialogOpenButton)
        self.folder_button.clicked.connect(self.choose_folder)
        self.winspiro_button=QPushButton('Elegir base Winspiro…')
        set_button_icon(self.winspiro_button,QStyle.SP_DialogOpenButton)
        self.winspiro_button.clicked.connect(self.choose_winspiro)
        if not exporting:
            tools.addWidget(self.folder_button)
            tools.addWidget(self.winspiro_button)
        self.location = QLabel('')
        self.location.setWordWrap(True)
        tools.addWidget(self.location, 1)
        self.select_all = QPushButton('Seleccionar todos')
        self.select_none = QPushButton('Quitar selección')
        self.select_all.clicked.connect(lambda: self.select_rows(True))
        self.select_none.clicked.connect(lambda: self.select_rows(False))
        tools.addWidget(self.select_all)
        tools.addWidget(self.select_none)
        self.review_button=QPushButton('Revisar pacientes…')
        self.review_button.setVisible(not exporting)
        self.review_button.clicked.connect(lambda:self.review_patients())
        tools.addWidget(self.review_button)
        layout.addLayout(tools)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(['Elegir', 'Paciente', 'DNI / ID', 'Fecha del estudio', 'Maniobras', 'Formato', 'Estado', 'Archivo'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self.show_details)
        layout.addWidget(self.table, 1)
        self.replace_box = QCheckBox('Reemplazar los estudios duplicados seleccionados (se crea una copia de seguridad)')
        self.replace_box.setChecked(False)
        self.replace_box.toggled.connect(self.replacement_changed)
        if not exporting:
            layout.addWidget(self.replace_box)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.hide()
        self.cancel_button = QPushButton('Cancelar operación')
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self.cancel_operation)
        progress_row.addWidget(self.progress_bar, 1)
        progress_row.addWidget(self.cancel_button)
        layout.addLayout(progress_row)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(110)
        self.details.setPlaceholderText('Seleccioná una fila para ver los detalles y las observaciones.')
        layout.addWidget(self.details)
        footer = QHBoxLayout()
        self.close_button = QPushButton('Cerrar')
        self.close_button.clicked.connect(self.reject)
        self.action = role(QPushButton('Exportar seleccionados…' if exporting else 'Importar seleccionados'), 'primary')
        self.action.setEnabled(False)
        self.action.clicked.connect(self.execute)
        footer.addStretch()
        footer.addWidget(self.close_button)
        footer.addWidget(self.action)
        layout.addLayout(footer)
        if exporting:
            self.items = transfer.export_candidates()
            self.fill_table()

    # Función: Bloquea controles incompatibles mientras hay trabajo o renderizado y configura
    #     barra/cancelación.
    # Parámetros:
    #   busy: Bool; True indica tarea en curso.
    # Devuelve: None.
    def set_busy(self, busy):
        for widget in (self.action, self.folder_button, self.winspiro_button, self.select_all, self.select_none,
                       self.replace_box, self.close_button, self.table,self.review_button):
            widget.setEnabled(not busy)
        self.action.setEnabled(not busy and bool(self.items))
        self.progress_bar.setVisible(busy)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(True)

    # Función: Crea y conecta el hilo de transferencia a callbacks de resultado, error, avance y
    #     cierre y lo inicia.
    # Parámetros:
    #   function: Callable de trabajo; recibe progress/cancelled solo cuando reporting=True.
    #   callback: Callable que se invoca al completar el trabajo o la carga de vista previa.
    #   reporting: Bool; indica que el trabajo acepta callbacks de avance y cancelación.
    # Devuelve: None; deja controles en modo ocupado.
    def start_task(self, function, callback, reporting=False):
        self.task = Task(function, self, reporting)
        self.set_busy(True)
        self.progress_bar.setRange(0, 0)
        self.cancel_button.setVisible(reporting)
        self.task.result.connect(callback)
        self.task.failure.connect(self.failed)
        self.task.cancelled.connect(self.operation_cancelled)
        self.task.progress.connect(self.update_progress)
        self.task.finished.connect(self.task_finished)
        self.task.start()

    # Función: Elimina de forma diferida el hilo terminado y reactiva controles si no sigue
    #     rellenando la tabla.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def task_finished(self):
        task, self.task = self.task, None
        task.deleteLater()
        if not self.rendering:
            self.set_busy(False)

    # Función: Actualiza barra y texto de avance, incluidos el nombre del archivo actual y etapas
    #     indeterminadas.
    # Parámetros:
    #   stage: Nombre de la etapa de lectura/importación.
    #   done: Cantidad de elementos completados.
    #   total: Total previsto; cero indica progreso indeterminado.
    #   name: Archivo o estudio que se está procesando.
    # Devuelve: None.
    def update_progress(self, stage, done, total, name=''):
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)
        self.status.setText(f'{stage}: {done:,} de {total:,}' if total else stage+'…')
        if name:
            self.status.setText(self.status.text()+' · '+name)

    # Función: Solicita interrupción cooperativa del trabajo y/o de la vista previa, sin cerrar el
    #     diálogo mientras procesa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la transacción de importación hará rollback si corresponde.
    def cancel_operation(self):
        if self.task:
            self.task.requestInterruption()
        if self.rendering:
            self.cancel_render = True
        self.cancel_button.setEnabled(False)
        self.status.setText('Cancelando… se termina el archivo actual. Si se estaba importando, se revierten los cambios.')

    # Función: Informa que terminó una cancelación sin cambios guardados.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def operation_cancelled(self):
        self.status.setText('Operación cancelada. No se guardaron cambios.')

    # Función: Muestra el fallo de transferencia y deja visible que la operación no se completó.
    # Parámetros:
    #   message: Descripción textual de la excepción del trabajo.
    # Devuelve: None.
    def failed(self, message):
        self.status.setText('No se completó la operación.')
        QMessageBox.warning(self, self.windowTitle(), message)

    # Función: Permite cerrar el diálogo solo si no hay tarea ni renderizado activo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; ignora el cierre prematuro.
    def reject(self):
        if self.task is None and not self.rendering:
            super().reject()

    # Función: Evita destruir el diálogo/hilo durante una operación y delega el cierre cuando ya
    #     está inactivo.
    # Parámetros:
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: None; acepta o ignora el evento según su estado.
    def closeEvent(self, event):
        if self.task is not None or self.rendering:
            event.ignore()
        else:
            super().closeEvent(event)

    # Función: Abre el selector de carpeta de importación y, si se acepta, inicia la lectura de
    #     fuentes compatibles.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def choose_folder(self):
        dialog = file_dialog(self, 'Carpeta de estudios para importar', 'Estudios (*.cow *.espiro *.wdb *.wsp)')
        dialog.setFileMode(QFileDialog.Directory)
        dialog.setOption(QFileDialog.ShowDirsOnly, True)
        folder = dialog.selectedFiles()[0] if dialog.exec() == QDialog.Accepted else ''
        dialog.deleteLater()
        self.scan_location(folder)

    # Función: Abre un selector WDB/WSP y escanea la base elegida si no se cancela.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def choose_winspiro(self):
        dialog=file_dialog(self,'Base Winspiro para importar','Winspiro (*.wdb *.wsp)')
        dialog.setFileMode(QFileDialog.ExistingFile)
        path=dialog.selectedFiles()[0] if dialog.exec()==QDialog.Accepted else ''
        dialog.deleteLater()
        self.scan_location(path)

    # Función: Limpia el lote anterior y lanza lectura con almacenamiento temporal para mantener
    #     ligera la vista previa.
    # Parámetros:
    #   folder: Ruta de la carpeta de origen/destino de la operación.
    # Devuelve: None; no hace nada si la ruta es vacía.
    def scan_location(self,folder):
        if folder:
            self.items = []
            self.patient_choices = {}
            self.errors = []
            self.table.setRowCount(0)
            self.location.setText(folder)
            self.status.setText('Leyendo archivos y comprobando duplicados…')
            self.details.clear()
            self.start_task(lambda progress, cancelled: transfer.scan_folder(folder, progress, cancelled, spool=True),
                            self.scanned, reporting=True)

    # Función: Recibe el lote leído y sus observaciones y comienza a rellenar la tabla.
    # Parámetros:
    #   result: Tupla (lista de estudios, lista de errores por archivo).
    # Devuelve: None.
    def scanned(self, result):
        self.items, self.errors = result
        self.fill_table(self.scan_complete)

    # Función: Presenta hasta 200 observaciones y el conteo total de archivos/sesiones omitidos al
    #     terminar la vista previa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; conserva detalle adicional en tooltip.
    def scan_complete(self):
        self.status.setToolTip('')
        messages = '\n'.join(f'{name}: {error}' for name, error in self.errors[:200])
        if len(self.errors) > 200:
            messages += f'\nSe muestran las primeras 200 observaciones de {len(self.errors)}.'
        self.details.setPlainText(messages)
        if self.errors:
            # Keep errors visible after selecting a row as well.
            self.status.setToolTip(messages)
            self.status.setText(self.status.text()+f' {len(self.errors)} observaciones de archivos o sesiones; detalles debajo.')

    # Función: Prepara la tabla y su estado de selección y la rellena de inmediato o por lotes
    #     cuando hay muchos estudios.
    # Parámetros:
    #   callback: Callable que se invoca al completar el trabajo o la carga de vista previa.
    # Devuelve: None; invoca callback cuando se haya terminado.
    def fill_table(self, callback=None):
        self.fill_callback = callback
        self.fill_index = 0
        self.cancel_render = False
        self.rendering = True
        self.table.clearContents()
        self.table.setRowCount(len(self.items))
        self.set_busy(True)
        if len(self.items) > 200:
            self.fill_timer.start(0)
        else:
            self.fill_batch()

    # Función: Añade hasta cien filas por paso, aplica fechas DD/MM/YYYY HH:MM y estados de
    #     duplicado sin bloquear un lote grande.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; permite cancelar la vista previa y conserva la selección revisada.
    def fill_batch(self):
        if self.cancel_render:
            self.fill_timer.stop()
            self.items = []
            self.table.setRowCount(0)
            self.rendering = False
            self.status.setText('Vista previa cancelada. Los archivos originales se conservan.')
            if self.task is None:
                self.set_busy(False)
            return
        end = min(self.fill_index+100, len(self.items))
        self.table.setUpdatesEnabled(False)
        self.table.blockSignals(True)
        for i in range(self.fill_index, end):
            item = self.items[i]
            if self.exporting:
                values = ['', f"{item['last_name']}, {item['first_name']}", item['dni'] or '',
                          item['created_at'], str(item['maneuver_count']), 'Espirometría', 'Disponible', '']
                duplicate = False
            else:
                values = ['', f"{item.patient['last_name']}, {item.patient['first_name']}", item.patient['dni'] or '',
                          item.session['created_at'], str(item.maneuver_count if isinstance(item, transfer.StoredStudy)
                                                         else len(item.maneuvers)+len(item.respiratory)),
                          'Breeze COW' if item.filename.lower().endswith('.cow') else
                          'Winspiro' if item.filename.lower().endswith(('.wdb','.wsp')) else '.espiro',
                          self.import_state(item), item.filename]
                duplicate = bool(item.duplicate_id)
            try:
                values[3] = datetime.fromisoformat(values[3]).strftime('%d/%m/%Y %H:%M')
            except (TypeError, ValueError):
                pass
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                if j == 0:
                    cell.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
                    checked = Qt.Checked if self.exporting else getattr(self, 'saved_checks', {}).get(item.uid, Qt.Checked)
                    cell.setCheckState(Qt.Unchecked if duplicate else checked)
                self.table.setItem(i, j, cell)
        self.table.blockSignals(False)
        self.table.setUpdatesEnabled(True)
        self.fill_index = end
        self.update_progress('Preparando lista de estudios', end, len(self.items))
        if end < len(self.items):
            if not self.fill_timer.isActive():
                self.fill_timer.start(0)
            return
        self.fill_timer.stop()
        self.rendering = False
        self.__dict__.pop('saved_checks', None)
        duplicates = 0 if self.exporting else sum(bool(s.duplicate_id) for s in self.items)
        self.status.setText(f'{len(self.items)} estudios disponibles.' +
                            (f' {duplicates} duplicados: no se reemplazan salvo que actives la opción y selecciones sus filas.' if duplicates else ''))
        self.action.setEnabled(bool(self.items) and self.task is None)
        if self.fill_callback:
            self.fill_callback()
        if self.task is None:
            self.set_busy(False)

    # Función: Marca o desmarca las casillas de todos los estudios de la tabla.
    # Parámetros:
    #   checked: Bool de selección masiva.
    # Devuelve: None.
    def select_rows(self, checked):
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)

    # Función: Actualiza los rótulos de duplicados al permitir reemplazos, sin seleccionar ninguno
    #     automáticamente.
    # Parámetros:
    #   enabled: Bool emitido por la casilla; la función consulta el estado actual del control.
    # Devuelve: None.
    def replacement_changed(self, enabled):
        # No implicit selection of duplicates: replacement needs the option AND the row.
        for i, item in enumerate(self.items):
            if not self.exporting and item.duplicate_id:
                self.table.item(i, 6).setText(self.import_state(item))

    # Función: Describe si una entrada es nueva, duplicada o requiere revisión de paciente según las
    #     decisiones actuales.
    # Parámetros:
    #   item: Study/StoredStudy de la vista previa, con duplicate_id y patient_review.
    # Devuelve: Cadena de estado para la fila.
    def import_state(self,item):
        if item.patient_review.get('required') and item.patient['transfer_uid'] not in self.patient_choices:
            return 'Revisar paciente'
        state=('Duplicado · reemplazable' if self.replace_box.isChecked() else 'Duplicado · se omite') if item.duplicate_id else 'Nuevo'
        if item.patient['transfer_uid'] in self.patient_choices:state+=' · paciente revisado'
        return state

    # Función: Revisa identidades de estudios seleccionados y conserva asociaciones/omisiones
    #     explícitas antes de importar, revalidando duplicados.
    # Parámetros:
    #   required_only: Bool; True abre solo decisiones obligatorias aún pendientes.
    # Devuelve: Bool; False si se cancela o falla una revisión, True si puede seguir.
    def review_patients(self,required_only=False):
        from app.import_identity import PatientIndex,batch_conflicts
        from app.import_patient_dialog import ImportPatientDialog
        selected=[item for i,item in enumerate(self.items) if self.table.item(i,0).checkState()==Qt.Checked]
        if not selected:
            QMessageBox.information(self,self.windowTitle(),'Seleccioná los estudios cuyos pacientes querés revisar.');return False
        with transfer.db.connect() as conn:index=PatientIndex(conn)
        conflicts=batch_conflicts(selected)
        groups={}
        for item in selected:groups.setdefault(item.patient['transfer_uid'],[]).append(item)
        choices=dict(self.patient_choices);omitted=set();duplicates={}
        reviewed=0
        for uid,items in groups.items():
            review=index.review(items[0].patient)
            if uid in conflicts:review.update(required=True,error=conflicts[uid],batch_conflict=True)
            if items[0].patient_review.get('error'):
                review.update(required=True,error=items[0].patient_review['error'])
            if required_only and (not review['required'] or uid in choices):continue
            if not required_only and not review['required'] and not review['candidates']:continue
            dialog=ImportPatientDialog(items[0].patient,review,self,len(items))
            try:
                if dialog.exec()!=QDialog.Accepted:return False
                reviewed+=1
                if dialog.omit:omitted.add(uid);continue
                choice=dialog.choice
                with transfer.db.connect() as conn:
                    for item in self.items:
                        if item.patient['transfer_uid']==uid:
                            duplicates[item.uid]=transfer._duplicate(conn,item,choice)
                choices[uid]=choice
            except transfer.TransferError as exc:
                QMessageBox.information(self,'Revisar paciente',str(exc));return False
            finally:dialog.deleteLater()
        self.patient_choices=choices
        for row,item in enumerate(self.items):
            if item.patient['transfer_uid'] in omitted:self.table.item(row,0).setCheckState(Qt.Unchecked)
            if item.uid in duplicates:
                if duplicates[item.uid] and not item.duplicate_id:self.table.item(row,0).setCheckState(Qt.Unchecked)
                item.duplicate_id=duplicates[item.uid]
            self.table.item(row,6).setText(self.import_state(item))
        if not required_only and not reviewed:
            QMessageBox.information(self,'Revisar pacientes','No se encontraron coincidencias con las fichas existentes entre los estudios seleccionados.')
        self.show_details()
        return True

    # Función: Materializa solo la entrada seleccionada y muestra tipos, incluidas, advertencias y
    #     ficha destino prevista.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no actúa en exportación o mientras se rellena la tabla.
    def show_details(self):
        if self.rendering:
            return
        row = self.table.currentRow()
        if self.exporting or not 0 <= row < len(self.items):
            return
        item = transfer.materialize(self.items[row])
        text = [item.filename, f"{len(item.maneuvers)} FVC, {len(item.respiratory)} SVC/MVV; "
                f"{sum(m['accepted'] for m in item.maneuvers)+sum(m['included'] for m in item.respiratory)} maniobras incluidas al importar."] + item.warnings
        if item.duplicate_id:
            text.append('Reemplazar sustituye las maniobras y el informe de este estudio. La ficha personal existente se conserva.')
        choice=self.patient_choices.get(item.patient['transfer_uid'])
        if choice:
            if choice.get('patient_id'):
                from app.import_identity import patient_label
                target=transfer.db.get_patient(choice['patient_id'])
                text.append('Destino elegido: '+(patient_label(dict(target)) if target else 'Ficha eliminada; volvé a revisar el paciente.'))
            else:text.append('Destino elegido: ficha nueva · DNI: '+(choice.get('dni') or 'sin DNI'))
        elif self.items[row].patient_review.get('required'):
            text.append('Posible paciente duplicado: requiere revisión antes de importar.')
        if getattr(self, 'errors', []):
            text += ['', 'Archivos omitidos / observaciones (hasta 200):'] + [f'{name}: {message}' for name, message in self.errors[:200]]
        self.details.setPlainText('\n'.join(text))

    # Función: Valida la selección y abre destino .espiro o revisa pacientes antes de lanzar la
    #     transacción de importación.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; cancelación del selector/revisión no escribe un paquete ni importa estudios.
    def execute(self):
        selected = [item for i, item in enumerate(self.items) if self.table.item(i, 0).checkState() == Qt.Checked]
        if not selected:
            QMessageBox.information(self, self.windowTitle(), 'Seleccioná al menos un estudio.')
            return
        if self.exporting:
            dialog = file_dialog(self, 'Exportar estudios', 'Estudios Espirometría (*.espiro)',
                                 'estudios_'+datetime.now().strftime('%Y%m%d_%H%M')+'.espiro', save=True)
            path = dialog.selectedFiles()[0] if dialog.exec() == QDialog.Accepted else ''
            dialog.deleteLater()
            if not path:
                return
            if not path.lower().endswith('.espiro'):
                path += '.espiro'
            self.status.setText('Exportando y verificando el paquete…')
            self.start_task(lambda: (transfer.export_studies(path, [s['id'] for s in selected]), path), self.exported)
        else:
            if not self.review_patients(required_only=True):return
            selected=[item for i,item in enumerate(self.items) if self.table.item(i,0).checkState()==Qt.Checked]
            if not selected:
                self.status.setText('No quedan estudios seleccionados para importar.');return
            replace = self.replace_box.isChecked()
            self.status.setText('Importando estudios…')
            self.start_task(lambda progress, cancelled: transfer.import_studies(selected, replace=replace,
                            progress=progress, cancelled=cancelled,patient_choices=dict(self.patient_choices)), self.imported, reporting=True)

    # Función: Confirma número de estudios exportados/verificados y muestra la ruta de destino.
    # Parámetros:
    #   result: Tupla (cantidad exportada, ruta textual del paquete).
    # Devuelve: None.
    def exported(self, result):
        count, path = result
        self.status.setText(f'{count} estudios exportados y verificados.')
        self.details.setPlainText('Archivo guardado:\n'+path)

    # Función: Conserva decisiones de selección, marca las entradas ya importadas como duplicados y
    #     refresca el lote tras la transacción confirmada.
    # Parámetros:
    #   result: Dict imported/skipped/replaced/backup/session_ids devuelto por import_studies.
    # Devuelve: None.
    def imported(self, result):
        self.changed |= bool(result['imported'])
        self.saved_checks = {item.uid: self.table.item(i, 0).checkState()
                             for i, item in enumerate(self.items)}
        for item in self.items:
            item.duplicate_id = result['session_ids'].get(item.uid, item.duplicate_id)
        self.fill_table(lambda: self.import_complete(result))
        self.cancel_button.hide()  # The transaction has already committed.

    # Función: Presenta los conteos finales de importación y la ruta de respaldo si se reemplazaron
    #     registros.
    # Parámetros:
    #   result: Resumen de la transacción con contadores y backup opcional.
    # Devuelve: None.
    def import_complete(self, result):
        self.status.setText(f"Importados: {result['imported']}. Reemplazados: {result['replaced']}. Omitidos: {result['skipped']}.")
        self.details.setPlainText('Copia de seguridad: '+result['backup'] if result['backup'] else 'Importación terminada. Los archivos originales se conservan.')
        self.action.setText('Importación terminada')
