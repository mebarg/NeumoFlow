import json
import math
import sys
import time
from pathlib import Path
from app.breeze_references import REFERENCE_NOTE
from app.reference_policy import (FVC_PARAMETERS, PARAMETERS, EQUATIONS, SUPPORTED, RECOMMENDED, LEGACY, SETTING, NHANES,
                                  configured_selection, reference_label, reference_description)
from app.reference_values import respiratory_references, respiratory_predicted
from app.predicted_curve import flow_volume_reference, LABEL as PREDICTED_CURVE_LABEL
from app.about import about_html
from app import report_signature
from app.fvc_display import validation_notices, display_curves, respiratory_validation_notices
from app.respiratory_display import volume_time_curve as respiratory_display_curve, volume_sign
from app.report_metadata import equipment_label, SPIROBANK_EXTRA, spirobank_number
from app import __version__
from app.number_format import format_bmi, format_percent
from app.patient_model import PatientModel
from app.devices.discovery import USBDiscoveryThread
from app.devices.mir_messages import display_notice
from app.fvc_quality import (processing as quality_processing, quality_text, metric_eligible, plot_regions, visible_notices)
from datetime import datetime

from PySide6.QtCore import QByteArray, QMarginsF, QRectF, QThread, Qt, QTimer, QSignalBlocker, QEvent
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QImageReader, QPixmap, QKeySequence, QPageLayout, QPainter, QPageSize, QPalette, QPdfWriter, QShortcut, QTextBlockFormat, QTextCharFormat, QTextCursor
from PySide6.QtPrintSupport import QPrintPreviewDialog, QPrinter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QComboBox,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStyle,
    QTabWidget,
    QTableWidget,
    QTableView,
    QTableWidgetItem,
    QTextEdit,
    QTextBrowser,
    QSpinBox,
    QSplitter,
    QScrollArea,
    QSizePolicy,
    QGridLayout,
    QVBoxLayout,
    QWidget,
)

from app import db
from app.transfer_dialog import TransferDialog
from app.charts import CURVE_COLORS, CurveWidget, ZScoreWidget
from app.reference_values import ETHNICITY_LABELS, gli2012_for_maneuver, gli2012_predicted
from app.report import SpirometryReportRenderer
from app import spirometry
from app.devices import (DEFAULT_DRIVER, SETTING as DEVICE_SETTING, available_drivers,
                         create_driver, driver_descriptor)
from app.workers import CalibrationSessionWorker, StudySessionWorker
from app.interpretation import generate_report
from app.ui_icons import set_button_icon, refresh_button_icon
from app.branding import APP_NAME, app_icon
from app.ui_theme import PatientStudyLink, PhaseSelector, StatusLabel, PhaseTableDelegate, ResultTableDelegate, apply_theme, role, repolish, file_dialog, install_dialog_theme


class MainWindow(QMainWindow):
    # Función: Inicializa SQLite/configuración, crea páginas y estado de adquisición, carga
    #     pacientes y activa detección USB periódica sin abrir hardware en el constructor.
    # Parámetros:
    #   repair_breeze: Solicitud manual de recuperación de fichas de Breeze.
    # Devuelve: None; deja la aplicación en la lista de pacientes.
    def __init__(self, *, repair_breeze=False):
        super().__init__()
        self.setWindowTitle(APP_NAME + " · CPFS/D")
        self.setWindowIcon(app_icon())
        apply_theme(self)
        install_dialog_theme(self)

        self.current_patient_id = None
        self.editing_patient_id = None
        self.current_session_id = None
        self.current_samples = None
        self.current_params = None
        self.study_curves = []
        self.study_curve_colors = []
        self.maneuver_curves = {}
        self.maneuver_volume_time_curves = {}
        self.study_volume_time_curves = []
        self.study_volume_time_colors = []
        self.maneuver_selected = {}
        self.maneuver_phase = {}
        self.updating_maneuver_table = False
        self.predicted_values = None
        self.current_phase = "pre"
        self.thread = None
        self.worker = None
        self.device_ready = False
        self.capture_active = False
        self._capture_page = None
        self._device_requested = False
        self._usb_snapshot=()
        self._usb_last_attempt=None
        self._usb_pending_driver=None
        self._usb_scanner=None
        self._usb_closing=False
        self._device_study_id = None
        self._pending_calibration_start = False
        self.maneuver_started_at = None
        self._fvc_end_cued = False
        self.calibration_thread = None
        self.calibration_worker = None
        self.calibration_strokes = []
        self.live_calibration_curve = []
        self._last_quality_ready = {}

        if repair_breeze:
            from app.database_startup import initialize_database
            initialize_database(self)
        else:
            db.init_db()
        self.spirobank_bt = sys.platform.startswith(('linux', 'win32')) and db.get_setting('spirobank_transport', 'usb') == 'bluetooth'
        self.driver_id = db.get_setting(DEVICE_SETTING, DEFAULT_DRIVER) or DEFAULT_DRIVER
        self._build_ui()
        self.sync_driver_ui()
        self.stack.currentChanged.connect(self.study_screen_changed)
        self.stack.currentChanged.connect(self.update_navigation)
        self.refresh_patients()
        self.show_patients()
        available = self.screen().availableGeometry()
        self.resize(min(1280, available.width() - 24), min(840, available.height() - 48))
        self.usb_detection_timer=QTimer(self)
        self.usb_detection_timer.setInterval(1500)
        self.usb_detection_timer.timeout.connect(self.poll_usb_devices)
        self.usb_detection_timer.start()

    # Función: Lanza enumeración USB en un hilo solo si la ventana está visible, no se está cerrando
    #     y no hay captura/calibración/enumeración activa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no bloquea la interfaz ni envía comandos al equipo.
    def poll_usb_devices(self):
        if self._usb_closing or getattr(self, '_usb_diagnostic_active', False) or not self.isVisible() or self._usb_scanner is not None or self.capture_active or self.calibration_worker is not None:return
        scanner=USBDiscoveryThread(self);self._usb_scanner=scanner
        scanner.detected.connect(self.usb_devices_detected)
        scanner.finished.connect(self.usb_discovery_finished)
        scanner.start()

    # Función: Libera la referencia al enumerador terminado y programa su eliminación Qt.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def usb_discovery_finished(self):
        scanner=self._usb_scanner;self._usb_scanner=None
        if scanner is not None:scanner.deleteLater()

    # Función: Actualiza la instantánea USB y selecciona/prepara un equipo inequívoco, conservando
    #     el elegido si hay varios y aplazando cambios con worker activo.
    # Parámetros:
    #   devices: Iterable de IDs de drivers detectados, incluidos repetidos cuando hay varios del
    #     mismo modelo.
    #   force: Bool; permite reintentar preparación aunque la instantánea no haya cambiado.
    # Devuelve: None; puede cerrar una sesión previa ante desconexión o cambio de driver.
    def usb_devices_detected(self,devices,force=False):
        if self._usb_closing or getattr(self, '_usb_diagnostic_active', False):return
        devices=tuple(devices);self._usb_snapshot=devices
        if self.using_bluetooth():return
        if self.capture_active or self.calibration_worker is not None:return
        target=self.driver_id if devices.count(self.driver_id)==1 else devices[0] if len(devices)==1 else None
        if target is None:
            self._usb_pending_driver=None;self._usb_last_attempt=None
            if self.worker is not None and self.driver_id not in devices:
                self.study_device_disconnected('Equipo desconectado · Conectalo por USB')
                self.worker.shutdown()
            self.update_device_indicator();return
        if self.worker is not None:
            if target!=self.driver_id:
                self._usb_pending_driver=target;self._device_requested=False;self.device_ready=False
                self.maneuver_button.setEnabled(False)
                for page in (self.svc_page,self.mvv_page):page.sync()
                self.worker.shutdown()
            return
        changed=target!=self.driver_id
        if changed:self.driver_combo.setCurrentIndex(self.driver_combo.findData(target))
        self._usb_pending_driver=None
        on_study=self.current_session_id is not None and self.stack.currentWidget() in (self.measurement_page,self.svc_page,self.mvv_page,self.summary_page)
        if on_study and (force or changed or self._usb_last_attempt!=devices):
            self._usb_last_attempt=devices;self._device_requested=True
            self.ensure_study_device()
        self.update_device_indicator()

    # Función: Ajusta alturas mínimas de gráficos al tamaño disponible y vuelve a distribuir el
    #     sumario.
    # Parámetros:
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: None; mantiene las curvas y sus datos intactos.
    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, 'mvv_page'):
            return
        chart_height = 140 if self.height() < 760 else 180
        for chart in (self.flow_volume_chart, self.volume_time_chart,
                      self.svc_page.chart, self.mvv_page.chart):
            chart.setMinimumHeight((200 if self.height()<760 else 260)
                                   if chart in (self.flow_volume_chart,self.volume_time_chart) else chart_height)
        self._layout_summary_charts()

    # Función: Adapta el sumario y la configuración del informe al ancho disponible.
    # Parámetros:
    #   watched: QObject observado; se comprueba si es el viewport del sumario.
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: Bool devuelto por el filtro base.
    def eventFilter(self, watched, event):
        if (hasattr(self,'summary_scroll') and watched is self.summary_scroll.viewport() and
                event.type()==QEvent.Resize):
            QTimer.singleShot(0,self._layout_summary_charts)
        if (event.type() == QEvent.Resize and hasattr(self, 'report_scroll')
                and watched is self.report_scroll.viewport()):
            wide = event.size().width() >= self.report_columns_min_width
            self.report_columns.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
        if event.type() == QEvent.Resize:
            for viewport, columns, threshold in getattr(self, '_settings_columns', ()):
                if watched is viewport:
                    wide = event.size().width() >= threshold
                    columns.setDirection(QBoxLayout.LeftToRight if wide else QBoxLayout.TopToBottom)
                    break
        return super().eventFilter(watched,event)

    # Función: Distribuye tabla/z-scores y gráficos según ancho/alto disponible, reserva controles
    #     de informe y adapta filas sin deformar sus coordenadas.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; modifica solo geometría/visibilidad de widgets.
    def _layout_summary_charts(self):
        if not hasattr(self,'summary_report_controls'):return
        keys=self._summary_chart_keys
        width=self.summary_scroll.viewport().width()
        side_by_side=width>=1480
        if self._summary_results_side_by_side!=side_by_side:
            self._summary_results_side_by_side=side_by_side
            results=self.summary_results_layout
            while results.count():results.takeAt(0)
            results.addWidget(self.summary_table,0,0)
            results.addWidget(self.summary_zscore_chart,0 if side_by_side else 1,
                              1 if side_by_side else 0,Qt.AlignTop)
            results.setColumnStretch(0,1)
            results.setColumnStretch(1,1 if side_by_side else 0)
        columns=min(len(keys),max(1,(width+8)//348))
        if len(keys)==4 and columns==3:columns=2
        panel_width=(width-8*(columns-1))/columns
        rows=math.ceil(len(keys)/columns)
        note=self.summary_reference_note
        note_height=(max(0,note.heightForWidth(width)) if not note.isHidden() else 0)
        # Reserve the compact table, z-scores, references and report controls.
        # Opening the report/expanding the table adds scrolling, not tiny plots.
        results_height=190 if side_by_side else 190+8+self.summary_zscore_chart.minimumHeight()
        fixed_height=(results_height+note_height+
                      self.summary_report_controls.sizeHint().height()+
                      self.summary_scroll.widget().layout().spacing()*(3 if note_height else 2))
        overhead=max(panel.minimumSizeHint().height()-chart.minimumHeight()
                     for key,panel,chart in (
                         ('fv',self.summary_chart_panels['fv'],self.summary_flow_volume_chart),
                         ('vt',self.summary_chart_panels['vt'],self.summary_volume_time_chart),
                         ('svc',self.summary_chart_panels['svc'],self.summary_svc_chart),
                         ('mvv',self.summary_chart_panels['mvv'],self.summary_mvv_chart)) if key in keys)
        available=(self.summary_scroll.viewport().height()-fixed_height-
                   8*(rows-1))//rows-overhead
        chart_height=max(140,min(480,round(panel_width*.62),available))
        state=(keys,columns,chart_height)
        if self._summary_chart_layout_state==state:return
        self._summary_chart_layout_state=state
        for chart in (self.summary_flow_volume_chart,self.summary_volume_time_chart,
                      self.summary_svc_chart,self.summary_mvv_chart):
            chart.setMinimumHeight(chart_height)
        grid=self.summary_charts_layout
        while grid.count():grid.takeAt(0)
        for i in range(4):grid.setColumnStretch(i,0);grid.setRowStretch(i,0)
        for key,panel in self.summary_chart_panels.items():panel.setVisible(key in keys)
        for index,key in enumerate(keys):grid.addWidget(self.summary_chart_panels[key],index//columns,index%columns)
        for col in range(columns):grid.setColumnStretch(col,1)

    # Función: Construye la barra lateral, páginas y pestañas compartidas, y conecta navegación y
    #     acciones principales.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; guarda los widgets como atributos de la ventana.
    def _build_ui(self):
        root = QWidget()
        root.setObjectName("appRoot")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(168)
        navigation = QVBoxLayout(self.sidebar)
        navigation.setContentsMargins(14, 26, 14, 20)
        navigation.setSpacing(8)
        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        brand_logo = QLabel()
        brand_logo.setObjectName("brandLogo")
        brand_logo.setFixedSize(36, 36)
        brand_logo.setPixmap(self.windowIcon().pixmap(36, 36))
        brand_logo.setAccessibleName("Logo de NeumoFlow")
        brand_row.addWidget(brand_logo)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        brand_row.addWidget(brand, 1)
        navigation.addLayout(brand_row)
        navigation.addSpacing(24)
        self.new_patient_button = self._make_button("Nuevo paciente", QStyle.SP_FileIcon)
        self.new_patient_button.setObjectName("newPatient")
        self.patients_button = self._make_button("Pacientes", QStyle.SP_DirHomeIcon)
        self.study_button = self._make_button("Estudio", QStyle.SP_MediaPlay)
        self.calibration_button = self._make_button("Calibración", QStyle.SP_ComputerIcon)
        self.settings_button = self._make_button("Configuración", QStyle.SP_FileDialogDetailedView)
        self.new_patient_button.setProperty("iconSurface", "dark")
        refresh_button_icon(self.new_patient_button)
        navigation.addWidget(self.new_patient_button)
        navigation.addSpacing(12)
        self.navigation_group = QButtonGroup(self)
        for button in (self.patients_button, self.study_button, self.calibration_button, self.settings_button):
            button.setProperty("iconSurface", "dark")
            refresh_button_icon(button)
            button.setCheckable(True)
            self.navigation_group.addButton(button)
            navigation.addWidget(button)
        self.study_button.setEnabled(False)
        navigation.addStretch()
        device_title = self.device_title = QLabel("CPFS/D USB")
        device_title.setWordWrap(True)
        navigation.addWidget(device_title)
        self.device_status_label = QLabel("Sin conexión activa")
        self.device_status_label.setObjectName("deviceStatus")
        self.device_status_label.setWordWrap(True)
        navigation.addWidget(self.device_status_label)
        self.brand_version = QLabel(f"v{__version__}")
        self.brand_version.setObjectName("brandVersion")
        self.brand_version.setAccessibleName(f"Versión de NeumoFlow {__version__}")
        navigation.addWidget(self.brand_version)
        self.update_badge = QPushButton()
        self.update_badge.setToolTip("Ver actualización disponible")
        self.update_badge.setStyleSheet("color: #69e0cb; padding: 2px; font-weight: bold")
        self.update_badge.hide()
        navigation.addWidget(self.update_badge)
        layout.addWidget(self.sidebar)

        workspace = QWidget()
        workspace.setObjectName("workspace")
        content = QVBoxLayout(workspace)
        content.setContentsMargins(22, 16, 22, 14)
        content.setSpacing(8)
        self.stack = QStackedWidget()
        self.patient_list_page = self._build_patient_list_page()
        self.new_patient_page = self._build_new_patient_page()
        self.patient_detail_page = self._build_patient_detail_page()
        self.new_study_page = self._build_new_study_page()
        self.measurement_page = self._build_measurement_page()
        self.summary_page = self._build_summary_page()
        from app.respiratory_page import RespiratoryPage
        self.svc_page = RespiratoryPage(self, "svc")
        self.mvv_page = RespiratoryPage(self, "mvv")
        self.calibration_page = self._build_calibration_page()
        self.settings_page = self._build_settings_page()
        for page in (
            self.patient_list_page, self.new_patient_page, self.patient_detail_page,
            self.new_study_page, self.measurement_page, self.summary_page, self.svc_page, self.mvv_page,
            self.calibration_page, self.settings_page,
        ):
            page.layout().setContentsMargins(0, 0, 0, 0)
            page.layout().setSpacing(8)
            self.stack.addWidget(page)
        content.addWidget(self.stack, 1)
        self.calibration_notice_label = role(QLabel(), 'calibrationNotice')
        self.calibration_notice_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.calibration_notice_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.calibration_notice_label.hide()
        chart_footer = QHBoxLayout()
        chart_footer.setContentsMargins(0, 0, 0, 0)
        chart_footer.addWidget(self.curve_legend_label)
        chart_footer.addStretch(1)
        chart_footer.addWidget(self.calibration_notice_label)
        content.addLayout(chart_footer)
        layout.addWidget(workspace, 1)
        self.setCentralWidget(root)
        self.new_patient_button.clicked.connect(self.show_new_patient)
        self.patients_button.clicked.connect(self.show_patients)
        self.study_button.clicked.connect(self.open_current_study)
        self.calibration_button.clicked.connect(lambda: self.stack.setCurrentWidget(self.calibration_page))
        self.settings_button.clicked.connect(lambda: self.stack.setCurrentWidget(self.settings_page))

    # Función: Reabre el estudio activo si aún existe y restaura su paciente correspondiente.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no hace nada si no hay estudio válido.
    def open_current_study(self):
        if self.current_session_id is not None:
            session = db.get_session(self.current_session_id)
            if session is None:
                return
            self.current_patient_id = session['patient_id']
            self.load_study(self.current_session_id)

    # Función: Sincroniza botón lateral activo, pestañas y cabecera de estudio al cambiar de página;
    #     mueve las pestañas compartidas al contenedor actual.
    # Parámetros:
    #   _args: Argumentos de señal Qt recibidos e ignorados por el callback.
    # Devuelve: None; actualiza también el indicador del equipo.
    def update_navigation(self, *_args):
        page = self.stack.currentWidget()
        study = page in (self.measurement_page, self.svc_page, self.mvv_page, self.summary_page)
        if study and self.study_tabs.parentWidget() != page:
            page.layout().insertWidget(1, self.study_tabs)
            self.study_tabs.show()
        active = (self.study_button if study else self.calibration_button if page == self.calibration_page
                  else self.settings_button if page == self.settings_page else self.patients_button)
        active.setChecked(True)
        self.study_button.setEnabled(self.current_session_id is not None)
        for button, target in ((self.measurement_tab,self.measurement_page),(self.svc_tab,self.svc_page),
                               (self.mvv_tab,self.mvv_page),(self.measurement_summary_tab,self.summary_page)):
            button.setChecked(page == target)
        self.update_device_indicator()

    # Función: Resume conexión, error, preparación, captura o calibración en la barra lateral con
    #     estilo y ayuda adecuados.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; refleja estado, no abre ni prepara USB.
    def update_device_indicator(self):
        link = 'Bluetooth' if self.using_bluetooth() else 'USB'
        issue = getattr(self, '_connection_issue', '')
        if self.calibration_worker is not None:
            text, state = 'Calibración en curso', 'busy'
        elif issue:
            text, state = issue, 'offline'
        elif self.capture_active:
            text, state = f'Conectado por {link} · Capturando', 'ready'
        elif self.device_ready:
            text, state = f'Conectado por {link} · Listo', 'ready'
        elif self.worker is not None:
            text, state = ('Preparando conexión…' if self._device_requested else 'Cerrando conexión…'), 'busy'
        else:
            text, state = ('Equipo detectado' if not self.using_bluetooth() and self._usb_snapshot.count(self.driver_id)==1 else 'Sin conexión activa'), 'idle'
        self.device_status_label.setText(text)
        self.device_status_label.setProperty('state', state)
        repolish(self.device_status_label)
        detail = getattr(self, '_connection_detail', '') if issue else (
            'Equipo seleccionado en Configuración. La conexión se confirma al preparar el estudio o la calibración.'
            if state=='idle' else text)
        self.device_status_label.setToolTip(detail)

    # Función: Crea un contenedor de superficie con el rol visual común.
    # Parámetros:
    #   Sin parámetros.
    # Devuelve: QFrame nuevo sin propietario explícito hasta insertarlo en un layout.
    @staticmethod
    def _surface():
        frame = role(QFrame(), 'surface')
        return frame

    # Función: Envuelve un gráfico con título y pista de unidades en una superficie uniforme.
    # Parámetros:
    #   title: Nombre visible del gráfico.
    #   chart: CurveWidget que recibe coordenadas y estilos de presentación.
    #   hint: Texto breve de unidades o contexto de presentación.
    # Devuelve: QFrame que contiene el encabezado y el gráfico.
    def _chart_panel(self, title, chart, hint):
        frame = self._surface()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 12, 12, 8)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.addWidget(role(QLabel(title), 'sectionTitle'))
        header.addStretch()
        header.addWidget(role(QLabel(hint), 'muted'))
        layout.addLayout(header)
        layout.addWidget(chart, 1)
        return frame

    # Función: Crea una superficie de formulario con título y márgenes compartidos.
    # Parámetros:
    #   title: Texto del título de la sección.
    # Devuelve: Tupla (QFrame, QLabel del título, QVBoxLayout interior).
    def _titled_panel(self, title):
        frame = self._surface()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 16, 20, 20)
        layout.setSpacing(16)
        label = role(QLabel(title), 'sectionTitle')
        layout.addWidget(label)
        return frame, label, layout

    # Función: Crea un botón con texto e icono del catálogo propio, manteniendo contraste de tema.
    # Parámetros:
    #   text: Texto visible del control o consulta de búsqueda.
    #   icon: QStyle.StandardPixmap elegido para su acción.
    # Devuelve: QPushButton nuevo.
    def _make_button(self, text, icon):
        button = QPushButton(text)
        set_button_icon(button, icon)
        return button

    # Función: Envuelve una página larga en un QScrollArea ajustable para que siga accesible sin
    #     elevar el tamaño mínimo de ventana.
    # Parámetros:
    #   widget: QWidget de contenido que debe poder desplazarse.
    # Devuelve: QScrollArea que toma propiedad del widget.
    @staticmethod
    def _scroll_content(widget):
        """Keep long pages reachable without increasing the window minimum size."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(widget)
        # The viewport and the content can retain the system's dark Window
        # brush when QScrollArea itself has a transparent background.
        for surface in (scroll, scroll.viewport(), widget):
            surface.setProperty('scrollBackground', True)
        return scroll

    # Función: Apila nombre y datos identificatorios con altura natural, permitiendo ajustar
    #     detalles en pantallas pequeñas.
    # Parámetros:
    #   name: QLabel/enlace con el nombre del paciente.
    #   details: QLabel de DNI/edad/sexo que se habilita para salto de línea.
    # Devuelve: QVBoxLayout reutilizable en las cabeceras de paciente.
    @staticmethod
    def _patient_heading(name, details):
        heading = QVBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(4)
        heading.setAlignment(Qt.AlignTop)
        for label in (name, details):
            label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            heading.addWidget(label)
        details.setWordWrap(True)
        return heading

    # Función: Aplica a la tabla una paleta de resultados clara con selección y texto legibles.
    # Parámetros:
    #   table: QTableWidget/QTableView de resultados.
    # Devuelve: None.
    @staticmethod
    def _set_light_result_palette(table):
        palette = table.palette()
        for role, color in ((QPalette.Base, '#ffffff'), (QPalette.AlternateBase, '#f3f4f6'),
                            (QPalette.Text, '#1f2937'), (QPalette.Highlight, '#bfdbfe'),
                            (QPalette.HighlightedText, '#111827')):
            palette.setColor(role, QColor(color))
        table.setPalette(palette)

    # Función: Recoge los IDs de ecuación seleccionados por parámetro y los guarda como ajuste para
    #     estudios nuevos.
    # Parámetros:
    #   _: Argumentos de la señal Qt que este callback no utiliza.
    # Devuelve: None; no cambia políticas históricas de estudios ya creados.
    def save_reference_selection(self, *_):
        selection = {key: combo.currentData() for key, combo in self.reference_combos.items()}
        db.set_setting(SETTING, json.dumps(selection))

    # Función: Aplica un conjunto de ecuaciones a los combos bloqueando señales intermedias y luego
    #     guarda la selección una sola vez.
    # Parámetros:
    #   selection: Dict parámetro→ID de ecuación compatible con los combos.
    # Devuelve: None.
    def set_reference_selection(self, selection):
        for key, equation in selection.items():
            combo = self.reference_combos[key]
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(equation))
            combo.blockSignals(False)
        self.save_reference_selection()

    # Función: Persiste si se resaltan valores bajo LIN y refresca tablas con las referencias
    #     actuales.
    # Parámetros:
    #   enabled: Bool del ajuste de resaltado rojo.
    # Devuelve: None.
    def save_fvc_display_settings(self, enabled):
        db.set_setting('fvc_red_abnormal', '1' if enabled else '0')
        self.refresh_study_summary()

    # Función: Persiste vista full/compact y sincroniza el botón y selector de configuración sin
    #     señales recursivas.
    # Parámetros:
    #   mode: full para columnas ampliadas o compact para la vista resumida.
    # Devuelve: None; ignora modos desconocidos.
    def set_fvc_table_view(self, mode):
        if mode not in ('full', 'compact'):return
        db.set_setting('fvc_table_view', mode)
        with QSignalBlocker(self.maneuver_details_button):
            self.maneuver_details_button.setChecked(mode=='full')
        if hasattr(self,'fvc_table_view_combo'):
            with QSignalBlocker(self.fvc_table_view_combo):
                self.fvc_table_view_combo.setCurrentIndex(self.fvc_table_view_combo.findData(mode))
        self.apply_maneuver_table_view()

    # Función: Marca celdas bajo LIN solo cuando el ajuste está activo y medición/LIN son finitos;
    #     borra colores/ayudas obsoletos.
    # Parámetros:
    #   table: QTableWidget de maniobras o sumario.
    #   row: Índice de fila, desde cero, en la tabla de maniobras.
    #   parameters: Dict de mediciones por clave en L/L/s y cocientes como fracción.
    #   references: Dict de referencias por parámetro, con predicho, LIN, porcentaje y z-score
    #     disponibles.
    #   groups: Mapping parámetro→índices de columnas que deben compartir el resaltado.
    # Devuelve: None; no cambia valores ni calcula nuevos límites.
    def _color_reference_cells(self, table, row, parameters, references, groups):
        for key, columns in groups.items():
            measured = parameters.get(key)
            reference = (references or {}).get(key) or {}
            lower = reference.get('lln')
            abnormal = (self.fvc_red_values.isChecked() and measured is not None and lower is not None
                        and math.isfinite(measured) and math.isfinite(lower) and measured < lower)
            for column in columns:
                item = table.item(row, column)
                if item is None:
                    continue
                marked = abnormal and item.text() not in ('', '-')
                item.setForeground(QColor('#b91c1c' if marked else '#1f2937'))
                item.setToolTip(f'Por debajo del límite inferior normal: {lower:.3f}' if marked else '')

    # Función: Crea búsqueda, lista de pacientes basada en modelo y acciones de abrir/editar,
    #     evitando widgets por ficha.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz de la página y atributos de sus controles.
    def _build_patient_list_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        self.patient_search_input = QLineEdit()
        self.patient_search_input.setPlaceholderText("Buscar por nombre, apellido, DNI o última espirometría (dd/mm/aaaa)")
        self.patient_search_input.textChanged.connect(self.filter_patients)
        search_row = QHBoxLayout()
        search_row.addWidget(self.patient_search_input, 1)
        self.patient_count_label = QLabel("Total de pacientes: 0")
        search_row.addWidget(self.patient_count_label)
        layout.addLayout(search_row)

        self.patient_model=PatientModel(self)
        self.patient_table = QTableView()
        self.patient_table.setModel(self.patient_model)
        self._set_light_result_palette(self.patient_table)
        self.patient_table.setColumnHidden(0, True)
        self.patient_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.patient_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.patient_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.patient_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.patient_table.setSortingEnabled(True)
        self.patient_table.sortByColumn(4, Qt.DescendingOrder)
        self.patient_table.doubleClicked.connect(lambda _index: self.open_selected_patient())
        layout.addWidget(self.patient_table)

        buttons = QHBoxLayout()
        open_button = self._make_button("Abrir paciente", QStyle.SP_DialogOpenButton)
        edit_button = self._make_button("Editar paciente", QStyle.SP_FileDialogDetailedView)
        open_button.clicked.connect(self.open_selected_patient)
        edit_button.clicked.connect(self.edit_selected_patient)
        buttons.addWidget(open_button)
        buttons.addWidget(edit_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        return root

    # Función: Crea el selector de etnia con los códigos que se guardan en la ficha.
    @staticmethod
    def _ethnicity_combo():
        combo = QComboBox()
        combo.addItem('Sin declarar', '')
        for key, (label, _) in ETHNICITY_LABELS.items():
            combo.addItem(label, key)
        return combo

    # Función: Crea el formulario común de alta y edición de pacientes.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz del formulario.
    def _build_new_patient_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        self.patient_form_box, self.patient_form_title, box_layout = self._titled_panel("Nuevo paciente")
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        box_layout.addLayout(form)
        form.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
        self.last_name_input = QLineEdit()
        self.first_name_input = QLineEdit()
        self.dni_input = QLineEdit()
        self.birth_date_input = QLineEdit()
        self.birth_date_input.setInputMask("00/00/0000;_")
        self.birth_date_input.setPlaceholderText("DD/MM/AAAA")
        self.sex_input = QComboBox()
        self.sex_input.addItem("", "")
        self.sex_input.addItem("Femenino", "F")
        self.sex_input.addItem("Masculino", "M")
        self.ethnicity_input = self._ethnicity_combo()
        self.ethnicity_hint = role(QLabel('Valor predeterminado. Revisalo antes de guardar.'), 'muted')
        self.ethnicity_hint.hide()
        self.ethnicity_input.activated.connect(self.ethnicity_hint.hide)
        for widget, width in (
            (self.last_name_input, 260),
            (self.first_name_input, 260),
            (self.dni_input, 120),
            (self.birth_date_input, 120),
            (self.sex_input, 140),
            (self.ethnicity_input, 280),
        ):
            widget.setFixedWidth(width)
        form.addRow("Apellido", self.last_name_input)
        form.addRow("Nombre", self.first_name_input)
        form.addRow("DNI", self.dni_input)
        form.addRow("Fecha nacimiento", self.birth_date_input)
        form.addRow("Sexo", self.sex_input)
        form.addRow("Etnia (GLI / NHANES)", self.ethnicity_input)
        form.addRow("", self.ethnicity_hint)
        self.patient_no_btps = QCheckBox("Sin corrección BTPS (estudio de jeringa)")
        form.addRow(self.patient_no_btps)
        layout.addWidget(self.patient_form_box)

        buttons = QHBoxLayout()
        self.save_patient_button = self._make_button("Guardar paciente", QStyle.SP_DialogSaveButton)
        cancel_button = self._make_button("Cancelar", QStyle.SP_DialogCancelButton)
        self.save_patient_button.clicked.connect(self.save_patient)
        cancel_button.clicked.connect(self.show_patients)
        buttons.addWidget(self.save_patient_button)
        buttons.addWidget(cancel_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        return root

    # Función: Construye la cabecera y las pestañas Estudios/Tendencia de una ficha, con navegación
    #     al estudio elegido.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz de detalles de paciente.
    def _build_patient_detail_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        self.patient_name_label = role(QLabel(), 'pageTitle')
        self.patient_data_label = role(QLabel(), 'muted')
        layout.addLayout(self._patient_heading(self.patient_name_label,self.patient_data_label))

        studies_header = QHBoxLayout()
        studies_header.addWidget(QLabel("Historial del paciente"))
        studies_header.addStretch()
        new_study_button = self._make_button("Nuevo estudio", QStyle.SP_FileDialogNewFolder)
        new_study_button.clicked.connect(self.show_new_study)
        studies_header.addWidget(new_study_button)
        layout.addLayout(studies_header)

        self.study_table = QTableWidget(0, 2)
        self.study_table.setHorizontalHeaderLabels(["ID", "Fecha y hora de realizacion"])
        self.study_table.setColumnHidden(0, True)
        self.study_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.study_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.study_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.study_table.doubleClicked.connect(lambda _index: self.open_selected_study())
        self.patient_history_tabs = QTabWidget()
        self.patient_history_tabs.addTab(self.study_table, "Estudios")
        from app.history_page import HistoryPage
        self.history_page = HistoryPage(self)
        self.history_page.open_study.connect(self.load_study)
        self.patient_history_tabs.addTab(self.history_page, "Tendencia")
        self.patient_history_tabs.currentChanged.connect(lambda _: self.update_navigation())
        layout.addWidget(self.patient_history_tabs)
        return root

    # Función: Construye la captura de peso/talla del estudio y las acciones de iniciar o volver a
    #     la ficha.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz del formulario de nuevo estudio.
    def _build_new_study_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        box, _, box_layout = self._titled_panel("Nuevo estudio")
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
        self.study_age_label = QLabel("-")
        self.study_weight_input = QLineEdit()
        self.study_height_input = QLineEdit()
        self.study_age_label.setFixedWidth(120)
        self.study_weight_input.setFixedWidth(92)
        self.study_height_input.setFixedWidth(92)
        form.addRow("Edad", self.study_age_label)
        form.addRow("Peso kg", self.study_weight_input)
        form.addRow("Altura cm", self.study_height_input)
        self.study_bmi_label = QLabel("–")
        form.addRow("IMC", self.study_bmi_label)
        self.study_weight_input.textChanged.connect(self.update_study_bmi)
        self.study_height_input.textChanged.connect(self.update_study_bmi)
        box_layout.addLayout(form)
        layout.addWidget(box)

        buttons = QHBoxLayout()
        start_study_button = self._make_button("Iniciar estudio", QStyle.SP_MediaPlay)
        back_button = self._make_button("Volver", QStyle.SP_ArrowBack)
        start_study_button.clicked.connect(self.start_study)
        back_button.clicked.connect(self.show_patient_detail)
        buttons.addWidget(start_study_button)
        buttons.addWidget(back_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        return root

    # Función: Construye la pantalla FVC con la fecha debajo de los controles, el estado
    #     de captura junto a la fase, la tabla y los gráficos. Restaura el divisor guardado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz de adquisición/revisión FVC.
    def _build_measurement_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setSpacing(10)
        header = QHBoxLayout()
        self.measurement_patient_label = self._patient_study_link()
        self.measurement_patient_data_label = role(QLabel(), 'muted')
        header.addLayout(self._patient_heading(self.measurement_patient_label,
                                              self.measurement_patient_data_label), 1)
        self.measurement_date_label = role(QLabel(), 'studyDate')
        self.measurement_date_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addLayout(header)

        self.study_tabs = QWidget()
        tabs = QHBoxLayout(self.study_tabs)
        tabs.setContentsMargins(0, 0, 0, 0)
        tabs.setSpacing(16)
        self.measurement_tab = role(QPushButton("FVC"), 'studyTab')
        self.measurement_summary_tab = role(QPushButton("Sumario"), 'studyTab')
        self.svc_tab = role(QPushButton("SVC"), "studyTab")
        self.mvv_tab = role(QPushButton("MVV"), "studyTab")
        self.svc_tab.clicked.connect(lambda: self.open_additional_measurement(self.svc_page))
        self.mvv_tab.clicked.connect(lambda: self.open_additional_measurement(self.mvv_page))
        for button in (self.measurement_tab, self.svc_tab, self.mvv_tab, self.measurement_summary_tab):
            button.setCheckable(True)
            tabs.addWidget(button)
        self.measurement_tab.setChecked(True)
        self.measurement_tab.clicked.connect(lambda: self.stack.setCurrentWidget(self.measurement_page))
        self.measurement_summary_tab.clicked.connect(self.show_summary)
        tabs.addStretch()
        tabs.addWidget(self.measurement_date_label)
        layout.addWidget(self.study_tabs)

        toolbar = QHBoxLayout()
        toolbar.addWidget(role(QLabel("Fase del estudio"), 'muted'))
        self.phase_selector = PhaseSelector()
        self.phase_selector.addItem("PRE", "pre")
        self.phase_selector.addItem("POST", "post")
        self.phase_selector.currentIndexChanged.connect(self.phase_changed)
        toolbar.addWidget(self.phase_selector)
        self.session_quality_label = role(QLabel('Realizá una maniobra'), 'sessionQuality')
        self.session_quality_label.setWordWrap(True)
        self.session_quality_label.setProperty('state', 'empty')
        toolbar.addWidget(self.session_quality_label, 2)
        self.status_label = StatusLabel("Listo")
        self.status_label.setMinimumWidth(300)
        self.status_label.setAlignment(Qt.AlignCenter)
        toolbar.addWidget(self.status_label, 1)
        layout.addLayout(toolbar)

        self.measurement_splitter = QSplitter(Qt.Vertical)
        self.measurement_splitter.setChildrenCollapsible(False)
        charts_root = QWidget()
        chart_column = QVBoxLayout(charts_root)
        chart_column.setContentsMargins(0, 0, 0, 0)
        chart_column.setSpacing(6)
        charts = QHBoxLayout()
        charts.setContentsMargins(0, 0, 0, 0)
        charts.setSpacing(12)
        self.flow_volume_chart = CurveWidget("flow_volume")
        self.volume_time_chart = CurveWidget("volume_time")
        for chart in (self.flow_volume_chart,self.volume_time_chart):chart.auto_vertical=True
        charts.addWidget(self._chart_panel("Flujo–volumen", self.flow_volume_chart, "Flujo en L/s"), 1)
        charts.addWidget(self._chart_panel("Volumen–tiempo", self.volume_time_chart, "Volumen en L"), 1)
        chart_column.addLayout(charts, 1)
        self.curve_legend_label = role(QLabel(""), "muted")
        self.curve_legend_label.setTextFormat(Qt.RichText)
        self.curve_legend_label.setWordWrap(False)
        self.curve_legend_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.curve_legend_label.hide()

        result_panel = self._surface()
        result_layout = QVBoxLayout(result_panel)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(0)
        result_header = QHBoxLayout()
        result_header.setContentsMargins(14, 8, 14, 4)
        result_header.addWidget(role(QLabel("Maniobras"), 'sectionTitle'))
        self.maneuver_count_label = role(QLabel("Sin maniobras"), 'muted')
        result_header.addSpacing(12)
        result_header.addWidget(self.maneuver_count_label)
        result_header.addStretch()
        self.maneuver_details_button = role(QPushButton("Ver más parámetros"), 'link')
        self.maneuver_details_button.setCheckable(True)
        self.maneuver_details_button.setChecked(db.get_setting('fvc_table_view','full')!='compact')
        self.maneuver_details_button.toggled.connect(lambda checked:self.set_fvc_table_view('full' if checked else 'compact'))
        result_header.addWidget(self.maneuver_details_button)
        result_layout.addLayout(result_header)
        self.maneuver_table = QTableWidget(0, 18 + len(SPIROBANK_EXTRA))
        self.maneuver_table.setObjectName("maneuverTable")
        self.maneuver_table.setItemDelegate(PhaseTableDelegate(self.maneuver_table))
        self._set_light_result_palette(self.maneuver_table)
        self.maneuver_table.setHorizontalHeaderLabels([
            "ID", "Hora", "Incluir", "Imprimir", "FVC (L)", "FVC %", "FVC z",
            "FEV1 (L)", "FEV1 %", "FEV1 z", "FEV1/FVC", "Rel z",
            "FEF 25–75", "FEF %", "FEF z", "PEF (L/s)", "Duración (s)", "Calidad",
            *(f"{name} ({unit})" for _, name, unit in SPIROBANK_EXTRA),
        ])
        self.maneuver_table.setColumnHidden(0, True)
        self.maneuver_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.maneuver_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.maneuver_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.maneuver_table.setShowGrid(False)
        self.maneuver_table.verticalHeader().setVisible(False)
        self.maneuver_table.verticalHeader().setDefaultSectionSize(33)
        self.maneuver_table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
        table_header = self.maneuver_table.horizontalHeader()
        # Keep the logical index used by existing quality and review actions.
        table_header.moveSection(17, table_header.count() - 1)
        table_header.setSectionResizeMode(17, QHeaderView.Stretch)
        for col in range(18, table_header.count()):
            label = self.maneuver_table.horizontalHeaderItem(col).text()
            self.maneuver_table.setColumnWidth(col, max(88, table_header.fontMetrics().horizontalAdvance(label) + 22))
        for col, width in {1:96, 2:58, 3:66, 4:84, 5:72, 6:65, 7:84, 8:72, 9:65,
                           10:92, 11:65, 12:88, 13:90, 14:65, 15:90, 16:90}.items():
            self.maneuver_table.setColumnWidth(col, width)
        self.maneuver_table.setMinimumHeight(88)
        self.maneuver_table.itemChanged.connect(self.maneuver_item_changed)
        self.maneuver_table.itemSelectionChanged.connect(self.highlight_selected_maneuver)
        result_layout.addWidget(self.maneuver_table, 1)
        self.measurement_splitter.addWidget(result_panel)
        self.measurement_splitter.addWidget(charts_root)
        self.measurement_splitter.setStretchFactor(0, 3)
        self.measurement_splitter.setStretchFactor(1, 2)
        self.measurement_splitter.setSizes([260, 380])
        saved_splitter = db.get_setting('fvc_splitter_state')
        if saved_splitter:
            try:
                state = QByteArray(bytes.fromhex(saved_splitter))
                self.measurement_splitter.restoreState(state)
            except (TypeError, ValueError):
                pass
        self._splitter_save_timer = QTimer(self)
        self._splitter_save_timer.setSingleShot(True)
        self._splitter_save_timer.setInterval(250)
        self._splitter_save_timer.timeout.connect(self._save_measurement_splitter)
        self.measurement_splitter.splitterMoved.connect(
            lambda position, index: self._splitter_save_timer.start())
        layout.addWidget(self.measurement_splitter, 1)
        self.apply_maneuver_table_view()

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.maneuver_button = role(self._make_button("Iniciar maniobra", QStyle.SP_MediaPlay), 'primary')
        self.maneuver_button.clicked.connect(self.toggle_maneuver)
        self.maneuver_button.setToolTip("Barra espaciadora: iniciar o finalizar la maniobra")
        self.maneuver_button.setAccessibleDescription("Barra espaciadora para iniciar o finalizar")
        controls.addWidget(self.maneuver_button)
        self.elapsed_label = role(QLabel("0 s"), 'timer')
        self.elapsed_label.setAlignment(Qt.AlignCenter)
        controls.addWidget(self.elapsed_label)
        self.zero_button = self._make_button("Flujo cero", QStyle.SP_BrowserReload)
        self.zero_button.clicked.connect(self.repeat_zero)
        controls.addWidget(self.zero_button)
        self.delete_button = role(self._make_button("Borrar excluidas", QStyle.SP_TrashIcon), 'danger')
        self.delete_button.setEnabled(False)
        self.delete_button.clicked.connect(self.delete_excluded_maneuvers)
        controls.addWidget(self.delete_button)
        header.addLayout(controls)
        self.maneuver_space_shortcut = QShortcut(QKeySequence(Qt.Key_Space), root)
        self.maneuver_space_shortcut.setAutoRepeat(False)
        self.maneuver_space_shortcut.setEnabled(False)
        self.maneuver_space_shortcut.activated.connect(self.space_maneuver)
        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.timeout.connect(self.update_elapsed_time)
        return root

    # Función: Formatea los parámetros adicionales del Spirobank y deja vacías las columnas de otros modelos.
    @staticmethod
    def _spirobank_cells(params, driver_id):
        if driver_id != 'mir-spirobank-ii':
            return [''] * len(SPIROBANK_EXTRA)
        return [spirobank_number(params.get(key), unit) or '–'
                for key, _, unit in SPIROBANK_EXTRA]

    # Función: Aplica columnas compactas/ampliadas y recalcula el número de maniobras de la fase sin
    #     ocultar las otras curvas ni cambiar inclusión.
    # Parámetros:
    #   _args: Argumentos de señal Qt recibidos e ignorados por el callback.
    # Devuelve: None.
    def apply_maneuver_table_view(self, *_args):
        expanded = self.maneuver_details_button.isChecked()
        self.maneuver_details_button.setText("Vista compacta" if expanded else "Ver más parámetros")
        self.maneuver_table.verticalHeader().setDefaultSectionSize(26)
        for column in (5,8):self.maneuver_table.setColumnHidden(column,False)
        for column in (6, 9, 11, 12, 13, 14, 16):
            self.maneuver_table.setColumnHidden(column, not expanded)
        has_spirobank = False
        count = 0
        for row in range(self.maneuver_table.rowCount()):
            maneuver = self._row_is_maneuver(row)
            if maneuver and self.maneuver_table.item(row, 0).data(Qt.UserRole) == 'mir-spirobank-ii':
                has_spirobank = True
            phase = self._phase_for_row(row) if maneuver else None
            if maneuver and phase == self.current_phase:
                count += 1
            self.maneuver_table.setRowHidden(row, False)
        for col in range(18, self.maneuver_table.columnCount()):
            self.maneuver_table.setColumnHidden(col, not (expanded and has_spirobank))
        header = self.maneuver_table.horizontalHeader()
        if expanded and has_spirobank:
            header.setSectionResizeMode(17, QHeaderView.Fixed)
            self.maneuver_table.setColumnWidth(17, 325)
        else:
            header.setSectionResizeMode(17, QHeaderView.Stretch)
        self.maneuver_count_label.setText(f"{count} {self.current_phase.upper()} registradas")

    # Función: Actualiza acciones y resalta la fila/curva elegida cuando no está rellenando tabla ni
    #     capturando.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def highlight_selected_maneuver(self):
        if not self.updating_maneuver_table:
            self.update_maneuver_buttons()
        if hasattr(self, 'flow_volume_chart') and not self.updating_maneuver_table and not self.capture_active:
            self.refresh_visible_curves()

    # Función: Construye tabla, z-scores, curvas de pruebas disponibles, acordeón de informe y
    #     acciones PDF/HL7, restaurando preferencias de presentación.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz del sumario.
    def _build_summary_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)

        header = QHBoxLayout()
        self.summary_patient_label = self._patient_study_link()
        self.summary_patient_data_label = role(QLabel(), "muted")
        print_button = self._make_button("Imprimir", QStyle.SP_DialogSaveButton)
        print_button.clicked.connect(self.preview_report)
        save_pdf_button = self._make_button("Guardar PDF", QStyle.SP_DialogSaveButton)
        role(save_pdf_button, "primary")
        save_pdf_button.clicked.connect(self.save_report_pdf)
        header.addLayout(self._patient_heading(self.summary_patient_label,
                                              self.summary_patient_data_label), 1)
        self.summary_table_toggle = self._make_button('Expandir tabla', QStyle.SP_TitleBarMaxButton)
        self.summary_table_toggle.setCheckable(True)
        self.summary_table_toggle.toggled.connect(self.apply_summary_table_view)
        header.addWidget(self.summary_table_toggle)
        self.export_hl7_button = self._make_button('Exportar HL7', QStyle.SP_DialogSaveButton)
        self.export_hl7_button.clicked.connect(self.save_study_hl7)
        header.addWidget(self.export_hl7_button)
        header.addWidget(print_button)
        header.addWidget(save_pdf_button)
        layout.addLayout(header)

        body = QWidget()
        self.summary_scroll = self._scroll_content(body)
        self.summary_scroll.viewport().installEventFilter(self)
        layout.addWidget(self.summary_scroll, 1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.summary_table = QTableWidget(0, 9)
        self.summary_table.setItemDelegate(ResultTableDelegate(self.summary_table))
        self._set_light_result_palette(self.summary_table)
        self.summary_table.setHorizontalHeaderLabels(
            ["Parametro", "Predicho", "PRE", "PRE % teo", "PRE z", "POST", "POST % teo", "POST z", "% cambio"]
        )
        self.summary_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.summary_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.summary_table.verticalHeader().setDefaultSectionSize(28)
        self.summary_table.verticalHeader().hide()
        self.summary_table.setShowGrid(False)
        self.summary_table.setMinimumHeight(190)
        results_panel=QWidget()
        self.summary_results_layout=QGridLayout(results_panel)
        self.summary_results_layout.setContentsMargins(0,0,0,0)
        self.summary_results_layout.setSpacing(8)
        self.summary_results_layout.addWidget(self.summary_table,0,0)
        self.summary_zscore_chart = ZScoreWidget()
        self.summary_results_layout.addWidget(self.summary_zscore_chart,1,0,Qt.AlignTop)
        self._summary_results_side_by_side=None
        layout.addWidget(results_panel)
        self.summary_reference_note = QLabel(REFERENCE_NOTE)
        self.summary_reference_note.setWordWrap(True)
        role(self.summary_reference_note, "muted")
        self.summary_reference_note.hide()
        layout.addWidget(self.summary_reference_note)

        self.summary_charts_layout = QGridLayout()
        self.summary_charts_layout.setSpacing(8)
        self.summary_flow_volume_chart = CurveWidget("flow_volume")
        self.summary_volume_time_chart = CurveWidget("volume_time")
        for chart in (self.summary_flow_volume_chart,self.summary_volume_time_chart):
            chart.auto_vertical=True;chart.setMinimumHeight(260)
        self.summary_svc_chart=CurveWidget('volume_time')
        self.summary_mvv_chart=CurveWidget('volume_time')
        for chart in (self.summary_svc_chart,self.summary_mvv_chart):chart.auto_vertical=True
        self.summary_chart_panels={
            'fv':self._chart_panel('Flujo / volumen',self.summary_flow_volume_chart,'L/s · L'),
            'vt':self._chart_panel('Volumen / tiempo',self.summary_volume_time_chart,'L · s'),
            'svc':self._chart_panel('SVC',self.summary_svc_chart,'Volumen / tiempo · L · s'),
            'mvv':self._chart_panel('MVV',self.summary_mvv_chart,'Volumen / tiempo · L · s')}
        for kind in ('fv','vt','svc','mvv'):
            legend=role(QLabel('<span style="color:#2563eb">━ PRE</span> · <span style="color:#dc2626">━ POST</span>'),'muted')
            self.summary_chart_panels[kind].layout().insertWidget(1,legend)
        self._summary_chart_keys=('fv','vt')
        self._summary_chart_layout_state=None
        layout.addLayout(self.summary_charts_layout,1)

        self.summary_report_controls = QWidget()
        report_controls = QHBoxLayout(self.summary_report_controls)
        report_controls.setContentsMargins(0,0,0,0)
        self.summary_report_toggle = QPushButton('▸ Abrir informe')
        self.summary_report_toggle.setCheckable(True)
        self.summary_report_toggle.setAccessibleName('Abrir o contraer el informe del estudio')
        self.summary_report_toggle.setSizePolicy(QSizePolicy.Maximum,QSizePolicy.Fixed)
        report_controls.addWidget(self.summary_report_toggle)
        report_controls.addStretch()
        self.auto_report_button = self._make_button("Interpretación automática", QStyle.SP_FileDialogDetailedView)
        self.auto_report_button.clicked.connect(self.preview_auto_report)
        report_controls.addWidget(self.auto_report_button)
        layout.addWidget(self.summary_report_controls)
        self.summary_report_input = QTextEdit()
        self.summary_report_input.setPlaceholderText("Escribir informe del estudio")
        self.summary_report_input.setMinimumHeight(200)
        self.summary_report_input.setMaximumHeight(320)
        self.summary_report_input.textChanged.connect(self.save_summary_report)
        layout.addWidget(self.summary_report_input)
        self.summary_report_input.hide()
        self.summary_report_toggle.toggled.connect(self._toggle_summary_report)
        self.summary_report_toggle.setChecked(db.get_setting('summary_report_expanded', '0') == '1')
        self._layout_summary_charts()
        return root

    # Función: Muestra/oculta el editor y persiste el acordeón; solicita nueva distribución y
    #     desplaza el editor a la vista al abrirlo.
    # Parámetros:
    #   expanded: Bool; True abre el editor, False lo contrae.
    # Devuelve: None; el texto sigue formando parte del informe aunque el editor esté cerrado.
    def _toggle_summary_report(self, expanded):
        self.summary_report_input.setVisible(expanded)
        self.summary_report_toggle.setText('▾ Contraer informe' if expanded else '▸ Abrir informe')
        db.set_setting('summary_report_expanded', '1' if expanded else '0')
        QTimer.singleShot(0,self._layout_summary_charts)
        if expanded:
            self.summary_scroll.widget().layout().activate()
            QTimer.singleShot(0, self._reveal_summary_report)

    # Función: Centra el área visible sobre el editor abierto después de que Qt termine de
    #     redistribuir el layout.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no actúa si el acordeón está cerrado.
    def _reveal_summary_report(self):
        if not self.summary_report_toggle.isChecked():return
        editor=self.summary_report_input
        center=editor.mapTo(self.summary_scroll.widget(),editor.rect().center())
        # QTextEdit's focus rectangle only covers the cursor; reveal the editor.
        self.summary_scroll.ensureVisible(center.x(),center.y(),0,editor.height()//2+12)

    # Función: Construye controles de jeringa/ambiente, verificación o ajuste MIR, tabla de golpes y
    #     gráfico de calibración.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz y atributos de los controles de calibración.
    def _build_calibration_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        top = QHBoxLayout()
        self.calibration_status_label = QLabel("Listo")
        self.calibration_status_label.setStyleSheet("font-size: 18px; font-weight: 600;")
        top.addWidget(self.calibration_status_label)
        top.addStretch()
        self.calibration_start_button = role(self._make_button("Iniciar calibracion", QStyle.SP_MediaPlay), "primary")
        self.calibration_stop_button = self._make_button("Finalizar calibracion", QStyle.SP_MediaStop)
        self.calibration_stop_button.setEnabled(False)
        self.calibration_reset_button = self._make_button("Reiniciar", QStyle.SP_BrowserReload)
        self.calibration_save_button = self._make_button("Guardar calibracion", QStyle.SP_DialogSaveButton)
        self.calibration_save_button.setEnabled(False)
        for button in (
            self.calibration_start_button,
            self.calibration_stop_button,
            self.calibration_reset_button,
            self.calibration_save_button,
        ):
            top.addWidget(button)
        layout.addLayout(top)

        inputs = QHBoxLayout()
        self.calibration_mir_mode = QComboBox()
        self.calibration_mir_mode.addItem('Ajustar calibración MIR', 'mir-adjust')
        self.calibration_mir_mode.addItem('Sólo verificar · conservar coeficientes', 'mir-verification')
        self.calibration_mir_mode.currentIndexChanged.connect(self.reset_calibration)
        self.calibration_mir_mode.currentIndexChanged.connect(self.sync_driver_ui)
        inputs.addWidget(self.calibration_mir_mode)
        self.calibration_volume_input = QLineEdit("3.0")
        self.calibration_temp_input = QLineEdit(str(spirometry._cal.get("temperatura_C") or ""))
        self.calibration_pressure_input = QLineEdit(str(spirometry._cal.get("presion_mmHg") or ""))
        self.calibration_humidity_input = QLineEdit(str(spirometry._cal.get("humedad_pct") or ""))
        self.calibration_environment_widgets = []
        for label, widget in (
            ("Volumen jeringa (L)", self.calibration_volume_input),
            ("Temperatura (C)", self.calibration_temp_input),
            ("Presion (mmHg)", self.calibration_pressure_input),
            ("Humedad (%)", self.calibration_humidity_input),
        ):
            input_label = QLabel(label)
            inputs.addWidget(input_label)
            if widget is not self.calibration_volume_input:
                self.calibration_environment_widgets.extend((input_label, widget))
            widget.setMaximumWidth(92)
            widget.textChanged.connect(self.refresh_calibration_result)
            inputs.addWidget(widget)
        inputs.addStretch()
        layout.addLayout(inputs)
        self.calibration_help = QLabel()
        self.calibration_help.setWordWrap(True)
        layout.addWidget(self.calibration_help)

        body = QHBoxLayout()
        self.calibration_table = QTableWidget(0, 6)
        self.calibration_table.setHorizontalHeaderLabels(["N", "Tipo", "Vol (L)", "Pico", "Dur. (s)", "Error"])
        self.calibration_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.calibration_table.verticalHeader().setVisible(False)
        self.calibration_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.calibration_table.setMinimumWidth(320)
        self.calibration_table.setMaximumWidth(480)
        body.addWidget(self.calibration_table, 2)
        self.calibration_chart = CurveWidget("volume_time")
        self.calibration_chart.calibration_mode = True
        body.addWidget(self.calibration_chart, 3)
        layout.addLayout(body, 1)

        self.calibration_result_label = QLabel(
            ("Pendiente de calibrar con jeringa" if spirometry._cal.get("fecha") == "pendiente" else
             f"Actual: esp {spirometry.FACTOR_ESP:.6f}    ins {spirometry.FACTOR_INS:.6f}")
        )
        layout.addWidget(self.calibration_result_label)
        self.calibration_start_button.clicked.connect(self.start_calibration_session)
        self.calibration_stop_button.clicked.connect(self.stop_calibration_session)
        self.calibration_reset_button.clicked.connect(self.reset_calibration)
        self.calibration_save_button.clicked.connect(self.save_calibration)
        return root

    # Función: Construye configuración de equipo, referencias, transferencia, informe/firma y Sobre,
    #     cargando y migrando ajustes persistentes compatibles.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QWidget raíz con pestañas de configuración.
    def _build_settings_page(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        tabs = QTabWidget()

        self._settings_columns = []

        def settings_columns(title, threshold, maximum=1180):
            """Limita el ancho de lectura y apila los paneles en ventanas angostas."""
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(12)
            layout.addWidget(role(QLabel(title), "studyDate"))
            content = QWidget()
            content.setMaximumWidth(maximum)
            columns = QBoxLayout(QBoxLayout.TopToBottom, content)
            columns.setContentsMargins(0, 0, 0, 0)
            columns.setSpacing(14)
            layout.addWidget(content, 0, Qt.AlignTop)
            layout.addStretch(1)
            scroll = self._scroll_content(page)
            self._settings_columns.append((scroll.viewport(), columns, threshold))
            scroll.viewport().installEventFilter(self)
            return scroll, columns

        # Función: Crea una ayuda secundaria que se ajusta al ancho del panel de configuración.
        def hint(text):
            label = role(QLabel(text), "muted")
            label.setWordWrap(True)
            return label

        self.device_scroll, device_columns = settings_columns("Configuración del espirómetro", 970, 1020)
        self.device_content = device_columns.parentWidget()
        controls = QWidget()
        controls.setMaximumWidth(610)
        control_layout = QVBoxLayout(controls)
        control_layout.setContentsMargins(0, 0, 0, 0)
        control_layout.setSpacing(14)
        device_columns.addWidget(controls, 1, Qt.AlignTop)
        model_panel, _, device_layout = self._titled_panel("Equipo para nuevas mediciones")
        device_layout.setSpacing(10)
        control_layout.addWidget(model_panel)
        model_label = QLabel("Modelo")
        device_layout.addWidget(model_label)
        self.driver_combo = QComboBox()
        self.driver_combo.setProperty('referenceSelector', True)
        for descriptor in available_drivers():
            if descriptor.live:
                self.driver_combo.addItem(descriptor.name, descriptor.id)
        current = self.driver_combo.findData(self.driver_id)
        if current < 0:
            self.driver_combo.addItem('Controlador no disponible: ' + self.driver_id, self.driver_id)
            current = self.driver_combo.count() - 1
        self.driver_combo.setCurrentIndex(current)
        self.driver_combo.currentIndexChanged.connect(self.change_driver)
        model_label.setBuddy(self.driver_combo)
        device_layout.addWidget(self.driver_combo)
        self.transport_label = QLabel("Conexión")
        device_layout.addWidget(self.transport_label)
        self.transport_combo = QComboBox()
        self.transport_combo.setAccessibleName('Conexión del Spirobank')
        self.transport_combo.addItem('USB · Mediciones y calibración', 'usb')
        self.transport_combo.addItem('Bluetooth · Mediciones y verificación', 'bluetooth')
        self.transport_combo.setCurrentIndex(int(self.spirobank_bt))
        self.transport_combo.currentIndexChanged.connect(self.change_transport)
        self.transport_label.setBuddy(self.transport_combo)
        self.transport_combo.setProperty('referenceSelector', True)
        device_layout.addWidget(self.transport_combo)
        self.spp_label = QLabel("Puerto COM saliente de MIR DEVICE")
        device_layout.addWidget(self.spp_label)
        self.spp_selection = db.get_setting('spirobank_windows_spp', '') or ''
        self.spp_combo = QComboBox()
        self.spp_combo.setAccessibleName('Puerto COM saliente de MIR DEVICE')
        self.spp_combo.currentIndexChanged.connect(self.change_spp_port)
        self.spp_refresh = QPushButton('Actualizar puertos')
        self.spp_refresh.clicked.connect(self.refresh_spp_ports)
        self.spp_label.setBuddy(self.spp_combo)
        self.spp_combo.setProperty('referenceSelector', True)
        ports = QHBoxLayout()
        ports.addWidget(self.spp_combo, 1)
        ports.addWidget(self.spp_refresh)
        device_layout.addLayout(ports)
        self.driver_image = QLabel()
        self.driver_image.setObjectName('selectedSpirometerImage')
        self.driver_image.setFixedSize(400, 260)
        self.driver_image.setAlignment(Qt.AlignCenter)
        self.driver_image.setStyleSheet('background: white; border: 1px solid #dce6eb; border-radius: 8px;')
        device_columns.addWidget(self.driver_image, 0, Qt.AlignLeft | Qt.AlignTop)
        features, _, feature_layout = self._titled_panel("Mediciones y calibración")
        feature_layout.setSpacing(10)
        control_layout.addWidget(features)
        self.driver_description = QLabel()
        self.driver_description.setWordWrap(True)
        feature_layout.addWidget(self.driver_description)
        self.usb_diagnostic_button = QPushButton('Revisar conexión USB…')
        self.usb_diagnostic_button.clicked.connect(lambda: self.show_usb_diagnostic())
        device_layout.addWidget(self.usb_diagnostic_button, 0, Qt.AlignLeft)

        self.fvc_scroll, fvc_columns = settings_columns("Configuración de FVC", 1020)
        preferences, _, display = self._titled_panel("Tabla de maniobras y pacientes")
        display.setSpacing(8)
        table_label = QLabel("Vista de la tabla de maniobras")
        self.fvc_table_view_combo=QComboBox()
        self.fvc_table_view_combo.setProperty('referenceSelector',True)
        self.fvc_table_view_combo.addItem('Total','full')
        self.fvc_table_view_combo.addItem('Compacta','compact')
        self.fvc_table_view_combo.setCurrentIndex(1 if db.get_setting('fvc_table_view','full')=='compact' else 0)
        self.fvc_table_view_combo.currentIndexChanged.connect(lambda _:self.set_fvc_table_view(self.fvc_table_view_combo.currentData()))
        table_label.setBuddy(self.fvc_table_view_combo)
        display.addWidget(table_label)
        display.addWidget(self.fvc_table_view_combo)
        ethnicity_label = QLabel("Etnia predeterminada para nuevos pacientes")
        self.default_ethnicity_combo = self._ethnicity_combo()
        self.default_ethnicity_combo.setProperty('referenceSelector', True)
        ethnicity_label.setBuddy(self.default_ethnicity_combo)
        saved = db.get_setting('default_patient_ethnicity', '')
        self.default_ethnicity_combo.setCurrentIndex(max(0, self.default_ethnicity_combo.findData(saved)))
        self.default_ethnicity_combo.currentIndexChanged.connect(
            lambda _: db.set_setting('default_patient_ethnicity', self.default_ethnicity_combo.currentData()))
        display.addWidget(ethnicity_label)
        display.addWidget(self.default_ethnicity_combo)
        display.addSpacing(5)
        self.fvc_red_values = QCheckBox("Mostrar en rojo los valores por debajo del límite normal")
        self.fvc_red_values.setChecked(db.get_setting('fvc_red_abnormal', '0') == '1')
        self.fvc_red_values.toggled.connect(self.save_fvc_display_settings)
        display.addWidget(self.fvc_red_values)
        display.addWidget(hint("Se aplica en Maniobras y Sumario cuando la ecuación elegida "
                               "ofrece un límite inferior normal para el parámetro."))
        equation_group, _, equation_layout = self._titled_panel("Ecuaciones de referencia por parámetro")
        equation_layout.setSpacing(10)
        equation_layout.addWidget(hint("Los cambios se guardan automáticamente y se aplican a estudios nuevos. "
                                       "Los estudios anteriores conservan sus referencias."))
        equation_form = QFormLayout()
        equation_form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        equation_form.setVerticalSpacing(8)
        equation_form.setHorizontalSpacing(16)
        selection = configured_selection(db.get_setting(SETTING))
        if db.get_setting('pef_nhanes_configured_v1') is None:
            if selection['pef']=='none':selection['pef']=NHANES
            db.set_setting(SETTING,json.dumps(selection))
            db.set_setting('pef_nhanes_configured_v1','1')
        self.reference_combos = {}
        for key, label in PARAMETERS.items():
            combo = QComboBox()
            combo.setObjectName("reference_" + key)
            combo.setProperty("referenceSelector", True)
            for equation in SUPPORTED[key]:
                combo.addItem(EQUATIONS[equation], equation)
            combo.setCurrentIndex(combo.findData(selection[key]))
            self.reference_combos[key] = combo
            equation_form.addRow(label, combo)
        equation_layout.addLayout(equation_form)
        equation_layout.addWidget(role(QLabel("Aplicar un conjunto de ecuaciones a FVC"), "sectionTitle"))
        presets = QHBoxLayout()
        recommended = QPushButton("GLI Global + GLI-2012 + NHANES para PEF")
        recommended.clicked.connect(lambda: self.set_reference_selection({k:RECOMMENDED[k] for k in FVC_PARAMETERS}))
        legacy = QPushButton("GLI-2012")
        legacy.clicked.connect(lambda: self.set_reference_selection({k:LEGACY[k] for k in FVC_PARAMETERS}))
        presets.addWidget(recommended)
        presets.addWidget(legacy)
        presets.addStretch()
        equation_layout.addLayout(presets)
        criteria, _, notes = self._titled_panel("Requisitos de las ecuaciones")
        notes.setSpacing(10)
        for name, description in (
            ("GLI Global", "No utiliza la etnia. GLI-2012 usa la registrada al crear el estudio."),
            ("PEF · NHANES III 1999", "De 8 a 80 años. Requiere etnia caucásica, afroamericana o mexicano-americana declarada."),
            ("SVC, IC y ERV · GLI 2021", "De 5 a 80 años y ascendencia europea declarada. SVC también puede usar el predicho de FVC sin trasladar su LIN ni su z-score."),
            ("MVV · Breeze", "Solo predicho y porcentaje. Polgar de 7 a 17 años. Zapletal2 de 6 a 18 años y de 107 a 182 cm. ITS para adultos, con límite superior de edad sin validar."),
        ):
            note = QLabel(f"<b>{name}</b> · {description}")
            note.setWordWrap(True)
            notes.addWidget(note)
        notes.addWidget(hint("Si faltan datos válidos o la edad queda fuera del rango, se muestra «–»."))
        sidebar = QVBoxLayout()
        sidebar.setSpacing(14)
        sidebar.addWidget(preferences)
        sidebar.addWidget(criteria)
        sidebar.addStretch()
        fvc_columns.addWidget(equation_group, 6, Qt.AlignTop)
        fvc_columns.addLayout(sidebar, 5)
        for combo in self.reference_combos.values():
            combo.currentIndexChanged.connect(self.save_reference_selection)
        tabs.addTab(self.fvc_scroll, "FVC")

        self.transfer_scroll, transfers = settings_columns("Traslado de estudios", 790, 980)
        incoming, _, receive = self._titled_panel("Importar estudios")
        outgoing, _, send = self._titled_panel("Exportar estudios")
        transfers.addWidget(incoming, 1)
        transfers.addWidget(outgoing, 1)
        receive.addWidget(hint("Elegí una base de Winspiro (.wdb o .wsp) o una carpeta con archivos "
                               "de Winspiro, Breeze (.cow) o NeumoFlow (.espiro)."))
        receive.addWidget(hint("Revisá la vista previa antes de importar. Se omiten duplicados por defecto "
                               "y se conservan los resultados sin recalcular ni volver a aplicar BTPS."))
        send.addWidget(hint("Seleccioná los estudios que querés llevar a otra instalación de NeumoFlow. "
                            "Se guardan juntos en un archivo .espiro."))
        send.addWidget(hint("El archivo contiene datos personales, informes, resultados y curvas. "
                            "El traslado conserva la configuración y la calibración del equipo de destino."))
        import_button = self._make_button("Importar estudios…", QStyle.SP_DialogOpenButton)
        export_button = self._make_button("Exportar a .espiro…", QStyle.SP_DialogSaveButton)
        import_button.clicked.connect(lambda: self.open_transfer(False))
        export_button.clicked.connect(lambda: self.open_transfer(True))
        for panel, button in ((receive, import_button), (send, export_button)):
            panel.setSpacing(12)
            panel.addStretch()
            role(button, "primary")
            refresh_button_icon(button)
            panel.addWidget(button, 0, Qt.AlignLeft)
        tabs.addTab(self.transfer_scroll, "Importar / exportar")

        report_tab = QWidget()
        report_tab.setObjectName("reportSettings")
        report_layout = QVBoxLayout(report_tab)
        report_layout.setContentsMargins(16, 14, 16, 14)
        content = QWidget()
        content.setMaximumWidth(1180)
        report_layout.addWidget(content)
        report_layout.addStretch()
        design = QVBoxLayout(content)
        design.setContentsMargins(0, 0, 0, 0)
        design.setSpacing(12)
        title_row = QHBoxLayout()
        title_row.addWidget(role(QLabel("Diseño del informe"), "studyDate"))
        title_row.addStretch()
        save_button = role(self._make_button("Guardar configuración", QStyle.SP_DialogSaveButton), "primary")
        refresh_button_icon(save_button)
        save_button.clicked.connect(self.save_report_settings)
        title_row.addWidget(save_button)
        design.addLayout(title_row)

        self.report_columns = QBoxLayout(QBoxLayout.TopToBottom)
        self.report_columns.setSpacing(14)
        design.addLayout(self.report_columns)
        header_panel, _, header = self._titled_panel("Encabezado")
        header.setSpacing(10)
        self.report_columns.addWidget(header_panel, 3)
        options = QVBoxLayout()
        options.setSpacing(12)
        self.report_columns.addLayout(options, 2)
        signature_panel, _, signature_layout = self._titled_panel("Firma del informe")
        signature_layout.setSpacing(8)
        options.addWidget(signature_panel)
        page_panel, _, page = self._titled_panel("Página")
        page.setSpacing(10)
        options.addWidget(page_panel)
        self.report_header_input = QTextEdit()
        self.report_header_input.setAcceptRichText(True)
        self.report_header_input.setMinimumHeight(135)
        self.report_header_input.setAccessibleName("Encabezado del informe")
        self.report_header_input.setHtml(
            self._normalize_report_header_html(
                db.get_setting("report_header_html", self._default_report_header_html())
            )
        )
        bold_button = QPushButton("Negrita")
        bold_button.setStyleSheet("font-weight: bold")
        bold_button.clicked.connect(self.toggle_report_header_bold)
        apply_all_button = QPushButton("Aplicar a todo")
        apply_all_button.setToolTip("Aplicar fuente, tamaño e interlineado a todo el encabezado")
        apply_all_button.clicked.connect(self.apply_report_header_format_to_all)
        self.report_font_family_input = QComboBox()
        self.report_font_family_input.addItem("Sans serif", "Sans Serif")
        self.report_font_family_input.addItem("Serif", "Serif")
        self.report_font_family_input.addItem("Monoespaciada", "Monospace")
        self.report_font_family_input.currentIndexChanged.connect(self.set_report_header_font_family)
        self.report_font_size_input = QSpinBox()
        self.report_font_size_input.setRange(8, 28)
        self.report_font_size_input.setValue(18)
        self.report_font_size_input.valueChanged.connect(self.set_report_header_font_size)
        self.report_line_height_input = QSpinBox()
        self.report_line_height_input.setRange(70, 160)
        self.report_line_height_input.setSuffix("%")
        self.report_line_height_input.setValue(int(db.get_setting("report_header_line_height", "85")))
        self.report_line_height_input.valueChanged.connect(self.set_report_header_line_height)
        font_tools = QHBoxLayout()
        for caption, field in (("Fuente", self.report_font_family_input),
                               ("Tamaño", self.report_font_size_input),
                               ("Interlineado", self.report_line_height_input)):
            group = QVBoxLayout()
            group.setSpacing(4)
            text = role(QLabel(caption), "muted")
            text.setBuddy(field)
            group.addWidget(text)
            group.addWidget(field)
            font_tools.addLayout(group, 2 if field is self.report_font_family_input else 1)
        header.addLayout(font_tools)
        format_buttons = QHBoxLayout()
        format_buttons.addWidget(bold_button)
        for caption, alignment in (("Izquierda", Qt.AlignLeft), ("Centro", Qt.AlignCenter),
                                   ("Derecha", Qt.AlignRight)):
            button = QPushButton(caption)
            button.clicked.connect(lambda checked=False, align=alignment: self.align_report_header(align))
            format_buttons.addWidget(button)
        format_buttons.addStretch()
        format_buttons.addWidget(apply_all_button)
        header.addLayout(format_buttons)
        header.addWidget(self.report_header_input, 1)

        header.addWidget(role(QLabel("Logo del encabezado"), "sectionTitle"))
        logo_row = QHBoxLayout()
        self.report_logo_preview = QLabel()
        self.report_logo_preview.setFixedSize(76, 64)
        self.report_logo_preview.setAlignment(Qt.AlignCenter)
        self.report_logo_preview.setStyleSheet("color: #627480; border: 1px solid #dce6eb; border-radius: 6px")
        logo_row.addWidget(self.report_logo_preview)
        self.report_logo_input = QLineEdit(db.get_setting("report_logo_path", "") or "")
        self.report_logo_input.setPlaceholderText("Sin imagen seleccionada")
        self.report_logo_input.setAccessibleName("Ruta del logo del encabezado")
        self.report_logo_input.setClearButtonEnabled(True)
        self.logo_preview_timer = QTimer(self, interval=250, singleShot=True)
        self.logo_preview_timer.timeout.connect(self._refresh_report_logo_preview)
        self.report_logo_input.textChanged.connect(lambda: self.logo_preview_timer.start())
        logo_button = self._make_button("Elegir logo", QStyle.SP_DialogOpenButton)
        logo_button.clicked.connect(self.select_report_logo)
        logo_row.addWidget(self.report_logo_input, 1)
        logo_row.addWidget(logo_button)
        header.addLayout(logo_row)
        self._report_signature_data=db.get_setting(report_signature.IMAGE_SETTING,'') or ''
        self._report_signature_name=db.get_setting(report_signature.NAME_SETTING,'') or ''
        self.report_signature_preview=QLabel()
        self.report_signature_preview.setFixedHeight(92)
        self.report_signature_preview.setAlignment(Qt.AlignCenter)
        self.report_signature_preview.setStyleSheet('background: white; border: 1px solid #dce6eb; border-radius: 6px;')
        signature_layout.addWidget(self.report_signature_preview)
        signature_buttons=QHBoxLayout()
        signature_load=self._make_button('Cargar firma',QStyle.SP_DialogOpenButton)
        signature_load.clicked.connect(self.select_report_signature)
        self.report_signature_remove=self._make_button('Quitar firma',QStyle.SP_TrashIcon)
        self.report_signature_remove.clicked.connect(self.clear_report_signature)
        signature_buttons.addWidget(signature_load)
        signature_buttons.addWidget(self.report_signature_remove)
        signature_buttons.addStretch()
        signature_layout.addLayout(signature_buttons)
        self.report_signature_default=QCheckBox('Incluir firma por defecto al guardar PDF')
        self.report_signature_default.setChecked(db.get_setting(report_signature.INCLUDE_SETTING,'0')=='1')
        signature_layout.addWidget(self.report_signature_default)
        signature_help = role(QLabel("El recuadro queda abajo a la derecha. Si no incluís la imagen, queda libre para firmar a mano."), 'muted')
        signature_help.setWordWrap(True)
        signature_layout.addWidget(signature_help)
        self._refresh_report_signature_preview()

        self.report_paper_size_input = QComboBox()
        self.report_paper_size_input.addItem("A4", "A4")
        self.report_paper_size_input.addItem("Legal", "Legal")
        self.report_paper_size_input.addItem("Carta", "Letter")
        saved_paper = db.get_setting("report_paper_size", "A4")
        self.report_paper_size_input.setCurrentIndex(self.report_paper_size_input.findData(saved_paper))
        paper_row = QHBoxLayout()
        paper_row.addWidget(QLabel("Tamaño de papel"))
        paper_row.addStretch()
        self.report_paper_size_input.setMinimumWidth(126)
        self.report_paper_size_input.setAccessibleName("Tamaño de papel")
        paper_row.addWidget(self.report_paper_size_input)
        page.addLayout(paper_row)
        page.addWidget(role(QLabel("Márgenes"), "muted"))
        margin_row = QGridLayout()
        self.report_margin_left_input = QSpinBox()
        self.report_margin_left_input.setRange(5, 40)
        self.report_margin_left_input.setSuffix(" mm")
        self.report_margin_left_input.setValue(int(db.get_setting("report_margin_left_mm", "12")))
        self.report_margin_top_input = QSpinBox()
        self.report_margin_top_input.setRange(5, 40)
        self.report_margin_top_input.setSuffix(" mm")
        self.report_margin_top_input.setValue(int(db.get_setting("report_margin_top_mm", "6")))
        self.report_margin_right_input = QSpinBox()
        self.report_margin_right_input.setRange(5, 40)
        self.report_margin_right_input.setSuffix(" mm")
        self.report_margin_right_input.setValue(int(db.get_setting("report_margin_right_mm", "12")))
        self.report_margin_bottom_input = QSpinBox()
        self.report_margin_bottom_input.setRange(5, 40)
        self.report_margin_bottom_input.setSuffix(" mm")
        self.report_margin_bottom_input.setValue(int(db.get_setting("report_margin_bottom_mm", "12")))
        for i, (label, field) in enumerate((("Izquierdo", self.report_margin_left_input),
                ("Superior", self.report_margin_top_input), ("Derecho", self.report_margin_right_input),
                ("Inferior", self.report_margin_bottom_input))):
            text = QLabel(label)
            text.setBuddy(field)
            field.setAccessibleName("Margen " + label.lower())
            margin_row.addWidget(text, i // 2, (i % 2) * 2)
            margin_row.addWidget(field, i // 2, (i % 2) * 2 + 1)
        margin_row.setHorizontalSpacing(10)
        page.addLayout(margin_row)
        # Windows puede calcular tamaños mínimos menores antes de aplicar el estilo de Qt.
        # En escritorios de 1024 px la barra lateral ya ocupa parte del ancho disponible.
        self.report_columns_min_width = max(
            1020, header_panel.minimumSizeHint().width() + options.minimumSize().width() + 64
        )
        self.report_scroll = self._scroll_content(report_tab)
        self.report_scroll.viewport().installEventFilter(self)
        tabs.addTab(self.report_scroll, "Informe")
        tabs.currentChanged.connect(
            lambda index: self._refresh_report_logo_preview() if tabs.widget(index) is self.report_scroll else None
        )
        tabs.addTab(self.device_scroll, 'Espirómetro')
        from app.update_panel import UpdatePanel
        self.updates = UpdatePanel(self, tabs)
        self.updates.page = self._scroll_content(self.updates)
        tabs.addTab(self.updates.page, 'Actualizaciones')
        self.about_browser = QTextBrowser()
        self.about_browser.setObjectName('aboutNeumoFlow')
        self.about_browser.setAccessibleName('Sobre NeumoFlow')
        self.about_browser.setFrameShape(QFrame.NoFrame)
        self.about_browser.setOpenExternalLinks(True)
        self.about_browser.document().setDocumentMargin(20)
        self.about_browser.document().setDefaultStyleSheet(
            'h1 {color: #0f766e; font-size: 22pt;} '
            'h2 {color: #164e63; font-size: 13pt; margin-top: 22px;} '
            'p {line-height: 140%;} a {color: #0f766e;}')
        self.about_browser.setHtml(about_html(__version__))
        tabs.addTab(self.about_browser, 'Sobre')

        layout.addWidget(tabs)
        return root

    # Función: Consulta el descriptor del driver guardado sin sustituir silenciosamente uno que
    #     falte.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: DriverDescriptor o None si ya no está registrado.
    def selected_driver(self):
        try:
            return driver_descriptor(self.driver_id)
        except ValueError:
            return None

    # Función: Comprueba si el driver seleccionado declara adquisición en vivo para un modo
    #     concreto.
    # Parámetros:
    #   mode: Modo de medición fvc/svc/mvv, o full/compact donde el método regula la tabla.
    # Devuelve: Bool.
    def supports_measurement(self, mode):
        descriptor = self.selected_driver()
        return descriptor is not None and descriptor.live and mode in descriptor.modes

    # Función: Actualiza nombre, imagen, capacidades, explicaciones y botones de equipo y sincroniza
    #     SVC/MVV con el driver elegido.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no abre USB por sí misma.
    def sync_driver_ui(self):
        show_transport = sys.platform.startswith(('linux', 'win32')) and self.driver_id == 'mir-spirobank-ii'
        self.transport_label.setVisible(show_transport)
        self.transport_combo.setVisible(show_transport)
        show_spp = sys.platform == 'win32' and self.using_bluetooth()
        self.spp_label.setVisible(show_spp)
        self.spp_combo.setVisible(show_spp)
        self.spp_refresh.setVisible(show_spp)
        if show_spp and not self.spp_combo.count():
            self.refresh_spp_ports()
        descriptor = self.selected_driver()
        self.usb_diagnostic_button.setVisible(sys.platform == 'win32' and self.driver_id == 'cpfs-d')
        name = descriptor.name if descriptor else 'Controlador no disponible'
        image_name = {
            'cpfs-d': 'cpfs-d.jpg',
            'mir-minispir-ii': 'mir-minispir-ii.png',
            'mir-spirobank-ii': 'mir-spirobank-ii.png',
        }.get(self.driver_id)
        image_path = Path(__file__).resolve().parent / 'data' / 'devices' / image_name if image_name else None
        pixmap = QPixmap(str(image_path)) if image_path else QPixmap()
        self.driver_image.clear()
        self.device_content.setMaximumWidth(610 if pixmap.isNull() else 1020)
        self.driver_image.setVisible(not pixmap.isNull())
        self.driver_image.setAccessibleName('Imagen de '+name)
        self.driver_image.setToolTip(name)
        if not pixmap.isNull():
            self.driver_image.setPixmap(pixmap.scaled(380, 240, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.setWindowTitle(APP_NAME + ' · ' + name)
        self.device_title.setText(name)
        can_calibrate = descriptor is not None and descriptor.calibration_profile in ('cpfs', 'mir-verification')
        mir_verification = descriptor is not None and descriptor.calibration_profile == 'mir-verification'
        allow_adjust = bool(not self.using_bluetooth() and mir_verification and descriptor.can_adjust_calibration)
        self.calibration_mir_mode.model().item(0).setEnabled(allow_adjust)
        entering_spirobank = (self.driver_id == 'mir-spirobank-ii' and
                              getattr(self, '_calibration_ui_driver', None) != self.driver_id)
        if mir_verification and (not allow_adjust or entering_spirobank) and self.calibration_mir_mode.currentData() == 'mir-adjust':
            previous = self.calibration_mir_mode.blockSignals(True)
            self.calibration_mir_mode.setCurrentIndex(1)
            self.calibration_mir_mode.blockSignals(previous)
        mir_adjust = allow_adjust and self.calibration_mir_mode.currentData() == 'mir-adjust'
        self.calibration_mir_mode.setVisible(mir_verification)
        self.calibration_mir_mode.setEnabled(self.calibration_worker is None)
        self.calibration_start_button.setText('Iniciar ajuste MIR' if mir_adjust else 'Iniciar verificación MIR' if mir_verification else 'Iniciar calibracion')
        self.calibration_stop_button.setText('Cancelar ajuste · restaurar anterior' if mir_adjust else 'Finalizar verificación' if mir_verification else 'Finalizar calibracion')
        self.calibration_save_button.setText('Aplicar correcciones MIR' if mir_adjust else 'Guardar calibracion')
        self.calibration_save_button.setVisible(not mir_verification or mir_adjust)
        self.calibration_volume_input.setEnabled(self.calibration_worker is None and
                                                not (mir_verification and self.calibration_strokes))
        self.calibration_table.setHorizontalHeaderLabels(
            ['N', 'Tipo', 'Vol (L)', 'Pico aprox.', 'Dur. aprox.', 'Error'] if mir_verification else
            ['N', 'Tipo', 'Vol (L)', 'Pico', 'Dur. (s)', 'Error'])
        for widget in (self.calibration_temp_input, self.calibration_pressure_input, self.calibration_humidity_input):
            widget.setEnabled(not mir_verification)
        for widget in self.calibration_environment_widgets:
            widget.setVisible(not mir_verification)
        stroke_hint = (
            'El Spirobank confirma cada volumen al invertir el sentido. Después del tercer ciclo, '
            'hacé un recorrido adicional para confirmar el anterior. '
            if self.driver_id == 'mir-spirobank-ii' else
            'Esperá a que aparezca cada volumen en la tabla. '
        )
        self.calibration_help.setText(
            ('MIR · El ajuste guarda los coeficientes anteriores y mide los recorridos sin corrección. '
             'Cancelar restaura los anteriores. Aplicar escribe y comprueba por lectura los nuevos. '
             'Mantené conectado el equipo hasta finalizar. ' if mir_adjust else
             'MIR · Verificación con los coeficientes actuales. ') +
            'Usá la turbina reutilizable y una jeringa de 3 L. '
            'Hacé recorridos completos de ida y vuelta, lentos, medios y rápidos. ' + stroke_hint +
            'Los datos se registran automáticamente. No se certifica la calibración clínica. '
            'Los campos ambientales no se aplican; la curva es una vista preliminar.' if mir_verification else '')
        if getattr(self, '_calibration_ui_driver', None) != self.driver_id:
            self._calibration_ui_driver = self.driver_id
            self.reset_calibration()
        if self.using_bluetooth():
            self.calibration_help.setText('Bluetooth · Solo verificación. Ajuste disponible por USB. ' + self.calibration_help.text())
            self.calibration_mir_mode.setEnabled(False)
        self.calibration_start_button.setEnabled(can_calibrate and self.calibration_worker is None)
        if descriptor:
            modes = ', '.join(mode.upper() for mode in ('fvc', 'svc', 'mvv') if mode in descriptor.modes)
            if show_transport:
                help_text = (
                    f'<b>Mediciones</b> ({modes}) por Bluetooth o USB.<br>'
                    '<b>Verificación con jeringa de 3 L</b> por Bluetooth o USB, sin cambiar los coeficientes.<br>'
                    '<b>Ajuste de calibración</b> solo por USB. Conectá el cable y seleccioná USB antes de ajustar.'
                )
                if show_spp:
                    help_text += ('<br>Emparejá <b>MIR DEVICE</b> en Windows. En Más opciones de Bluetooth → '
                                  'Puertos COM, buscá el puerto saliente de MIR DEVICE y seleccionalo arriba.')
                elif self.using_bluetooth():
                    help_text += '<br>Para usar Bluetooth, emparejá un único <b>MIR DEVICE</b> en Linux.'
                self.driver_description.setText('<p>' + help_text.replace('<br>', '</p><p>') +
                                                '</p><p>Las funciones MIR están en validación.</p>')
            else:
                self.driver_description.setText(f'<p><b>Mediciones disponibles</b> · {modes}</p>'
                    + ('Calibración y verificación MIR con jeringa de 3 L.' if allow_adjust else
                       'Verificación MIR con jeringa de 3 L.' if mir_verification else
                       'Calibración con jeringa disponible.' if can_calibrate else
                       'Este controlador no ofrece calibración con jeringa en esta pantalla.'))
        else:
            self.driver_description.setText('El controlador guardado no está instalado. Seleccioná un espirómetro disponible.')
        self.zero_button.setEnabled(bool(descriptor and descriptor.can_zero) and not self.capture_active)
        self.show_calibration_notice()
        for page in (self.svc_page, self.mvv_page):
            page.sync()

    # Función: Repone los puertos de Windows sin guardar cambios provocados por recargar la lista.
    def refresh_spp_ports(self):
        from app.devices.mir_bluetooth import windows_spp_ports
        try:
            ports = windows_spp_ports()
        except OSError:
            ports = {}
        with QSignalBlocker(self.spp_combo):
            self.spp_combo.clear()
            self.spp_combo.addItem('Seleccioná el COM saliente de MIR DEVICE' if ports else
                                   'Sin puertos Bluetooth disponibles', '')
            for name, hwid in ports.items():
                self.spp_combo.addItem(name, name + '|' + hwid)
            self.spp_combo.setCurrentIndex(max(0, self.spp_combo.findData(self.spp_selection)))

    # Función: Guarda el puerto elegido cuando el equipo está libre y revierte cambios durante la captura.
    def change_spp_port(self, index):
        if self.capture_active or self.worker is not None or self.calibration_worker is not None:
            self.refresh_spp_ports()
            QMessageBox.information(self, 'Conexión', 'Cerrá la conexión activa antes de cambiar el puerto.')
            return
        self.spp_selection = self.spp_combo.currentData() or ''
        db.set_setting('spirobank_windows_spp', self.spp_selection)
        self._connection_issue = ''
        self.update_device_indicator()

    # Función: Elige el transporte de la plataforma y fija el puerto de Windows para el trabajador.
    def bluetooth_factory(self):
        from app.devices.mir_bluetooth import bluetooth_driver, windows_bluetooth_driver
        if sys.platform == 'win32':
            from functools import partial
            return partial(windows_bluetooth_driver, self.spp_combo.currentData() or '')
        return bluetooth_driver

    # Función: Indica si el equipo seleccionado es el Spirobank y se eligió la conexión inalámbrica.
    def using_bluetooth(self):
        return self.driver_id == 'mir-spirobank-ii' and self.spirobank_bt

    # Función: Cambia la conexión solo en reposo e invalida el estado de la conexión anterior.
    def change_transport(self, index):
        if self.capture_active or self.worker is not None or self.calibration_worker is not None:
            with QSignalBlocker(self.transport_combo):
                self.transport_combo.setCurrentIndex(int(self.spirobank_bt))
            QMessageBox.information(self, 'Conexión', 'Cerrá la conexión activa antes de cambiar el transporte.')
            return
        self.spirobank_bt = self.transport_combo.currentData() == 'bluetooth'
        db.set_setting('spirobank_transport', self.transport_combo.currentData())
        self._usb_pending_driver = self._usb_last_attempt = None
        self._connection_issue = ''
        self.device_ready = False
        self.sync_driver_ui()
        self.update_device_indicator()

    # Función: Cambia y persiste el driver elegido solo cuando no hay captura, conexión o
    #     calibración activa; de lo contrario restaura el combo.
    # Parámetros:
    #   _index: Índice emitido por el combo; la función lee currentData para obtener el ID.
    # Devuelve: None; puede mostrar una indicación de esperar.
    def change_driver(self, _index):
        selected = self.driver_combo.currentData()
        if selected == self.driver_id:
            return
        if self.capture_active or self.worker is not None or self.calibration_worker is not None:
            with QSignalBlocker(self.driver_combo):
                self.driver_combo.setCurrentIndex(self.driver_combo.findData(self.driver_id))
            QMessageBox.information(self, 'Espirómetro', 'Esperá a que termine la conexión activa antes de cambiar de equipo.')
            return
        driver_descriptor(selected)  # Never silently fall back to another device.
        self.driver_id = selected
        self._connection_issue = ''
        db.set_setting(DEVICE_SETTING, selected)
        self.device_ready = False
        self.sync_driver_ui()
        self.update_device_indicator()

    # Función: Abre el diálogo importar/exportar solo fuera de captura/calibración y refresca fichas
    #     si hubo cambios confirmados.
    # Parámetros:
    #   exporting: Bool; True abre exportación .espiro, False importación de fuentes compatibles.
    # Devuelve: None.
    def open_transfer(self, exporting=False):
        if self.capture_active or self.calibration_worker is not None:
            QMessageBox.information(self, "Estudios", "Finalizá la captura o calibración antes de trasladar estudios.")
            return
        dialog = TransferDialog(self, exporting=exporting)
        dialog.exec()
        if dialog.changed:
            self.refresh_patients()
            if self.current_session_id is not None and db.get_session(self.current_session_id) is None:
                self.current_session_id = None
        dialog.deleteLater()

    # Función: Abre el selector de imagen y actualiza la ruta del logo en el formulario, sin
    #     guardarla si se cancela.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la persistencia ocurre al guardar configuración.
    def select_report_logo(self):
        dialog = file_dialog(self, "Seleccionar imagen", "Imagenes (*.png *.jpg *.jpeg *.bmp)")
        path = dialog.selectedFiles()[0] if dialog.exec() == QDialog.Accepted else ""
        dialog.deleteLater()
        if path:
            self.report_logo_input.setText(path)

    def _refresh_report_logo_preview(self):
        """Muestra el logo a escala sin modificar la imagen original ni la ruta guardada."""
        path = self.report_logo_input.text().strip()
        preview = self.report_logo_preview
        preview.clear()
        preview.setToolTip(path)
        if not path:
            preview.setText("Sin logo")
            return
        reader = QImageReader(path)
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(66, 54, Qt.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            preview.setText("Revisar")
            preview.setToolTip("No se pudo leer el logo. Revisá la ruta o elegí otra imagen.")
        else:
            preview.setPixmap(QPixmap.fromImage(image).scaled(66, 54, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # Función: Lee una firma elegida, la valida y convierte a PNG base64 autocontenido para la vista
    #     previa y configuración.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; muestra errores de imagen y no depende del archivo original después de guardar
    #     el ajuste.
    def select_report_signature(self):
        dialog=file_dialog(self,'Seleccionar imagen de firma','Imágenes (*.png *.jpg *.jpeg *.bmp *.webp)')
        path=dialog.selectedFiles()[0] if dialog.exec()==QDialog.Accepted else ''
        dialog.deleteLater()
        if not path:return
        try:
            encoded=report_signature.encode_image(report_signature.read_image(path))
        except ValueError as exc:
            QMessageBox.warning(self,'Firma del informe',str(exc))
            return
        self._report_signature_data=encoded
        self._report_signature_name=Path(path).name
        self.report_signature_default.setChecked(True)
        self._refresh_report_signature_preview()

    # Función: Quita del formulario la imagen y su nombre y desactiva la inclusión predeterminada.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; refresca controles/vista previa, pendiente de guardar los ajustes.
    def clear_report_signature(self):
        self._report_signature_data=''
        self._report_signature_name=''
        self.report_signature_default.setChecked(False)
        self._refresh_report_signature_preview()

    # Función: Actualiza miniatura, nombre y acciones de firma según exista un PNG base64 válido en
    #     el formulario.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; deshabilita opciones de inclusión/eliminación cuando la imagen es nula.
    def _refresh_report_signature_preview(self):
        image=report_signature.decode_image(self._report_signature_data)
        self.report_signature_preview.clear()
        if image.isNull():
            self.report_signature_preview.setText('Sin imagen de firma')
            self.report_signature_default.setChecked(False)
        else:
            pixmap=QPixmap.fromImage(image).scaled(300,80,Qt.KeepAspectRatio,Qt.SmoothTransformation)
            self.report_signature_preview.setPixmap(pixmap)
        self.report_signature_preview.setToolTip(self._report_signature_name)
        self.report_signature_default.setEnabled(not image.isNull())
        self.report_signature_remove.setEnabled(not image.isNull())

    # Función: Alterna negrita del texto seleccionado o párrafo actual en el editor de encabezado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def toggle_report_header_bold(self):
        fmt = QTextCharFormat()
        fmt.setFontWeight(QFont.Normal if self.report_header_input.fontWeight() > QFont.Normal else QFont.Bold)
        self._merge_report_header_format(fmt)

    # Función: Aplica el tamaño tipográfico elegido al rango actual del encabezado.
    # Parámetros:
    #   size: Tamaño de fuente en puntos.
    # Devuelve: None.
    def set_report_header_font_size(self, size):
        fmt = QTextCharFormat()
        fmt.setFontPointSize(size)
        self._merge_report_header_format(fmt)

    # Función: Aplica la familia de fuente seleccionada al rango actual del encabezado.
    # Parámetros:
    #   _args: Argumentos de señal Qt recibidos e ignorados por el callback.
    # Devuelve: None; consulta currentData del combo de familia.
    def set_report_header_font_family(self, *_args):
        fmt = QTextCharFormat()
        fmt.setFontFamily(self.report_font_family_input.currentData())
        self._merge_report_header_format(fmt)

    # Función: Establece interlineado proporcional y elimina márgenes extra de los párrafos
    #     seleccionados o actual.
    # Parámetros:
    #   percent: Interlineado en porcentaje de la altura normal de línea.
    # Devuelve: None.
    def set_report_header_line_height(self, percent):
        cursor = self.report_header_input.textCursor()
        block_fmt = QTextBlockFormat()
        block_fmt.setLineHeight(float(percent), QTextBlockFormat.ProportionalHeight.value)
        block_fmt.setTopMargin(0)
        block_fmt.setBottomMargin(0)
        if cursor.hasSelection():
            cursor.mergeBlockFormat(block_fmt)
        else:
            cursor.select(QTextCursor.BlockUnderCursor)
            cursor.mergeBlockFormat(block_fmt)
        self.report_header_input.setTextCursor(cursor)

    # Función: Cambia la alineación del bloque actual/seleccionado del encabezado y compacta sus
    #     márgenes.
    # Parámetros:
    #   alignment: Qt.AlignmentFlag, por ejemplo AlignLeft, AlignHCenter o AlignRight.
    # Devuelve: None.
    def align_report_header(self, alignment):
        cursor = self.report_header_input.textCursor()
        block_fmt = QTextBlockFormat()
        block_fmt.setAlignment(alignment)
        block_fmt.setTopMargin(0)
        block_fmt.setBottomMargin(0)
        cursor.mergeBlockFormat(block_fmt)
        self.report_header_input.setTextCursor(cursor)

    # Función: Combina formato de caracteres con la selección o el párrafo actual, normalizando
    #     encabezados de bloque si no hay selección.
    # Parámetros:
    #   fmt: QTextCharFormat con los atributos que deben aplicarse.
    # Devuelve: None.
    def _merge_report_header_format(self, fmt):
        cursor = self.report_header_input.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.BlockUnderCursor)
            block_fmt = QTextBlockFormat()
            block_fmt.setHeadingLevel(0)
            block_fmt.setTopMargin(0)
            block_fmt.setBottomMargin(0)
            cursor.mergeBlockFormat(block_fmt)
        cursor.mergeCharFormat(fmt)
        self.report_header_input.mergeCurrentCharFormat(fmt)

    # Función: Aplica familia, tamaño e interlineado del formulario a todo el documento de
    #     encabezado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; modifica el editor, todavía sin guardar SQLite.
    def apply_report_header_format_to_all(self):
        cursor = QTextCursor(self.report_header_input.document())
        cursor.select(QTextCursor.Document)
        char_fmt = QTextCharFormat()
        char_fmt.setFontFamily(self.report_font_family_input.currentData())
        char_fmt.setFontPointSize(self.report_font_size_input.value())
        cursor.mergeCharFormat(char_fmt)
        block_fmt = QTextBlockFormat()
        block_fmt.setTopMargin(0)
        block_fmt.setBottomMargin(0)
        block_fmt.setLineHeight(float(self.report_line_height_input.value()), QTextBlockFormat.ProportionalHeight.value)
        cursor.mergeBlockFormat(block_fmt)

    # Función: Guarda HTML, logo, firma, inclusión predeterminada, papel y márgenes tras normalizar
    #     bloques y confirma al usuario.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; escribe app_settings, no genera ni imprime un PDF.
    def save_report_settings(self):
        self._compact_report_header_blocks()
        db.set_setting("report_header_html", self.report_header_input.toHtml())
        db.set_setting("report_logo_path", self.report_logo_input.text().strip())
        db.set_setting(report_signature.IMAGE_SETTING,self._report_signature_data)
        db.set_setting(report_signature.NAME_SETTING,self._report_signature_name)
        db.set_setting(report_signature.INCLUDE_SETTING,'1' if self.report_signature_default.isChecked() else '0')
        db.set_setting("report_paper_size", self.report_paper_size_input.currentData())
        db.set_setting("report_header_line_height", str(self.report_line_height_input.value()))
        db.set_setting("report_margin_left_mm", str(self.report_margin_left_input.value()))
        db.set_setting("report_margin_top_mm", str(self.report_margin_top_input.value()))
        db.set_setting("report_margin_right_mm", str(self.report_margin_right_input.value()))
        db.set_setting("report_margin_bottom_mm", str(self.report_margin_bottom_input.value()))
        QMessageBox.information(self, "Configuración", "Configuración del informe guardada.")

    # Función: Normaliza todo el encabezado a párrafos sin márgenes y con el interlineado elegido
    #     para evitar separación accidental.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; afecta el documento del editor.
    def _compact_report_header_blocks(self):
        cursor = QTextCursor(self.report_header_input.document())
        cursor.select(QTextCursor.Document)
        block_fmt = QTextBlockFormat()
        block_fmt.setTopMargin(0)
        block_fmt.setBottomMargin(0)
        block_fmt.setLineHeight(float(self.report_line_height_input.value()), QTextBlockFormat.ProportionalHeight.value)
        block_fmt.setHeadingLevel(0)
        cursor.mergeBlockFormat(block_fmt)

    # Función: Proporciona un encabezado HTML centrado de respaldo cuando no hay configuración
    #     guardada.
    # Parámetros:
    #   Sin parámetros.
    # Devuelve: Cadena HTML de título.
    @staticmethod
    def _default_report_header_html():
        return "<p style='font-size:18pt; font-weight:700; text-align:center; margin:0;'>Informe espirometria</p>"

    # Función: Sustituye etiquetas h1/h2/h3 por párrafos para evitar márgenes implícitos al imprimir
    #     contenido antiguo.
    # Parámetros:
    #   html: Texto HTML del encabezado guardado.
    # Devuelve: Cadena HTML normalizada.
    @staticmethod
    def _normalize_report_header_html(html):
        return (
            html.replace("<h1", "<p")
            .replace("</h1>", "</p>")
            .replace("<h2", "<p")
            .replace("</h2>", "</p>")
            .replace("<h3", "<p")
            .replace("</h3>", "</p>")
        )

    # Función: Sale del modo edición, borra la búsqueda, recarga el modelo y muestra la lista de
    #     fichas.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def show_patients(self):
        self.editing_patient_id = None
        with QSignalBlocker(self.patient_search_input):self.patient_search_input.clear()
        self.refresh_patients()
        self.stack.setCurrentWidget(self.patient_list_page)

    # Función: Valida capacidad, jeringa y modo del equipo, cierra una sesión de medición previa y
    #     crea el worker/hilo de calibración con controles bloqueados.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; errores de requisitos se informan sin iniciar hardware.
    def start_calibration_session(self):
        if self.using_bluetooth() and self.calibration_mir_mode.currentData() != 'mir-verification':
            return
        descriptor = self.selected_driver()
        if descriptor is None or descriptor.calibration_profile not in ('cpfs', 'mir-verification'):
            QMessageBox.information(self, 'Calibración', 'El controlador seleccionado no admite este procedimiento de calibración.')
            return
        if self.calibration_worker is not None:
            return
        if descriptor.calibration_profile == 'mir-verification' and self._mir_calibration_target() != 3.0:
            QMessageBox.warning(self, 'Verificación MIR', 'Para verificar este equipo, usá una jeringa de 3 L.')
            return
        if self.worker is not None:
            self._pending_calibration_start = True
            self._device_requested = False
            self.worker.shutdown()
            self.calibration_status_label.setText("Liberando el espirómetro del estudio")
            return
        self._connection_issue = ''
        # A new acquisition must not reuse strokes from the previous session.
        # Saved calibration factors remain active in spirometry.
        self.reset_calibration()
        self.calibration_thread = QThread()
        inputs = self._calibration_inputs()
        environment = (dict(zip(('syringe_volume_L', 'temperature_C', 'pressure_mmHg', 'humidity_pct'), inputs))
                       if inputs is not None else None)
        if descriptor.calibration_profile == 'mir-verification':
            environment = {'syringe_volume_L': self._mir_calibration_target(),
                           'mode': self.calibration_mir_mode.currentData(), 'host_btps_applied': False}
        if self.using_bluetooth():
            self.calibration_worker = CalibrationSessionWorker(environment=environment, driver_id=self.driver_id,
                                                               driver_factory=self.bluetooth_factory())
        else:
            self.calibration_worker = CalibrationSessionWorker(environment=environment, driver_id=self.driver_id)
        self.calibration_worker.moveToThread(self.calibration_thread)
        self.calibration_thread.started.connect(self.calibration_worker.run)
        self.calibration_worker.status.connect(self.calibration_status_label.setText)
        self.calibration_worker.progress.connect(self.update_live_calibration_curve)
        self.calibration_worker.stroke_finished.connect(self.calibration_stroke_finished)
        self.calibration_worker.ready.connect(self.calibration_session_ready)
        self.calibration_worker.failed.connect(self.calibration_failed)
        self.calibration_worker.recording_saved.connect(self.calibration_recording_saved)
        self.calibration_worker.calibration_info.connect(self.calibration_device_info)
        self.calibration_worker.calibration_applied.connect(self.calibration_device_applied)
        self.calibration_worker.closed.connect(self.calibration_thread.quit)
        self.calibration_worker.failed.connect(self.calibration_thread.quit)
        self.calibration_thread.finished.connect(self.calibration_thread_finished)
        self.calibration_start_button.setEnabled(False)
        self.calibration_volume_input.setEnabled(False)
        self.calibration_reset_button.setEnabled(False)
        self.calibration_mir_mode.setEnabled(False)
        self.update_device_indicator()
        self.calibration_thread.start()

    # Función: Habilita la parada cuando el worker confirmó que el equipo y el procedimiento están
    #     preparados.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def calibration_session_ready(self):
        self.calibration_stop_button.setEnabled(True)

    # Función: Guarda los coeficientes/identidad iniciales recibidos del equipo y vuelve a calcular
    #     el resumen visible.
    # Parámetros:
    #   info: Dict de estado inicial de verificación/ajuste emitido por el worker.
    # Devuelve: None.
    def calibration_device_info(self, info):
        self.calibration_info = info
        self.refresh_calibration_result()

    # Función: Presenta las correcciones MIR confirmadas por lectura y deja pendiente su
    #     verificación de volumen y reconexión.
    # Parámetros:
    #   info: Dict de propuesta aplicada con coeficientes leídos en centésimas de porcentaje.
    # Devuelve: None; deshabilita otra aplicación inmediata.
    def calibration_device_applied(self, info):
        self.calibration_status_label.setText('Correcciones MIR aplicadas')
        self.calibration_result_label.setText(
            f"MIR · Correcciones aplicadas y comprobadas por lectura: esp {info['expiration_raw']/100:+.2f}% · "
            f"ins {info['inspiration_raw']/100:+.2f}%. Falta verificar los volúmenes y la persistencia al reconectar el equipo.")
        self.calibration_save_button.setEnabled(False)

    # Función: Conserva la ruta de auditoría y la presenta como ayuda sin sobrescribir estados
    #     finales/error importantes.
    # Parámetros:
    #   path: Ruta textual del registro de esta sesión entregada por el worker.
    # Devuelve: None.
    def calibration_recording_saved(self, path):
        self.last_calibration_recording = path
        self.calibration_status_label.setToolTip(f"Registro de esta sesión: {path}")
        if self.selected_driver().calibration_profile == 'mir-verification':
            if self.calibration_status_label.text() not in (
                    'Captura MIR finalizada', 'Correcciones MIR aplicadas', 'Error',
                    'Verificación completada · captura finalizada automáticamente'):
                self.calibration_status_label.setText('Registro de verificación MIR guardado')
            self.calibration_status_label.setToolTip(path)

    # Función: Solicita shutdown cooperativo del worker de calibración si está activo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no destruye el hilo antes de que libere sus recursos.
    def stop_calibration_session(self):
        if self.calibration_worker is not None:
            self.calibration_worker.shutdown()

    # Función: Añade un punto de avance y muestra los golpes finalizados junto con el golpe actual.
    # Parámetros:
    #   point: Tripleta (tiempo s, volumen L, flujo L/s) del golpe de jeringa.
    # Devuelve: None.
    def update_live_calibration_curve(self, point):
        self.live_calibration_curve.append(point)
        curves = [stroke["curva"] for stroke in self.calibration_strokes if stroke.get("curva")]
        self.calibration_chart.set_curves([*curves, self.live_calibration_curve])

    # Función: Conserva un golpe completo, refresca tabla/resumen y distingue descartes; limpia el
    #     trazo provisional al terminar.
    # Parámetros:
    #   stroke: Dict del golpe de jeringa o None si quedó incompleto.
    # Devuelve: None; un stroke vacío no se guarda.
    def calibration_stroke_finished(self, stroke):
        if not stroke:
            if self.calibration_worker is not None:
                self.live_calibration_curve = []
            return
        else:
            self.calibration_strokes.append(stroke)
            self.refresh_calibration_table()
            self.refresh_calibration_result()
            self.calibration_status_label.setText(
                'Recorrido descartado. Repetilo.' if stroke.get('calibration_accepted') is False
                else 'Golpe guardado')
        self.live_calibration_curve = []

    # Función: Traduce fallos de calibración/USB, distingue fin nativo MIR y cero inestable y
    #     actualiza disponibilidad y mensajes.
    # Parámetros:
    #   trace: Traceback o descripción textual de un fallo del worker; se traduce a un mensaje para
    #     el operador.
    # Devuelve: None; muestra advertencias/errores sin aprobar una calibración fallida.
    def calibration_failed(self, trace):
        self._connection_issue = 'Error de conexión o calibración'
        self._connection_detail = self._device_error_message(trace)
        self.update_device_indicator()
        if 'El MiniSpir II finalizó la captura de jeringa (04).' in trace:
            self.calibration_save_button.setEnabled(False)
            self.calibration_status_label.setText('Captura MIR finalizada')
            self.refresh_calibration_result()
            QMessageBox.warning(self, 'Captura MIR finalizada',
                                'El MiniSpir II terminó la captura antes de que se solicitara la parada. '
                                'Los recorridos completos quedaron en el registro. '
                                'Volvé a iniciar la captura para repetir la prueba.')
            return
        if "Cero inestable o fuera de rango:" in trace:
            self.calibration_status_label.setText("Repetir puesta a cero")
            QMessageBox.warning(self, "Puesta a cero incompleta",
                                self._device_error_message(trace, zero_action="Iniciar calibracion"))
            return
        self.calibration_status_label.setText("Error")
        from app.windows_usb import needs_diagnosis
        if needs_diagnosis(trace) and self.show_usb_diagnostic(trace):
            return
        QMessageBox.critical(self, "Calibracion", self._device_error_message(trace))

    # Función: Libera referencias del worker/hilo terminado, restaura controles y, si se solicitó,
    #     vuelve a preparar el estudio.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def calibration_thread_finished(self):
        self.calibration_stop_button.setEnabled(False)
        self.calibration_reset_button.setEnabled(True)
        self.calibration_save_button.setEnabled(False)
        self.calibration_worker = None
        self.calibration_thread = None
        self.sync_driver_ui()
        if (self.calibration_status_label.text() == 'Captura MIR finalizada'
                and self.calibration_mir_mode.currentData() == 'mir-adjust'):
            self.refresh_calibration_result()
            self.calibration_status_label.setText('Ajuste finalizado sin aplicar · coeficientes anteriores restaurados')
        self.update_device_indicator()
        for page in (self.svc_page,self.mvv_page):
            page.sync()
        if self._device_requested:
            self.ensure_study_device()

    # Función: Solicita detener una sesión activa y limpia golpes, curvas y resumen para empezar una
    #     verificación nueva.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no borra ni cambia la calibración persistente ya guardada.
    def reset_calibration(self):
        if self.calibration_worker is not None:
            self.calibration_worker.shutdown()
        self.calibration_strokes = []
        self.calibration_info = None
        self.live_calibration_curve = []
        self.calibration_table.setRowCount(0)
        self.calibration_chart.set_curves([])
        self.calibration_result_label.setText(
            ("Pendiente de calibrar con jeringa" if spirometry._cal.get("fecha") == "pendiente" else
             f"Actual: esp {spirometry.FACTOR_ESP:.6f}    ins {spirometry.FACTOR_INS:.6f}")
        )
        self.calibration_save_button.setEnabled(False)
        self.calibration_status_label.setText("Listo")
        if self.selected_driver() and self.selected_driver().calibration_profile == 'mir-verification':
            if self.calibration_worker is None:
                self.calibration_volume_input.setEnabled(True)
            self.refresh_calibration_result()

    # Función: Representa todos los golpes con volumen, pico, duración y estado, resaltando fuera de
    #     tolerancia y actualizando el gráfico.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no reescribe las muestras de los golpes.
    def refresh_calibration_table(self):
        from app.devices.mir_calibration import verification_volume_ok

        descriptor = self.selected_driver()
        mir = descriptor is not None and descriptor.calibration_profile == 'mir-verification'
        target = self._mir_calibration_target() if mir else None
        verifying = target == 3 and self.calibration_mir_mode.currentData() == 'mir-verification'
        self.calibration_table.setRowCount(len(self.calibration_strokes))
        for row, stroke in enumerate(self.calibration_strokes):
            volume = stroke['vol_modelo']
            error_text = ''
            if target:
                error_pct = (abs(volume) / target - 1) * 100
                error_text = f'{error_pct:+.2f}'.rstrip('0').rstrip('.').replace('.', ',') + '%'
            values = [
                str(row + 1),
                stroke["direction"].upper(),
                f"{volume:+.3f}",
                f"{stroke['pico']:.2f}",
                f"{stroke['duracion']:.2f}",
                error_text,
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if verifying and not verification_volume_ok(volume):
                    item.setBackground(QColor('#fee2e2'))
                    item.setForeground(QColor('#b91c1c'))
                    item.setToolTip('Fuera del límite de verificación de ±3 %. Repetí esta maniobra.')
                self.calibration_table.setItem(row, col, item)
        self.calibration_chart.set_curves([stroke["curva"] for stroke in self.calibration_strokes if stroke.get("curva")])

    # Función: Lee jeringa y condiciones ambientales, acepta coma decimal y comprueba volumen
    #     positivo y condiciones físicas.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Tupla (litros, temperatura °C, presión mmHg, humedad %) o None si hay un dato
    #     inválido.
    def _calibration_inputs(self):
        try:
            values = (
                float(self.calibration_volume_input.text().replace(",", ".")),
                float(self.calibration_temp_input.text().replace(",", ".")),
                float(self.calibration_pressure_input.text().replace(",", ".")),
                float(self.calibration_humidity_input.text().replace(",", ".")),
            )
            if not 0 < values[0] < float("inf"):
                return None
            spirometry.btps_factor(values[1], values[2], values[3])
            return values
        except ValueError:
            return None

    # Función: Lee el volumen nominal del control y comprueba que esté entre 0 y 10 L.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Float o None; la exigencia concreta de 3 L se valida al iniciar el perfil MIR.
    def _mir_calibration_target(self):
        try:
            value = float(self.calibration_volume_input.text().replace(',', '.'))
            return value if 0 < value <= 10 else None
        except ValueError:
            return None

    # Función: Recalcula el resumen por equipo: verificación/propuesta MIR o factores diarios CPFS;
    #     habilita guardar solo cuando se cumplen los requisitos.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no escribe coeficientes ni archivos de calibración.
    def refresh_calibration_result(self):
        descriptor = self.selected_driver()
        if descriptor and descriptor.calibration_profile == 'mir-verification':
            from app.devices.mir_calibration import verification_result
            target = self._mir_calibration_target()
            self.calibration_save_button.setEnabled(False)
            self.calibration_result_label.setStyleSheet('')
            if target is None:
                self.calibration_result_label.setText('Ingresá el volumen de la jeringa (3 L).')
                return
            result = verification_result(self.calibration_strokes, target)
            parts = []
            for direction, label in (('push', 'Espiración'), ('pull', 'Inspiración')):
                stats = result[direction]
                parts.append(f"{label}: {stats['count']} recorridos" +
                             (f" · promedio {stats['mean_l']:.3f} L" if stats['count'] else ''))
            info = getattr(self, 'calibration_info', None)
            if info:
                parts.append(f"Correcciones leídas: esp {info['expiration_pct']:+.2f}% · ins {info['inspiration_pct']:+.2f}% · BTPS equipo {info['device_btps']:.3f}")
            parts.append('Verificación · coeficientes conservados')
            if self.calibration_mir_mode.currentData() == 'mir-adjust':
                proposal = next((s.get('calibration_proposal') for s in reversed(self.calibration_strokes)), None)
                ready = bool(proposal and proposal['coverage_complete'] and
                             all(result[k]['count'] >= 3 for k in result))
                capture_ended = self.calibration_status_label.text() == 'Captura MIR finalizada'
                can_apply = ready and self.calibration_worker is not None and not capture_ended
                parts[-1] = ('Correcciones propuestas: esp ' + f"{proposal['expiration_raw']/100:+.2f}% · ins {proposal['inspiration_raw']/100:+.2f}%"
                             if proposal else 'Pendiente de recorridos completos en ambos sentidos')
                rejected = {direction: sum(
                    stroke.get('direction') == direction and stroke.get('calibration_accepted') is False
                    for stroke in self.calibration_strokes) for direction in ('push', 'pull')}
                if any(rejected.values()):
                    parts.append(f"Descartados fuera de ±15%: esp {rejected['push']}/20 · ins {rejected['pull']}/20. Repetí esos recorridos.")
                if proposal and not ready:
                    pending = []
                    for direction, label in (('push', 'espiración'), ('pull', 'inspiración')):
                        remaining = 3 - result[direction]['count']
                        if remaining > 0:
                            unit = 'recorrido' if remaining == 1 else 'recorridos'
                            pending.append(f'{remaining} {unit} más en {label}')
                        counts = proposal['flow_bins'][direction]['counts']
                        ranges = [f'{low / 100:g}–{high / 100:g}'.replace('.', ',')
                                  for (low, high), count in zip(proposal['flow_bounds_cl_s'], counts) if not count]
                        if ranges:
                            pending.append(f'{label} a {", ".join(ranges)} L/s')
                    if pending:
                        parts.append('Falta completar ' + ' · '.join(pending) + '.')
                if can_apply:
                    parts.append('Ajuste listo. Presioná «Aplicar correcciones MIR» para terminar y guardar.')
                    self.calibration_result_label.setStyleSheet('color: #166534; font-weight: 600;')
                elif capture_ended:
                    parts.append('La captura terminó. Iniciá un nuevo ajuste para aplicar correcciones.')
                elif proposal is None:
                    parts.append('Requiere ≥3 recorridos por sentido y cobertura de cuatro rangos de flujo; si falta cobertura, variá la velocidad.')
                self.calibration_save_button.setEnabled(can_apply)
            else:
                from app.devices.mir_calibration import verification_quality
                quality = verification_quality(self.calibration_strokes, target)
                strokes = [stroke for stroke in self.calibration_strokes
                           if stroke.get('calibration_accepted', True)]
                valid_volumes = quality['volumes_ok']
                enough_directions = quality['directions_ok']
                times_in_range = quality['durations_ok']
                flow_varies = quality['flow_varies']
                high_flow_covered = quality['high_flow_covered']
                if not strokes:
                    parts.append('Hacé ciclos completos push y pull con la jeringa de 3 L.')
                elif not enough_directions:
                    pending = [f"{max(0, 3 - result[d]['count'])} más en {label}"
                               for d, label in (('push', 'espiración'), ('pull', 'inspiración'))
                               if result[d]['count'] < 3]
                    parts.append('Falta ' + ' y '.join(pending) + '.')
                if strokes and not valid_volumes:
                    parts.append('Hay recorridos fuera de 2,91–3,09 L. Repetí la verificación.')
                if strokes and not times_in_range:
                    parts.append('Variá la velocidad. Cada recorrido debe durar entre 0,5 y 6 s.')
                if strokes and times_in_range and not flow_varies:
                    parts.append('Falta variar más el flujo entre recorridos lentos, medios y rápidos.')
                if strokes and not high_flow_covered:
                    parts.append('Falta un recorrido rápido con pico de 6–12 L/s en cualquier sentido.')
                if quality['complete']:
                    parts.append('Criterios completos. NeumoFlow finaliza la captura automáticamente.')
                    self.calibration_result_label.setStyleSheet('color: #166534; font-weight: 600;')
            self.calibration_result_label.setText('    '.join(parts))
            self.calibration_result_label.setWordWrap(True)
            return
        inputs = self._calibration_inputs()
        if inputs is None:
            self.calibration_result_label.setText("Completar datos ambientales para calcular la calibracion.")
            self.calibration_save_button.setEnabled(False)
            return
        volume, temp, pressure, humidity = inputs
        pushes = [s for s in self.calibration_strokes if s["direction"] == "push"]
        pulls = [s for s in self.calibration_strokes if s["direction"] == "pull"]
        result = spirometry.calcular_resultado_calibracion(pushes, pulls, temp, pressure, humidity, volume)
        if result is None:
            self.calibration_result_label.setText(
                f"Golpes: PUSH {len(pushes)}    PULL {len(pulls)}    "
                + ("Pendiente de calibrar con jeringa" if spirometry._cal.get("fecha") == "pendiente" else
                   f"Actual: esp {spirometry.FACTOR_ESP:.6f}    ins {spirometry.FACTOR_INS:.6f}")
            )
            self.calibration_save_button.setEnabled(False)
            return
        self.calibration_result_label.setText(
            f"PUSH {len(pushes)} prom {result['prom_push']:.3f} L error {format_percent(result['err_esp'])}%    "
            f"PULL {len(pulls)} prom {result['prom_pull']:.3f} L error {format_percent(result['err_ins'])}%    "
            f"Nuevo: esp {result['factor_esp']:.6f} ins {result['factor_ins']:.6f}    "
            f"{'Dentro de tolerancia' if result['ok_ats'] else 'Fuera de tolerancia'}"
        )
        self.calibration_result_label.setStyleSheet(
            "color: #166534; font-weight: 600;" if result["ok_ats"] else "color: #b91c1c; font-weight: 600;"
        )
        self.calibration_save_button.setEnabled(len(pushes) >= 4 and len(pulls) >= 4 and result["ok_ats"])

    # Función: Para MIR solicita aplicar una propuesta habilitada; para CPFS confirma y persiste
    #     factores válidos y los activa en memoria.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; requiere condiciones/golpes adecuados y comunica la acción completada.
    def save_calibration(self):
        descriptor = self.selected_driver()
        if descriptor and descriptor.calibration_profile == 'mir-verification':
            if (descriptor.can_adjust_calibration and self.calibration_mir_mode.currentData() == 'mir-adjust' and self.calibration_worker is not None
                    and self.calibration_save_button.isEnabled()):
                self.calibration_save_button.setEnabled(False)
                self.calibration_stop_button.setEnabled(False)
                self.calibration_status_label.setText('Aplicando y comprobando correcciones MIR')
                self.calibration_worker.apply_calibration()
            return
        if descriptor is None or descriptor.calibration_profile != 'cpfs':
            return
        inputs = self._calibration_inputs()
        if inputs is None:
            QMessageBox.warning(self, "Calibracion", "Completar volumen y datos ambientales.")
            return
        volume, temp, pressure, humidity = inputs
        pushes = [s for s in self.calibration_strokes if s["direction"] == "push"]
        pulls = [s for s in self.calibration_strokes if s["direction"] == "pull"]
        result = spirometry.calcular_resultado_calibracion(pushes, pulls, temp, pressure, humidity, volume)
        if result is None or len(pushes) < 4 or len(pulls) < 4:
            QMessageBox.warning(self, "Calibracion", "Se requieren al menos 4 PUSH y 4 PULL.")
            return
        if not result["ok_ats"]:
            QMessageBox.warning(
                self,
                "Calibracion",
                "Calibracion fuera de tolerancia: PUSH y PULL deben quedar dentro de +/-3%.",
            )
            return
        cal = {
            "volumen_jeringa": volume,
            "factor_esp": result["factor_esp"],
            "factor_ins": result["factor_ins"],
            "golpes_push": pushes,
            "golpes_pull": pulls,
            "temperatura_C": temp,
            "presion_mmHg": pressure,
            "humedad_pct": humidity,
            "btps_factor": round(result["btps_factor"], 4),
            "fecha": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "nota": f"calibracion GUI err_esp={result['err_esp']:.2f}%, err_ins={result['err_ins']:.2f}%",
        }
        spirometry.guardar_calibracion(cal)
        spirometry.aplicar_calibracion(cal)
        if self.calibration_worker is not None:
            self.calibration_worker.shutdown()
        self.calibration_result_label.setText(
            f"Calibracion activa: esp {spirometry.FACTOR_ESP:.6f}    ins {spirometry.FACTOR_INS:.6f}"
        )
        self.calibration_result_label.setStyleSheet("color: #166534; font-weight: 600;")
        QMessageBox.information(self, "Calibracion", "Calibracion guardada y aplicada.")

    # Función: Consulta las fichas una vez, reemplaza los datos del modelo y reaplica la búsqueda
    #     activa con su contador.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no carga las curvas de los estudios.
    def refresh_patients(self):
        self.patients = list(db.list_patients())
        self.patient_model.load_patients(self.patients,self.patient_search_input.text())
        self.filter_patients(self.patient_search_input.text() if hasattr(self, "patient_search_input") else "")

    # Función: Limpia el formulario y precarga la etnia elegida para las altas nuevas.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no crea registros hasta guardar.
    def show_new_patient(self):
        self.editing_patient_id = None
        self.patient_form_title.setText("Nuevo paciente")
        self.save_patient_button.setText("Guardar paciente")
        self.last_name_input.clear()
        self.first_name_input.clear()
        self.dni_input.clear()
        self.birth_date_input.clear()
        self.patient_no_btps.setChecked(False)
        self.sex_input.setCurrentIndex(0)
        default = self.default_ethnicity_combo.currentData()
        self.ethnicity_input.setCurrentIndex(max(0, self.ethnicity_input.findData(default)))
        self.ethnicity_hint.setVisible(bool(default))
        self.stack.setCurrentWidget(self.new_patient_page)

    # Función: Aplica la consulta al modelo precalculado y muestra cantidad visible/total sin
    #     reconstruir widgets por paciente.
    # Parámetros:
    #   text: Texto visible del control o consulta de búsqueda.
    # Devuelve: None.
    def filter_patients(self, text):
        needle = text.strip().lower()
        self.patient_model.set_query(text)
        count=self.patient_model.rowCount()
        self.patient_count_label.setText(
            f"Pacientes: {count} / {len(self.patients)}" if needle
            else f"Total de pacientes: {len(self.patients)}"
        )

    # Función: Valida identificación/fechas/DNI y crea o actualiza la ficha; si es el paciente del
    #     estudio abierto refresca predichos y cabeceras sin recalcular mediciones.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; muestra errores sin guardar una ficha inválida y refresca la vista al
    #     completar.
    def save_patient(self):
        last_name = self.last_name_input.text().strip()
        first_name = self.first_name_input.text().strip()
        dni = self.dni_input.text().strip()
        birth_date_text = self.birth_date_input.text().strip()
        birth_date_digits = "".join(char for char in birth_date_text if char.isdigit())

        if not last_name or not first_name or not dni or len(birth_date_digits) != 8:
            QMessageBox.warning(
                self,
                "Paciente",
                "Apellido, nombre, DNI y fecha de nacimiento son obligatorios.",
            )
            return
        try:
            birth_date = datetime.strptime(birth_date_text, "%d/%m/%Y").date().isoformat()
        except ValueError:
            QMessageBox.warning(self, "Paciente", "La fecha de nacimiento debe tener formato DD/MM/AAAA.")
            return
        existing_patient = db.get_patient_by_dni(dni)
        if existing_patient is not None and existing_patient["id"] != self.editing_patient_id:
            QMessageBox.warning(self, "Paciente", "Ya existe un paciente con ese DNI.")
            return
        if self.editing_patient_id is None:
            patient_id = db.create_patient(
                last_name,
                first_name,
                dni,
                birth_date,
                self.sex_input.currentData(),
                self.ethnicity_input.currentData(),
                no_btps=self.patient_no_btps.isChecked(),
            )
        else:
            patient_id = self.editing_patient_id
            db.update_patient(
                patient_id,
                last_name,
                first_name,
                dni,
                birth_date,
                self.sex_input.currentData(),
                self.ethnicity_input.currentData(),
                no_btps=self.patient_no_btps.isChecked(),
            )
            self.editing_patient_id = None
        self.current_patient_id = patient_id
        session=db.get_session(self.current_session_id) if self.current_session_id is not None else None
        if session is not None and session['patient_id']==patient_id:
            patient=db.get_patient(patient_id)
            name=f"{patient['first_name']} {patient['last_name']}"
            for label in (self.measurement_patient_label,self.summary_patient_label):label.setText(name)
            for label in (self.measurement_patient_data_label,self.summary_patient_data_label):
                label.setText(self._patient_header_details(patient, session))
            self.refresh_study_summary()
            self.svc_page.load();self.mvv_page.load()
        self.refresh_patients()
        self.show_patient_detail()

    # Función: Conserva el punto de entrada de alta delegando a la misma validación y guardado que
    #     la edición.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def create_patient(self):
        self.save_patient()

    # Función: Obtiene el ID real del índice del modelo y muestra sus estudios si hay selección
    #     válida.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def open_selected_patient(self):
        index = self.patient_table.currentIndex()
        if not index.isValid():
            return
        self.current_patient_id = index.sibling(index.row(),0).data(Qt.UserRole)
        self.show_patient_detail()

    # Función: Carga la ficha seleccionada en el formulario de edición sin inferir sexo/etnia
    #     ausentes; si ya no existe refresca la lista.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; los cambios se persisten solo al guardar.
    def edit_selected_patient(self):
        index = self.patient_table.currentIndex()
        if not index.isValid():
            return
        patient_id = index.sibling(index.row(),0).data(Qt.UserRole)
        patient = db.get_patient(patient_id)
        if patient is None:
            self.refresh_patients()
            return
        self.editing_patient_id = patient_id
        self.patient_form_title.setText("Editar paciente")
        self.save_patient_button.setText("Guardar cambios")
        self.last_name_input.setText(patient["last_name"] or "")
        self.first_name_input.setText(patient["first_name"] or "")
        self.patient_no_btps.setChecked(bool(patient['no_btps']))
        self.dni_input.setText(patient["dni"] or "")
        self.birth_date_input.setText(self._fmt_birth_date(patient["birth_date"]) if patient["birth_date"] else "")
        self.sex_input.setCurrentIndex(max(0, self.sex_input.findData(patient["sex"] or "")))
        self.ethnicity_hint.hide()
        ethnicity_index = self.ethnicity_input.findData(patient["ethnicity"] or "")
        self.ethnicity_input.setCurrentIndex(max(0,ethnicity_index))
        self.stack.setCurrentWidget(self.new_patient_page)

    # Función: Crea el enlace de nombre que devuelve a la lista de estudios de la ficha.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: PatientStudyLink con estilo de título y señal conectada.
    def _patient_study_link(self):
        label = role(PatientStudyLink(), 'pageTitle')
        label.activated.connect(self.back_to_patient_studies)
        return label

    # Función: Vuelve a los estudios del paciente solo fuera de captura; si se está midiendo informa
    #     que hay que finalizar primero.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def back_to_patient_studies(self):
        if self.capture_active:
            message = 'Finalizá la maniobra para volver a los estudios del paciente'
            if self._capture_page is not None:
                self._capture_page.status.setText(message)
            else:
                self.status_label.setText(message)
            return
        self.show_patient_detail()

    # Función: Consulta y presenta cabecera, estudios y tendencia de la ficha actual, conservando la
    #     pestaña cuando sigue siendo el mismo paciente.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; vuelve a la lista si la ficha dejó de existir.
    def show_patient_detail(self):
        patient = db.get_patient(self.current_patient_id)
        if patient is None:
            self.show_patients()
            return
        self.patient_name_label.setText(f"{patient['first_name']} {patient['last_name']}")
        self.patient_data_label.setText(self._patient_header_details(patient))
        studies = db.list_sessions_for_patient(self.current_patient_id)
        self.study_table.setRowCount(len(studies))
        for row, study in enumerate(studies):
            self.study_table.setItem(row, 0, QTableWidgetItem(str(study["id"])))
            created_at = datetime.fromisoformat(study["created_at"]).strftime("%d/%m/%Y %H:%M")
            self.study_table.setItem(row, 1, QTableWidgetItem(created_at))
        if getattr(self, '_history_patient_id', None) != self.current_patient_id:
            self.patient_history_tabs.setCurrentIndex(0)
        self._history_patient_id = self.current_patient_id
        self.history_page.load(self.current_patient_id)
        self.stack.setCurrentWidget(self.patient_detail_page)

    # Función: Refresca el IMC a partir del peso y la altura editados en el estudio.
    def update_study_bmi(self):
        self.study_bmi_label.setText(format_bmi(self.study_weight_input.text(), self.study_height_input.text()))

    # Función: Precarga edad, peso y talla de la ficha en el formulario de nuevo estudio.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no crea un estudio todavía.
    def show_new_study(self):
        patient = db.get_patient(self.current_patient_id)
        self.study_age_label.setText(self._fmt_age(patient["birth_date"]))
        self.study_weight_input.setText("" if patient["weight_kg"] is None else str(patient["weight_kg"]))
        self.study_height_input.setText("" if patient["height_cm"] is None else str(patient["height_cm"]))
        self.stack.setCurrentWidget(self.new_study_page)

    # Función: Recupera el ID de la fila elegida y carga ese estudio con su paciente y maniobras.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no actúa sin fila seleccionada.
    def open_selected_study(self):
        row = self.study_table.currentRow()
        if row < 0:
            return
        self.current_session_id = int(self.study_table.item(row, 0).text())
        self.load_study(self.current_session_id)

    # Función: Valida ambiente y antropometría, crea el estudio con referencias guardadas y
    #     actualiza peso/talla de ficha para próximos estudios.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; carga la medición y muestra aviso de calibración cuando corresponde.
    def start_study(self):
        try:
            environment = self.measurement_environment()
        except ValueError as exc:
            QMessageBox.warning(self, "Calibración diaria", str(exc))
            return
        try:
            weight_kg = float(self.study_weight_input.text().replace(",", "."))
            height_cm = float(self.study_height_input.text().replace(",", "."))
        except ValueError:
            QMessageBox.warning(self, "Estudio", "Peso y altura deben ser numericos.")
            return
        self.current_session_id = db.create_session(
            self.current_patient_id,
            create_driver(self.driver_id).calibration_date(),
            height_cm=height_cm,
            weight_kg=weight_kg,
        )
        db.update_patient_anthropometrics(self.current_patient_id, height_cm, weight_kg)
        self.load_study(self.current_session_id)
        self.show_calibration_notice(environment)

    # Función: Cambia el contexto actual, limpia y carga maniobras/curvas/referencias y mediciones
    #     respiratorias y solicita preparar el equipo para adquirir.
    # Parámetros:
    #   session_id: Identificador entero del estudio en SQLite.
    # Devuelve: None; conserva datos históricos y no sustituye sus resultados por un cálculo nuevo.
    def load_study(self, session_id):
        self.current_session_id = session_id
        session = db.get_session(session_id)
        if session is None:
            return
        self.elapsed_timer.stop()
        self.maneuver_started_at = None
        self.volume_time_chart.acquisition_active = False
        self.current_patient_id = session["patient_id"]
        self.measurement_date_label.setText(self._fmt_study_datetime(session["created_at"]))
        patient = db.get_patient(self.current_patient_id)
        self.measurement_patient_label.setText(f"{patient['first_name']} {patient['last_name']}")
        self.zero_button.setToolTip(
            "Jeringa · sin corrección BTPS" if patient['no_btps'] else
            f"Paciente · calibración del estudio: {session['calibration_date'] or 'sin fecha registrada'}")
        source = json.loads(session["source_json"] or "{}")
        if source.get("origin") == "breeze":
            self.zero_button.setToolTip("Importado de Breeze · calibración original: " + str(session["calibration_date"] or "sin fecha"))
        self.measurement_patient_data_label.setText(self._patient_header_details(patient, session))
        predicted = gli2012_predicted(patient, session)
        self.predicted_values = predicted
        self.updating_maneuver_table = True
        self.maneuver_table.setRowCount(0)
        self.updating_maneuver_table = False
        self.study_curves = []
        self.study_curve_colors = []
        self.maneuver_curves = {}
        self.maneuver_volume_time_curves = {}
        self.study_volume_time_curves = []
        self.study_volume_time_colors = []
        self.maneuver_selected = {}
        self.maneuver_phase = {}
        self.set_study_phase()
        self.flow_volume_chart.set_predicted_curve([])
        self.flow_volume_chart.set_curves([])
        self.volume_time_chart.set_curves([])
        self.flow_volume_chart.set_curve_styles([])
        self.volume_time_chart.set_curve_styles([])
        self.study_curve_colors = []
        volume = (spirometry._cal.get('volumen_jeringa') or 3.) if patient['no_btps'] else (predicted or {}).get('fvc')
        if volume is None or not math.isfinite(volume) or volume<=0:
            volume=6.
        self.flow_volume_chart.configure_study_axes(volume)
        self.volume_time_chart.configure_study_axes(volume)
        self.elapsed_label.setText("0 s")
        self.status_label.setText("Listo")
        self.add_predicted_row()
        self.add_phase_header_row("pre")
        self.add_phase_summary_row("pre")
        self.add_phase_header_row("post")
        self.add_phase_summary_row("post")
        self.load_saved_maneuvers(patient, session)
        self.refresh_visible_curves()
        self.refresh_study_summary()
        self.update_maneuver_buttons()
        self.svc_page.load()
        self.mvv_page.load()
        self.stack.setCurrentWidget(self.measurement_page)
        self.show_calibration_notice()
        self._device_requested = True
        self.ensure_study_device()

    # Función: Carga cabecera e informe guardado sin disparar guardados recursivos y actualiza la
    #     tabla y las curvas antes de mostrar el sumario.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no requiere que el espirómetro esté conectado.
    def show_summary(self):
        if self.current_session_id is None:
            return
        session = db.get_session(self.current_session_id)
        patient = db.get_patient(self.current_patient_id)
        self.summary_patient_label.setText(f"{patient['first_name']} {patient['last_name']}")
        self.summary_patient_data_label.setText(self._patient_header_details(patient, session))
        self.summary_report_input.blockSignals(True)
        self.summary_report_input.setPlainText(session["notes"] or "")
        self.summary_report_input.blockSignals(False)
        self.refresh_summary_page()
        self.stack.setCurrentWidget(self.summary_page)

    # Función: Guarda el contenido actual del editor en notes del estudio si hay un estudio activo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no modifica mediciones ni selección de curvas.
    def save_summary_report(self):
        if self.current_session_id is None:
            return
        db.update_session_notes(self.current_session_id, self.summary_report_input.toPlainText())

    # Función: Genera un borrador local FVC/SVC/MVV, permite editarlo y lo añade al texto existente
    #     solo si el usuario acepta.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; cancelar conserva intacto el informe previo.
    def preview_auto_report(self):
        if self.current_session_id is None:
            return
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        maneuvers = db.list_maneuvers_for_session(self.current_session_id)
        draft = generate_report(patient, session, maneuvers,
                                respiratory_records=db.list_respiratory_measurements(self.current_session_id))
        dialog = QDialog(self)
        dialog.setWindowTitle("Interpretación automática · borrador editable")
        dialog.resize(760, 560)
        layout = QVBoxLayout(dialog)
        note = QLabel("Revisá el borrador y las curvas. Podés editarlo antes de agregarlo al informe. "
                      "El texto que ya escribiste se conserva. Volvé a generarlo si modificás las maniobras.")
        note.setWordWrap(True)
        layout.addWidget(note)
        editor = QTextEdit()
        editor.setAcceptRichText(False)
        editor.setPlainText(draft)
        layout.addWidget(editor)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.addButton("Agregar al informe", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            text = editor.toPlainText().strip()
            if text:
                current = self.summary_report_input.toPlainText().rstrip()
                self.summary_report_input.setPlainText((current+'\n\n' if current else '')+text)
                self.summary_report_toggle.setChecked(True)
                self.summary_report_input.setFocus()

    # Función: Guarda el texto y abre vista previa de impresión con el papel configurado y renderer
    #     compartido.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la impresión efectiva se controla desde el diálogo de vista previa.
    def preview_report(self):
        if self.current_session_id is None:
            return
        self.save_summary_report()
        self.refresh_summary_page()
        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageSize(self._report_page_size())
        printer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)
        preview = QPrintPreviewDialog(printer, self)
        preview._printer = printer
        preview.finished.connect(preview.deleteLater)
        preview.setWindowTitle("Vista previa del informe")
        preview.paintRequested.connect(self.render_report)
        preview.showMaximized()
        preview.exec()

    # Función: Dibuja el payload del estudio en el dispositivo de impresión solicitado.
    # Parámetros:
    #   device: QPrinter/QPdfWriter de salida o dispositivo Qt equivalente según la acción.
    # Devuelve: None; crea/cierra un QPainter sobre el dispositivo sin recalcular resultados.
    def render_report(self, device):
        painter = QPainter(device)
        renderer = SpirometryReportRenderer(self._report_payload())
        renderer.render(painter, QRectF(device.paperRect(QPrinter.Unit.DevicePixel)))
        painter.end()

    # Función: Genera un PDF del estudio con papel configurado y la imagen de firma según la
    #     elección de esta exportación.
    # Parámetros:
    #   path: Ruta del archivo que se lee o escribe; se acepta str o Path según el llamador.
    #   include_signature: Bool o None; None usa la preferencia persistente de inclusión de imagen.
    # Devuelve: None; escribe el archivo y propaga errores del sistema/renderer.
    def export_report_pdf(self, path, include_signature=None):
        if include_signature is None:
            include_signature=db.get_setting(report_signature.INCLUDE_SETTING,'0')=='1'
        writer = QPdfWriter(str(path))
        writer.setPageSize(self._report_page_size())
        writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Millimeter)
        painter = QPainter(writer)
        renderer = SpirometryReportRenderer(self._report_payload(include_signature=include_signature))
        renderer.render(painter, QRectF(writer.pageLayout().fullRectPixels(writer.resolution())))
        painter.end()

    # Función: Guarda el informe, solicita destino y permite cambiar la inclusión de imagen de firma
    #     para este PDF, añadiendo extensión si falta.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; cancelar el selector no exporta un archivo.
    def save_report_pdf(self):
        if self.current_session_id is None:
            return
        self.save_summary_report()
        self.refresh_summary_page()
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        date_part = datetime.fromisoformat(session["created_at"]).strftime("%Y%m%d_%H%M")
        suggested = f"espirometria_{patient['dni'] or patient['id']}_{date_part}.pdf"
        dialog = file_dialog(self, "Guardar informe PDF", "PDF (*.pdf)", suggested, save=True)
        signature_check=QCheckBox('Incluir imagen de firma en este PDF',dialog)
        has_signature=not report_signature.decode_image(db.get_setting(report_signature.IMAGE_SETTING,'')).isNull()
        signature_check.setEnabled(has_signature)
        signature_check.setChecked(has_signature and db.get_setting(report_signature.INCLUDE_SETTING,'0')=='1')
        signature_check.setToolTip('Configuración → Informe → Firma del informe')
        dialog_layout=dialog.layout()
        if isinstance(dialog_layout,QGridLayout):
            dialog_layout.addWidget(signature_check,dialog_layout.rowCount(),0,1,dialog_layout.columnCount())
        else:dialog_layout.addWidget(signature_check)
        path = dialog.selectedFiles()[0] if dialog.exec() == QDialog.Accepted else ""
        include_signature=signature_check.isChecked()
        dialog.deleteLater()
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        self.export_report_pdf(path,include_signature=include_signature)

    # Función: Guarda el texto y solicita destino .hl7 para el estudio actual, conservando decimales
    #     y el perfil de intercambio del módulo HL7.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; muestra errores de validación/escritura y no envía datos por red.
    def save_study_hl7(self):
        if self.current_session_id is None:
            return
        self.save_summary_report()
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        try:
            date_part = datetime.fromisoformat(session['created_at']).strftime('%Y%m%d_%H%M')
            suggested = f"estudio_{patient['id']}_{date_part}.hl7"
            dialog = file_dialog(self, 'Exportar estudio HL7', 'HL7 (*.hl7)', suggested, save=True)
            path = dialog.selectedFiles()[0] if dialog.exec() == QDialog.Accepted else ''
            dialog.deleteLater()
            if not path:
                return
            if not path.lower().endswith('.hl7'):
                path += '.hl7'
            from app.hl7_export import export_study
            export_study(path, self.current_session_id)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, 'Exportar HL7', str(exc))

    # Función: Recupera HTML normalizado, logo y márgenes persistidos para construir informes con la
    #     misma apariencia.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict de opciones de encabezado y márgenes en mm.
    def _report_appearance(self):
        return {
            "header_html": self._normalize_report_header_html(
                db.get_setting("report_header_html", self._default_report_header_html())
            ),
            "header_logo_path": db.get_setting("report_logo_path", ""),
            "margin_left_mm": self._setting_int("report_margin_left_mm", 12),
            "margin_top_mm": self._setting_int("report_margin_top_mm", 6),
            "margin_right_mm": self._setting_int("report_margin_right_mm", 12),
            "margin_bottom_mm": self._setting_int("report_margin_bottom_mm", 12),
        }

    # Función: Crea una instantánea independiente de registros, filtros, gráficos y apariencia de
    #     tendencia para que la impresión no cambie con la interfaz.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict de informe histórico o None si faltan paciente/registros seleccionados.
    def _history_report_payload(self):
        import copy
        page=self.history_page
        patient=db.get_patient(page.patient_id) if page.patient_id is not None else None
        records=page.report_records()
        if patient is None or not records:return None
        phases=[phase for phase,check in (('pre',page.pre),('post',page.post)) if check.isChecked()]
        phase_label=' · '.join('PRE: círculos azules' if phase=='pre' else 'POST: cuadrados verdes' for phase in phases) or 'Sin fases activas'
        return {
            **self._report_appearance(),
            'title':'Tendencia espirométrica',
            'patient':dict(patient),'birth_date':self._fmt_birth_date(patient['birth_date']),
            'sex':self._fmt_sex(patient['sex']),
            'records':copy.deepcopy(records),
            'plot_records':copy.deepcopy([r for r in page.records if r['session_id'] in page.selected_studies]),
            'phases':phases,'phase_label':phase_label,
            'chart_keys':[combo.currentData() for combo in page.selectors],
            'issued_at':datetime.now().strftime('%d/%m/%Y %H:%M'),
        }

    # Función: Configura tamaño de papel, orientación apaisada y márgenes externos cero para que el
    #     renderer aplique sus márgenes internos.
    # Parámetros:
    #   device: QPrinter/QPdfWriter de salida o dispositivo Qt equivalente según la acción.
    # Devuelve: None; modifica el dispositivo PDF/impresora.
    def _configure_history_device(self,device):
        if isinstance(device,QPrinter):device.setFullPage(True)
        device.setPageSize(self._report_page_size())
        device.setPageOrientation(QPageLayout.Landscape)
        device.setPageMargins(QMarginsF(0,0,0,0),QPageLayout.Millimeter)

    # Función: Captura el payload de tendencia y abre su vista previa de impresión apaisada.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no abre nada si no hay registros imprimibles.
    def preview_history_report(self):
        payload=self._history_report_payload()
        if payload is None:return
        printer=QPrinter(QPrinter.HighResolution)
        self._configure_history_device(printer)
        preview=QPrintPreviewDialog(printer,self)
        preview._printer=printer
        preview.finished.connect(preview.deleteLater)
        preview.setWindowTitle('Imprimir tendencia')
        preview.paintRequested.connect(lambda device:self.render_history_report(device,payload))
        preview.showMaximized();preview.exec()

    # Función: Dibuja la instantánea de tendencia y garantiza cerrar el painter aun si falla el
    #     renderer.
    # Parámetros:
    #   device: QPrinter/QPdfWriter de salida o dispositivo Qt equivalente según la acción.
    #   payload: Dict de instantánea histórica creado por _history_report_payload.
    # Devuelve: None; OSError si no puede iniciarse el dispositivo de impresión.
    def render_history_report(self,device,payload):
        from app.history_report import HistoryReportRenderer
        painter=QPainter(device)
        if not painter.isActive():raise OSError('No se pudo iniciar la impresión de la tendencia.')
        try:
            rect=QRectF(device.pageLayout().fullRectPixels(device.resolution()))
            HistoryReportRenderer(payload).render(painter,rect)
        finally:painter.end()

    # Función: Crea un PDF apaisado de tendencia a 144 dpi, usando el payload entregado o la
    #     selección actual.
    # Parámetros:
    #   path: Ruta del archivo que se lee o escribe; se acepta str o Path según el llamador.
    #   payload: Instantánea opcional de tendencia; None la captura desde la pantalla.
    # Devuelve: Bool True si se renderiza, False si no hay datos; errores de escritura se propagan.
    def export_history_pdf(self,path,payload=None):
        payload=payload or self._history_report_payload()
        if payload is None:return False
        writer=QPdfWriter(str(path));writer.setResolution(144)
        writer.setTitle('NeumoFlow - Tendencia espirométrica');writer.setCreator('NeumoFlow')
        self._configure_history_device(writer)
        self.render_history_report(writer,payload)
        return True

    # Función: Solicita destino para la tendencia seleccionada y muestra errores de exportación sin
    #     cambiar el historial.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; cancelar el selector no genera archivo.
    def save_history_pdf(self):
        payload=self._history_report_payload()
        if payload is None:return
        patient=payload['patient']
        suggested=f"tendencia_{patient['dni'] or patient['id']}_{datetime.now():%Y%m%d_%H%M}.pdf"
        dialog=file_dialog(self,'Guardar tendencia PDF','PDF (*.pdf)',suggested,save=True)
        path=dialog.selectedFiles()[0] if dialog.exec()==QDialog.Accepted else ''
        dialog.deleteLater()
        if not path:return
        if not path.lower().endswith('.pdf'):path+='.pdf'
        try:self.export_history_pdf(path,payload)
        except (OSError,RuntimeError) as exc:QMessageBox.warning(self,'Guardar tendencia',str(exc))

    # Función: Reúne resultados formateados, referencias, datos del paciente, informe y gráficos
    #     renderizados a tamaño de impresión independiente de la pantalla.
    # Parámetros:
    #   include_signature: Bool que incluye la imagen de firma en el PDF/payload; no es firma
    #     criptográfica.
    # Devuelve: Dict consumido por SpirometryReportRenderer; incluye páginas SVC/MVV solo cuando hay
    #     curvas/resultados incluidos.
    def _report_payload(self, *, include_signature=False):
        self.refresh_summary_page()
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        charts = []
        for chart in (self.summary_flow_volume_chart, self.summary_volume_time_chart):
            # Report graphs must not inherit a short viewport from a small monitor.
            print_chart = CurveWidget(chart.mode)
            print_chart.auto_vertical=chart.auto_vertical
            print_chart.resize(520, 420)
            print_chart.set_curves(chart.curves)
            print_chart.set_predicted_curve(chart.predicted_curve, chart.predicted_curve_label)
            print_chart.set_curve_styles(chart.curve_colors)
            print_chart.print_mode = True
            image = QImage(print_chart.size(), QImage.Format_ARGB32)
            image.fill(Qt.white)
            print_chart.render(image)
            charts.append(image)
        headers = [
            self.summary_table.horizontalHeaderItem(col).text()
            for col in range(self.summary_table.columnCount())
        ]
        rows = [
            [self.summary_table.item(row, col).text() for col in range(self.summary_table.columnCount())]
            for row in range(self.summary_table.rowCount())
        ]
        red_cells=[
            [self.fvc_red_values.isChecked() and
             self.summary_table.item(row,col).foreground().color()==QColor('#b91c1c')
             for col in range(self.summary_table.columnCount())]
            for row in range(self.summary_table.rowCount())]
        maneuvers=db.list_maneuvers_for_session(self.current_session_id)
        respiratory_charts=self._respiratory_report_charts()
        return {
            "title": "Informe espirometria",
            "signature_image":report_signature.decode_image(db.get_setting(report_signature.IMAGE_SETTING,'')) if include_signature else None,
            **self._report_appearance(),
            "patient": patient,
            "session": session,
            "birth_date": self._fmt_birth_date(patient["birth_date"]),
            "sex": self._fmt_sex(patient["sex"]),
            "age": self._fmt_age(patient["birth_date"]),
            "study_datetime": self._fmt_study_datetime(session["created_at"]),
            "summary_headers": headers,
            "summary_rows": rows,
            "summary_red_cells": red_cells,
            "has_fvc":any(m['review_status']=='accepted' for m in maneuvers),
            "report_footer":self._report_footer(session,
                [json.loads(m['processing_json'] or '{}') for m in maneuvers if m['review_status']=='accepted'],FVC_PARAMETERS),
            "fvc_summary_rows":rows[:5],
            "fvc_summary_red_cells":red_cells[:5],
            "fvc_reference_label":reference_label(session,parameters=FVC_PARAMETERS),
            "fvc_reference_note":'\n'.join(filter(None,[
                REFERENCE_NOTE if json.loads(session['source_json'] or '{}').get('origin')=='breeze' else reference_description(session,parameters=FVC_PARAMETERS),
                *validation_notices(maneuvers,patient,session)])),
            "zscore_threshold_label": self.summary_zscore_chart.threshold_label,
            "reference_label": reference_label(session),
            "reference_note": '\n'.join(filter(None, [
                REFERENCE_NOTE if json.loads(session["source_json"] or "{}").get("origin") == "breeze" else reference_description(session),
                *validation_notices(db.list_maneuvers_for_session(self.current_session_id), patient, session),
                *respiratory_validation_notices(db.list_respiratory_measurements(self.current_session_id))])),
            "zscore_rows": self._report_zscore_rows(rows),
            "charts": charts,
            "respiratory_charts": respiratory_charts,
            "respiratory_pages":self._respiratory_report_pages(respiratory_charts,headers,rows,red_cells,session),
            "report_text": self.summary_report_input.toPlainText(),
        }

    # Función: Renderiza las curvas respiratorias elegidas por prueba/fase, con marcas y
    #     referencias, en imágenes para el informe.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Lista de dicts con kind, phase, QImage, result y texto de referencia.
    def _respiratory_report_charts(self):
        records=db.list_respiratory_measurements(self.current_session_id)
        result=[]
        for kind in ('svc','mvv'):
            for record in self._respiratory_curve_entries(records,kind):
                phase=record['phase']
                driver_id=(record['result'].get('device') or {}).get('driver_id')
                chart=CurveWidget('volume_time')
                chart.resize(1000,420)
                if kind == 'svc' and record['result'].get('marker_time') is not None:
                    label = 'Inicio estimado' if record['result'].get('marker_source') == 'automatic' else 'Inicio marcado'
                    chart.set_time_markers([(record['result']['marker_time'], label)])
                if kind == 'svc':
                    level = (record['result'].get('svc_reference_adjustment') or {}).get('reference_volume',record['result'].get('baseline_volume'))
                    if type(level) in (int,float):chart.set_reference_levels([(volume_sign(driver_id)*level,'Referencia IC/ERV')])
                chart.configure_study_axes(6.,30. if kind=='svc' else 20.)
                chart.set_curve(respiratory_display_curve(record['result']['acq_curve'],driver_id));chart.print_mode=True
                image=QImage(chart.size(),QImage.Format_ARGB32);image.fill(Qt.white);chart.render(image)
                chart.deleteLater()
                result.append({'kind':kind,'phase':phase,'image':image,'result':record['result'],
                    'reference_label':reference_label(db.get_session(self.current_session_id)),
                    'reference':reference_description(db.get_session(self.current_session_id)) or 'Sin referencia SVC/MVV configurada'})
        return result

    # Función: Selecciona por fase la SVC o MVV incluida con mayor valor principal y resultado
    #     disponible.
    # Parámetros:
    #   records: Mediciones respiratorias deserializadas del estudio.
    #   kind: svc o mvv, usado como filtro y clave de valor principal.
    # Devuelve: Lista de dicts kind/phase/result; puede estar vacía.
    @staticmethod
    def _respiratory_curve_entries(records,kind):
        entries=[]
        for phase in ('pre','post'):
            candidates=[r for r in records if r['kind']==kind and r['phase']==phase and
                        r['included'] and r['result'].get(kind) is not None]
            if candidates:
                record=max(candidates,key=lambda r:r['result'][kind])
                entries.append({'kind':kind,'phase':phase,'result':record['result']})
        return entries

    # Función: Configura curvas, signos, colores PRE/POST, marcas y niveles IC/ERV de un gráfico
    #     común respiratorio.
    # Parámetros:
    #   chart: CurveWidget que recibe coordenadas y estilos de presentación.
    #   entries: Mediciones seleccionadas con phase y result.
    #   kind: svc o mvv; define extensión temporal y referencias de nivel.
    # Devuelve: Lista de dicts de leyenda label/color.
    @staticmethod
    def _configure_respiratory_chart(chart,entries,kind):
        curves=[];markers=[];levels=[];legend=[]
        for entry in entries:
            params=entry['result'];phase=entry['phase'].upper()
            driver_id=(params.get('device') or {}).get('driver_id')
            curves.append(respiratory_display_curve(params.get('acq_curve',[]),driver_id))
            legend.append({'label':phase,'color':CURVE_COLORS[0 if phase=='PRE' else 1]})
            if kind=='svc':
                if params.get('marker_time') is not None:markers.append((params['marker_time'],phase+' · inicio'))
                level=(params.get('svc_reference_adjustment') or {}).get('reference_volume',params.get('baseline_volume'))
                if type(level) in (int,float):levels.append((volume_sign(driver_id)*level,phase+' · IC/ERV'))
        chart.configure_study_axes(6.,30. if kind=='svc' else 20.)
        if entries and all((e['result'].get('device') or {}).get('driver_id') == 'mir-spirobank-ii'
                           for e in entries):
            chart.auto_vertical = True
        chart.set_curves(curves);chart.set_curve_styles([e['color'] for e in legend])
        chart.set_time_markers(markers);chart.set_reference_levels(levels)
        return legend

    # Función: Construye una página por prueba respiratoria con tabla filtrada, curva compuesta
    #     PRE/POST, avisos y pie específico.
    # Parámetros:
    #   entries: Entradas de gráficos respiratorios con kind/phase/result.
    #   headers: Encabezados de tabla del sumario.
    #   rows: Matriz de textos del sumario de todos los parámetros.
    #   red_cells: Matriz booleana que identifica el resaltado clínico ya decidido para cada celda.
    #   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
    # Devuelve: Lista de payloads de página, sin duplicar pruebas por fase.
    def _respiratory_report_pages(self,entries,headers,rows,red_cells,session):
        pages=[]
        labels={'svc':{'SVC (L)','IC (L)','ERV (L)','IRV (L)','VT SVC (L)','EVC (L)','IVC (L)',
                       'VE SVC (L/min)','FR SVC (min⁻¹)','TI SVC (s)','TE SVC (s)','VT/TI SVC (L/s)','TI/Ttot SVC'},
                'mvv':{'MVV (L/min)','FR (min⁻¹)'}}
        records=db.list_respiratory_measurements(self.current_session_id)
        for kind in ('svc','mvv'):
            selected=[e for e in entries if e['kind']==kind]
            if not selected:continue
            indices=[i for i,row in enumerate(rows) if row[0] in labels[kind] and
                     any(row[col] not in ('-','–','') for col in (2,5))]
            chart=CurveWidget('volume_time');chart.resize(1000,440)
            legend=self._configure_respiratory_chart(chart,selected,kind);chart.print_mode=True
            image=QImage(chart.size(),QImage.Format_ARGB32);image.fill(Qt.white);chart.render(image);chart.deleteLater()
            parameters=('svc','ic','erv') if kind=='svc' else ('mvv',)
            warnings=list(dict.fromkeys(display_notice(warning) for record in records if record['kind']==kind and record['included'] and
                                       record['result'].get(kind) is not None for warning in record['result'].get('warnings',[])))
            pages.append({'kind':kind,'summary_headers':headers,'summary_rows':[rows[i] for i in indices],
                          'summary_red_cells':[red_cells[i] for i in indices],
                          'image':image,'legend':legend,'reference_label':reference_label(session,parameters=parameters),
                          'reference':reference_description(session,parameters=parameters),'warnings':warnings,
                          'footer':self._report_footer(session,[r['result'] for r in records if r['kind']==kind and
                              r['included'] and r['result'].get(kind) is not None],parameters)})
        return pages

    # Función: Resume referencias, equipo y versión de la página, distinguiendo estudios de jeringa
    #     e importados y evitando trazas USB largas.
    # Parámetros:
    #   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
    #   results: Resultados incluidos de la prueba que aporta procedencia del equipo.
    #   parameters: Claves de parámetros cuya referencia corresponde a esta página.
    # Devuelve: Dict references/equipment/software.
    def _report_footer(self,session,results,parameters):
        source=json.loads(session['source_json'] or '{}')
        patient=db.get_patient(self.current_patient_id)
        if patient['no_btps']:
            references='Referencias: no aplicables a prueba con jeringa.'
        elif source.get('origin')=='breeze':
            references='Referencias originales de Breeze.'
        else:
            references=reference_description(session,parameters=parameters,compact=True)
            if not references:
                references=('Referencias: GLI-2012.' if not source.get('reference_policy') and
                            set(parameters)&set(FVC_PARAMETERS) else 'Referencias: sin referencia seleccionada.')
        if any((r.get('device') or {}).get('driver_id') == 'mir-spirobank-ii' for r in results):
            references += '\nSpirobank II New en validación. Revisar curvas y calidad de las maniobras.'
            if any((r.get('device') or {}).get('validation') == 'bench-only' for r in results):
                references += ' Incluye prueba de banco.'
        return {'references':references,'equipment':equipment_label(results),'software':APP_NAME+' '+__version__}

    # Función: Traduce el nombre guardado del papel a su identificador Qt.
    # Parámetros:
    #   name: Nombre A4, Legal o Letter.
    # Devuelve: QPageSize.PageSizeId; A4 como respaldo.
    @staticmethod
    def _page_size_id(name):
        return {
            "A4": QPageSize.A4,
            "Legal": QPageSize.Legal,
            "Letter": QPageSize.Letter,
        }.get(name, QPageSize.A4)

    # Función: Construye el tamaño de página desde el ajuste persistente.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: QPageSize del papel seleccionado.
    def _report_page_size(self):
        return QPageSize(self._page_size_id(db.get_setting("report_paper_size", "A4")))

    # Función: Lee un ajuste entero con recuperación segura ante texto inválido o ausencia.
    # Parámetros:
    #   key: Clave interna del parámetro o ajuste que se consulta.
    #   default: Entero de respaldo para una clave ausente/inválida.
    # Devuelve: Entero guardado o default.
    @staticmethod
    def _setting_int(key, default):
        try:
            return int(db.get_setting(key, str(default)))
        except (TypeError, ValueError):
            return default

    # Función: Extrae solo FVC, FEV1, cociente y FEF25–75 de las filas formateadas para el gráfico
    #     de z-score impreso.
    # Parámetros:
    #   rows: Matriz del sumario con z-scores en columnas 4 y 7.
    # Devuelve: Lista (etiqueta, z PRE o None, z POST o None).
    @staticmethod
    def _report_zscore_rows(rows):
        wanted = {"FVC", "FEV1", "FEV1/FVC", "FEF 25-75"}
        result = []
        for row in rows:
            if row[0] not in wanted:
                continue
            result.append((row[0], MainWindow._parse_optional_float(row[4]), MainWindow._parse_optional_float(row[7])))
        return result

    # Función: Convierte texto de celda a float sin interpretar el guion de dato ausente como cero.
    # Parámetros:
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    # Devuelve: Float o None si el tipo/formato no es convertible.
    @staticmethod
    def _parse_optional_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    # Función: Activa negrita en la fuente de una celda sin modificar los demás atributos de fuente.
    # Parámetros:
    #   item: QTableWidgetItem de la celda afectada, con su fila/columna y estado actuales.
    # Devuelve: None.
    @staticmethod
    def _set_bold(item):
        font = QFont(item.font())
        font.setBold(True)
        item.setFont(font)

    # Función: Inserta en tabla todas las FVC guardadas del estudio y sincroniza el avance PRE/POST
    #     persistido.
    # Parámetros:
    #   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
    #   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
    # Devuelve: None; cada fila conserva su estado de inclusión/impresión y procedencia.
    def load_saved_maneuvers(self, patient, session):
        maneuvers = db.list_maneuvers_for_session(self.current_session_id)
        for maneuver in maneuvers:
            self._insert_saved_maneuver_row(maneuver, patient, session)
        self.set_study_phase()

    # Función: Presenta una FVC guardada con referencias/avisos actuales y registra sus curvas
    #     proyectadas, fase y selección en los mapas de interfaz.
    # Parámetros:
    #   maneuver: Fila/mapping de maniobra FVC con ID, métricas, fase y JSON de procesamiento.
    #   patient: Registro del paciente (mapping/Row): identificación, sexo, nacimiento y etnia.
    #   session: Registro del estudio (mapping/Row): fecha, antropometría, notas y procedencia.
    # Devuelve: None; no reescribe la medición histórica.
    def _insert_saved_maneuver_row(self, maneuver, patient, session):
        processing = quality_processing(maneuver)
        if (processing.get('device') or {}).get('driver_id') == 'mir-minispir-ii':
            from app.devices.mir_quality import annotate_for_study
            processing = annotate_for_study(processing, patient, session)
        params = {
            "fvc": maneuver["fvc"],
            "fev1": maneuver["fev1"],
            "fef2575": maneuver["fef2575"],
            "fev1_fvc": maneuver["fev1_fvc"],
            "pef": maneuver["pef"],
            "duracion": maneuver["duration"],
            "bev": maneuver["bev"],
            "meseta_eofe": bool(maneuver["eofe_ok"]),
        }
        references = gli2012_for_maneuver(patient, session, params)
        row = self._phase_summary_row(maneuver["phase"])
        self.maneuver_table.insertRow(row)
        created_at = datetime.fromisoformat(maneuver["created_at"]).strftime("%H:%M:%S")
        values = [
            str(maneuver["id"]),
            created_at,
            "",
            "-",
            self._fmt_metric(maneuver["fvc"]),
            self._fmt_reference(references, "fvc", "percent"),
            self._fmt_reference(references, "fvc", "zscore"),
            self._fmt_metric(maneuver["fev1"]),
            self._fmt_reference(references, "fev1", "percent"),
            self._fmt_reference(references, "fev1", "zscore"),
            "-" if maneuver["fev1_fvc"] is None else f"{format_percent(maneuver['fev1_fvc']*100)}%",
            self._fmt_reference(references, "fev1_fvc", "zscore"),
            self._fmt_metric(maneuver["fef2575"]),
            self._fmt_reference(references, "fef2575", "percent"),
            self._fmt_reference(references, "fef2575", "zscore"),
            self._fmt_metric(maneuver["pef"]),
            self._fmt_metric(maneuver["duration"]),
            quality_text(processing) if processing.get("quality_version") or processing.get('device') else self._fmt_quality(self._quality_errors_from_row(maneuver)),
        ]
        driver_id = (processing.get("device") or {}).get("driver_id")
        values.extend(self._spirobank_cells(processing, driver_id))
        self.updating_maneuver_table = True
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            if col == 0:
                item.setData(Qt.UserRole, driver_id)
            if col == 10 and driver_id == 'mir-spirobank-ii':
                ratio = spirobank_number(maneuver["fev1_fvc"], '%')
                if ratio is not None:
                    item.setToolTip(f'FEV1/FVC {ratio} %')
            if col == 2:
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setToolTip('Incluir la maniobra. Los parámetros afectados por alertas de calidad requieren revisión por separado.')
                item.setCheckState(Qt.Checked if maneuver["review_status"] == "accepted" else Qt.Unchecked)
            if col == 3:
                item.setText("")
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if maneuver["print_selected"] else Qt.Unchecked)
            if col in {4, 7, 10}:
                self._set_bold(item)
            item.setTextAlignment(Qt.AlignCenter)
            if col == 17 and self._row_is_maneuver(row):
                item.setToolTip(value + '\nEvaluación orientativa: requiere revisión visual del operador.')
                if (processing.get('device') or {}).get('driver_id') == 'mir-spirobank-ii':
                    notice = display_notice(processing.get('validation_notice'))
                    if notice:
                        item.setToolTip(item.toolTip() + '\n' + notice)
                if 'BEV elevado' in value:
                    item.setForeground(QColor('#b91c1c'))
            self.maneuver_table.setItem(row, col, item)
        self.updating_maneuver_table = False
        # Drivers may project their original payloads for presentation. Raw
        # records and measured scalar results stay untouched on reopen.
        curve, vt_curve = display_curves(processing)
        self.maneuver_volume_time_curves[maneuver["id"]] = vt_curve
        if curve:
            self.maneuver_curves[maneuver["id"]] = curve
        self.maneuver_selected[maneuver["id"]] = maneuver["review_status"] == "accepted"
        self.maneuver_phase[maneuver["id"]] = maneuver["phase"]
        self.refresh_curve_row_colors()
        self.refresh_visible_curves()

    # Función: Alterna la acción de captura FVC entre solicitar parada e intentar iniciar una nueva
    #     maniobra.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; las operaciones USB quedan en el worker.
    def toggle_maneuver(self):
        if self.capture_active and self.worker is not None:
            self.worker.stop()
            self.maneuver_button.setEnabled(False)
            self.status_label.setText("Finalizando")
            return
        self.start_maneuver()

    # Función: Traduce Espacio al botón de maniobra solo en la página FVC y cuando la acción está
    #     habilitada.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def space_maneuver(self):
        if self.stack.currentWidget() == self.measurement_page and self.maneuver_button.isEnabled():
            self.maneuver_button.click()

    # Función: Guarda en la página respiratoria propietaria el tiempo de esfuerzo confirmado por el
    #     worker.
    # Parámetros:
    #   marker_time: Inicio de esfuerzo marcado, en segundos relativos, o None si no existe marca.
    # Devuelve: None.
    def additional_effort_marked(self, marker_time):
        if self._capture_page is not None:
            self._capture_page.mark_time=marker_time

    # Función: Carga y muestra SVC/MVV si no hay otra captura activa.
    # Parámetros:
    #   page: RespiratoryPage SVC/MVV propietaria de la captura o vista solicitada.
    # Devuelve: None; no inicia una maniobra automáticamente.
    def open_additional_measurement(self, page):
        if self.capture_active:return
        page.load()
        self.stack.setCurrentWidget(page)

    # Función: Bloquea cambios de página/fase durante una captura y sincroniza las acciones
    #     respiratorias.
    # Parámetros:
    #   locked: Bool; True impide navegar mientras adquiere.
    # Devuelve: None.
    def lock_capture_navigation(self, locked):
        self.phase_selector.setEnabled(not locked)
        for button in (self.measurement_tab,self.svc_tab,self.mvv_tab,self.measurement_summary_tab,
                       self.patients_button,self.new_patient_button,self.settings_button,self.calibration_button,self.study_button):
            button.setEnabled(not locked)
        for page in (self.svc_page,self.mvv_page):page.sync()

    # Función: Comprueba equipo listo, fase y ambiente e inicia SVC/MVV desde su página, reiniciando
    #     solo el estado provisional de esa captura.
    # Parámetros:
    #   page: RespiratoryPage SVC/MVV propietaria de la captura o vista solicitada.
    # Devuelve: None; no inicia si falta capacidad, conexión o condiciones válidas.
    def start_additional_capture(self, page):
        if self.capture_active:return
        if not self.supports_measurement(page.kind):return
        self.set_study_phase(page.phase.currentData())
        if self.worker is None or not self.device_ready:
            return
        try:
            environment=self.measurement_environment()
        except ValueError as exc:
            QMessageBox.warning(self,"Condiciones de medición",str(exc));return
        self.show_calibration_notice(environment)
        self._capture_page=page
        self.capture_active=True
        self.maneuver_started_at=None
        self.lock_capture_navigation(True)
        page.marked=False;page.mark_time=None;page.baseline_cued=False;page.plateau_cued=False
        page.chart.set_time_markers([])
        page.chart.set_reference_levels([])
        page.live_curve=[];page.chart.set_curves([])
        if page.kind == 'svc':
            page.chart.auto_vertical = False
            page.chart.configure_study_axes(6., 30.)
        page.sync()
        self.worker.start_capture(environment,mode=page.kind,
            direction=page.svc_direction() if page.kind=='svc' else 'evc',
            target_seconds=page.option.currentData() if page.kind=='mvv' else 12)

    # Función: Solicita al driver la política ambiental del paciente/jeringa de la ficha activa sin
    #     abrir otro transporte.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict de ambiente; ValueError si no hay paciente o condiciones necesarias.
    def measurement_environment(self):
        patient = db.get_patient(self.current_patient_id)
        if patient is None:
            raise ValueError("Seleccioná una ficha de paciente")
        return create_driver(self.driver_id).environment_for_patient(bool(patient['no_btps']))

    # Función: Actualiza la advertencia roja del pie del estudio sin abrir diálogos.
    # Parámetros:
    #   environment: Contexto ambiental opcional; None consulta el equipo/paciente actual.
    # Devuelve: None; oculta el aviso si la calibración está vigente o se sale del estudio.
    def show_calibration_notice(self, environment=None):
        on_study = self.current_session_id is not None and self.stack.currentWidget() in (
            self.measurement_page, self.svc_page, self.mvv_page, self.summary_page)
        if environment is None:
            try:
                environment = self.measurement_environment() if on_study else {}
            except ValueError:
                environment = {}
        notice = environment.get('calibration_notice')
        date = str(environment.get('calibration_date') or '')[:10]
        text = ('Calibración desactualizada' + (f' · última: {date}' if date else '')
                + ' · se recomienda calibrar hoy') if notice else ''
        self.calibration_notice_label.setText(text)
        self.calibration_notice_label.setToolTip(notice or '')
        self.calibration_notice_label.setVisible(bool(on_study and notice))

    # Función: Mantiene la sesión USB y su cero entre FVC, SVC, MVV y sumario;
    #     cierra al salir del estudio para liberar el equipo, incluida la calibración.
    # Parámetros:
    #   _args: Argumentos de señal Qt recibidos e ignorados por el callback.
    # Devuelve: None; el sumario también se puede revisar si no hay equipo conectado.
    def study_screen_changed(self, *_args):
        self.show_calibration_notice()
        self.curve_legend_label.setVisible(
            self.stack.currentWidget() == self.measurement_page and bool(self.curve_legend_label.text()))
        self.maneuver_space_shortcut.setEnabled(self.stack.currentWidget() == self.measurement_page)
        # Reviewing an offline report must not initiate a connection attempt.
        # Keep an existing session in the summary; USB reinsertion can reopen it.
        self._device_requested = ((self.stack.currentWidget() in (self.measurement_page,self.svc_page,self.mvv_page)
                                   or (self.stack.currentWidget() == self.summary_page and self.worker is not None))
                                  and self.current_session_id is not None)
        if self._device_requested:
            self.ensure_study_device()
        elif self.worker is not None:
            self.device_ready = False
            self.worker.shutdown()
        self.update_device_indicator()

    # Función: Crea y conecta el hilo/worker de estudio cuando se necesita y no hay conflicto,
    #     preservando identidad de estudio y modo soportado.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; la apertura/preparación USB sucede en el worker.
    def ensure_study_device(self):
        if getattr(self, '_usb_diagnostic_active', False):
            return
        if not self._device_requested:
            return
        mode = ('svc' if self.stack.currentWidget() == self.svc_page else
                'mvv' if self.stack.currentWidget() == self.mvv_page else 'fvc')
        if not self.supports_measurement(mode):
            self._device_requested = False
            self.status_label.setText('El controlador seleccionado no admite esta medición')
            return
        if self.calibration_worker is not None:
            self.maneuver_button.setEnabled(False)
            self.status_label.setText("Finalizá la calibración antes de preparar el estudio")
            return
        if self.worker is not None:
            if self._device_study_id != self.current_session_id:
                self.device_ready = False
                self.worker.shutdown()
            return
        self.device_ready = False
        self.maneuver_button.setEnabled(False)
        self.zero_button.setEnabled(False)
        self._connection_issue = ''
        self.status_label.setText("Preparando conexión con el espirómetro")
        self._device_study_id = self.current_session_id
        self.thread = QThread()
        if self.using_bluetooth():
            self.worker = StudySessionWorker(driver_id=self.driver_id, driver_factory=self.bluetooth_factory())
        else:
            self.worker = StudySessionWorker(driver_id=self.driver_id)
        worker = self.worker
        worker.moveToThread(self.thread)
        self.thread.started.connect(worker.run)
        worker.status.connect(self.status_label.setText)
        worker.status.connect(self.svc_page.driver_status)
        worker.status.connect(self.mvv_page.status.setText)
        worker.ready.connect(self.study_device_ready)
        worker.capture_started.connect(self.maneuver_detected)
        worker.effort_marked.connect(self.additional_effort_marked)
        worker.progress.connect(self.update_live_curve)
        worker.finished.connect(self.study_capture_finished)
        worker.capture_closed.connect(self.capture_closed)
        worker.failed.connect(self.study_device_failed)
        worker.disconnected.connect(self.study_device_disconnected)
        worker.closed.connect(self.thread.quit, Qt.DirectConnection)
        worker.closed.connect(worker.deleteLater)
        self.thread.finished.connect(self.measurement_thread_finished)
        self.update_device_indicator()
        self.thread.start()

    # Función: Habilita captura y cero solo si la confirmación del worker corresponde al estudio
    #     todavía activo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; limpia el aviso de conexión y sincroniza SVC/MVV.
    def study_device_ready(self):
        if not self._device_requested or self._device_study_id != self.current_session_id:
            return
        self.device_ready = True
        self._connection_issue = ''
        self.maneuver_button.setText('Iniciar maniobra')
        self.maneuver_button.setEnabled(self.supports_measurement('fvc'))
        descriptor = self.selected_driver()
        self.zero_button.setEnabled(bool(descriptor and descriptor.can_zero))
        for page in (self.svc_page,self.mvv_page):page.sync()
        self.update_device_indicator()

    # Función: Solicita un nuevo cero fuera de captura o inicia la preparación si aún no hay worker.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; bloquea captura hasta recibir ready.
    def repeat_zero(self):
        if self.capture_active:
            return
        descriptor = self.selected_driver()
        if descriptor is None or not descriptor.can_zero:
            return
        self._device_requested = True
        if self.worker is None:
            self.ensure_study_device()
            return
        self.device_ready = False
        self.maneuver_button.setEnabled(False)
        self.zero_button.setEnabled(False)
        self.status_label.setText("Puesta a cero: mantené el sensor en reposo")
        self.update_device_indicator()
        for page in (self.svc_page,self.mvv_page):page.sync()
        self.worker.zero()

    # Función: Invalida disponibilidad, cierra el estado de captura de interfaz y muestra
    #     desconexión sin permitir nuevas maniobras.
    # Parámetros:
    #   message: Descripción de desconexión emitida por el driver/worker.
    # Devuelve: None; conserva las mediciones ya guardadas.
    def study_device_disconnected(self, message):
        self._usb_last_attempt=None
        self._device_requested = False
        self.device_ready = False
        self._connection_issue = 'Bluetooth desconectado' if self.using_bluetooth() else 'Equipo desconectado · Conectalo por USB'
        self._connection_detail = message
        self.capture_closed()
        self.status_label.setText(message)
        for page in (self.svc_page,self.mvv_page):page.status.setText(message)
        self.update_device_indicator()

    # Función: Registra el fallo de preparación del equipo y delega su presentación al manejador de
    #     errores de medición.
    # Parámetros:
    #   trace: Traceback o descripción textual de un fallo del worker; se traduce a un mensaje para
    #     el operador.
    # Devuelve: None.
    def study_device_failed(self, trace):
        self._device_requested = False
        self.device_ready = False
        if self.driver_id == 'cpfs-d' and self._usb_io_failure(trace):
            # A failed transfer need not remove the device from USB enumeration.
            # Wait for a manual zero or actual replug, never resume a partial effort.
            self._usb_last_attempt = self._usb_snapshot
            self._connection_issue = 'Error USB · Repetí Flujo cero'
            self._connection_detail = self._device_error_message(trace)
            active, page = self.capture_active, self._capture_page
            self.capture_closed()
            if active and page is not None:
                page.live_curve = []
                page.show_curves()
            elif active:
                self.refresh_visible_curves()
            message = 'Error USB · Reconectá y pulsá «Flujo cero»'
            if active:
                message = 'Error USB · Maniobra incompleta · Repetí «Flujo cero»'
                self._connection_detail += ' La maniobra interrumpida no se guardó. Repetila al recuperar la conexión.'
            self.status_label.setText(message)
            for tab in (self.svc_page, self.mvv_page):
                tab.status.setText(message)
            self.update_device_indicator()
            return
        self._connection_issue = 'No se pudo preparar el equipo'
        self._connection_detail = self._device_error_message(trace)
        self.update_device_indicator()
        self.measurement_failed(trace)

    # Función: Guarda resultados recibidos solo si la sesión sigue perteneciendo al estudio actual,
    #     derivando SVC/MVV a su almacenamiento y FVC a su manejador.
    # Parámetros:
    #   samples: Secuencia de muestras de adquisición que se serializa o procesa sin cambiar el
    #     original.
    #   params: Dict final del driver o None si no hubo maniobra calculable.
    # Devuelve: None; una captura respiratoria sin resultado completo se conserva sin inclusión
    #     cuando corresponde.
    def study_capture_finished(self, samples, params):
        if self._device_requested and self._device_study_id == self.current_session_id:
            if self._capture_page is not None:
                page=self._capture_page
                if params is None:
                    page.status.setText('Sin maniobra completa; repetí la captura.')
                    return
                db.save_respiratory_measurement(self.current_session_id,page.kind,page.phase.currentData(),params,samples)
                page.load()
                page.status.setText('Medición guardada e incluida; revisá la curva.' if params.get(page.kind) is not None and params[page.kind]>0
                                    else 'Captura incompleta guardada; no incluida.')
                self.refresh_summary_page()
            else:
                self.measurement_finished(samples, params)

    # Función: Restablece controles/navegación, detiene el temporizador y limpia la página
    #     propietaria al terminar una captura.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; habilita otra maniobra solo si el equipo sigue listo.
    def capture_closed(self):
        self.capture_active = False
        self.volume_time_chart.acquisition_active = False
        self.volume_time_chart.update()
        self.update_device_indicator()
        self._capture_page = None
        self.lock_capture_navigation(False)
        for page in (self.svc_page,self.mvv_page):page.sync()
        self.elapsed_timer.stop()
        self.update_elapsed_time()
        self.maneuver_started_at = None
        self.maneuver_button.setText("Iniciar maniobra")
        self.maneuver_button.setProperty("recording", False)
        repolish(self.maneuver_button)
        set_button_icon(self.maneuver_button, QStyle.SP_MediaPlay)
        self.maneuver_button.setEnabled(self.device_ready and self.supports_measurement('fvc'))
        descriptor = self.selected_driver()
        self.zero_button.setEnabled(self.device_ready and bool(descriptor and descriptor.can_zero))
        self.update_maneuver_buttons()

    # Función: Valida FVC, fase, conexión y contexto y lanza una captura nueva, limpiando únicamente
    #     trazos y calidad provisionales.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; conserva curvas y mediciones previas del estudio.
    def start_maneuver(self):
        if self.capture_active:
            return
        if not self.supports_measurement('fvc'):
            return
        self.set_study_phase(self.current_phase)
        if self.worker is None or not self.device_ready:
            return
        try:
            environment = self.measurement_environment()
        except ValueError as exc:
            QMessageBox.warning(self, "Condiciones de medición", str(exc))
            return
        self.show_calibration_notice(environment)
        self.current_samples = None
        self.current_params = None
        self.volume_time_chart.acquisition_active = True
        self._fvc_end_cued = False
        self.flow_volume_chart.set_curves(self.study_curves)
        self.volume_time_chart.set_curves(self.study_volume_time_curves)
        self.maneuver_started_at = None
        self.elapsed_label.setText("0 s")
        self.capture_active = True
        self.update_maneuver_buttons()
        self._capture_page = None
        self.lock_capture_navigation(True)
        self.zero_button.setEnabled(False)
        self.maneuver_button.setText("Finalizar maniobra")
        self.maneuver_button.setProperty("recording", True)
        repolish(self.maneuver_button)
        set_button_icon(self.maneuver_button, QStyle.SP_MediaStop)
        self.status_label.setText("Iniciando captura")
        self.flow_volume_chart.set_quality_regions([])
        self.volume_time_chart.set_quality_regions([])
        self.zero_button.setToolTip(create_driver(self.driver_id).describe_environment(environment) +
            (f" · calibración {environment['calibration_date']}" if 'calibration_date' in environment else ""))
        self.worker.start_capture(environment)

    # Función: Actualiza la etiqueta de segundos desde el comienzo registrado de la maniobra usando
    #     reloj monotónico.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no actúa si aún no hay hora de inicio.
    def update_elapsed_time(self):
        if self.maneuver_started_at is None:
            return
        elapsed = int(time.monotonic() - self.maneuver_started_at)
        self.elapsed_label.setText(f"{elapsed} s")

    # Función: Inicia el contador visual una sola vez al detectar esfuerzo durante una captura
    #     activa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; configura el timer a 250 ms.
    def maneuver_detected(self):
        self.update_device_indicator()
        if self.capture_active and self.maneuver_started_at is None:
            self.maneuver_started_at = time.monotonic()
            self.elapsed_label.setText("0 s")
            self.elapsed_timer.start(250)

    # Función: Enruta el avance a SVC/MVV o superpone la curva provisional FVC con color propio a
    #     las ya guardadas.
    # Parámetros:
    #   vol_curve: Curva provisional de tripletas (tiempo s, volumen L, flujo L/s).
    # Devuelve: None; la VT MIR viva permanece explícitamente estimada hasta el resultado final.
    def update_live_curve(self, vol_curve):
        if self._capture_page is not None:
            self._capture_page.progress(vol_curve)
            return
        if self.current_params is None:
            if self.driver_id in ('mir-minispir-ii', 'mir-spirobank-ii'):
                self.status_label.setText('Capturando · VT estimada en vivo; se confirma al finalizar')
            elif self.capture_active:
                from app.fvc_live import capture_cue
                cue = capture_cue(vol_curve)
                self.status_label.setText(cue)
                if self.status_label.property('state') == 'eofe' and not self._fvc_end_cued:
                    QApplication.beep()
                    self._fvc_end_cued = True
            curves = [*self.study_curves, vol_curve]
            live_color=CURVE_COLORS[len(self.maneuver_phase) % len(CURVE_COLORS)]
            self.flow_volume_chart.set_curve_styles([*self.study_curve_colors,live_color],len(curves)-1)
            self.flow_volume_chart.set_curves(curves)
            # The active acquisition still displays preparation/flat zero in real time.
            volume_curves=[*self.study_volume_time_curves,vol_curve]
            self.volume_time_chart.set_curve_styles([*self.study_volume_time_colors,live_color],len(volume_curves)-1)
            self.volume_time_chart.set_curves(volume_curves)

    # Función: Añade calidad MIR contextual cuando procede y guarda la FVC con sus muestras,
    #     actualizando tabla, curvas, referencias y feedback.
    # Parámetros:
    #   samples: Secuencia de muestras de adquisición que se serializa o procesa sin cambiar el
    #     original.
    #   params: Dict FVC calculado/recuperado o None si no hubo resultado.
    # Devuelve: None; distingue una captura sin parámetros de la ausencia de muestras,
    #     sin guardar una maniobra ficticia ni borrar la curva provisional.
    def measurement_finished(self, samples, params):
        if params and (params.get('device') or {}).get('driver_id') == 'mir-minispir-ii':
            from app.devices.mir_quality import annotate_for_study
            params = annotate_for_study(params, db.get_patient(self.current_patient_id),
                                        db.get_session(self.current_session_id))
        self.current_samples = samples
        self.current_params = params
        if not params:
            self.status_label.setText(
                "Sin parámetros FVC · curva sin guardar. Repetí la maniobra."
                if samples else "Sin muestras del equipo · repetí la captura."
            )
            return

        maneuver_id = db.save_maneuver(
            self.current_session_id,
            params,
            samples,
            review_status="accepted",
            phase=self.current_phase,
        )
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        references = gli2012_for_maneuver(patient, session, params)
        created_at = time.strftime("%H:%M:%S")
        row = self._phase_summary_row(self.current_phase)
        self.maneuver_table.insertRow(row)
        values = [
            str(maneuver_id),
            created_at,
            "",
            "-",
            self._fmt_metric(params.get("fvc")),
            self._fmt_reference(references, "fvc", "percent"),
            self._fmt_reference(references, "fvc", "zscore"),
            self._fmt_metric(params.get("fev1")),
            self._fmt_reference(references, "fev1", "percent"),
            self._fmt_reference(references, "fev1", "zscore"),
            "-" if params.get("fev1_fvc") is None else f"{format_percent(params['fev1_fvc']*100)}%",
            self._fmt_reference(references, "fev1_fvc", "zscore"),
            self._fmt_metric(params.get("fef2575")),
            self._fmt_reference(references, "fef2575", "percent"),
            self._fmt_reference(references, "fef2575", "zscore"),
            self._fmt_metric(params.get("pef")),
            self._fmt_metric(params.get("duracion")),
            quality_text(params),
        ]
        driver_id = (params.get("device") or {}).get("driver_id")
        values.extend(self._spirobank_cells(params, driver_id))
        self.updating_maneuver_table = True
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            if col == 0:
                item.setData(Qt.UserRole, driver_id)
            if col == 10 and driver_id == 'mir-spirobank-ii':
                ratio = spirobank_number(params.get("fev1_fvc"), '%')
                if ratio is not None:
                    item.setToolTip(f'FEV1/FVC {ratio} %')
            if col == 2:
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked)
                item.setToolTip('Incluir la maniobra. Los parámetros afectados por alertas de calidad requieren revisión por separado.')
            if col == 3:
                item.setText("")
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
            if col in {4, 7, 10}:
                self._set_bold(item)
            item.setTextAlignment(Qt.AlignCenter)
            if col == 17 and self._row_is_maneuver(row):
                item.setToolTip(value + '\nEvaluación orientativa: requiere revisión visual del operador.')
                if (params.get('device') or {}).get('driver_id') == 'mir-spirobank-ii':
                    notice = display_notice(params.get('validation_notice'))
                    if notice:
                        item.setToolTip(item.toolTip() + '\n' + notice)
                if 'BEV elevado' in value:
                    item.setForeground(QColor('#b91c1c'))
            self.maneuver_table.setItem(row, col, item)
        self.updating_maneuver_table = False
        self.maneuver_table.selectRow(row)
        display_curve, vt_curve = display_curves(params)
        self.maneuver_curves[maneuver_id] = display_curve
        self.maneuver_volume_time_curves[maneuver_id] = vt_curve
        self.maneuver_selected[maneuver_id] = True
        self.maneuver_phase[maneuver_id] = self.current_phase
        self.refresh_curve_row_colors()
        self.refresh_visible_curves()
        if (params.get('mir') or {}).get('curve_status') == 'unavailable':
            note = 'Valores guardados; curvas finales no disponibles. Repetí la maniobra.'
            if params['mir'].get('requires_reconnect'):
                note = 'Valores guardados; descarga incompleta. Desconectá y reconectá el equipo antes de repetir.'
            self.status_label.setText(note)
        else:
            self.status_label.setText('Maniobra guardada')
        self.refresh_study_summary(notify=True)
        self.update_maneuver_buttons()

    # Función: Pide confirmación y elimina de la base las FVC excluidas, limpiando sus filas y
    #     curvas de la interfaz.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; cancelar conserva todas las maniobras.
    def delete_excluded_maneuvers(self):
        rows_to_delete = [
            row
            for row in range(self.maneuver_table.rowCount())
            if self._row_is_maneuver(row) and self.maneuver_table.item(row, 2).checkState() != Qt.Checked
        ]
        if not rows_to_delete:
            return
        answer = QMessageBox.question(
            self,
            "Borrar maniobras",
            "Desea borrar todas las maniobras no seleccionadas?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        deleted = db.delete_excluded_maneuvers(self.current_session_id)
        for row in reversed(rows_to_delete):
            maneuver_id = int(self.maneuver_table.item(row, 0).text())
            self.maneuver_curves.pop(maneuver_id, None)
            self.maneuver_volume_time_curves.pop(maneuver_id, None)
            self.maneuver_selected.pop(maneuver_id, None)
            self.maneuver_phase.pop(maneuver_id, None)
            self.maneuver_table.removeRow(row)
        self.refresh_curve_row_colors()
        self.refresh_visible_curves()
        self.status_label.setText(f"Maniobras borradas: {deleted}")
        self.refresh_study_summary()
        self.update_maneuver_buttons()

    # Función: Persiste cambios manuales de inclusión o impresión y recalcula la presentación;
    #     ignora filas especiales y cambios programáticos.
    # Parámetros:
    #   item: QTableWidgetItem de la celda afectada, con su fila/columna y estado actuales.
    # Devuelve: None.
    def maneuver_item_changed(self, item):
        if self.updating_maneuver_table or item.column() not in {2, 3}:
            return
        row = item.row()
        if not self._row_is_maneuver(row):
            return
        maneuver_id = int(self.maneuver_table.item(row, 0).text())
        if item.column() == 2:
            include = item.checkState() == Qt.Checked
            db.update_maneuver_status(maneuver_id, "accepted" if include else "excluded")
            self.maneuver_selected[maneuver_id] = include
            self.status_label.setText("Maniobra incluida" if include else "Maniobra excluida")
            if not include and self.maneuver_table.item(row, 3).checkState() == Qt.Checked:
                self._set_print_row(None, self._phase_for_row(row))
            self.refresh_visible_curves()
        else:
            if item.checkState() == Qt.Checked:
                self._set_print_row(row, self._phase_for_row(row))
            else:
                self._set_print_row(None, self._phase_for_row(row))
        self.refresh_study_summary()
        self.update_maneuver_buttons()

    # Función: Aplica la fase elegida en el selector FVC a todas las páginas del estudio.
    # Parámetros:
    #   _args: Argumentos de señal Qt recibidos e ignorados por el callback.
    # Devuelve: None.
    def phase_changed(self, *_args):
        self.set_study_phase(self.phase_selector.currentData())

    # Función: Sincroniza los selectores PRE/POST y persiste el inicio de POST; una vez iniciado
    #     POST impide regresar a PRE.
    # Parámetros:
    #   phase: pre, post o None; None usa PRE salvo que POST ya esté iniciado.
    # Devuelve: None; durante captura conserva la fase activa.
    def set_study_phase(self, phase=None):
        if self.current_session_id is None:return
        if self.capture_active:phase=self.current_phase
        locked=db.post_phase_started(self.current_session_id)
        if phase=='post' or locked:
            db.begin_post_phase(self.current_session_id)
            phase='post';locked=True
        else:phase='pre'
        self.current_phase=phase
        tip='Etapa POST iniciada: no se pueden registrar nuevas maniobras PRE.' if locked else ''
        for selector in (self.phase_selector,self.svc_page.phase,self.mvv_page.phase):
            with QSignalBlocker(selector):
                selector.setItemEnabled(selector.findData('pre'),not locked)
                selector.setItemToolTip(selector.findData('pre'),tip)
                selector.setCurrentIndex(selector.findData(phase))
        self.status_label.setText(f"Fase {self.current_phase.upper()}")
        self.apply_maneuver_table_view()
        self.update_session_feedback()

    # Función: Habilita Borrar excluidas únicamente cuando hay alguna FVC sin incluir en la tabla.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None.
    def update_maneuver_buttons(self):
        has_excluded = any(
            self._row_is_maneuver(r) and self.maneuver_table.item(r, 2).checkState() != Qt.Checked
            for r in range(self.maneuver_table.rowCount())
        )
        if hasattr(self, "delete_button"):
            self.delete_button.setEnabled(has_excluded)

    # Función: Asigna colores por orden de adquisición, manteniendo la identidad de la curva aunque
    #     cambie el orden de la tabla.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Dict de ID de maniobra a color de CURVE_COLORS.
    def maneuver_colors(self):
        # Curve identity/colors follow acquisition order, independently of table ranking.
        ids = list(self.maneuver_phase)
        return {key: CURVE_COLORS[i % len(CURVE_COLORS)] for i, key in enumerate(ids)}

    # Función: Redibuja el indicador de color de cada maniobra con la paleta estable por ID.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; las filas de encabezado y resumen no reciben indicador.
    def refresh_curve_row_colors(self):
        colors = self.maneuver_colors()
        for row in range(self.maneuver_table.rowCount()):
            if self._row_is_maneuver(row):
                key = int(self.maneuver_table.item(row, 0).text())
                swatch = QPixmap(10, 10)
                swatch.fill(Qt.transparent)
                painter = QPainter(swatch)
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(colors[key]))
                painter.drawEllipse(1, 1, 8, 8)
                painter.end()
                self.maneuver_table.item(row, 1).setIcon(QIcon(swatch))

    # Función: Muestra las FVC incluidas y la fila activa aunque esté excluida, con colores estables
    #     y regiones de calidad de la maniobra activa.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; actualiza los gráficos FV y VT y sus listas de curvas.
    def refresh_visible_curves(self):
        ids = [key for key in self.maneuver_curves if self.maneuver_selected.get(key, False)]
        selected_row = self.maneuver_table.currentRow()
        selected_id = int(self.maneuver_table.item(selected_row, 0).text()) if self._row_is_maneuver(selected_row) else None
        if selected_id in self.maneuver_curves and selected_id not in ids:
            ids.append(selected_id)
        self.study_curves = [self.maneuver_curves[key] for key in ids]
        colors = self.maneuver_colors()
        self.study_curve_colors = [colors[key] for key in ids]
        row = self.maneuver_table.currentRow()
        selected = int(self.maneuver_table.item(row, 0).text()) if self._row_is_maneuver(row) else None
        highlight = ids.index(selected) if selected in ids else None
        counts = {"pre": 0, "post": 0}
        names = {}
        for key in colors:
            phase = self.maneuver_phase.get(key, "pre")
            counts[phase] += 1
            names[key] = f"{phase.upper()} {counts[phase]}"
        entries = [f'<span style="color:{colors[key]}">━</span> {names[key]}' +
                   (" · seleccionada" if key == selected else "") for key in ids]
        self.curve_legend_label.setText(" &nbsp; &nbsp; ".join(entries[:6]) +
            (f" &nbsp; +{len(entries)-6} curvas" if len(entries) > 6 else ""))
        self.curve_legend_label.setToolTip(" · ".join(names[key] for key in ids))
        self.curve_legend_label.setVisible(bool(entries) and self.stack.currentWidget() == self.measurement_page)
        self.flow_volume_chart.set_curve_styles(self.study_curve_colors,highlight)
        self.flow_volume_chart.set_curves(self.study_curves)
        volume_ids=[key for key in ids if self.maneuver_volume_time_curves.get(key)]
        self.study_volume_time_curves=[self.maneuver_volume_time_curves[key] for key in volume_ids]
        self.study_volume_time_colors=[colors[key] for key in volume_ids]
        self.volume_time_chart.set_curve_styles(self.study_volume_time_colors,volume_ids.index(selected) if selected in volume_ids else None)
        self.volume_time_chart.set_curves(self.study_volume_time_curves)
        record = next((m for m in db.list_maneuvers_for_session(self.current_session_id) if m['id'] == selected), None) if selected else None
        params = quality_processing(record) if record else {}
        self.flow_volume_chart.set_quality_regions(plot_regions(params, acquisition=True))
        self.volume_time_chart.set_quality_regions(plot_regions(params))

    # Función: Crea o rellena una fila especial de predichos y referencias, sin convertirla en una
    #     maniobra seleccionable.
    # Parámetros:
    #   row: Índice de fila existente o None para agregarla al final.
    # Devuelve: None.
    def add_predicted_row(self,row=None):
        if row is None:
            row = self.maneuver_table.rowCount()
            self.maneuver_table.insertRow(row)
        predicted = self.predicted_values or {}
        references = gli2012_for_maneuver(
            db.get_patient(self.current_patient_id), db.get_session(self.current_session_id), predicted)
        values = [
            "",
            "Predicho",
            "",
            "",
            self._fmt_metric(predicted.get("fvc")),
            "-",
            self._fmt_reference(references, "fvc", "zscore"),
            self._fmt_metric(predicted.get("fev1")),
            "-",
            self._fmt_reference(references, "fev1", "zscore"),
            "-" if predicted.get("fev1_fvc") is None else f"{format_percent(predicted['fev1_fvc']*100)}%",
            self._fmt_reference(references, "fev1_fvc", "zscore"),
            self._fmt_metric(predicted.get("fef2575")),
            "-",
            self._fmt_reference(references, "fef2575", "zscore"),
            self._fmt_metric(predicted.get('pef')),
            "-",
            "-",
        ]
        values.extend([''] * len(SPIROBANK_EXTRA))
        self.updating_maneuver_table = True
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setBackground(QColor("#fff7d6"))
            if col in {1, 4, 7, 10}:
                self._set_bold(item)
            item.setTextAlignment(Qt.AlignCenter)
            if col == 17 and self._row_is_maneuver(row):
                item.setToolTip(value + '\nEvaluación orientativa: requiere revisión visual del operador.')
                if 'BEV elevado' in value:
                    item.setForeground(QColor('#b91c1c'))
            self.maneuver_table.setItem(row, col, item)
        self.updating_maneuver_table = False

    # Función: Añade una fila separadora PRE o POST con fondo propio y sin ID de maniobra.
    # Parámetros:
    #   phase: Fase del estudio: pre o post.
    # Devuelve: None.
    def add_phase_header_row(self, phase):
        row = self.maneuver_table.rowCount()
        self.maneuver_table.insertRow(row)
        values = ["", phase.upper(), "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""]
        values.extend([''] * len(SPIROBANK_EXTRA))
        self.updating_maneuver_table = True
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setBackground(QColor("#e1f1ef"))
            item.setTextAlignment(Qt.AlignCenter)
            if col == 17 and self._row_is_maneuver(row):
                item.setToolTip(value + '\nEvaluación orientativa: requiere revisión visual del operador.')
                if 'BEV elevado' in value:
                    item.setForeground(QColor('#b91c1c'))
            self.maneuver_table.setItem(row, col, item)
        self.updating_maneuver_table = False

    # Función: Añade la fila de mejores valores de la fase, inicialmente sin resultados.
    # Parámetros:
    #   phase: Fase del estudio: pre o post.
    # Devuelve: None; usa la etiqueta ATS para PRE y Compuesto para POST.
    def add_phase_summary_row(self, phase):
        row = self.maneuver_table.rowCount()
        self.maneuver_table.insertRow(row)
        label = "ATS" if phase == "pre" else "Compuesto"
        values = ["", label, "", "", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-", "-"]
        values.extend([''] * len(SPIROBANK_EXTRA))
        self.updating_maneuver_table = True
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setBackground(QColor("#e5e7eb"))
            if col in {1, 4, 7, 10}:
                self._set_bold(item)
            item.setToolTip("Resumen de mejores valores incluidos en " + phase.upper())
            item.setTextAlignment(Qt.AlignCenter)
            if col == 17 and self._row_is_maneuver(row):
                item.setToolTip(value + '\nEvaluación orientativa: requiere revisión visual del operador.')
                if 'BEV elevado' in value:
                    item.setForeground(QColor('#b91c1c'))
            self.maneuver_table.setItem(row, col, item)
        self.updating_maneuver_table = False

    # Función: Distingue una maniobra real de los encabezados y resúmenes por su ID en la columna
    #     oculta.
    # Parámetros:
    #   row: Índice de fila, desde cero, en la tabla de maniobras.
    # Devuelve: Bool; False si no existe celda o está vacía.
    def _row_is_maneuver(self, row):
        item = self.maneuver_table.item(row, 0)
        return item is not None and bool(item.text())

    # Función: Busca la fila de resumen identificada por ATS o Compuesto.
    # Parámetros:
    #   phase: Fase del estudio: pre o post.
    # Devuelve: Índice de fila o rowCount() si no existe.
    def _phase_summary_row(self, phase):
        label = "ATS" if phase == "pre" else "Compuesto"
        for row in range(self.maneuver_table.rowCount()):
            label_item = self.maneuver_table.item(row, 1)
            if label_item and label_item.text() == label:
                return row
        return self.maneuver_table.rowCount()

    # Función: Reordena FVC, actualiza referencias del paciente y mejores valores por fase,
    #     selección de impresión, porcentajes, colores y sumario.
    # Parámetros:
    #   notify: Bool; permite avisar acústicamente cuando una fase pasa por primera vez a estado
    #     listo.
    # Devuelve: None; no altera las muestras originales y no actúa sin estudio.
    def refresh_study_summary(self, notify=False):
        if self.current_session_id is None:
            return
        maneuvers = db.list_maneuvers_for_session(self.current_session_id)
        maneuvers_by_id = {m["id"]: m for m in maneuvers}
        self.rank_maneuver_rows(maneuvers_by_id)
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        self.predicted_values=gli2012_predicted(patient,session)
        self.flow_volume_chart.set_predicted_curve(
            flow_volume_reference(patient,session,self.predicted_values), PREDICTED_CURVE_LABEL)
        if self.maneuver_table.rowCount():self.add_predicted_row(row=0)
        accepted = [m for m in maneuvers if m["review_status"] == "accepted"]
        accepted_pre = [m for m in accepted if m["phase"] == "pre"]
        accepted_post = [m for m in accepted if m["phase"] == "post"]
        pre_summary = self._phase_summary("PRE", accepted_pre)
        post_summary = self._phase_summary("POST", accepted_post)
        parts = [pre_summary, post_summary]

        best_pre_fvc = self._best_metric(accepted_pre, "fvc")
        best_pre_fev1 = self._best_metric(accepted_pre, "fev1")
        best_pre_fef2575 = self._best_metric(accepted_pre, "fef2575")
        best_pre_pef = self._best_metric(accepted_pre, "pef")
        best_post_fvc = self._best_metric(accepted_post, "fvc")
        best_post_fev1 = self._best_metric(accepted_post, "fev1")
        best_post_fef2575 = self._best_metric(accepted_post, "fef2575")
        best_post_pef = self._best_metric(accepted_post, "pef")
        if best_pre_fvc and best_post_fvc:
            parts.append(f"Cambio FVC {format_percent(self._percent_change(best_pre_fvc['fvc'], best_post_fvc['fvc']),signed=True)}%")
        if best_pre_fev1 and best_post_fev1:
            parts.append(f"Cambio FEV1 {format_percent(self._percent_change(best_pre_fev1['fev1'], best_post_fev1['fev1']),signed=True)}%")
        if best_pre_fef2575 and best_post_fef2575:
            parts.append(f"Cambio FEF25-75 {format_percent(self._percent_change(best_pre_fef2575['fef2575'], best_post_fef2575['fef2575']),signed=True)}%")

        best_ids = {
            ("pre", "fvc"): best_pre_fvc["id"] if best_pre_fvc else None,
            ("pre", "fev1"): best_pre_fev1["id"] if best_pre_fev1 else None,
            ("post", "fvc"): best_post_fvc["id"] if best_post_fvc else None,
            ("post", "fev1"): best_post_fev1["id"] if best_post_fev1 else None,
        }
        for row in range(self.maneuver_table.rowCount()):
            if not self._row_is_maneuver(row):
                continue
            maneuver_id = int(self.maneuver_table.item(row, 0).text())
            phase = maneuvers_by_id[maneuver_id]["phase"]
            if phase == "post":
                fvc_item = self.maneuver_table.item(row, 5)
                fev1_item = self.maneuver_table.item(row, 8)
                fef_item = self.maneuver_table.item(row, 13)
                maneuver = maneuvers_by_id[maneuver_id]
                fvc = maneuver["fvc"]
                fev1 = maneuver["fev1"]
                fef2575 = maneuver["fef2575"]
                fvc_percent = self._metric_percent_of_predicted(maneuver, "fvc")
                fev1_percent = self._metric_percent_of_predicted(maneuver, "fev1")
                fef_percent = self._metric_percent_of_predicted(maneuver, "fef2575")
                fvc_item.setText(
                    "-" if not best_pre_fvc or fvc is None else f"{fvc_percent} ({format_percent(self._percent_change(best_pre_fvc['fvc'], fvc),signed=True)})"
                )
                fev1_item.setText(
                    "-" if not best_pre_fev1 or fev1 is None else f"{fev1_percent} ({format_percent(self._percent_change(best_pre_fev1['fev1'], fev1),signed=True)})"
                )
                fef_item.setText(
                    "-" if not best_pre_fef2575 or fef2575 is None else f"{fef_percent} ({format_percent(self._percent_change(best_pre_fef2575['fef2575'], fef2575),signed=True)})"
                )
            else:
                maneuver = maneuvers_by_id[maneuver_id]
                self.maneuver_table.item(row, 5).setText(self._metric_percent_of_predicted(maneuver, "fvc"))
                self.maneuver_table.item(row, 8).setText(self._metric_percent_of_predicted(maneuver, "fev1"))
                self.maneuver_table.item(row, 13).setText(self._metric_percent_of_predicted(maneuver, "fef2575"))

            references = gli2012_for_maneuver(patient, session, dict(maneuver))
            for key,column in (('fvc',6),('fev1',9),('fev1_fvc',11),('fef2575',14)):
                self.maneuver_table.item(row,column).setText(self._fmt_reference(references,key,'zscore'))
            self._color_reference_cells(self.maneuver_table, row, dict(maneuver), references,
                {'fvc':(4,5,6), 'fev1':(7,8,9), 'fev1_fvc':(10,11), 'fef2575':(12,13,14),'pef':(15,)})

        self._ensure_print_selection(best_ids, maneuvers_by_id)

        self._update_phase_summary_row("pre", best_pre_fvc, best_pre_fev1, best_pre_fef2575, best_pre_pef, None, None, None)
        self._update_phase_summary_row("post", best_post_fvc, best_post_fev1, best_post_fef2575, best_post_pef, best_pre_fvc, best_pre_fev1, best_pre_fef2575)
        self.refresh_summary_page()
        self.apply_maneuver_table_view()
        self.update_session_feedback(maneuvers, notify=notify)

    # Función: Evalúa calidad y repetibilidad de la sesión con la edad del paciente, actualiza el
    #     indicador y opcionalmente avisa al alcanzar el objetivo.
    # Parámetros:
    #   maneuvers: Lista ya cargada de maniobras o None para consultarlas.
    #   notify: Bool; permite avisar acústicamente cuando una fase pasa por primera vez a estado
    #     listo.
    # Devuelve: None; el sonido requiere notify y una transición al estado listo.
    def update_session_feedback(self, maneuvers=None, notify=False):
        if self.current_session_id is None:
            return
        from app.session_quality import session_feedback
        from app.reference_values import age_years
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        try:
            age = age_years(patient['birth_date'], datetime.fromisoformat(session['created_at']).date())
        except (ValueError, TypeError):
            age = None
        maneuvers = maneuvers if maneuvers is not None else db.list_maneuvers_for_session(self.current_session_id)
        result = session_feedback(maneuvers, self.current_phase, age)
        key = (self.current_session_id, self.current_phase)
        previous = self._last_quality_ready.get(key, False)
        self._last_quality_ready[key] = result['ready']
        self.session_quality_label.setText(result['text'])
        self.session_quality_label.setToolTip(result['tooltip'])
        self.session_quality_label.setProperty('state', result['state'])
        repolish(self.session_quality_label)
        if notify and result['ready'] and not previous:
            QApplication.beep()

    # Función: Ordena únicamente las maniobras de cada fase por FVC + FEV1 descendente, conservando
    #     selección e identidad de colores.
    # Parámetros:
    #   maneuvers_by_id: Dict ID a registro FVC usado para calcular la puntuación.
    # Devuelve: None.
    def rank_maneuver_rows(self, maneuvers_by_id):
        """Order only the maneuver rows in each phase by descending FVC + FEV1."""
        table=self.maneuver_table
        current=table.currentRow()
        selected=int(table.item(current,0).text()) if self._row_is_maneuver(current) else None
        changed=False
        # Función: Obtiene la puntuación de la maniobra de una fila para ordenar dentro de su fase.
        # Parámetros:
        #   row: Índice de fila, desde cero, en la tabla de maniobras.
        # Devuelve: Suma FVC + FEV1 en L o menos infinito si falta algún valor finito.
        def score(row):
            maneuver=maneuvers_by_id[int(table.item(row,0).text())]
            values=(maneuver['fvc'],maneuver['fev1'])
            return sum(values) if all(value is not None and math.isfinite(value) for value in values) else -math.inf
        with QSignalBlocker(table):
            for phase in ('pre','post'):
                rows=[row for row in range(table.rowCount()) if self._row_is_maneuver(row) and self._phase_for_row(row)==phase]
                ranked=sorted(rows,key=score,reverse=True)
                if rows==ranked:continue
                cells=[[table.takeItem(row,column) for column in range(table.columnCount())] for row in ranked]
                for row,items in zip(rows,cells):
                    for column,item in enumerate(items):table.setItem(row,column,item)
                changed=True
            if changed and selected is not None:
                table.selectRow(self._row_for_maneuver(selected))
        if changed:
            self.refresh_visible_curves()

    # Función: Busca la maniobra incluida con el mayor valor disponible de un parámetro.
    # Parámetros:
    #   maneuvers: Lista de maniobras FVC del estudio; el llamador filtra fase/inclusión donde
    #     corresponda.
    #   key: Clave interna del parámetro o ajuste que se consulta.
    # Devuelve: Registro de maniobra o None si no hay candidatas.
    @staticmethod
    def _best_metric(maneuvers, key):
        valid = [m for m in maneuvers if m[key] is not None and metric_eligible(m, key)]
        return max(valid, key=lambda m: m[key]) if valid else None

    # Función: Resume cantidad seleccionada, mejores FVC/FEV1 y diferencia entre las dos mejores de
    #     cada métrica.
    # Parámetros:
    #   label: Etiqueta legible de fase para anteponer al resumen.
    #   maneuvers: Lista de maniobras FVC del estudio; el llamador filtra fase/inclusión donde
    #     corresponda.
    # Devuelve: Texto de fase; la comprobación simple de repetibilidad usa 150 mL.
    def _phase_summary(self, label, maneuvers):
        fvc_values = sorted((m["fvc"] for m in maneuvers if m["fvc"] is not None and metric_eligible(m, "fvc")), reverse=True)
        fev1_values = sorted((m["fev1"] for m in maneuvers if m["fev1"] is not None and metric_eligible(m, "fev1")), reverse=True)
        parts = [f"{label}: {len(maneuvers)} sel."]
        if fvc_values:
            parts.append(f"FVC {fvc_values[0]:.2f} L")
        if fev1_values:
            parts.append(f"FEV1 {fev1_values[0]:.2f} L")
        if len(fvc_values) >= 2 and len(fev1_values) >= 2:
            fvc_diff = fvc_values[0] - fvc_values[1]
            fev1_diff = fev1_values[0] - fev1_values[1]
            parts.append(f"rep {'OK' if fvc_diff <= 0.150 and fev1_diff <= 0.150 else 'repetir'}")
        return " ".join(parts)

    # Función: Calcula el cambio relativo respecto del valor basal, conservando decimales internos.
    # Parámetros:
    #   baseline: Valor basal numérico.
    #   value: Valor de comparación en la misma unidad.
    # Devuelve: Porcentaje numérico; 0.0 si el basal es cero o ausente.
    @staticmethod
    def _percent_change(baseline, value):
        return ((value - baseline) / baseline) * 100 if baseline else 0.0

    # Función: Escribe los mejores valores independientes, su cociente, referencias y cambios en la
    #     fila de resumen de una fase.
    # Parámetros:
    #   phase: Fase del estudio: pre o post.
    #   best_fvc: Registro con mayor FVC incluida o None.
    #   best_fev1: Registro con mayor FEV1 incluido o None.
    #   best_fef2575: Registro con mayor FEF25–75 incluido o None.
    #   best_pef: Registro con mayor PEF incluido o None.
    #   baseline_fvc: Mejor registro PRE de FVC para comparar POST o None.
    #   baseline_fev1: Mejor registro PRE de FEV1 para comparar POST o None.
    #   baseline_fef2575: Mejor registro PRE de FEF25–75 para comparar POST o None.
    # Devuelve: None; no actúa si aún no existe la fila.
    def _update_phase_summary_row(self, phase, best_fvc, best_fev1, best_fef2575, best_pef, baseline_fvc, baseline_fev1, baseline_fef2575):
        row = self._phase_summary_row(phase)
        if row >= self.maneuver_table.rowCount():
            return
        best_ratio = None
        if best_fvc and best_fev1 and best_fvc["fvc"]:
            best_ratio = best_fev1["fev1"] / best_fvc["fvc"]
        fvc_z = self._summary_zscore(best_fvc, "fvc")
        fev1_z = self._summary_zscore(best_fev1, "fev1")
        fef2575_z = self._summary_zscore(best_fef2575, "fef2575")
        values = {
            4: self._fmt_metric(best_fvc["fvc"] if best_fvc else None),
            5: self._summary_percent(best_fvc, baseline_fvc, "fvc"),
            6: fvc_z,
            7: self._fmt_metric(best_fev1["fev1"] if best_fev1 else None),
            8: self._summary_percent(best_fev1, baseline_fev1, "fev1"),
            9: fev1_z,
            10: "-" if best_ratio is None else f"{format_percent(best_ratio*100)}%",
            12: self._fmt_metric(best_fef2575["fef2575"] if best_fef2575 else None),
            13: self._summary_percent(best_fef2575, baseline_fef2575, "fef2575"),
            14: fef2575_z,
            15: self._fmt_metric(best_pef["pef"] if best_pef else None),
        }
        for col, value in values.items():
            self.maneuver_table.item(row, col).setText(value)
        parameters = {'fvc':best_fvc['fvc'] if best_fvc else None,
                      'fev1':best_fev1['fev1'] if best_fev1 else None,
                      'fev1_fvc':best_ratio,
                      'fef2575':best_fef2575['fef2575'] if best_fef2575 else None}
        references = gli2012_for_maneuver(db.get_patient(self.current_patient_id),
                                         db.get_session(self.current_session_id), parameters)
        self._color_reference_cells(self.maneuver_table, row, parameters, references,
            {'fvc':(4,5,6), 'fev1':(7,8,9), 'fev1_fvc':(10,11), 'fef2575':(12,13,14)})

    # Función: Compone el porcentaje del predicho y, cuando hay basal, el cambio relativo entre
    #     maniobras.
    # Parámetros:
    #   maneuver: Fila/mapping de maniobra FVC con ID, métricas, fase y JSON de procesamiento.
    #   baseline: Registro basal de la misma métrica o None.
    #   key: Clave interna del parámetro o ajuste que se consulta.
    # Devuelve: Texto con porcentajes enteros o guion sin maniobra.
    def _summary_percent(self, maneuver, baseline, key):
        if not maneuver:
            return "-"
        predicted_percent = self._metric_percent_of_predicted(maneuver, key)
        if not baseline:
            return predicted_percent
        change = self._percent_change(baseline[key], maneuver[key])
        return f"{predicted_percent} ({format_percent(change,signed=True)})"

    # Función: Calcula y formatea el porcentaje del predicho actual para una métrica de la maniobra.
    # Parámetros:
    #   maneuver: Fila/mapping de maniobra FVC con ID, métricas, fase y JSON de procesamiento.
    #   key: Clave interna del parámetro o ajuste que se consulta.
    # Devuelve: Porcentaje entero como texto, o guion sin valor/predicho válido.
    def _metric_percent_of_predicted(self, maneuver, key):
        predicted = (self.predicted_values or {}).get(key)
        if not predicted or maneuver[key] is None:
            return "-"
        return format_percent((maneuver[key] / predicted) * 100)

    # Función: Conserva la curva incluida elegida para imprimir o selecciona una de las mejores por
    #     fase, priorizando ausencia de alertas.
    # Parámetros:
    #   best_ids: Dict (fase, métrica) a ID de las mejores maniobras.
    #   maneuvers_by_id: Dict ID a registro para comprobar calidad e inclusión.
    # Devuelve: None; persiste la selección de impresión.
    def _ensure_print_selection(self, best_ids, maneuvers_by_id):
        for phase in ("pre", "post"):
            selected_row = self._current_print_row(phase)
            if selected_row is not None and self._row_is_maneuver(selected_row):
                maneuver_id = int(self.maneuver_table.item(selected_row, 0).text())
                if self.maneuver_selected.get(maneuver_id, False):
                    continue

            preferred_id = None
            if best_ids[(phase, "fvc")] and best_ids[(phase, "fvc")] == best_ids[(phase, "fev1")]:
                preferred_id = best_ids[(phase, "fvc")]
            if preferred_id is None:
                for row in range(self.maneuver_table.rowCount()):
                    if not self._row_is_maneuver(row) or self._phase_for_row(row) != phase:
                        continue
                    maneuver_id = int(self.maneuver_table.item(row, 0).text())
                    if not self.maneuver_selected.get(maneuver_id, False):
                        continue
                    if not self._quality_errors_from_row(maneuvers_by_id[maneuver_id]):
                        preferred_id = maneuver_id
                        break
            preferred_row = self._row_for_maneuver(preferred_id) if preferred_id is not None else None
            self._set_print_row(preferred_row, phase)

    # Función: Localiza la maniobra marcada para imprimir dentro de una fase.
    # Parámetros:
    #   phase: Fase del estudio: pre o post.
    # Devuelve: Índice de fila o None.
    def _current_print_row(self, phase):
        for row in range(self.maneuver_table.rowCount()):
            if (
                self._row_is_maneuver(row)
                and self._phase_for_row(row) == phase
                and self.maneuver_table.item(row, 3).checkState() == Qt.Checked
            ):
                return row
        return None

    # Función: Recupera la fase asociada al ID de una fila de maniobra.
    # Parámetros:
    #   row: Índice de una fila real con ID; no debe ser encabezado ni resumen.
    # Devuelve: pre, post o None si el ID no tiene fase registrada.
    def _phase_for_row(self, row):
        maneuver_id = int(self.maneuver_table.item(row, 0).text())
        return self.maneuver_phase.get(maneuver_id)

    # Función: Busca en la tabla la fila de una maniobra por su ID persistente.
    # Parámetros:
    #   maneuver_id: Identificador entero de la maniobra FVC almacenada.
    # Devuelve: Índice de fila o None si no está cargada.
    def _row_for_maneuver(self, maneuver_id):
        for row in range(self.maneuver_table.rowCount()):
            if self._row_is_maneuver(row) and int(self.maneuver_table.item(row, 0).text()) == maneuver_id:
                return row
        return None

    # Función: Marca una única curva para imprimir por fase y guarda la elección evitando señales
    #     recursivas de tabla.
    # Parámetros:
    #   row: Índice de maniobra elegida o None para quitar la selección de esa fase.
    #   phase: Fase del estudio: pre o post.
    # Devuelve: None.
    def _set_print_row(self, row, phase):
        maneuver_id = None
        self.updating_maneuver_table = True
        for current_row in range(self.maneuver_table.rowCount()):
            if not self._row_is_maneuver(current_row) or self._phase_for_row(current_row) != phase:
                continue
            checked = current_row == row
            self.maneuver_table.item(current_row, 3).setCheckState(Qt.Checked if checked else Qt.Unchecked)
            if checked:
                maneuver_id = int(self.maneuver_table.item(current_row, 0).text())
        self.updating_maneuver_table = False
        db.set_print_selected(self.current_session_id, phase, maneuver_id)

    # Función: Alterna la altura de la tabla entre vista compacta y todas sus filas, actualizando
    #     texto y ayuda del botón.
    # Parámetros:
    #   _args: Argumentos de señal Qt recibidos e ignorados por el callback.
    # Devuelve: None; conserva un mínimo de altura de 70 píxeles.
    def apply_summary_table_view(self, *_args):
        expanded = self.summary_table_toggle.isChecked()
        self.summary_table_toggle.setText('Contraer tabla' if expanded else 'Expandir tabla')
        self.summary_table_toggle.setToolTip('Mostrar la tabla completa; los gráficos continúan debajo.'
                                            if not expanded else 'Volver a la tabla compacta.')
        height = (self.summary_table.horizontalHeader().height()+
                  sum(self.summary_table.rowHeight(row) for row in range(self.summary_table.rowCount()))+
                  2*self.summary_table.frameWidth()+4) if expanded else 190
        self.summary_table.setFixedHeight(max(height, 70))

    # Función: Reconstruye valores y curvas del sumario con FVC incluidas y resultados SVC/MVV
    #     disponibles, referencias guardadas y formato de presentación.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; no recalcula ni sustituye muestras históricas.
    def refresh_summary_page(self):
        if self.current_session_id is None or not hasattr(self, "summary_table"):
            return
        maneuvers = db.list_maneuvers_for_session(self.current_session_id)
        accepted_pre = [m for m in maneuvers if m["review_status"] == "accepted" and m["phase"] == "pre"]
        accepted_post = [m for m in maneuvers if m["review_status"] == "accepted" and m["phase"] == "post"]
        best_pre = self._summary_best_values(accepted_pre)
        best_post = self._summary_best_values(accepted_post)
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        self.predicted_values=gli2012_predicted(patient,session)
        self.summary_flow_volume_chart.set_predicted_curve(
            flow_volume_reference(patient,session,self.predicted_values), PREDICTED_CURVE_LABEL)
        pre_references = gli2012_for_maneuver(patient, session, best_pre) or {}
        post_references = gli2012_for_maneuver(patient, session, best_post) or {}
        rows = [
            ("FVC", "fvc", True),
            ("FEV1", "fev1", True),
            ("FEV1/FVC", "fev1_fvc", False),
            ("FEF 25-75", "fef2575", True),
            ("PEF", "pef", True),
        ]
        from app.respiratory_measurements import summary as respiratory_summary
        extra_records=db.list_respiratory_measurements(self.current_session_id)
        extra=respiratory_summary(extra_records)
        for key,label in (('svc','SVC (L)'),('ic','IC (L)'),('erv','ERV (L)'),('vt','VT SVC (L)'),
                          ('mvv','MVV (L/min)'),('frequency','FR (min⁻¹)')):
            if any(r['kind']==('mvv' if key in ('mvv','frequency') else 'svc') for r in extra_records):
                rows.append((label,key,False))
                best_pre[key]=extra.get(('pre',key));best_post[key]=extra.get(('post',key))
        for key,label in (('evc','EVC (L)'),('ivc','IVC (L)'),('irv','IRV (L)'),('ve','VE SVC (L/min)'),('respiratory_rate','FR SVC (min⁻¹)'),
                          ('ti','TI SVC (s)'),('te','TE SVC (s)'),
                          ('vt_ti','VT/TI SVC (L/s)'),('ti_ttot','TI/Ttot SVC')):
            if any(extra.get((phase,key)) is not None for phase in ('pre','post')):
                rows.append((label,key,False))
                best_pre[key]=extra.get(('pre',key));best_post[key]=extra.get(('post',key))
        pre_references.update(respiratory_references(patient,session,best_pre))
        post_references.update(respiratory_references(patient,session,best_post))
        all_predicted={**(self.predicted_values or {}),**respiratory_predicted(patient,session)}
        for i,(label,key,has_percent) in enumerate(rows):
            if key in ('svc','ic','erv','mvv'):rows[i]=(label,key,True)
        self.summary_table.setRowCount(len(rows))
        for row, (label, key, has_predicted_percent) in enumerate(rows):
            predicted = all_predicted.get(key)
            pre_value = best_pre.get(key)
            post_value = best_post.get(key)
            values = [
                label,
                self._fmt_summary_value(key, predicted),
                self._fmt_summary_value(key, pre_value),
                self._summary_value_percent(pre_value, predicted) if has_predicted_percent else "-",
                self._fmt_reference(pre_references,key,"zscore"),
                self._fmt_summary_value(key, post_value),
                self._summary_value_percent(post_value, predicted) if has_predicted_percent else "-",
                self._fmt_reference(post_references,key,"zscore"),
                "-" if pre_value is None or post_value is None else format_percent(self._percent_change(pre_value, post_value),signed=True),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignCenter)
                if col == 0:
                    item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                if label in {"FVC", "FEV1", "FEV1/FVC"} and col in {2, 5}:
                    self._set_bold(item)
                self.summary_table.setItem(row, col, item)
            self._color_reference_cells(self.summary_table,row,best_pre,pre_references,{key:(2,3,4)})
            self._color_reference_cells(self.summary_table,row,best_post,post_references,{key:(5,6,7)})

        self.apply_summary_table_view()
        curves = []
        volume_curves = []
        curve_colors = []
        volume_colors = []
        for phase in ("pre", "post"):
            row = self._current_print_row(phase)
            if row is None:
                continue
            maneuver_id = int(self.maneuver_table.item(row, 0).text())
            curve = self.maneuver_curves.get(maneuver_id)
            if curve:
                curves.append(curve)
                curve_colors.append(CURVE_COLORS[0 if phase=='pre' else 1])
            volume_curve=self.maneuver_volume_time_curves.get(maneuver_id)
            if volume_curve:
                volume_curves.append(volume_curve)
                volume_colors.append(CURVE_COLORS[0 if phase=='pre' else 1])
        self.summary_flow_volume_chart.set_curves(curves)
        self.summary_flow_volume_chart.set_curve_styles(curve_colors)
        self.summary_volume_time_chart.set_curves(volume_curves)
        self.summary_volume_time_chart.set_curve_styles(volume_colors)
        available=[]
        for kind,chart in (('svc',self.summary_svc_chart),('mvv',self.summary_mvv_chart)):
            entries=self._respiratory_curve_entries(extra_records,kind)
            self._configure_respiratory_chart(chart,entries,kind)
            if entries:available.append(kind)
        self._summary_chart_keys=(('fv','vt') if accepted_pre or accepted_post or not available else ())+tuple(available)
        self._layout_summary_charts()
        self.summary_zscore_chart.set_rows(self._summary_zscore_rows())
        session = db.get_session(self.current_session_id)
        imported = json.loads(session["source_json"] or "{}").get("origin") == "breeze"
        description = 'Referencias originales de Breeze.' if imported else reference_description(session,compact=True)
        self.summary_reference_note.setText(description)
        self.summary_reference_note.setVisible(bool(description))
        self.measurement_patient_data_label.setToolTip(description)
        self.summary_patient_data_label.setToolTip(description)
        self.summary_zscore_chart.threshold_label = "z = −1.645" if imported else "LLN"
        self.summary_zscore_chart.update()

    # Función: Lee de la tabla las filas de FVC, FEV1, cociente y FEF25–75 para el gráfico de
    #     z-score.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: Lista de tuplas (etiqueta, z PRE o None, z POST o None).
    def _summary_zscore_rows(self):
        wanted = {"FVC", "FEV1", "FEV1/FVC", "FEF 25-75"}
        rows = []
        for row in range(self.summary_table.rowCount()):
            label_item = self.summary_table.item(row, 0)
            if label_item is None or label_item.text() not in wanted:
                continue
            pre_item = self.summary_table.item(row, 4)
            post_item = self.summary_table.item(row, 7)
            rows.append(
                (
                    label_item.text(),
                    self._parse_optional_float(pre_item.text() if pre_item else None),
                    self._parse_optional_float(post_item.text() if post_item else None),
                )
            )
        return rows

    # Función: Delega la composición de mejores parámetros FVC al mismo resumen usado por la
    #     tendencia.
    # Parámetros:
    #   maneuvers: Lista de maniobras FVC del estudio; el llamador filtra fase/inclusión donde
    #     corresponda.
    # Devuelve: Dict de métricas del resumen FVC.
    def _summary_best_values(self, maneuvers):
        from app.history import fvc_summary
        return fvc_summary(maneuvers)

    # Función: Obtiene la referencia del estudio para un valor y formatea su z-score.
    # Parámetros:
    #   key: Clave interna del parámetro o ajuste que se consulta.
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    # Devuelve: Texto con dos decimales o guion si no está disponible.
    def _summary_value_zscore(self, key, value):
        if value is None:
            return "-"
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        references = gli2012_for_maneuver(patient, session, {key: value})
        return self._fmt_reference(references, key, "zscore")

    # Función: Formatea valores del sumario distinguiendo el cociente FEV1/FVC de los valores
    #     absolutos.
    # Parámetros:
    #   key: Clave interna del parámetro o ajuste que se consulta.
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    # Devuelve: Cociente porcentual entero con signo %, número con dos decimales o guion sin dato.
    @staticmethod
    def _fmt_summary_value(key, value):
        if value is None:
            return "-"
        return f"{format_percent(value*100)}%" if key == "fev1_fvc" else f"{value:.2f}"

    # Función: Formatea el porcentaje de un valor respecto de su predicho sin modificar el valor
    #     almacenado.
    # Parámetros:
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    #   predicted: Valor predicho en la misma unidad que value.
    # Devuelve: Texto entero o guion si falta valor o el predicho es nulo/cero.
    @staticmethod
    def _summary_value_percent(value, predicted):
        if value is None or not predicted:
            return "-"
        return format_percent((value / predicted) * 100)

    # Función: Convierte la lista de alertas a texto y presenta tos/cierre glótico como
    #     posibilidades.
    # Parámetros:
    #   errors: Lista de etiquetas de calidad.
    # Devuelve: OK si no hay alertas; de lo contrario, etiquetas separadas por punto y coma.
    @staticmethod
    def _fmt_quality(errors):
        labels = {'Tos':'Posible tos', 'Cierre glotico':'Posible cierre glótico'}
        errors = visible_notices(errors)
        return "OK" if not errors else "; ".join(labels.get(error, error) for error in errors)

    # Función: Recupera alertas JSON guardadas o construye el respaldo histórico con BEV, duración y
    #     meseta.
    # Parámetros:
    #   maneuver: Fila/mapping de maniobra FVC con ID, métricas, fase y JSON de procesamiento.
    # Devuelve: Lista de etiquetas; el respaldo compara BEV con el mayor entre 100 mL y 5 % de FVC.
    @staticmethod
    def _quality_errors_from_row(maneuver):
        if maneuver["quality_errors_json"]:
            return visible_notices(json.loads(maneuver["quality_errors_json"]))
        errors = []
        bev_limit = max(0.100, (maneuver["fvc"] or 0) * 0.05)
        if maneuver["bev"] is not None and maneuver["bev"] > bev_limit:
            errors.append("BEV alto")
        if maneuver["duration"] is not None and maneuver["duration"] < 0.5:
            errors.append("Duracion <0.5 s")
        if not maneuver["eofe_ok"]:
            errors.append("Sin meseta")
        return errors

    # Función: Busca el z-score contextual de una métrica de maniobra para mostrarlo en tabla.
    # Parámetros:
    #   maneuver: Fila/mapping de maniobra FVC con ID, métricas, fase y JSON de procesamiento.
    #   key: Clave interna del parámetro o ajuste que se consulta.
    # Devuelve: Texto con dos decimales o guion sin maniobra/referencia.
    def _summary_zscore(self, maneuver, key):
        if not maneuver:
            return "-"
        patient = db.get_patient(self.current_patient_id)
        session = db.get_session(self.current_session_id)
        references = gli2012_for_maneuver(patient, session, {key: maneuver[key]})
        return self._fmt_reference(references, key, "zscore")

    # Función: Presenta un fallo de adquisición con un mensaje operativo, distinguiendo cero
    #     inestable de otros errores.
    # Parámetros:
    #   trace: Traceback o descripción textual de un fallo del worker; se traduce a un mensaje para
    #     el operador.
    # Devuelve: None; actualiza la etiqueta de estado y abre un aviso.
    def measurement_failed(self, trace):
        if "Cero inestable o fuera de rango:" in trace:
            self.status_label.setText("Repetir puesta a cero")
            QMessageBox.warning(self, "Puesta a cero incompleta", self._device_error_message(trace))
            return
        self.status_label.setText("Error")
        from app.windows_usb import needs_diagnosis
        if needs_diagnosis(trace) and self.show_usb_diagnostic(trace):
            return
        QMessageBox.critical(self, "Medicion", self._device_error_message(trace))

    # Función: Abre diagnóstico CPFS/D en Windows y libera la sesión antes de permitir reparar.
    # Parámetros: trace: fallo USB opcional; vacío cuando se abre desde Configuración.
    # Devuelve: bool que indica si el asistente se mostró; pausa detección/reconexión durante él.
    def show_usb_diagnostic(self, trace=''):
        if sys.platform != 'win32' or self.driver_id != 'cpfs-d':
            return False
        if getattr(self, '_usb_diagnostic_active', False):
            return True
        if self.capture_active or (self.calibration_worker is not None and not trace):
            QMessageBox.information(self, 'Conexión USB', 'Finalizá la captura o calibración antes de revisar el controlador.')
            return False
        from app.windows_usb_dialog import WindowsUSBDialog
        self._usb_diagnostic_active = True
        was_polling = self.usb_detection_timer.isActive()
        self.usb_detection_timer.stop()
        self._device_requested = False
        self._pending_calibration_start = False
        self._usb_pending_driver = None
        self.device_ready = False
        if self.worker is not None:
            self.worker.shutdown()
        self.maneuver_button.setEnabled(False)
        for page in (self.svc_page, self.mvv_page):
            page.sync()
        try:
            dialog = WindowsUSBDialog(self, trace)
            dialog.exec()
            if dialog.diagnosis_result is not None:
                from app.windows_usb import diagnosis_text
                self._connection_detail = diagnosis_text(dialog.diagnosis_result)
                self._connection_issue = ('Reiniciar Windows para completar conexión' if dialog.restart_required else
                                          'Controlador USB incompatible' if dialog.diagnosis_result['status'] == 'incompatible' else
                                          'Conexión USB pendiente de preparar')
            dialog.deleteLater()
        finally:
            self._usb_diagnostic_active = False
            # Do not automatically reopen the same failing session just because
            # the diagnostic closed. The operator can retry after reconnecting.
            self._usb_last_attempt = self._usb_snapshot
            if was_polling:
                self.usb_detection_timer.start()
            self.update_device_indicator()
        return True

    # Función: Identifica fallos de entrada y salida USB en el mensaje final de la excepción.
    @staticmethod
    def _usb_io_failure(trace):
        # Only inspect the final exception. An earlier USB error can be chained
        # to a different failure, including an unsuccessful calibration restore.
        reason = trace.strip().splitlines()[-1] if trace.strip() else ''
        return 'USBError:' in reason and ('[Errno 5]' in reason or 'LIBUSB_ERROR_IO' in reason)

    # Función: Traduce fallos USB y de puesta a cero conocidos a instrucciones legibles para
    #     recuperar la conexión.
    # Parámetros:
    #   trace: Traceback o descripción textual de un fallo del worker; se traduce a un mensaje para
    #     el operador.
    #   zero_action: Nombre visible de la acción de cero a indicar al operador.
    # Devuelve: Texto de ayuda para mostrar en el diálogo.
    @staticmethod
    def _device_error_message(trace, zero_action="Flujo cero"):
        reason=trace.strip().splitlines()[-1] if trace.strip() else ''
        if MainWindow._usb_io_failure(trace):
            return ('Se interrumpió la comunicación USB con el espirómetro (error 5). '
                    'Las maniobras guardadas se conservan. Revisá el cable y reconectá el equipo. '
                    'Si el error se repite, probá otro puerto USB.')
        if 'NotImplementedError' in reason and 'usb' in trace.lower():
            return ('La biblioteca USB no pudo abrir el espirómetro; todavía no comenzó la calibración ni la medición.\n\n'
                    'En Windows puede deberse a un controlador USB incompatible, como el utilizado por Breeze. '
                    'Revisá la conexión desde Configuración → Espirómetro → Revisar conexión USB. '
                    'El diagnóstico comprueba el controlador antes de ofrecer cambiarlo. '
                    'Cambiarlo a WinUSB puede impedir que Breeze reconozca el equipo hasta restaurar su controlador.')
        if 'No se encontró MIR MiniSpir II' in reason:
            return ('No se detecta el MiniSpir conectado a este sistema.\n\n'
                    'Podés consultar los estudios guardados e imprimir informes sin el equipo. '
                    'Para medir, conectalo por USB y volvé a abrir la pestaña de medición. '
                    'Si está conectado a una máquina virtual, devolvelo primero a este sistema.')
        if 'Conectá un único MIR MiniSpir II' in reason:
            return 'Se detectó más de un MiniSpir. Dejá conectado un solo equipo y volvé a intentar la conexión.'
        if "Cero inestable o fuera de rango:" in trace:
            return (
                "No se pudo completar la puesta a cero porque la señal no estuvo estable "
                "o quedó fuera del rango esperado.\n\n"
                "Dejá el sensor apoyado e inmóvil, sin soplar ni mover la jeringa.\n\n"
                f"Después presioná «{zero_action}» para repetirla y mantené el sensor "
                "quieto hasta que la aplicación indique que está listo."
            )
        if "USBError" in trace and ("[Errno 13]" in trace or "Access denied" in trace):
            return (
                "El sistema no permitió abrir la conexión USB del espirómetro.\n\n"
                "Puede estar en uso por otra instancia de esta aplicación u otro programa, "
                "o haber un problema con los permisos o el controlador USB.\n\n"
                "Cerrá las otras ventanas del espirómetro, incluida la versión de prueba "
                "iniciada con Python. Desconectá y reconectá el equipo y abrí una sola "
                "instancia de la aplicación. Si usás una máquina virtual, comprobá que "
                "el dispositivo esté conectado al sistema donde ejecutás la app.\n\n"
                "Si continúa, revisá la instalación del controlador USB. "
                "La falta de calibración no causa este error de acceso USB."
            )
        if "Resource busy" in trace or ("USBError" in trace and "[Errno 16]" in trace):
            return (
                "El espirómetro está ocupado y no se puede iniciar la captura.\n\n"
                "Puede estar asignado a una máquina virtual o en uso por otra aplicación.\n\n"
                "Si usás VirtualBox, desmarcá el espirómetro en Dispositivos → USB "
                "para devolverlo a este sistema. Si otra aplicación lo está usando, "
                "detené su captura o cerrala.\n\n"
                "Después volvé a iniciar la maniobra o la calibración."
            )
        if "Dispositivo no encontrado" not in trace:
            return trace
        return (
            "No se pudo iniciar porque la app no detecta el espirometro.\n\n"
            "Como corregirlo:\n"
            "1. Conecte el espirometro al puerto USB.\n"
            "2. Verifique que el cable este bien conectado y que el equipo este encendido.\n"
            "3. Si ya estaba conectado, desconectelo y vuelva a conectarlo.\n"
            "4. Cierre cualquier otro programa que pueda estar usando el dispositivo.\n"
            "5. Vuelva a intentar iniciar la medicion.\n\n"
            "Si el problema continua, pruebe otro puerto USB o reinicie la aplicacion."
        )

    # Función: Libera referencias de hilo/worker, restablece controles y continúa cambios de equipo
    #     o preparación pendientes.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; también puede iniciar la calibración que estaba esperando el cierre.
    def measurement_thread_finished(self):
        thread = self.thread
        self.device_ready = False
        self.capture_closed()
        self.worker = None
        self.thread = None
        for page in (self.svc_page,self.mvv_page):page.sync()
        self.update_device_indicator()
        descriptor = self.selected_driver()
        self.zero_button.setEnabled(bool(descriptor and descriptor.can_zero))
        self.maneuver_button.setEnabled(False)
        self.maneuver_button.setText('Iniciar maniobra')
        if thread is not None:
            thread.deleteLater()
        if self._usb_pending_driver and not self._usb_closing:
            self.usb_devices_detected(self._usb_snapshot,force=True)
        elif self._device_requested:
            self.ensure_study_device()
        elif self._pending_calibration_start:
            self._pending_calibration_start = False
            if self.stack.currentWidget() == self.calibration_page:
                self.start_calibration_session()

    # Función: Guarda en ajustes el estado binario del divisor tabla/gráficos codificado en
    #     hexadecimal.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; permite restaurar la distribución en el próximo inicio.
    def _save_measurement_splitter(self):
        db.set_setting('fvc_splitter_state',
                       bytes(self.measurement_splitter.saveState()).hex())

    # Función: Guarda el divisor pendiente, detiene detección USB y solicita el cierre ordenado de
    #     workers e hilos antes de cerrar la ventana.
    # Parámetros:
    #   event: Evento Qt recibido; su clase concreta depende del método sobrescrito.
    # Devuelve: None; espera la finalización de los hilos activos.
    def closeEvent(self, event):
        self.updates.stop()
        if self._splitter_save_timer.isActive():
            self._splitter_save_timer.stop()
            self._save_measurement_splitter()
        self._usb_closing=True
        self.usb_detection_timer.stop()
        if self._usb_scanner is not None:
            self._usb_scanner.wait()
        self._device_requested = False
        if self.worker is not None:
            self.worker.shutdown()
        if self.calibration_worker is not None:
            self.calibration_worker.shutdown()
        for thread in (self.thread, self.calibration_thread):
            if thread is not None and thread.isRunning():
                thread.quit()
                thread.wait()
        super().closeEvent(event)

    # Función: Formatea una magnitud numérica con precisión fija para tablas y etiquetas.
    # Parámetros:
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    #   digits: Cantidad de decimales; por defecto 2.
    # Devuelve: Texto numérico o guion si value es None.
    @staticmethod
    def _fmt_metric(value, digits=2):
        return "-" if value is None else f"{value:.{digits}f}"

    # Función: Convierte una fecha ISO a la presentación de fecha de nacimiento.
    # Parámetros:
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    # Devuelve: DD/MM/YYYY, guion sin dato o texto original si no se puede interpretar.
    @staticmethod
    def _fmt_birth_date(value):
        if not value:
            return "-"
        try:
            return datetime.fromisoformat(value).strftime("%d/%m/%Y")
        except ValueError:
            return value

    # Función: Convierte la fecha y hora ISO del estudio al formato de presentación común.
    # Parámetros:
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    # Devuelve: DD/MM/YYYY HH:MM, guion sin dato o texto original si es inválido.
    @staticmethod
    def _fmt_study_datetime(value):
        if not value:
            return "-"
        try:
            return datetime.fromisoformat(value).strftime("%d/%m/%Y %H:%M")
        except ValueError:
            return value

    def _patient_header_details(self, patient, session=None):
        """El IMC histórico usa solo las medidas de la fecha del estudio."""
        details = (f"DNI: {patient['dni'] or '-'}    Edad: {self._fmt_age(patient['birth_date'])}"
                   f"    Sexo: {self._fmt_sex(patient['sex'])}")
        if session is not None:
            details += f"    IMC: {format_bmi(session['weight_kg'], session['height_cm'])}"
        return details

    # Función: Calcula años cumplidos respecto de la fecha actual para el encabezado del paciente.
    # Parámetros:
    #   birth_date: Fecha de nacimiento ISO YYYY-MM-DD; cadena vacía si no está disponible.
    # Devuelve: Texto N años o guion sin fecha ISO válida; no calcula edad a la fecha del estudio.
    @staticmethod
    def _fmt_age(birth_date):
        if not birth_date:
            return "-"
        try:
            born = datetime.fromisoformat(birth_date).date()
        except ValueError:
            return "-"
        today = datetime.now().date()
        years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
        return f"{years} años"

    # Función: Traduce los códigos de sexo almacenados a etiquetas de presentación.
    # Parámetros:
    #   value: Valor que se presenta o convierte; None representa un dato ausente.
    # Devuelve: Femenino para F, Masculino para M o guion para otro valor/ausencia.
    @staticmethod
    def _fmt_sex(value):
        return {"F": "Femenino", "M": "Masculino"}.get(value, "-")

    # Función: Extrae un campo de referencia y aplica formato de porcentaje o magnitud.
    # Parámetros:
    #   references: Dict de referencias por parámetro, con predicho, LIN, porcentaje y z-score
    #     disponibles.
    #   key: Clave interna del parámetro o ajuste que se consulta.
    #   field: Clave del campo de referencia, por ejemplo predicted, percent o zscore.
    # Devuelve: Porcentaje entero para percent, dos decimales para otros campos o guion sin dato.
    @staticmethod
    def _fmt_reference(references, key, field):
        if not references or not references.get(key):
            return "-"
        value = references[key].get(field)
        if value is None:
            return "-"
        return format_percent(value) if field == "percent" else f"{value:.2f}"
