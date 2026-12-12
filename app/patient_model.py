"""Virtual patient table: cache display/search values and draw visible cells only."""
from datetime import datetime
from PySide6.QtCore import QAbstractTableModel,QModelIndex,Qt


class PatientModel(QAbstractTableModel):
    headers=('ID','Nombre','Apellido','DNI','Ultima espirometria')

    # Función: Inicializa el modelo de fichas con búsqueda vacía y orden por último estudio
    #     descendente.
    # Parámetros:
    #   parent: QModelIndex de padre en rowCount/columnCount; en el constructor es el QObject
    #     propietario.
    # Devuelve: None; no consulta SQLite hasta que el propietario le entrega filas.
    def __init__(self,parent=None):
        super().__init__(parent);self.rows=[];self.visible=[];self.needle=''
        self.sort_column=4;self.sort_order=Qt.DescendingOrder

    # Función: Prepara una vez textos, claves de orden y búsqueda, evitando crear widgets por cada
    #     paciente.
    # Parámetros:
    #   patients: Iterable de filas con ID, nombres, DNI y last_spirometry_at.
    #   text: Consulta textual de búsqueda; se normaliza con strip/casefold.
    # Devuelve: None; reinicia el modelo y aplica filtro/orden.
    def load_patients(self,patients,text=''):
        rows=[]
        for patient in patients:
            last=patient['last_spirometry_at']
            try:
                stamp=datetime.fromisoformat(last) if last else None
                date_key=stamp.timestamp() if stamp else float('-inf')
                display_date=stamp.strftime('%d/%m/%Y %H:%M') if stamp else '-'
            except (ValueError,TypeError,OverflowError,OSError):
                date_key=float('-inf');display_date=str(last or '-')
            values=(str(patient['id']),patient['first_name'] or '',patient['last_name'] or '',
                    patient['dni'] or '',display_date)
            keys=(patient['id'],values[1].casefold(),values[2].casefold(),values[3].casefold(),date_key)
            rows.append((values,keys,'\0'.join(keys[1:4]),display_date.split(' ')[0]))
        self.beginResetModel()
        self.rows=rows;self.needle=text.strip().casefold();self._filter()
        self.endResetModel()

    # Función: Actualiza los índices visibles por coincidencia de nombre/DNI o fecha y aplica el
    #     orden activo.
    # Parámetros:
    #   Sin parámetros explícitos; utiliza el estado del objeto.
    # Devuelve: None; conserva las filas fuente sin alterarlas.
    def _filter(self):
        needle=self.needle
        self.visible=[i for i,row in enumerate(self.rows) if not needle or needle in row[2] or
                      ('/' in needle and needle in row[3])]
        self.visible.sort(key=lambda i:self.rows[i][1][self.sort_column],reverse=self.sort_order==Qt.DescendingOrder)

    # Función: Cambia el filtro solo si la búsqueda normalizada es diferente, notificando el
    #     reinicio del modelo Qt.
    # Parámetros:
    #   text: Consulta textual de búsqueda; se normaliza con strip/casefold.
    # Devuelve: None.
    def set_query(self,text):
        needle=text.strip().casefold()
        if needle!=self.needle:
            self.beginResetModel();self.needle=needle;self._filter();self.endResetModel()

    # Función: Reordena índices visibles por columna preservando los QModelIndex persistentes y
    #     notificando el cambio de layout.
    # Parámetros:
    #   column: Índice de columna de datos.
    #   order: Qt.AscendingOrder o Qt.DescendingOrder.
    # Devuelve: None; ignora columnas fuera de rango.
    def sort(self,column,order=Qt.AscendingOrder):
        if not 0<=column<len(self.headers):return
        self.layoutAboutToBeChanged.emit()
        indexes=self.persistentIndexList()
        identities=[(self.visible[index.row()],index.column()) for index in indexes]
        self.sort_column=column;self.sort_order=order
        self.visible.sort(key=lambda i:self.rows[i][1][column],reverse=order==Qt.DescendingOrder)
        positions={source:row for row,source in enumerate(self.visible)}
        self.changePersistentIndexList(indexes,[self.index(positions[source],col) for source,col in identities])
        self.layoutChanged.emit()

    # Función: Informa el número de fichas visibles en este modelo plano.
    # Parámetros:
    #   parent: QModelIndex de padre en rowCount/columnCount; en el constructor es el QObject
    #     propietario.
    # Devuelve: Entero; cero para un índice de padre válido.
    def rowCount(self,parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    # Función: Informa las columnas de la lista plana de pacientes.
    # Parámetros:
    #   parent: QModelIndex de padre en rowCount/columnCount; en el constructor es el QObject
    #     propietario.
    # Devuelve: Entero; cero para un índice de padre válido.
    def columnCount(self,parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    # Función: Devuelve texto o clave de orden precalculada de una celda visible, sin consultas SQL
    #     por celda.
    # Parámetros:
    #   index: QModelIndex de la celda consultada.
    #   role: Rol Qt solicitado: DisplayRole para texto o UserRole para ordenación/datos internos.
    # Devuelve: Dato del rol solicitado o None para rol/índice no manejado.
    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid():return None
        if role==Qt.DisplayRole:return self.rows[self.visible[index.row()]][0][index.column()]
        if role==Qt.UserRole:return self.rows[self.visible[index.row()]][1][index.column()]
        return None

    # Función: Proporciona rótulos de columna o numeración de filas para la vista Qt.
    # Parámetros:
    #   section: Índice de columna/fila solicitado.
    #   orientation: Qt.Horizontal para nombres de columnas; vertical para números de fila.
    #   role: Rol Qt solicitado: DisplayRole para texto o UserRole para ordenación/datos internos.
    # Devuelve: Texto del encabezado o None si el rol no es DisplayRole.
    def headerData(self,section,orientation,role=Qt.DisplayRole):
        if role!=Qt.DisplayRole:return None
        return self.headers[section] if orientation==Qt.Horizontal else str(section+1)
