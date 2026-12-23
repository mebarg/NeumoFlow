"""Progreso de la recuperación inicial de fichas de Breeze."""
import time

from PySide6.QtCore import QEventLoop, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout

from app import db


class DatabaseStartup(QThread):
    progress = Signal(str, int, int, int)

    # Función: Prepara la base fuera del hilo gráfico y conserva cualquier excepción para el diálogo.
    def run(self):
        self.error = None
        previous = None
        last_time = 0

        # Función: Limita la frecuencia de las señales de avance para evitar saturar la cola de Qt.
        def notify(stage, done, total, count):
            nonlocal previous, last_time
            now = time.monotonic()
            if stage != previous or done == total or now - last_time >= 0.08:
                previous, last_time = stage, now
                self.progress.emit(stage, done, total, count)

        try:
            # El hilo abre y cierra su propia conexión. Al regresar ya se confirmó la transacción.
            db.init_db(repair_breeze=True, progress=notify)
        except Exception as exc:
            self.error = exc


class RepairDialog(QDialog):
    # Función: Prepara los indicadores de avance de la revisión manual de Breeze.
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('NeumoFlow · Recuperación de fichas')
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)
        self.heading = QLabel()
        self.heading.setStyleSheet('font-size: 16px; font-weight: bold; color: #087f83')
        self.bar = QProgressBar()
        self.bar.setMinimumHeight(22)
        self.detail = QLabel()
        self.footer = QLabel('Mantené NeumoFlow abierto hasta que termine el proceso.')
        for widget in (self.heading, self.detail, self.bar, self.footer):
            layout.addWidget(widget)
        self.reviewed = self.count = 0

    # Función: Impide que Escape cierre el diálogo mientras el trabajador usa la base.
    def reject(self):
        # Escape no debe interrumpir la migración al iniciar.
        pass

    # Función: Actualiza el contador y la etapa con los datos recibidos del hilo de reparación.
    @Slot(str, int, int, int)
    def report(self, stage, done, total, count):
        self.count = count
        if stage == 'review':
            self.reviewed = done
            title = 'Revisando sexo y etnia de las fichas de Breeze'
            detail = f'Fichas revisadas {done} de {total}  ·  Para completar {count}'
        elif stage == 'backup':
            title = 'Creando copia de seguridad'
            detail = f'Fichas para completar {count}  ·  Respaldo {done * 100 // total} %' if total else 'Preparando el respaldo…'
        elif stage == 'save':
            title = 'Completando los datos faltantes'
            detail = f'Fichas procesadas {done} de {total}'
        else:
            title = 'Confirmando los cambios'
            detail = f'Fichas procesadas {count}'
        self.heading.setText(title)
        self.detail.setText(detail)
        self.bar.setRange(0, total)
        self.bar.setValue(done)
        if not self.isVisible():
            self.show()

    # Función: Muestra el resumen final antes del cierre automático del diálogo.
    def completed(self):
        self.heading.setText('Revisión finalizada')
        self.detail.setText(f'Fichas revisadas {self.reviewed}  ·  Fichas actualizadas {self.count}')
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.footer.setText('Abriendo NeumoFlow…')


# Función: Espera la preparación de la base atendiendo eventos de Qt y detiene el inicio si falla.
def initialize_database(parent):
    dialog = RepairDialog(parent)
    worker = DatabaseStartup()
    loop = QEventLoop()
    worker.progress.connect(dialog.report)
    worker.finished.connect(loop.quit)
    worker.start()
    loop.exec()
    worker.wait()
    if not worker.error and dialog.isVisible():
        dialog.completed()
        QTimer.singleShot(1800, loop.quit)
        loop.exec()
    dialog.hide()
    dialog.deleteLater()
    if worker.error:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(parent, 'NeumoFlow · Base de datos',
                             'No se pudo finalizar la preparación de la base. Revisá el espacio disponible '
                             'y los permisos de la carpeta de datos antes de volver a abrir NeumoFlow.\n'
                             + str(worker.error))
        raise SystemExit(1) from worker.error
