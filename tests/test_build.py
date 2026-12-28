import contextlib
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from queue import Queue
from threading import Thread
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build


class SetupCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='VerySlot CLI ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cache = self.root / 'cache'
        self.enter = contextlib.ExitStack()
        self.addCleanup(self.enter.close)
        self.enter.enter_context(patch.object(build.toolchain, 'home', return_value=self.cache))
        self.enter.enter_context(patch.dict(os.environ, CONAN_HOME=str(self.root / 'conan')))

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(sys, 'argv', ['build.py', *args]), contextlib.redirect_stdout(output):
            build.main()
        return output.getvalue()

    def test_local_work_tree_is_opt_in_and_does_not_redirect_dist(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        wrapper.mkdir(parents=True)
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        with patch.object(build, 'HERE', wrapper), patch.object(build, 'ROOT', project), \
                patch.object(build, 'configure', return_value=(None, None, [], (self.root / 'qt',))), \
                patch.object(build, 'snapshot', side_effect=InterruptedError):
            for args, parent in [((), wrapper / 'build'),
                                 (('--work-dir', 'local'), self.cache / 'build'),
                                 (('--work-dir', str(project / 'local')), project / 'local')]:
                with self.subTest(args=args), self.assertRaises(InterruptedError):
                    self.cli(*args)
                self.assertEqual(len(list(parent.glob(f'{build.SYSTEM}-*/'))), 1)
        self.assertTrue((wrapper / 'dist' / build.SYSTEM).is_dir())
        self.assertFalse((self.root / 'dist').exists())

    def test_local_build_reuses_objects_across_plugin_changes_until_clean(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        for name in [*build.BASE, 'veryslot2_table', 'veryslot2_chart']:
            (project / name).mkdir(parents=True)
            (project / name / 'CMakeLists.txt').touch()
        work = self.cache / 'build'
        wrapper.mkdir()
        with patch.object(build, 'HERE', wrapper), patch.object(build, 'ROOT', project), \
                patch.object(build, 'configure', return_value=(self.root / 'qt', None, [], (self.root / 'qt',))) as kit, \
                patch.object(build, 'snapshot', side_effect=InterruptedError):
            def start(*args):
                with self.assertRaises(InterruptedError):
                    self.cli('--work-dir', 'local', *args)

            start()
            tree, = work.iterdir()
            obj = tree / 'obj/core.o'
            obj.parent.mkdir()
            obj.touch()
            start()
            start('--plugins', 'all')
            start('--plugins', 'table', '--clean', 'deploy')
            self.assertEqual(list(work.iterdir()), [tree])
            self.assertTrue(obj.exists())
            start('--build-type', 'Release')
            kit.return_value = (self.root / 'other-qt', None, [], (self.root / 'other-qt',))
            start()
            self.assertEqual(len(list(work.iterdir())), 3)
            start('--clean')
            self.assertFalse(obj.exists())
            self.assertEqual(len(list(work.iterdir())), 1)

    def legacy_tree(self, wrapper, work, system=build.SYSTEM, suffix='ab12cd34'):
        tree = work / f'{system}-Release-{suffix}'
        (tree / 'obj').mkdir(parents=True, exist_ok=True)
        (tree / 'obj/CMakeCache.txt').write_text(
            'CMAKE_PROJECT_NAME:STATIC=VerySlot2Portable\n'
            f'CMAKE_HOME_DIRECTORY:INTERNAL={wrapper.as_posix()}\n'
            f'VERYSLOT2_ROOT:UNINITIALIZED={tree.as_posix()}/src\n', encoding='utf-8')
        return tree

    def test_clean_targets_keep_tools_other_platforms_and_unmanaged_trees(self):
        wrapper = self.root / 'project/portable'
        work = self.cache / 'build'
        other = 'windows' if build.SYSTEM == 'linux' else 'linux'
        keep = [self.legacy_tree(wrapper, work, other),
                self.legacy_tree(wrapper, wrapper / 'build'),
                self.legacy_tree(self.root / 'other/portable', work, suffix='abcdefgh')]
        for folder in (self.cache / 'venv', self.cache / 'Qt',
                       work / f'{build.SYSTEM}-RelWithDebInfo-12345678',
                       wrapper / 'dist' / other / 'VerySlot2'):
            folder.mkdir(parents=True)
            keep.append(folder)
        wrong_marker = work / f'{build.SYSTEM}-Release-wrong'
        wrong_marker.mkdir()
        (wrong_marker / '.veryslot2-build').write_text('different checkout', encoding='utf-8')
        keep.append(wrong_marker)
        config = self.cache / 'config.json'
        config.write_text('leave untouched')
        output = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        with patch.object(build, 'HERE', wrapper):
            for target, remove_build, remove_deploy in [
                    ((), True, False), (('build',), True, False),
                    (('deploy',), False, True), (('all',), True, True)]:
                with self.subTest(target=target):
                    tree = self.legacy_tree(wrapper, work)
                    output.mkdir(parents=True, exist_ok=True)
                    (output / 'qt.conf').write_text(build.QT_CONFIG)
                    for _ in range(2):
                        self.cli('clean', *target, '--work-dir', 'local')
                    self.assertEqual(tree.exists(), not remove_build)
                    self.assertEqual(output.exists(), not remove_deploy)
                    self.assertEqual(config.read_text(), 'leave untouched')
                    for path in keep:
                        self.assertTrue(path.is_dir(), path)

    def test_clean_all_refuses_unmanaged_deploy_before_removing_builds(self):
        wrapper = self.root / 'portable'
        tree = self.legacy_tree(wrapper, wrapper / 'build')
        output = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        output.mkdir(parents=True)
        note = output / 'qt.conf'
        note.write_text('custom')
        with patch.object(build, 'HERE', wrapper), self.assertRaises(RuntimeError):
            self.cli('clean', 'all')
        self.assertEqual(note.read_text(), 'custom')
        self.assertTrue(tree.exists())

    def link_directory(self, link, target):
        if os.name == 'nt':
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)],
                           check=True, capture_output=True)
        else:
            link.symlink_to(target, target_is_directory=True)

    def test_clean_does_not_follow_links_to_managed_directories(self):
        wrapper = self.root / 'portable'
        outside = self.root / 'outside'
        output = outside / 'VerySlot2'
        output.mkdir(parents=True)
        (output / 'qt.conf').write_text(build.QT_CONFIG)
        tree = self.legacy_tree(wrapper, outside)
        (wrapper / 'build').mkdir(parents=True)
        self.link_directory(wrapper / 'build' / tree.name, tree)
        (wrapper / 'dist').mkdir()
        self.link_directory(wrapper / 'dist' / build.SYSTEM, outside)
        with patch.object(build, 'HERE', wrapper):
            self.cli('clean')
            with self.assertRaises(RuntimeError):
                self.cli('clean', 'deploy')
        self.assertTrue(tree.exists())
        self.assertTrue(output.exists())

    def test_clean_build_refuses_protected_or_linked_work_paths(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        work = wrapper / 'build'
        tree = self.legacy_tree(wrapper, work)
        source = project / 'veryslot2_chart'
        (source / 'nested').mkdir(parents=True)
        (project / '.git').mkdir()
        (self.cache / 'venv').mkdir(parents=True)
        link = self.root / 'linked'
        self.link_directory(link, wrapper)
        regular_file = self.root / 'not a directory'
        regular_file.touch()
        with patch.multiple(build, HERE=wrapper, ROOT=project):
            for path in (project, project.parent, Path.home(), Path(project.anchor), wrapper,
                         wrapper / 'dist', project / '.git', source, source / 'nested',
                         self.cache, self.cache / 'venv', regular_file, link / 'build',
                         link / '..' / 'portable' / 'build', self.root / 'missing' / '..' / 'linked' / 'build'):
                with self.subTest(path=path), self.assertRaises((ValueError, RuntimeError)):
                    self.cli('clean', 'build', '--work-dir', str(path))
            self.assertTrue(tree.is_dir())
            missing = self.root / 'absent'
            self.assertIn('Nothing to clean.', self.cli('clean', '--work-dir', str(missing)))
            self.assertFalse(missing.exists())

    def test_clean_refuses_dependency_overlap_and_keeps_other_targets_independent(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        work = wrapper / 'build'
        release = self.legacy_tree(wrapper, work)
        debug = work / f'{build.SYSTEM}-RelWithDebInfo-debug'
        debug.mkdir()
        (debug / '.veryslot2-build').write_text(wrapper.as_posix(), encoding='utf-8')
        kit = release / 'kit'
        conan = debug / 'conan'
        for path in (kit, conan):
            path.mkdir()
            (path / 'dependency').touch()
        output = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        output.mkdir(parents=True)
        (output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        build.toolchain.save_cache({'kits': [{'prefix': str(kit)}]})
        with patch.multiple(build, HERE=wrapper, ROOT=project):
            for conan_home in (self.root / 'conan', conan):
                with self.subTest(conan_home=conan_home), patch.dict(os.environ, CONAN_HOME=str(conan_home)), \
                        self.assertRaisesRegex(RuntimeError, 'protected'):
                    self.cli('clean', 'build')
                self.assertTrue((kit / 'dependency').exists())
                self.assertTrue((conan / 'dependency').exists())
                # Exercise the Conan guard independently of the kit guard.
                build.toolchain.save_cache({})
            previous = output.with_name('.VerySlot2.previous')
            previous.mkdir()
            with self.assertRaisesRegex(RuntimeError, 'Recover the previous build'):
                self.cli('clean', 'deploy')
            previous.rmdir()
            self.assertIn('Removed:', self.cli('clean', 'deploy', '--work-dir', str(project)))
            self.assertFalse(output.exists())
            self.assertTrue(release.exists())
            self.assertTrue(debug.exists())
            (self.cache / 'config.json').write_text('{invalid', encoding='utf-8')
            keep = work / 'notes.txt'
            keep.touch()
            self.assertIn('Removed:', self.cli('clean', 'build'))
            self.assertFalse(release.exists())
            self.assertFalse(debug.exists())
            self.assertTrue(keep.exists())
            self.assertIn('Nothing to clean.', self.cli('clean', 'deploy'))

    def test_clean_build_preserves_a_source_module_linked_into_a_managed_tree(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        tree = self.legacy_tree(wrapper, wrapper / 'build')
        source = tree / 'src' / 'chart'
        source.mkdir(parents=True)
        (source / 'CMakeLists.txt').touch()
        self.link_directory(project / 'veryslot2_chart', source)
        with patch.multiple(build, HERE=wrapper, ROOT=project), self.assertRaisesRegex(RuntimeError, 'protected'):
            self.cli('clean', 'build')
        self.assertTrue((source / 'CMakeLists.txt').is_file())

    def test_prebuild_cleanup_preserves_the_active_auto_detected_qt_kit(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        tree = self.legacy_tree(wrapper, wrapper / 'build')
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        kit = tree / 'active Qt'
        kit.mkdir()
        (kit / 'lib').mkdir()
        (kit / 'lib' / 'library').touch()
        with patch.multiple(build, HERE=wrapper, ROOT=project), \
                patch.object(build, 'configure', return_value=(kit / 'cmake', kit / 'lib', [], (kit / 'lib',))), \
                patch.object(build, 'snapshot', side_effect=InterruptedError), \
                self.assertRaisesRegex(RuntimeError, 'protected'):
            self.cli('--clean')
        self.assertTrue((kit / 'lib' / 'library').is_file())

    def test_standalone_cleanup_cannot_interrupt_a_build_at_publish(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        work = self.root / 'custom'
        tree = self.legacy_tree(wrapper, work)
        wrapper.mkdir(parents=True)
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        for name in ('build.py', 'toolchain.py', 'qt_kits.py'):
            shutil.copy(build.HERE / name, wrapper)
        output = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        output.mkdir(parents=True)
        (output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        cache = str(self.root / 'child cache')
        with patch.dict(os.environ, XDG_CACHE_HOME=cache, LOCALAPPDATA=cache):
            # Real main/build transaction; avoid SDK, compile and runtime probing.
            driver = """
import sys
import build
build.configure = lambda _: (build.ROOT / 'qt', build.ROOT / 'qt', [], (build.ROOT / 'qt',))
build.snapshot = lambda *args: args[1].mkdir(exist_ok=True) or []
build.subprocess.run = build.collect = build.verify = lambda *a, **k: None
def publish(*args):
    print('AT PUBLISH', flush=True)
    sys.stdin.buffer.read(1)
build.publish = publish
build.main()
"""
            with subprocess.Popen([sys.executable, '-u', '-c', driver], cwd=wrapper,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True) as child:
                handshake = Queue()

                def read_until_publish():
                    for line in child.stdout:
                        if line.strip() == 'AT PUBLISH':
                            handshake.put(line.strip())
                            return
                    handshake.put('Builder exited before publish')
                reader = Thread(target=read_until_publish)
                reader.start()

                def clean(target, path):
                    return subprocess.run([sys.executable, wrapper / 'build.py', 'clean', target,
                                           '--work-dir', str(path)], cwd=project, text=True,
                                          capture_output=True, timeout=5)

                try:
                    self.assertEqual(handshake.get(timeout=5), 'AT PUBLISH')
                    for target, path in [('build', work), ('deploy', work), ('deploy', work / 'other')]:
                        with self.subTest(target=target, path=path):
                            result = clean(target, path)
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn('Another build or cleanup is running for this project.', result.stderr)
                            self.assertTrue(tree.exists())
                            self.assertTrue(output.exists())
                finally:
                    child.stdin.close()
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
                    reader.join(timeout=5)
                self.assertEqual(child.returncode, 0)
            result = clean('build', work)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(tree.exists())
            self.assertTrue(output.exists())

    def test_prebuild_clean_preserves_new_tree_even_on_interruption(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        work = self.root / 'custom'
        output = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        wrapper.mkdir(parents=True)
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        with patch.object(build, 'HERE', wrapper), patch.object(build, 'ROOT', project), \
                patch.object(build, 'configure', return_value=(None, None, [], (self.root / 'qt',))), \
                patch.object(build, 'snapshot', side_effect=InterruptedError):
            for target in [(), ('build',), ('deploy',), ('all',)]:
                with self.subTest(target=target):
                    tree = self.legacy_tree(wrapper, work)
                    output.mkdir(parents=True, exist_ok=True)
                    (output / 'qt.conf').write_text(build.QT_CONFIG)
                    with self.assertRaises(InterruptedError):
                        self.cli('--work-dir', str(work), '--plugins', 'all', '--clean', *target)
                    self.assertEqual(tree.exists(), target == ('deploy',))
                    self.assertEqual(output.exists(), target in [(), ('build',)])
                    self.assertEqual(len(set(work.iterdir()) - {tree}), 1)
                    self.cli('clean', 'all', '--work-dir', str(work))
                    self.assertEqual(list(work.iterdir()), [])

    def test_default_deploy_ignores_unverified_qt_prefix_from_discovery(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        wrapper.mkdir(parents=True)
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        kit = self.root / 'actual Qt'
        work = self.root / 'work'
        output = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        unavailable = {'prefix': str(self.root), 'version': '', 'error': 'qmake failed'}
        build.toolchain.save_cache({'kits': [unavailable], 'qt': str(kit)})
        with patch.multiple(build, HERE=wrapper, ROOT=project), \
                patch.object(build, 'configure', return_value=(kit, None, [], (kit,))), \
                patch.object(build, 'snapshot', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.cli('--qt', str(kit), '--work-dir', str(work))
            output.mkdir()
            (output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
            build.toolchain.save_cache({'kits': [{**unavailable, 'version': '5.15.2'}]})
            with self.assertRaisesRegex(ValueError, 'protected deploy directory'):
                self.cli('clean', 'deploy')
            self.assertTrue(output.exists())
            build.toolchain.save_cache({'kits': [unavailable]})
            self.assertIn('Removed:', self.cli('clean', 'deploy'))
            self.assertFalse(output.exists())

    def test_custom_deploy_dir_publishes_and_cleans_without_touching_dist(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        wrapper.mkdir(parents=True)
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        default = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        default.mkdir(parents=True)
        (default / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        (default / 'keep.txt').write_text('default', encoding='utf-8')
        home = self.root / 'home'
        work = home / 'temp'
        work.mkdir(parents=True)
        notes = work / 'notes.txt'
        notes.write_text('keep', encoding='utf-8')
        cases = [
            (work, home / 'out' / 'deploy', 'deploy'),
            (work, work / 'deploy', 'all'),
            (wrapper / 'build', wrapper / 'build' / 'deploy', 'deploy'),
        ]

        def collect(source, target, names, plugins, qt_lib):
            target.mkdir()
            (target / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
            (target / 'VerySlot2').write_text('new', encoding='utf-8')

        with patch.multiple(build, HERE=wrapper, ROOT=project), patch.object(Path, 'home', return_value=home), \
                patch.object(build, 'configure', return_value=(self.root / 'qt', None, [], (self.root / 'qt',))), \
                patch.object(build.subprocess, 'run'), patch.object(build, 'verify'), \
                patch.object(build, 'collect', side_effect=collect):
            for base, deploy, clean_target in cases:
                with self.subTest(deploy=deploy):
                    args = ('--work-dir', str(base), '--deploy-dir', str(deploy))
                    deploy.mkdir(parents=True)
                    output = self.cli(*args)
                    self.assertIn(f'Ready: {deploy}', output)
                    self.assertEqual((deploy / 'VerySlot2').read_text(encoding='utf-8'), 'new')
                    self.assertEqual((deploy / 'qt.conf').read_text(encoding='utf-8'), build.QT_CONFIG)
                    self.assertEqual(list(deploy.parent.glob('.staging-*')), [])
                    tree, = base.glob(f'{build.SYSTEM}-*/')
                    self.cli('clean', clean_target, *args)
                    self.assertFalse(deploy.exists())
                    self.assertEqual(tree.exists(), clean_target == 'deploy')
                    self.assertEqual(notes.read_text(encoding='utf-8'), 'keep')
                    self.assertEqual((default / 'keep.txt').read_text(encoding='utf-8'), 'default')

    def test_prebuild_clean_deploy_honors_custom_dir_and_keeps_dist(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        wrapper.mkdir(parents=True)
        for name in build.BASE:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        default = wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        default.mkdir(parents=True)
        (default / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        (default / 'keep.txt').write_text('default', encoding='utf-8')
        work = self.root / 'work'
        deploy = self.root / 'out' / 'deploy'
        deploy.mkdir(parents=True)
        (deploy / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        (deploy / 'old.txt').write_text('old', encoding='utf-8')
        with patch.object(build, 'HERE', wrapper), patch.object(build, 'ROOT', project), \
                patch.object(build, 'configure', return_value=(None, None, [], (self.root / 'qt',))), \
                patch.object(build, 'snapshot', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.cli('--work-dir', str(work), '--deploy-dir', str(deploy), '--clean', 'deploy')
        self.assertFalse(deploy.exists())
        self.assertTrue((default / 'keep.txt').is_file())
        self.assertEqual(len(list(work.glob(f'{build.SYSTEM}-*/'))), 1)

    def test_custom_deploy_dir_refuses_protected_linked_and_unmanaged_paths(self):
        project = self.root / 'project'
        wrapper = project / 'portable'
        wrapper.mkdir(parents=True)
        for name in [*build.BASE, 'veryslot2_chart']:
            (project / name).mkdir()
            (project / name / 'CMakeLists.txt').touch()
        work = self.root / 'temp' / 'work'
        tree = self.legacy_tree(wrapper, work)
        nested_output = tree / 'deploy'
        nested_output.mkdir()
        (nested_output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        output = self.root / 'out' / 'deploy'
        output.mkdir(parents=True)
        (output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        (output / 'keep.txt').write_text('managed', encoding='utf-8')
        unmanaged = self.root / 'unmanaged'
        unmanaged.mkdir()
        (unmanaged / 'keep.txt').write_text('unmanaged', encoding='utf-8')
        link = self.root / 'linked'
        self.link_directory(link, output.parent)
        other_system = 'windows' if build.SYSTEM == 'linux' else 'linux'
        other_system_output = wrapper / 'dist' / other_system / 'VerySlot2'
        other_system_output.mkdir(parents=True)
        (other_system_output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        refused = [project, project.parent, Path.home(), Path(project.anchor), wrapper,
                   wrapper / 'build', project / 'veryslot2_chart', self.cache, work, work.parent,
                   nested_output, unmanaged, link / 'deploy', self.root / 'missing' / '..' / 'linked' / 'deploy',
                   project / 'veryslot2_future', other_system_output]
        with patch.multiple(build, HERE=wrapper, ROOT=project), \
                patch.object(build, 'configure', side_effect=InterruptedError):
            with self.assertRaisesRegex(RuntimeError, 'unmanaged output'):
                self.cli('--deploy-dir', str(unmanaged))
            for path in refused:
                with self.subTest(path=path), self.assertRaises((ValueError, RuntimeError)):
                    self.cli('clean', 'all', '--work-dir', str(work), '--deploy-dir', str(path))
            for path in (nested_output, work / f'{other_system}-RelWithDebInfo-ab12' / 'deploy'):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'protected deploy directory'):
                    self.cli('--work-dir', str(work), '--deploy-dir', str(path))
            self.assertTrue((tree / 'obj/CMakeCache.txt').is_file())
            self.assertTrue((nested_output / 'qt.conf').is_file())
            self.assertEqual((output / 'keep.txt').read_text(encoding='utf-8'), 'managed')
            self.assertEqual((unmanaged / 'keep.txt').read_text(encoding='utf-8'), 'unmanaged')
            self.assertTrue((other_system_output / 'qt.conf').is_file())

    def test_invalid_clean_modes_leave_artifacts_intact(self):
        wrapper = self.root / 'portable'
        tree = self.legacy_tree(wrapper, wrapper / 'build')
        with patch.object(build, 'HERE', wrapper), contextlib.redirect_stderr(io.StringIO()):
            for args in [('init', '--clean'), ('clean', '--clean'), ('--clean', '--check'),
                         ('--list-qt', '--clean'), ('clean', '--list-plugins'), ('clean', 'unknown'),
                         ('clean', '--plugins', 'table'), ('init', 'all')]:
                with self.subTest(args=args), self.assertRaises(SystemExit) as error:
                    self.cli(*args)
                self.assertEqual(error.exception.code, 2)
                self.assertTrue(tree.exists())

    def test_missing_linux_dependencies_produce_one_install_command(self):
        message = build._linux_dependency_error(False, '''
            libxcb-util.so.1 => not found
            libxcb-util.so.1 => not found
            libxcb-shape.so.0 => not found
            libother.so.1 => not found
            libGL.so.1 => /lib/libGL.so.1 (0x1234)
        ''')
        self.assertIn('GL/gl.h', message)
        self.assertIn('libother.so.1', message)
        self.assertIn('sudo apt install libgl-dev libxcb-shape0 libxcb-util1', message)
        self.assertEqual(message.count('libxcb-util1'), 1)
        self.assertNotIn('libGL.so.1', message)
        self.assertFalse(build._linux_dependency_error(True, 'libGL.so.1 => /lib/libGL.so.1'))

    def test_list_before_init_shows_all_paths_without_saving_or_installing(self):
        kits = [build.qt_kits.Kit(self.root / 'msvc', '5.15.2', 'MSVC'),
                build.qt_kits.Kit(self.root / 'gcc', '5.15.13')]
        with patch.object(build.qt_kits, 'discover', return_value=kits), \
                patch.object(build.toolchain, 'prepare', side_effect=AssertionError):
            text = self.cli('--list-qt', '--qt-root', str(self.root))
        for value in ('MSVC', '5.15.2', '5.15.13', str(self.root / 'msvc'), str(self.root / 'gcc')):
            self.assertIn(value, text)
        self.assertFalse((self.cache / 'config.json').exists())

    def test_init_prioritizes_5152_and_one_off_override_does_not_change_default(self):
        preferred = self.root / 'gcc_64'
        other = self.root / 'system'
        kits = [build.qt_kits.Kit(other, '5.15.13'), build.qt_kits.Kit(preferred, '5.15.2')]
        tools = self.root / 'tools'
        tools.mkdir()
        with patch.object(build.qt_kits, 'discover', return_value=kits), \
                patch.object(build.toolchain, 'prepare', side_effect=lambda qt, paths: (qt, [str(tools)])), \
                patch.object(build, 'check_environment', return_value=(None, None, [], (preferred,))):
            self.cli('init')
            saved = build.toolchain.load_cache()
            self.assertEqual(saved['qt'], str(preferred))
            self.assertEqual({k['prefix'] for k in saved['kits']}, {str(other), str(preferred)})
            self.cli('--check', '--qt', str(other))
            self.assertEqual(build.toolchain.load_cache(), saved)
            self.assertIn(str(tools), os.environ['PATH'].split(os.pathsep))
            self.cli('init', '--qt', str(other))
            self.assertEqual(build.toolchain.load_cache()['qt'], str(other))

    def test_failed_install_keeps_previous_selection(self):
        other = self.root / 'system'
        kit = build.qt_kits.Kit(other, '5.15.13')
        saved = {'qt': str(other), 'kits': [], 'paths': []}
        build.toolchain.save_cache(saved)
        with patch.object(build.qt_kits, 'discover', return_value=[kit]), \
                patch.object(build.toolchain, 'prepare', side_effect=RuntimeError('offline')), \
                self.assertRaisesRegex(RuntimeError, 'offline'):
            self.cli('init')
        self.assertEqual(build.toolchain.load_cache(), saved)

    def test_missing_qmake_does_not_suggest_reinstalling_conan(self):
        with patch.object(build.shutil, 'which', side_effect=lambda tool: None if 'qmake' in str(tool) else tool), \
                patch.dict(os.environ, PATH=''), self.assertRaises(RuntimeError) as error:
            build.check_environment(self.root, [])
        self.assertIn('qmake', str(error.exception))
        self.assertNotIn('conan', str(error.exception).lower())


class PackagingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='VerySlot test ')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_generation_only_changes_the_private_source_tree(self):
        module = self.root / 'veryslot2_appdesktop'
        (module / 'build').mkdir(parents=True)
        (module / 'build/old.dll').touch()
        (module / 'app.ts').write_text('original')
        snapshot = self.root / 'private'
        build.snapshot(self.root, snapshot, [module.name])
        (snapshot / module.name / 'app.ts').write_text('generated')
        self.assertEqual((module / 'app.ts').read_text(), 'original')
        self.assertFalse((snapshot / module.name / 'build/old.dll').exists())

    def test_snapshot_preserves_unchanged_files_and_syncs_backdated_edits_and_deletions(self):
        module = self.root / 'app'
        (module / 'icons').mkdir(parents=True)
        (module / 'icons/old.png').touch()
        (module / 'stable.cpp').write_text('unchanged')
        source = module / 'edit.cpp'
        source.write_text('before')
        private = self.root / 'private'
        build.snapshot(self.root, private, ['app'])
        copy = private / 'app'
        stable = copy / 'stable.cpp'
        os.utime(stable, (100, 100))
        source.write_text('edited')
        os.utime(source, (50, 50))
        (module / 'icons/old.png').unlink()
        (module / 'new.cpp').touch()
        build.snapshot(self.root, private, ['app'])
        self.assertEqual(stable.stat().st_mtime, 100)
        self.assertEqual((copy / 'edit.cpp').read_text(), 'edited')
        self.assertGreater((copy / 'edit.cpp').stat().st_mtime, 100)
        self.assertFalse((copy / 'icons/old.png').exists())
        self.assertTrue((copy / 'new.cpp').is_file())

    def test_all_selects_only_buildable_modules_for_the_host(self):
        for name in ('appdesktop', 'verycore', 'table', 'spectrum', 'chart', 'incomplete'):
            module = self.root / ('veryslot2_' + name)
            module.mkdir()
            if name != 'incomplete':
                (module / 'CMakeLists.txt').touch()
        for windows, expected in [(False, ['chart', 'table']), (True, ['chart', 'spectrum', 'table'])]:
            with self.subTest(windows=windows), patch.object(build, 'WINDOWS', windows):
                available = build.available_plugins(self.root)
                self.assertEqual(build.select_plugins(['all'], available), expected)
                self.assertEqual(build.select_plugins([], available), [])
                self.assertEqual(build.select_plugins(['table'], available), ['table'])
                with self.assertRaisesRegex(ValueError, 'all'):
                    build.select_plugins(['table', 'all'], available)
        self.assertEqual(build.select_plugins(['all'], []), [])

    def test_only_requested_modules_can_enter_the_build(self):
        for name in ('appdesktop', 'verycore', 'table', 'ctrlconst', 'chart'):
            module = self.root / ('veryslot2_' + name)
            module.mkdir()
            (module / 'CMakeLists.txt').touch()
        modules = build.available_plugins(self.root)
        self.assertEqual(modules, ['chart', 'ctrlconst', 'table'])
        for name in ('gcode', '../table', 'appdesktop', 'chart;table'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                build.select_plugins([name], modules)

    def test_fewer_plugins_replace_old_output_not_unmanaged_files(self):
        output = self.root / 'VerySlot2'
        first = self.root / 'first'
        (first / 'plugins/chart').mkdir(parents=True)
        (first / 'qt.conf').write_text(build.QT_CONFIG)
        build.publish(first, output)
        second = self.root / 'second'
        (second / 'plugins/app').mkdir(parents=True)
        (second / 'qt.conf').write_text(build.QT_CONFIG)
        build.publish(second, output)
        self.assertTrue((output / 'plugins/app').is_dir())
        self.assertFalse((output / 'plugins/chart').exists())
        output.rename(self.root / 'moved')
        output.mkdir()
        note = output / 'notes.txt'
        note.write_text('keep')
        third = self.root / 'third'
        third.mkdir()
        with self.assertRaises(RuntimeError):
            build.publish(third, output)
        self.assertEqual(note.read_text(), 'keep')

    def test_qt_plugins_exclude_debug_and_unrequested_backends(self):
        files = ['platforms/qwindows.dll', 'platforms/qwindowsd.dll',
                 'styles/thirdparty.dll',
                 'styles/qwindowsvistastyle.dll', 'styles/qwindowsvistastyled.dll',
                 'imageformats/qjpeg.dll', 'imageformats/qsvg.dll',
                 'iconengines/qsvgicon.dll', 'canbus/qtvirtualcanbus.dll',
                 'canbus/qtvirtualcanbusd.dll', 'platforms/qminimal.dll']
        for file in files:
            path = self.root / file
            path.parent.mkdir(exist_ok=True)
            path.touch()
        selected = build.qt_plugins(self.root, [], windows=True)
        self.assertEqual({p.name for p in selected}, {'qwindows.dll', 'qwindowsvistastyle.dll',
                         'qjpeg.dll', 'qsvg.dll', 'qsvgicon.dll'})
        can = build.qt_plugins(self.root, ['ctrlconst'], windows=True)
        self.assertEqual({p.name for p in can} - {p.name for p in selected}, {'qtvirtualcanbus.dll'})
        (self.root / files[0]).unlink()
        with self.assertRaisesRegex(RuntimeError, 'qwindows'):
            build.qt_plugins(self.root, [], windows=True)

    def test_plugin_data_kept_without_import_archives_or_headers(self):
        source = self.root / 'install'
        (source / 'plugins/ctrlconst/TCL').mkdir(parents=True)
        (source / 'plugins/app').mkdir()
        for name in ['plugins/ctrlconst/TCL/project.tcl', 'plugins/ctrlconst/libctrlconst.dll.a',
                     'plugins/ctrlconst/libctrlconst.dll', 'plugins/ctrlconst/controller.h',
                     'plugins/ctrlconst/manifest.json', 'plugins/ctrlconst/ctrlconst_ru.qm',
                     'plugins/ctrlconst/ctrlconst_en.qm']:
            (source / name).touch()
        target = self.root / 'out'
        build.copy_plugin(source, target, 'ctrlconst')
        plugin = target / 'plugins/ctrlconst'
        self.assertTrue((plugin / 'TCL/project.tcl').is_file())
        self.assertTrue((plugin / 'manifest.json').is_file())
        self.assertFalse((plugin / 'libctrlconst.dll.a').exists())
        self.assertFalse((plugin / 'controller.h').exists())

    def test_32_bit_or_wrong_family_compiler_rejected(self):
        for triple in ('i686-w64-mingw32', 'x86_64-linux-gnu'):
            with self.assertRaisesRegex(RuntimeError, 'MinGW'):
                build.validate_compiler(triple, windows=True)
        with self.assertRaisesRegex(RuntimeError, 'x86_64'):
            build.validate_compiler('aarch64-linux-gnu', windows=False)
