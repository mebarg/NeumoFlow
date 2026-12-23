import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication
from app import db, updates
from app.main_window import MainWindow


def metadata(version='1.10.0'):
    names = [f'NeumoFlowSetup-{version}.exe', f'neumoflow_{version}_mint21_amd64.deb']
    return dict(tag_name='v'+version, body='<img src="https://example.org">', draft=False, prerelease=False,
                assets=[dict(name=name, size=4, digest='sha256:'+hashlib.sha256(b'test').hexdigest())
                        for name in names])


class Releases(unittest.TestCase):
    def test_stable_only_numeric_version_and_platform(self):
        self.assertTrue(updates.newer('1.10.0', '1.9.99'))
        self.assertFalse(updates.newer('1.9.0', '1.10.0'))
        self.assertFalse(updates.newer('1.10.0', '1.10.0'))
        for platform, suffix in [('linux','.deb'),('win32','.exe')]:
            self.assertTrue(updates.parse_release(metadata(), platform).filename.endswith(suffix))
        for fields in [dict(tag_name='v1.2.3/evil'),dict(draft=True),dict(prerelease=True),
                       dict(assets=[]),dict(assets=metadata()['assets']*2)]:
            with self.assertRaises(ValueError):
                updates.parse_release({**metadata(),**fields})

    def test_public_query_and_download(self):
        with patch('app.updates._open', return_value=BytesIO(json.dumps(metadata()).encode())) as get:
            release = updates.parse_release(updates.latest())
            get.assert_called_once_with(updates.API)
        with TemporaryDirectory() as folder:
            for raw in [b'bad', b'xxxx', b'too big']:
                with patch('app.updates._open', return_value=BytesIO(raw)), self.assertRaises(ValueError):
                    updates.download(release, folder, lambda n: None, Event())
                self.assertEqual(list(Path(folder).iterdir()), [])
            with patch('app.updates._open', return_value=BytesIO(b'test')):
                path = updates.download(release, folder, lambda n: None, Event())
                self.assertTrue(updates.verified(path, release))
                path.write_bytes(b'fake')
                self.assertFalse(updates.verified(path, release))

    def test_redirects(self):
        for url in ['http://github.com/file','https://example.org/file','https://github.com@evil.net/file']:
            with self.assertRaises(ValueError):
                updates.GithubRedirect().redirect_request(None,None,302,'',{},url)


class UpdateUi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for item in [patch.object(db, 'DB_PATH', self.folder/'test.sqlite3'),
                     patch('app.update_panel.__version__', '1.9.0')]:
            item.start()
            self.addCleanup(item.stop)
        self.w = MainWindow()
        self.addCleanup(self.w.close)
        self.w.usb_detection_timer.stop()
        self.panel = self.w.updates
        self.w.show()
        self.qt.processEvents()

    def finish(self):
        deadline = time.monotonic() + 4
        while self.panel.task and time.monotonic() < deadline:
            self.qt.processEvents()
            time.sleep(.01)
        self.assertIsNone(self.panel.task)

    # Verifica que los controles de actualización se mantengan agrupados en ambos tamaños.
    def test_compact_controls_on_desktop_and_small_screen(self):
        p = self.panel
        p.display(updates.parse_release(metadata('1.9.0')))
        p.show_panel()
        for width, height in ((1366, 690), (1920, 1000)):
            self.w.resize(width, height)
            self.qt.processEvents()
            self.assertLess(p.check_button.mapTo(p, p.check_button.rect().center()).y(), 110)
            self.assertLess(p.auto.mapTo(p, p.auto.rect().center()).y(), 240)
            self.assertLess(p.status.geometry().bottom(), p.auto.y())
            self.assertEqual(p.page.horizontalScrollBar().maximum(), 0)

    def test_daily_skip_defer_and_manual(self):
        p = self.panel
        p.start()
        with patch.object(updates, 'latest', return_value=metadata()) as query:
            p.auto.setChecked(False)
            p.automatic()
            query.assert_not_called()
            p.auto.setChecked(True)
            p.automatic()
            self.finish()
            p.automatic()
            query.assert_called_once()
            self.assertTrue(p.badge.isVisible())
            p.remind()
            self.assertTrue(p.banner.isHidden())
            db.set_setting('updates_until','0')
            p.automatic()
            self.assertTrue(p.banner.isVisible())
            p.skip()
            self.assertTrue(p.badge.isHidden())
            p.check_button.click()
            self.finish()
            self.assertFalse(p.details.isHidden())
            self.assertTrue(p.banner.isHidden())
            p.display(updates.parse_release(metadata('1.11.0')))
            p.badge.click()
            self.assertTrue(p.isVisible())
            self.assertEqual(p.notes.toPlainText(), metadata()['body'])

    def test_no_interruptions(self):
        p = self.panel
        with patch.object(updates, 'latest', return_value=metadata()) as query:
            self.w.capture_active = True
            p.automatic()
            query.assert_not_called()
            self.w.capture_active = False
            p.automatic()
            self.w.calibration_worker = object()
            try:
                self.finish()
                self.assertTrue(p.banner.isHidden())
                self.assertTrue(p.badge.isHidden())
            finally:
                self.w.calibration_worker = None
            p.automatic()
            self.assertTrue(p.banner.isVisible())
            self.w.stack.setCurrentWidget(self.w.measurement_page)
            self.assertTrue(p.badge.isHidden())

    def test_offline_and_verified_install_requires_click(self):
        p = self.panel
        with patch.object(updates, 'latest', side_effect=OSError):
            p.check()
            self.finish()
            self.assertIn('No se pudo',p.status.text())
        p.display(updates.parse_release(metadata()))
        p.show_panel()
        with patch('app.update_panel.QStandardPaths.writableLocation', return_value=str(self.folder)), \
                patch('app.updates._open', return_value=BytesIO(b'test')), \
                patch('app.update_panel.QDesktopServices.openUrl', return_value=True) as launch:
            p.action.click()
            self.finish()
            launch.assert_not_called()
            p.action.click()
            self.finish()
            launch.assert_called_once()
            p.path.write_bytes(b'fake')
            p.action.click()
            self.finish()
            launch.assert_called_once()
            self.assertIsNone(p.path)
