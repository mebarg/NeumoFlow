"""Non-blocking release checks and opt-in installer downloads."""
import json
from queue import Empty, Queue
from threading import Event, Thread
import time

from PySide6.QtCore import Qt, QTimer, QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout, QWidget)

from app import __version__, db, updates

DAY = 86400


def timestamp(key):
    try:
        return int(db.get_setting(key, '0'))
    except (TypeError, ValueError):
        return 0


def label(text):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setWordWrap(True)
    return widget


def run_task(queue, operation):
    try:
        queue.put(('done', operation()))
    except Exception:
        queue.put(('error', None))


class UpdatePanel(QWidget):
    def __init__(self, window, tabs):
        super().__init__()
        self.host = window
        self.tabs = tabs
        self.release = self.path = self.task = None
        self.queue = Queue()
        self.cancelled = Event()
        self.poll = QTimer(self, interval=150)
        self.poll.timeout.connect(self.receive)
        self.daily = QTimer(self, interval=60000)
        self.daily.timeout.connect(self.automatic)

        layout = QVBoxLayout(self)
        layout.addWidget(label(f'NeumoFlow · Versión instalada {__version__}'))
        self.auto = QCheckBox('Buscar actualizaciones automáticamente una vez al día')
        self.auto.setChecked(db.get_setting('updates_auto', '1') == '1')
        self.auto.toggled.connect(self.toggle)
        layout.addWidget(self.auto)
        layout.addWidget(label('La consulta se realiza en GitHub sin enviar datos de pacientes ni del espirómetro.'))
        self.check_button = QPushButton('Buscar actualizaciones')
        self.check_button.clicked.connect(self.check)
        layout.addWidget(self.check_button, alignment=Qt.AlignLeft)
        self.status = label('')
        layout.addWidget(self.status)
        self.details = QWidget()
        body = QVBoxLayout(self.details)
        body.setContentsMargins(0, 0, 0, 0)
        self.title = label('')
        body.addWidget(self.title)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        body.addWidget(self.notes)
        self.action = QPushButton('Descargar actualización')
        self.action.clicked.connect(self.download_or_open)
        body.addWidget(self.action, alignment=Qt.AlignLeft)
        self.details.hide()
        layout.addWidget(self.details, 1)

        self.badge = window.update_badge
        self.badge.clicked.connect(self.show_panel)
        self.banner = QWidget()
        row = QHBoxLayout(self.banner)
        row.setContentsMargins(0, 0, 0, 0)
        self.message = label('')
        row.addWidget(self.message, 1)
        for title, slot in [('Ver novedades', self.show_panel), ('Recordarme después', self.remind),
                            ('Omitir versión', self.skip)]:
            button = QPushButton(title)
            button.clicked.connect(slot)
            row.addWidget(button)
        self.banner.hide()
        window.patient_list_page.layout().insertWidget(0, self.banner)
        window.stack.currentChanged.connect(self.refresh_notice)

    def start(self):
        self.daily.start()
        QTimer.singleShot(2500, self, self.automatic)

    def stop(self):
        self.cancelled.set()
        self.daily.stop()
        self.poll.stop()

    def busy(self):
        return self.host.capture_active or self.host.calibration_worker is not None

    def toggle(self, enabled):
        db.set_setting('updates_auto', '1' if enabled else '0')
        self.refresh_notice()

    def automatic(self):
        if (self.cancelled.is_set() or self.busy() or self.task or not self.auto.isChecked()
                or self.host.stack.currentWidget() != self.host.patient_list_page):
            return
        elapsed = time.time() - timestamp('updates_last')
        if not 0 <= elapsed < DAY:
            self.check()
        elif not self.release and not self.status.text():
            try:
                self.display(updates.parse_release(json.loads(db.get_setting('updates_cache', ''))))
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
        self.refresh_notice()

    def display(self, release):
        if not updates.newer(release.version, __version__):
            self.release = self.path = None
            self.details.hide()
            self.status.setText('NeumoFlow está actualizado.')
        else:
            if release != self.release:
                self.path = None
                self.action.setText('Descargar actualización')
                self.status.clear()
            self.release = release
            self.title.setText(f'Nueva versión {release.version} · {release.filename} · {release.size/1048576:.1f} MiB')
            self.notes.setPlainText(release.notes)
            self.message.setText(f'Nueva versión de NeumoFlow disponible · v{release.version}')
            self.badge.setText(f'↑ v{release.version}')
            self.details.show()
        self.refresh_notice()

    def refresh_notice(self):
        visible = bool(self.release and self.auto.isChecked() and not self.busy()
                       and self.host.stack.currentWidget() == self.host.patient_list_page
                       and db.get_setting('updates_skip') != self.release.version
                       and (db.get_setting('updates_later') != self.release.version
                            or timestamp('updates_until') <= time.time()))
        self.banner.setVisible(visible)
        self.badge.setVisible(visible)

    def remind(self):
        db.set_setting('updates_later', self.release.version)
        db.set_setting('updates_until', str(int(time.time()) + DAY))
        self.refresh_notice()

    def skip(self):
        db.set_setting('updates_skip', self.release.version)
        self.refresh_notice()

    def show_panel(self):
        if not self.busy():
            self.host.stack.setCurrentWidget(self.host.settings_page)
            self.tabs.setCurrentWidget(self.page)

    def submit(self, task, operation):
        self.task = task
        self.check_button.setEnabled(False)
        self.action.setEnabled(False)
        Thread(target=run_task, args=(self.queue, operation), daemon=True).start()
        self.poll.start()

    def check(self):
        if self.task or self.busy():
            return
        db.set_setting('updates_last', str(int(time.time())))
        self.status.setText('Consultando GitHub…')
        self.submit('check', updates.latest)

    def download_or_open(self):
        if self.task or self.busy() or not self.release:
            return
        release, path = self.release, self.path
        if path:
            self.status.setText('Verificando el instalador…')
            self.submit('open', lambda: updates.verified(path, release))
            return
        folder = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        if not folder:
            self.status.setText('No se encontró la carpeta de descargas.')
            return
        queue, cancelled = self.queue, self.cancelled
        self.status.setText('Descargando…')
        self.submit('download', lambda: updates.download(release, folder,
                    lambda n: queue.put(('progress', n)), cancelled))

    def receive(self):
        if self.cancelled.is_set():
            return
        while True:
            try:
                kind, value = self.queue.get_nowait()
            except Empty:
                return
            if kind != 'progress':
                break
            self.status.setText(f'Descargando… {value} %')
        self.poll.stop()
        task, self.task = self.task, None
        self.check_button.setEnabled(True)
        self.action.setEnabled(True)
        if kind == 'error' or value is False:
            if task == 'check':
                self.status.setText('No se pudo consultar GitHub. Podés volver a intentar más tarde.')
            else:
                self.path = None
                self.action.setText('Descargar actualización')
                self.status.setText('No se pudo descargar o verificar el instalador. Volvé a descargarlo.')
        elif task == 'check':
            db.set_setting('updates_cache', json.dumps(value))
            self.status.setText(f'Instalador guardado en {self.path}' if self.path else '')
            self.display(updates.parse_release(value))
        elif task == 'download':
            self.path = value
            self.status.setText(f'SHA-256 verificado. Archivo guardado en {value}. '
                                'Cerrá NeumoFlow antes de completar la instalación.')
            self.action.setText('Abrir instalador')
        elif self.busy() or not self.isVisible():
            self.status.setText('Cuando termines, pulsá Abrir instalador de nuevo.')
        elif QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path))):
            self.status.setText('Cerrá NeumoFlow antes de completar la instalación.')
        else:
            self.status.setText(f'Abrí el instalador manualmente desde {self.path}.')
