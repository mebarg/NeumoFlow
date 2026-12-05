"""Review one incoming identity against local records before committing import."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,
    QTableWidget,QTableWidgetItem,QHeaderView,QAbstractItemView,QPushButton,
    QInputDialog,QMessageBox)
from app import db
from app.import_identity import identity,normal,patient_label
from app.ui_theme import apply_theme,role


class ImportPatientDialog(QDialog):
    def __init__(self,patient,review,parent=None,count=1):
        super().__init__(parent)
        self.patient=patient;self.choice=None;self.omit=False;self.batch_conflict=review.get('batch_conflict',False)
        self.patients=[dict(p) for p in db.list_patients()]
        self.candidate_ids={p['id'] for p in review.get('candidates',[])}
        self.setWindowTitle('Revisar paciente antes de importar');self.resize(900,540);apply_theme(self)
        layout=QVBoxLayout(self)
        label=QLabel(f'Origen: {patient_label(patient)}\n{count} estudios seleccionados de este paciente.')
        label.setWordWrap(True);layout.addWidget(label)
        note=QLabel('Elegí una ficha existente si corresponde a la misma persona, o creá una ficha nueva. '
                    'Los datos personales de una ficha existente se conservan.')
        note.setWordWrap(True);layout.addWidget(note)
        if review.get('error'):
            error=QLabel(review['error']);error.setWordWrap(True);layout.addWidget(error)
        self.search=QLineEdit();self.search.setPlaceholderText('Buscar otra ficha por nombre o DNI…')
        self.search.textChanged.connect(self.refresh);layout.addWidget(self.search)
        self.table=QTableWidget(0,4);self.table.setHorizontalHeaderLabels(['Paciente','DNI / ID','Nacimiento','Coincidencia'])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.verticalHeader().hide();self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows);self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        layout.addWidget(self.table,1)
        self.use=role(QPushButton('Usar ficha seleccionada'),'primary');self.use.clicked.connect(self.use_selected)
        self.table.itemSelectionChanged.connect(lambda:self.use.setEnabled(self.table.currentRow()>=0))
        row=QHBoxLayout()
        for text,callback in (('Cancelar revisión',self.reject),('Omitir este paciente',self.skip),('Crear paciente nuevo',self.create_new)):
            button=QPushButton(text);button.clicked.connect(callback);row.addWidget(button)
        row.addStretch();row.addWidget(self.use);layout.addLayout(row)
        self.refresh()

    def refresh(self,*_):
        query=normal(self.search.text())
        self.shown=[p for p in self.patients if (all(part in normal(patient_label(p)) for part in query.split()) if query else p['id'] in self.candidate_ids)]
        self.shown.sort(key=lambda p:(p['id'] not in self.candidate_ids,normal(p['last_name']),normal(p['first_name'])))
        self.shown=self.shown[:200];self.table.setRowCount(len(self.shown));self.table.clearSelection();self.table.setCurrentCell(-1,-1)
        for row,p in enumerate(self.shown):
            birth=p['birth_date'] or '–'
            if p['birth_date']:
                from datetime import date
                birth=date.fromisoformat(birth).strftime('%d/%m/%Y')
            for col,text in enumerate((p['last_name']+', '+p['first_name'],p['dni'] or '–',birth,
                                       'Posible coincidencia' if p['id'] in self.candidate_ids else 'Otra ficha')):
                self.table.setItem(row,col,QTableWidgetItem(text))
        self.use.setEnabled(False)

    def use_selected(self):
        row=self.table.currentRow()
        if not 0<=row<len(self.shown):return
        target=self.shown[row]
        self.choice={'patient_id':target['id'],'target_identity':identity(target),'source_identity':identity(self.patient)}
        self.accept()

    def create_new(self):
        dni=self.patient['dni'] or ''
        if dni and (self.batch_conflict or any(p['dni']==dni for p in self.patients)):
            dni,ok=QInputDialog.getText(self,'DNI de la ficha nueva',
                'El DNI/ID de origen ya existe. Ingresá el DNI correcto o dejalo vacío para crear la ficha sin DNI:')
            if not ok:return
            dni=dni.strip()
            if dni and any(p['dni']==dni for p in self.patients):
                QMessageBox.information(self,'DNI existente','Ese DNI ya pertenece a una ficha. Elegí esa ficha o ingresá otro DNI.');return
        self.choice={'create_new':True,'dni':dni or None,'source_identity':identity(self.patient)}
        self.accept()

    def skip(self):
        self.omit=True;self.accept()
