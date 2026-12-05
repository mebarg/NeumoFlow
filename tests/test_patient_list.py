"""Patient sorting, row identity and registered count on a disposable database."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PySide6.QtCore import QPoint, QThread, Qt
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
        return [table.item(row, 1).text() for row in range(table.rowCount())]

    def assert_row_identity(self):
        table = self.window.patient_table
        for row in range(table.rowCount()):
            self.assertEqual([table.item(row, col).text() for col in (1, 2, 3)],
                             self.expected[table.item(row, 0).text()])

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
                keys = [table.item(row, column).data(Qt.UserRole) for row in range(table.rowCount())]
                self.assertEqual(keys, sorted(keys, reverse=header.sortIndicatorOrder()==Qt.DescendingOrder))
                self.assert_row_identity()
        table.sortItems(1, Qt.AscendingOrder)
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
        self.assertEqual(self.window.patient_table.rowCount(), 0)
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


if __name__ == '__main__':
    unittest.main()
