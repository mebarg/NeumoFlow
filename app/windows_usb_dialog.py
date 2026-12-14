"""Asistente USB sin consola: diagnostica primero y solo repara tras confirmación."""
from PySide6.QtCore import QProcess, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextEdit, QVBoxLayout

from app import windows_usb


class WindowsUSBDialog(QDialog):
    # Función: Crea el asistente e inicia una consulta CIM de solo lectura en un proceso separado.
    # Parámetros: parent: ventana que comprueba si sus workers ya liberaron USB; trace: fallo original.
    # Devuelve: None; ninguna apertura del diálogo cambia un controlador.
    def __init__(self, parent, trace=''):
        super().__init__(parent)
        self.setWindowTitle('Conexión CPFS/D · NeumoFlow')
        self.resize(670, 490)
        self.process = None
        self.mode = None
        self.diagnosis_result = None
        self.repaired = False
        self.restart_required = False
        self.timed_out = False
        self.trace = trace
        layout = QVBoxLayout(self)
        self.status = QLabel('Consultando el controlador USB de Windows…')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.details = QTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        buttons = QHBoxLayout()
        self.check = QPushButton('Volver a comprobar')
        self.check.clicked.connect(self.diagnose)
        self.copy = QPushButton('Copiar diagnóstico')
        self.copy.clicked.connect(self.copy_diagnosis)
        self.repair = QPushButton('Configurar para NeumoFlow…')
        self.repair.clicked.connect(self.configure)
        self.close_button = QPushButton('Cerrar')
        self.close_button.clicked.connect(self.reject)
        for button in (self.check, self.copy, self.repair, self.close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.diagnosis_timeout)
        self.diagnose()

    # Función: Ejecuta argumentos propios sin shell y conecta finalización/errores al asistente.
    # Parámetros: command: lista ejecutable/argumentos; mode: diagnose o repair.
    # Devuelve: None; bloquea acciones incompatibles mientras el proceso está activo.
    def start_process(self, command, mode):
        self.mode = mode
        self.timed_out = False
        process = self.process = QProcess(self)
        process.finished.connect(self.process_finished)
        process.errorOccurred.connect(self.process_error)
        self.check.setEnabled(False)
        self.repair.setEnabled(False)
        self.close_button.setEnabled(mode != 'repair')
        process.start(command[0], command[1:])
        if mode == 'diagnose':
            self.timer.start(15000)

    # Función: Repite el diagnóstico sin instalar, reclamar interfaces ni enviar comandos al CPFS/D.
    # Parámetros: ninguno; usa exclusivamente el script CIM fijo de windows_usb.
    # Devuelve: None; un fallo de consulta se presenta como desconocido, no como desconexión probada.
    def diagnose(self):
        if self.process is not None:
            return
        self.status.setText('Consultando el controlador USB de Windows…')
        self.start_process(windows_usb.powershell_command(windows_usb.DIAGNOSTIC_SCRIPT), 'diagnose')

    # Función: Interrumpe solo una consulta CIM que excedió el plazo, nunca una instalación elevada.
    # Parámetros: ninguno; usa el proceso diagnóstico activo.
    # Devuelve: None; process_finished informa que no hubo diagnóstico concluyente.
    def diagnosis_timeout(self):
        if self.process is not None and self.mode == 'diagnose':
            self.timed_out = True
            self.process.kill()

    # Función: Informa que PowerShell no pudo iniciarse; los demás errores llegan con finished.
    # Parámetros: error: QProcess.ProcessError emitido por Qt.
    # Devuelve: None; restaura los controles sin afirmar que se reparó el equipo.
    def process_error(self, error):
        if self.process is not None and error == QProcess.FailedToStart:
            message = self.process.errorString()
            self.finish_process()
            self.show_result({'status': 'unknown', 'error': message})

    # Función: Libera el proceso terminado y restablece controles del asistente.
    # Parámetros: ninguno; el proceso ya debe haber terminado o fallado al iniciar.
    # Devuelve: None; no habilita reparar sin un diagnóstico incompatible confirmado.
    def finish_process(self):
        self.timer.stop()
        process, self.process = self.process, None
        if process is not None:
            process.deleteLater()
        self.check.setEnabled(True)
        self.close_button.setEnabled(True)

    # Función: Procesa el resultado de CIM o de la instalación y comprueba otra vez tras una reparación.
    # Parámetros: code: código del proceso; exit_status: terminación normal o fallo de Qt.
    # Devuelve: None; 3010 requiere reinicio, 1223 indica UAC cancelado y no se declara éxito sin verificar.
    def process_finished(self, code, exit_status):
        if self.process is None:
            return
        output = bytes(self.process.readAllStandardOutput()).decode('utf-8', errors='replace')
        error = bytes(self.process.readAllStandardError()).decode('utf-8', errors='replace')
        mode = self.mode
        self.finish_process()
        if mode == 'diagnose':
            try:
                if self.timed_out:
                    raise ValueError('La consulta de Windows superó los 15 segundos.')
                if code or exit_status != QProcess.NormalExit:
                    raise ValueError(error.strip()[:1200] or 'No se pudo completar la consulta USB.')
                result = windows_usb.parse_diagnosis(output)
            except (ValueError, TypeError) as exc:
                result = {'status': 'unknown', 'error': str(exc)}
            self.show_result(result)
        elif code in (0, 3010) and exit_status == QProcess.NormalExit:
            self.repaired = True
            self.restart_required = code == 3010
            if self.restart_required:
                self.status.setText('Windows necesita reiniciarse para completar el cambio. Reiniciá antes de medir o calibrar.')
                self.repair.setEnabled(False)
            else:
                self.diagnose()
        else:
            self.status.setText('Se canceló el permiso de administrador. No se completó la configuración.' if code == 1223 else
                                'No se pudo completar la configuración. El detalle quedó en C:\\ProgramData\\Espirometro\\USB\\setup-usb.log. Volvé a comprobar el controlador.')

    # Función: Presenta estado y detalles y habilita configurar solo con un CPFS/D incompatible confirmado.
    # Parámetros: result: resultado clasificado o consulta desconocida.
    # Devuelve: None; un paquete ausente se explica sin descargar ni ejecutar herramientas externas.
    def show_result(self, result):
        self.diagnosis_result = result
        text = windows_usb.diagnosis_text(result)
        self.details.setPlainText(text)
        if self.restart_required:
            self.status.setText('Windows necesita reiniciarse para completar el cambio. Reiniciá antes de medir o calibrar.')
        else:
            self.status.setText('Conexión configurada. Cerrá este diálogo y volvé a iniciar la calibración o abrí la pestaña de medición.'
                                if self.repaired and result['status'] == 'compatible' else text.split('\n\n')[0])
        available = windows_usb.repair_files() is not None
        self.repair.setEnabled(result['status'] == 'incompatible' and available and not self.restart_required)
        if result['status'] == 'incompatible' and not available:
            self.details.append('\nFalta el paquete USB integrado. Instalá NeumoFlow con el instalador completo para configurar la conexión.')

    # Función: Exige sesión USB liberada y confirmación sobre Breeze antes de solicitar elevación UAC.
    # Parámetros: ninguno; consulta el diagnóstico vigente y los workers de la ventana propietaria.
    # Devuelve: None; cancelar no ejecuta el helper ni modifica controladores.
    def configure(self):
        if self.process is not None or not self.diagnosis_result or self.diagnosis_result['status'] != 'incompatible' or self.restart_required:
            return
        owner = self.parentWidget()
        if owner.worker is not None or owner.calibration_worker is not None:
            QMessageBox.information(self, 'Conexión USB', 'Esperá a que NeumoFlow termine de liberar la conexión y volvé a intentar.')
            return
        if QMessageBox.question(self, 'Configurar conexión CPFS/D', windows_usb.DRIVER_WARNING,
                               QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            command = windows_usb.repair_command()
        except FileNotFoundError as exc:
            QMessageBox.warning(self, 'Conexión USB', str(exc))
            return
        self.status.setText('Esperando permiso de Windows y configurando la conexión. Mantené conectado el CPFS/D.')
        self.start_process(command, 'repair')

    # Función: Copia únicamente el diagnóstico USB visible para permitir soporte a distancia.
    # Parámetros: ninguno; no consulta ni copia datos clínicos.
    # Devuelve: None; escribe texto en el portapapeles.
    def copy_diagnosis(self):
        QApplication.clipboard().setText(self.status.text() + '\n\n' + self.details.toPlainText() +
                                        ('\n\nFallo USB original:\n' + self.trace if self.trace else ''))

    # Función: Cierra la consulta de solo lectura o impide abandonar una instalación todavía activa.
    # Parámetros: ninguno; usa el modo y el proceso actual.
    # Devuelve: None; durante instalación mantiene el diálogo y el proceso vivos.
    def reject(self):
        if self.process is not None:
            if self.mode == 'repair':
                return
            self.process.kill()
            if not self.process.waitForFinished(1000):
                return
        super().reject()

    # Función: Aplica al cierre con X la misma protección que al botón Cerrar durante una instalación.
    # Parámetros: event: QCloseEvent de Qt.
    # Devuelve: None; no deja un proceso elevado ejecutándose con su asistente destruido.
    def closeEvent(self, event):
        if self.process is not None and self.mode == 'repair':
            event.ignore()
            return
        self.reject()
        event.accept()
