"""Version belongs to this checkout/build, not the newest release online."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from app.version import get_version,FALLBACK_VERSION,valid_version


class AppVersionTests(unittest.TestCase):
    def test_source_uses_its_git_tag_including_worktree_git_files(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'.git').write_text('gitdir: /synthetic/worktree')
            with patch('app.version.subprocess.check_output',return_value='v1.0.10\n') as command:
                self.assertEqual(get_version(root,frozen=False),'1.0.10')
                self.assertEqual(command.call_args.kwargs['cwd'],root)
                self.assertEqual(command.call_args.args[0][:3],['git','describe','--tags'])

    def test_frozen_build_uses_embedded_version_and_never_queries_git(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'_build_version.json';path.write_text(json.dumps({'version':'1.0.11'}))
            with patch('app.version.subprocess.check_output',side_effect=AssertionError('Git must not be called')):
                self.assertEqual(get_version(folder,frozen=True,metadata_file=path),'1.0.11')

    def test_source_without_git_and_broken_metadata_fall_back_without_preventing_startup(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);path=root/'_build_version.json'
            self.assertEqual(get_version(root,frozen=False),FALLBACK_VERSION)
            for data in ('not json','[]','{}','{"version":"v1.0.11"}','{"version":"1.0.11-beta"}'):
                path.write_text(data)
                self.assertEqual(get_version(root,frozen=True,metadata_file=path),FALLBACK_VERSION)
            (root/'.git').mkdir()
            for error in (FileNotFoundError(),subprocess.TimeoutExpired('git',1),subprocess.CalledProcessError(1,'git')):
                with patch('app.version.subprocess.check_output',side_effect=error):
                    self.assertEqual(get_version(root,frozen=False),FALLBACK_VERSION)

    def test_invalid_git_tags_are_not_displayed_as_release_versions(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'.git').mkdir()
            for tag in ('v01.0.10','v1.0.11-beta','v65536.0.1','not-a-version'):
                with patch('app.version.subprocess.check_output',return_value=tag):
                    self.assertEqual(get_version(root,frozen=False),FALLBACK_VERSION)
        for value in ('1.0.10','0.0.0','65535.0.1'):self.assertTrue(valid_version(value))
        for value in (None,'1.0.2\n','01.0.2','65536.0.1'):self.assertFalse(valid_version(value))
