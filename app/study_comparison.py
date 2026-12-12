"""Read-only comparison: stored summaries and display projections, no acquisition."""
import json
import math
from datetime import datetime
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,
    QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QGridLayout,QWidget,
    QScrollArea,QDialogButtonBox)
from app import db
from app.history import METRICS,patient_history,display_value
from app.fvc_display import display_curves
from app.fvc_quality import metric_eligible
from app.respiratory_display import volume_time_curve
from app.charts import CurveWidget
from app.ui_theme import apply_theme
from app.number_format import format_percent

COLORS=('#2563eb','#dc2626')


# Función: Recupera un estudio de la ficha/fase solicitadas y selecciona sus curvas
#     incluidas/impresas junto con el mismo resumen de tendencia.
# Parámetros:
#   patient_id: Identificador entero de la ficha de paciente en SQLite.
#   session_id: Identificador entero del estudio en SQLite.
#   phase: Fase del estudio: pre o post.
# Devuelve: Dict con fecha, valores, curvas FV/VT/SVC/MVV, referencia y criterios de selección;
#     ValueError para otra ficha/fase.
def comparison_study(patient_id,session_id,phase):
    session=db.get_session(session_id)
    if session is None or session['patient_id']!=patient_id:
        raise ValueError('El estudio no corresponde al paciente seleccionado')
    if phase not in ('pre','post'):raise ValueError('Fase de comparación inválida')
    row=next((r for r in patient_history(patient_id,session_ids=[session_id]) if r['phase']==phase),None)
    values=row['values'] if row else {key:None for key in METRICS}
    curves={key:[] for key in ('fv','vt','svc','mvv')}
    details=[]
    maneuvers=[dict(m) for m in db.list_maneuvers_for_session(session_id)
               if m['phase']==phase and m['review_status']=='accepted']
    if maneuvers:
        # Same saved print choice when available; otherwise highest FVC+FEV1.
        chosen=max(maneuvers,key=lambda m:(bool(m['print_selected']),
            sum(m[k] or 0. for k in ('fvc','fev1') if metric_eligible(m,k)),m['id']))
        curves['fv'],curves['vt']=display_curves(json.loads(chosen['processing_json'] or '{}'))
        details.append('FVC: curva elegida para imprimir' if chosen['print_selected'] else 'FVC: maniobra incluida con mayor FVC + FEV1')
    records=db.list_respiratory_measurements(session_id)
    for kind in ('svc','mvv'):
        candidates=[r for r in records if r['phase']==phase and r['kind']==kind and r['included'] and r['result'].get(kind) is not None]
        if candidates:
            best=max(candidates,key=lambda r:r['result'][kind])['result']
            curves[kind]=volume_time_curve(best.get('acq_curve') or [],(best.get('device') or {}).get('driver_id'))
            details.append(kind.upper()+': maniobra incluida con mayor valor')
    return dict(session_id=session_id,phase=phase,created_at=session['created_at'],values=values,
                curves=curves,details=details,reference=row['reference'] if row else 'Sin valores incluidos')


# Función: Calcula el cambio B−A y su variación porcentual; para FEV1/FVC expresa el cambio absoluto
#     en puntos porcentuales.
# Parámetros:
#   key: Clave de métrica; fev1_fvc se almacena como fracción.
#   a: Valor del estudio A en unidades clínicas.
#   b: Valor del estudio B en las mismas unidades.
# Devuelve: Tupla de textos (diferencia, % cambio); «–» cuando falta un dato o el porcentaje divide
#     por cero.
def difference(key,a,b):
    if a is None or b is None:return '–','–'
    delta=0. if math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12) else b-a
    change=f'{format_percent(delta*100,signed=True)} pp' if key=='fev1_fvc' else f'{delta:+.2f}'
    return change,(f'{format_percent(delta/a*100,signed=True)}%' if a else '–')


class StudyComparisonDialog(QDialog):
    # Función: Construye selectores de dos estudios y fase, tabla de diferencias y gráficos
    #     superpuestos sin modificar la ficha.
    # Parámetros:
    #   patient_id: Identificador entero de la ficha de paciente en SQLite.
    #   parent: QWidget o None; propietario Qt que controla la vida del objeto.
    #   selected: IDs de estudios inicialmente elegidos, o None para la selección predeterminada.
    # Devuelve: None; consulta el historial e inicializa la comparación.
    def __init__(self,patient_id,parent=None,selected=None):
        super().__init__(parent)
        self.patient_id=patient_id
        self.setWindowTitle('Comparar estudios');self.resize(1160,850);apply_theme(self)
        layout=QVBoxLayout(self)
        patient=db.get_patient(patient_id)
        title=QLabel(f"{patient['first_name']} {patient['last_name']} · DNI: {patient['dni'] or '–'}")
        layout.addWidget(title)
        controls=QHBoxLayout();self.selectors=[]
        sessions=sorted(db.list_sessions_for_patient(patient_id),key=lambda s:(s['created_at'],s['id']))
        for index,label in enumerate(('A · Anterior','B · Posterior')):
            controls.addWidget(QLabel(label));combo=QComboBox()
            for s in sessions:
                combo.addItem(datetime.fromisoformat(s['created_at']).strftime('%d/%m/%Y %H:%M')+f" · #{s['id']}",s['id'])
            self.selectors.append(combo);controls.addWidget(combo,1)
        controls.addWidget(QLabel('Fase'));self.phase=QComboBox();self.phase.addItem('PRE','pre');self.phase.addItem('POST','post')
        controls.addWidget(self.phase);layout.addLayout(controls)
        ids=selected if selected and len(selected)==2 else [s['id'] for s in sessions[-2:]]
        for combo,sid in zip(self.selectors,ids):combo.setCurrentIndex(combo.findData(sid))
        self.notice=QLabel();self.notice.setWordWrap(True);layout.addWidget(self.notice)
        self.table=QTableWidget(len(METRICS),5)
        self.table.setHorizontalHeaderLabels(['Parámetro','A','B','Diferencia B − A','Cambio respecto de A'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setFixedHeight(315);layout.addWidget(self.table)
        scroll=QScrollArea();scroll.setWidgetResizable(True)
        panel=QWidget();grid=QGridLayout(panel);self.charts={};self.legends={}
        for index,(key,title) in enumerate((('fv','Flujo / volumen'),('vt','Volumen / tiempo'),('svc','SVC · Volumen / tiempo'),('mvv','MVV · Volumen / tiempo'))):
            card=QWidget();card_layout=QVBoxLayout(card);card_layout.addWidget(QLabel(title))
            legend=QLabel();legend.setWordWrap(True);card_layout.addWidget(legend);self.legends[key]=legend
            chart=CurveWidget('flow_volume' if key=='fv' else 'volume_time');chart.setMinimumHeight(230)
            if key in ('fv','vt'):chart.auto_vertical=True
            card_layout.addWidget(chart);grid.addWidget(card,index//2,index%2);self.charts[key]=chart
        scroll.setWidget(panel);layout.addWidget(scroll,1)
        note=QLabel('Solo se comparan maniobras incluidas de la misma fase. La tabla usa los valores del sumario; '
                    'cada curva corresponde a una maniobra. Se conservan las referencias y las escalas originales de volumen y tiempo, sin recalcular resultados.')
        note.setWordWrap(True);layout.addWidget(note)
        buttons=QDialogButtonBox(QDialogButtonBox.Close);buttons.button(QDialogButtonBox.Close).setText('Cerrar')
        buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        for combo in [*self.selectors,self.phase]:combo.currentIndexChanged.connect(self.refresh)
        self.refresh()

    # Función: Actualiza valores, diferencias, referencias, curvas y leyendas para dos estudios
    #     distintos de la fase elegida.
    # Parámetros:
    #   _: Argumentos posicionales de señales Qt que se ignoran.
    # Devuelve: None; si la selección no es válida limpia los resultados y solicita elegir estudios
    #     diferentes.
    def refresh(self,*_):
        ids=[c.currentData() for c in self.selectors]
        valid=all(sid is not None for sid in ids) and ids[0]!=ids[1]
        self.snapshots=[comparison_study(self.patient_id,sid,self.phase.currentData()) for sid in ids] if valid else []
        self.notice.setText('Elegí dos estudios diferentes.' if not valid else
            ' · '.join(f"{label}: {s['reference']}" for label,s in zip(('A','B'),self.snapshots)))
        for row,(key,(label,unit)) in enumerate(METRICS.items()):
            a,b=[s['values'][key] for s in self.snapshots] if valid else (None,None)
            for column,text in enumerate((label+' ('+unit+')',display_value(key,a),display_value(key,b),*difference(key,a,b))):
                self.table.setItem(row,column,QTableWidgetItem(text))
        for key,chart in self.charts.items():
            entries=[(i,s['curves'][key]) for i,s in enumerate(self.snapshots) if s['curves'][key]]
            chart.set_curves([curve for _,curve in entries]);chart.set_curve_styles([COLORS[i] for i,_ in entries])
            labels=[]
            for i,s in enumerate(self.snapshots):
                stamp=datetime.fromisoformat(s['created_at']).strftime('%d/%m/%Y %H:%M')
                labels.append(f'<span style="color:{COLORS[i]}">{"A" if i==0 else "B"} · {stamp} · {s["phase"].upper()}</span>'+
                              ('' if s['curves'][key] else ' · sin curva incluida'))
            self.legends[key].setText(' &nbsp; '.join(labels))
