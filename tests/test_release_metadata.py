import hashlib
import importlib.util
import json
import os
import runpy
import sys
from types import ModuleType,SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('release_metadata', ROOT/'packaging/release_metadata.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ReleaseMetadataTests(unittest.TestCase):
    def test_windows_and_linux_specs_embed_the_requested_build_version(self):
        hooks=ModuleType('PyInstaller.utils.hooks')
        hooks.collect_data_files=lambda *args:[]
        hooks.collect_dynamic_libs=lambda *args:[]
        hooks.copy_metadata=lambda *args:[]
        modules={'PyInstaller':ModuleType('PyInstaller'),'PyInstaller.utils':ModuleType('PyInstaller.utils'),
                 'PyInstaller.utils.hooks':hooks}
        for spec_name in ('espirometro.spec','neumoflow-linux.spec'):
            with self.subTest(spec=spec_name),TemporaryDirectory() as folder:
                root=Path(folder);(root/'app/data/devices').mkdir(parents=True);(root/'packaging').mkdir()
                (root/'packaging/release_metadata.py').write_text((ROOT/'packaging/release_metadata.py').read_text())
                captured=[]
                def analysis(*args,**kwargs):
                    captured.extend(kwargs['datas'])
                    return SimpleNamespace(pure=[],scripts=[],binaries=[],datas=kwargs['datas'],zipfiles=[])
                with patch.dict(sys.modules,modules),patch.object(sys,'path',list(sys.path)), \
                     patch.dict(os.environ,{'NEUMOFLOW_BUILD_VERSION':'1.0.12'}):
                    runpy.run_path(str(ROOT/'packaging'/spec_name),init_globals={
                        'SPECPATH':str(root/'packaging'),'Analysis':analysis,
                        'PYZ':lambda *args,**kwargs:None,'EXE':lambda *args,**kwargs:None,
                        'COLLECT':lambda *args,**kwargs:None})
                version_file=root/'build/_build_version.json'
                self.assertEqual(json.loads(version_file.read_text()),{'version':'1.0.12'})
                self.assertIn((version_file.resolve(),'app'),[(Path(p).resolve(),d) for p,d in captured])

    def test_runtime_version_resource_matches_explicit_installer_version(self):
        with TemporaryDirectory() as folder:
            path=release.write_runtime_version(Path(folder)/'build/_build_version.json','1.0.12')
            self.assertEqual(json.loads(path.read_text()),{'version':'1.0.12'})
            with self.assertRaises(ValueError):release.write_runtime_version(path,'1.0.12-beta')
            self.assertEqual(json.loads(path.read_text()),{'version':'1.0.12'})

    def test_tag_requires_portable_numeric_version(self):
        self.assertEqual(release.release_version('v1.0.3'), '1.0.3')
        self.assertEqual(release.release_version('v65535.0.1'), '65535.0.1')
        for tag in ('1.0.3', 'v01.0.3', 'v1.2', 'v1.0.3-beta', 'v1.2.3\n',
                    'v65536.0.0', 'v1.2.3;echo bad', 'v'+'9'*10000+'.0.0'):
            with self.subTest(tag=tag[:80]), self.assertRaises(ValueError):
                release.release_version(tag)

    def test_publish_requires_both_installers_and_matching_checksums(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            names = ['NeumoFlowSetup-1.0.3.exe', 'neumoflow_1.0.3_mint21_amd64.deb']
            for name in names:
                data = name.encode()
                (directory/name).write_bytes(data)
                (directory/(name+'.sha256')).write_text(hashlib.sha256(data).hexdigest()+'  '+name+'\n')
            self.assertEqual(len(release.verify_assets(directory, 'v1.0.3')), 4)
            (directory/names[0]).write_bytes(b'tampered')
            with self.assertRaises(ValueError):
                release.verify_assets(directory, 'v1.0.3')
            (directory/names[0]).write_bytes(names[0].encode())
            extra = directory/'patient.db'
            extra.write_bytes(b'never publish')
            with self.assertRaises(ValueError):
                release.verify_assets(directory, 'v1.0.3')
            extra.unlink()
            (directory/names[1]).unlink()
            with self.assertRaises(ValueError):
                release.verify_assets(directory, 'v1.0.3')
