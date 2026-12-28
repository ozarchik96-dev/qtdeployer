import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import toolchain


class ToolchainTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='build tools ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for ctx in (patch.dict(os.environ), patch.object(toolchain, 'home', return_value=self.root)):
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_deleted_venv_is_not_added_to_fresh_path(self):
        scripts = self.root / 'Scripts'
        scripts.mkdir()
        os.environ['PATH'] = str(self.root)
        toolchain.save_cache({'paths': [str(self.root / 'removed'), str(scripts)]})
        toolchain.activate(toolchain.load_cache()['paths'])
        self.assertEqual(os.environ['PATH'].split(os.pathsep), [str(scripts), str(self.root)])

    def test_invalid_cached_path_cannot_add_working_directory(self):
        (self.root / 'config.json').write_text('{"paths": ["."]}')
        with self.assertRaisesRegex(ValueError, 'config.json'):
            toolchain.load_cache()

    def test_interrupted_write_preserves_previous_configuration(self):
        saved = {'paths': [str(self.root)]}
        toolchain.save_cache(saved)
        with patch.object(Path, 'replace', side_effect=PermissionError), self.assertRaises(PermissionError):
            toolchain.save_cache({'paths': []})
        self.assertEqual(toolchain.load_cache(), saved)

    def test_interrupted_venv_bootstrap_is_retried_before_install(self):
        python = self.root / 'venv' / ('Scripts/python.exe' if toolchain.WINDOWS else 'bin/python')
        python.parent.mkdir(parents=True)
        python.touch()
        def missing_venv(command, **kwargs):
            if command[1:3] == ['-m', 'venv']:
                raise toolchain.subprocess.CalledProcessError(1, command)
            self.fail('pip cannot run until ensurepip succeeds')
        with patch.object(toolchain.subprocess, 'run', side_effect=missing_venv), \
                self.assertRaisesRegex(RuntimeError, 'Cannot create'):
            toolchain._pip(['conan>=2,<3'])

    def test_wrong_conan_and_old_cmake_are_not_reused(self):
        for tool, bad, good in [('conan', 'Conan version 1.59.0', 'Conan version 2.14.0'),
                                ('cmake', 'cmake version 3.9.4', 'cmake version 3.24.0')]:
            with self.subTest(tool=tool):
                self.assertFalse(toolchain.compatible(tool, bad))
                self.assertTrue(toolchain.compatible(tool, good))
