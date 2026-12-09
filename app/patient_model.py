"""Virtual patient table: cache display/search values and draw visible cells only."""
from datetime import datetime
from PySide6.QtCore import QAbstractTableModel,QModelIndex,Qt


class PatientModel(QAbstractTableModel):
    headers=('ID','Nombre','Apellido','DNI','Ultima espirometria')

    def __init__(self,parent=None):
        super().__init__(parent);self.rows=[];self.visible=[];self.needle=''
        self.sort_column=4;self.sort_order=Qt.DescendingOrder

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

    def _filter(self):
        needle=self.needle
        self.visible=[i for i,row in enumerate(self.rows) if not needle or needle in row[2] or
                      ('/' in needle and needle in row[3])]
        self.visible.sort(key=lambda i:self.rows[i][1][self.sort_column],reverse=self.sort_order==Qt.DescendingOrder)

    def set_query(self,text):
        needle=text.strip().casefold()
        if needle!=self.needle:
            self.beginResetModel();self.needle=needle;self._filter();self.endResetModel()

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

    def rowCount(self,parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def columnCount(self,parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def data(self,index,role=Qt.DisplayRole):
        if not index.isValid():return None
        if role==Qt.DisplayRole:return self.rows[self.visible[index.row()]][0][index.column()]
        if role==Qt.UserRole:return self.rows[self.visible[index.row()]][1][index.column()]
        return None

    def headerData(self,section,orientation,role=Qt.DisplayRole):
        if role!=Qt.DisplayRole:return None
        return self.headers[section] if orientation==Qt.Horizontal else str(section+1)
