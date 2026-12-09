"""Patient sorting, row identity and registered count on a disposable database."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QThread, Qt,QPersistentModelIndex
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from app import db
from app.main_window import MainWindow


class PatientListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        database = patch.object(db, 'DB_PATH', Path(folder.name) / 'patients.sqlite3')
        database.start()
        self.addCleanup(database.stop)
        threads = patch.object(QThread, 'start')
        threads.start()
        self.addCleanup(threads.stop)
        self.window = MainWindow()
        self.addCleanup(self.window.close)
        self.expected = {}
        for last, first, dni, dates in [
            ('Alvarez', 'Zoe', '30', ['2025-12-31T15:00:00', '2026-01-02T09:00:00']),
            ('Perez', 'Ana', '20', ['2026-01-01T16:00:00']),
            ('Garcia', 'Mario', '10', []),
        ]:
            pid = db.create_patient(last, first, dni)
            self.expected[str(pid)] = [first, last, dni]
            for date in dates:
                sid = db.create_session(pid)
                with db.connect() as connection:
                    connection.execute('UPDATE sessions SET created_at=? WHERE id=?', (date, sid))
        self.window.refresh_patients()

    def names(self):
        table = self.window.patient_table
        return [table.model().index(row,1).data() for row in range(table.model().rowCount())]

    def assert_row_identity(self):
        table = self.window.patient_table
        for row in range(table.model().rowCount()):
            self.assertEqual([table.model().index(row,col).data() for col in (1, 2, 3)],
                             self.expected[table.model().index(row,0).data()])

    def test_default_order_is_latest_visit_with_unseen_patients_last(self):
        self.assertEqual(self.names(), ['Zoe', 'Ana', 'Mario'])
        self.assert_row_identity()

    def test_each_visible_header_sorts_and_filtering_preserves_rows_and_order(self):
        table = self.window.patient_table
        self.window.show()
        self.qt.processEvents()
        header = table.horizontalHeader()
        for column in (1, 2, 3, 4):
            point = QPoint(header.sectionViewportPosition(column) + header.sectionSize(column)//2,
                           header.height()//2)
            for _ in range(2):
                QTest.mouseClick(header.viewport(), Qt.LeftButton, pos=point)
                self.assertEqual(header.sortIndicatorSection(), column)
                keys = [table.model().index(row,column).data(Qt.UserRole) for row in range(table.model().rowCount())]
                self.assertEqual(keys, sorted(keys, reverse=header.sortIndicatorOrder()==Qt.DescendingOrder))
                self.assert_row_identity()
        table.sortByColumn(1, Qt.AscendingOrder)
        self.window.patient_search_input.setText('20')
        self.assertEqual(self.names(), ['Ana'])
        self.window.patient_search_input.clear()
        self.window.refresh_patients()
        self.assertEqual(self.names(), ['Ana', 'Mario', 'Zoe'])
        self.assert_row_identity()

    def test_count_shows_matches_and_total_only_while_searching(self):
        self.assertEqual(self.window.patient_count_label.text(), 'Total de pacientes: 3')
        self.window.patient_search_input.setText('20')
        self.assertEqual(self.window.patient_count_label.text(), 'Pacientes: 1 / 3')
        self.window.patient_search_input.setText('missing')
        self.assertEqual(self.window.patient_table.model().rowCount(), 0)
        self.assertEqual(self.window.patient_count_label.text(), 'Pacientes: 0 / 3')
        db.create_patient('Nuevo', 'Paciente', '40')
        self.window.refresh_patients()
        self.assertEqual(self.window.patient_count_label.text(), 'Pacientes: 0 / 4')
        self.window.patient_search_input.clear()
        self.assertEqual(self.window.patient_count_label.text(), 'Total de pacientes: 4')
        self.window.patient_search_input.setText('   ')
        self.assertEqual(self.window.patient_count_label.text(), 'Total de pacientes: 4')
        self.window.patient_search_input.setText('02/01/2026')
        self.assertEqual(self.names(), ['Zoe'])
        self.assertEqual(self.window.patient_count_label.text(), 'Pacientes: 1 / 4')
        self.window.patient_search_input.setText('09:00')
        self.assertEqual(self.names(), [])
        self.window.patient_search_input.setText('31/12/2025')
        self.assertEqual(self.names(), [])  # Search the displayed latest visit.

    def test_selected_patient_survives_sorting_and_filtering_cannot_open_a_different_row(self):
        w=self.window;table=w.patient_table;model=table.model()
        table.selectRow(0)
        selected=QPersistentModelIndex(table.currentIndex())
        expected=model.index(0,0).data(Qt.UserRole)
        for column in (1,2,3,4):
            for order in (Qt.AscendingOrder,Qt.DescendingOrder):
                table.sortByColumn(column,order)
                self.assertTrue(selected.isValid())
                index=table.currentIndex()
                self.assertEqual(index.sibling(index.row(),0).data(Qt.UserRole),expected)
                with patch.object(w,'show_patient_detail') as opened:
                    w.open_selected_patient();opened.assert_called_once()
                    self.assertEqual(w.current_patient_id,expected)
        w.patient_search_input.setText('not-a-patient')
        self.assertFalse(table.currentIndex().isValid())
        with patch.object(w,'show_patient_detail') as opened:
            w.open_selected_patient();opened.assert_not_called()

    def test_7500_patients_can_be_filtered_sorted_and_cleared_without_reloading_database(self):
        w=self.window;model=w.patient_table.model()
        patients=[dict(id=1000+i,first_name=f'Nombre {i:05}',last_name=f'Apellido {i:05}',
                       dni=f'PRUEBA-{i:05}',last_spirometry_at='2025-12-09T12:00:00' if i%2 else None)
                  for i in range(7500)]
        before=[dict(p) for p in db.list_patients()]
        with patch.object(db,'list_patients',return_value=patients) as query:
            w.refresh_patients();query.assert_called_once()
            self.assertEqual(model.rowCount(),7500)
            self.assertEqual(w.patient_count_label.text(),'Total de pacientes: 7500')
            w.patient_search_input.setText('PRUEBA-07499')
            self.assertEqual(model.rowCount(),1)
            self.assertEqual(model.index(0,0).data(Qt.UserRole),8499)
            self.assertEqual(w.patient_count_label.text(),'Pacientes: 1 / 7500')
            w.patient_search_input.setText('09/12/2025')
            self.assertEqual(model.rowCount(),3750)
            w.patient_table.sortByColumn(2,Qt.DescendingOrder)
            w.patient_search_input.clear()
            self.assertEqual(model.rowCount(),7500)
            self.assertEqual(model.index(0,2).data(),'Apellido 07499')
            query.assert_called_once()
        self.assertEqual([dict(p) for p in db.list_patients()],before)


if __name__ == '__main__':
    unittest.main()
