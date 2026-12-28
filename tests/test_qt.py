import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qt_kits


class QtTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='Qt tests ')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.outputs = {}
        for context in (patch.dict(os.environ, {'PATH': ''}, clear=True),
                        patch.object(Path, 'home', return_value=self.home),
                        patch.object(qt_kits, 'WINDOWS', False),
                        patch.object(qt_kits, '_system_bins', return_value=[]),
                        patch.object(subprocess, 'check_output', side_effect=self.query)):
            context.start()
            self.addCleanup(context.stop)

    def query(self, args, **kwargs):
        command, option = args
        if option != '-query':
            raise subprocess.CalledProcessError(1, args)
        result = self.outputs[Path(command)]
        if isinstance(result, Exception):
            raise result
        return result

    def kit(self, path, version='5.15.2', name='qmake', spec='linux-g++', lib='lib'):
        prefix = self.home / path
        bins = prefix / 'bin'
        bins.mkdir(parents=True, exist_ok=True)
        qmake = bins / name
        qmake.touch()
        libs = prefix / lib
        self.outputs[qmake] = (f'QT_VERSION:{version}\nQT_INSTALL_PREFIX:{prefix}\n'
                               f'QT_INSTALL_LIBS:{libs}\nQT_INSTALL_BINS:{bins}\n'
                               f'QT_INSTALL_PLUGINS:{prefix}/plugins\nQMAKE_XSPEC:{spec}\n')
        for module in ('Qt5', 'Qt5Core', 'Qt5Gui', 'Qt5Widgets', 'Qt5Network', 'Qt5Svg',
                       'Qt5PrintSupport', 'Qt5LinguistTools'):
            directory = libs / 'cmake' / module
            directory.mkdir(parents=True, exist_ok=True)
            (directory / (module + 'Config.cmake')).touch()
        (libs / 'libQt5Core.so.5').write_bytes(b'\x7fELF\x02\x01' + bytes(12) + b'>\x00')
        return prefix

    def test_multiple_kits_duplicate_sources_and_unrelated_subtrees(self):
        qt = self.kit('Qt/5.15.2/gcc_64')
        other = self.kit('extras/6.6.1/gcc_64', '6.6.1', 'qmake6')
        nested = self.kit('extras/Qt/5.15.13/gcc_64', '5.15.13')
        self.kit('extras/project/build/private')
        os.environ['QTDIR'] = str(qt)
        found = qt_kits.discover([self.home / 'extras'], [qt])
        self.assertCountEqual([(k.prefix, k.version, bool(k.error)) for k in found],
                              [(qt, '5.15.2', False), (other, '6.6.1', True), (nested, '5.15.13', False)])

    def test_environment_and_creator_outside_standard_directories(self):
        prefixes = [self.kit(f'sdks/{i}') for i in range(5)]
        os.environ['Qt5_DIR'] = str(prefixes[0] / 'lib/cmake/Qt5')
        os.environ['CMAKE_PREFIX_PATH'] = os.pathsep.join(map(str, prefixes[1:3]))
        os.environ['QTDIR'] = str(prefixes[3])
        xml = self.home / '.config/QtProject/qtcreator/qtversion.xml'
        xml.parent.mkdir(parents=True)
        xml.write_text(f'<qtcreator><data><valuemap><value key="QMakePath">'
                       f'{prefixes[4]}/bin/qmake</value></valuemap></data></qtcreator>')
        self.assertCountEqual([k.prefix for k in qt_kits.discover([], [])], prefixes)

    def test_versioned_system_qmake_survives_prefix_reuse_with_qt6_installed(self):
        system = self.kit('usr', '5.15.13', 'qmake-qt5', lib='lib/x86_64-linux-gnu')
        self.kit('usr', '6.4.2')
        other = self.kit('custom')
        os.environ['PATH'] = os.pathsep.join(str(p / 'bin') for p in (system, other))
        found = qt_kits.discover([], [])
        self.assertCountEqual([(k.prefix, k.version) for k in found],
                              [(system, '5.15.13'), (system, '6.4.2'), (other, '5.15.2')])
        self.assertEqual(qt_kits.qt_for_prefix(system)['QT_VERSION'], '5.15.13')

    def test_incomplete_or_wrong_arch_kits_not_selected(self):
        damaged = self.kit('missing')
        (damaged / 'lib/cmake/Qt5Svg/Qt5SvgConfig.cmake').unlink()
        wrong = self.kit('arm')
        (wrong / 'lib/libQt5Core.so.5').write_bytes(b'\x7fELF\x02\x01' + bytes(12) + b'\xb7\x00')
        found = {k.prefix: k.error for k in qt_kits.discover([], [damaged, wrong])}
        self.assertIn('Qt5Svg', found[damaged])
        self.assertIn('x86-64', found[wrong])
        with self.assertRaisesRegex(RuntimeError, 'Qt5SerialBus'):
            qt_kits.qt_for_prefix(self.kit('basic'), ['Qt5SerialBus'])

    def test_windows_drive_colons_and_compiler(self):
        prefix = self.kit('msvc', name='qmake.exe', spec='win32-msvc')
        qmake = prefix / 'bin/qmake.exe'
        self.outputs[qmake] += 'QT_HOST_DATA:C:/Qt/data\n'
        self.assertEqual(qt_kits.query_qt(qmake)['QT_HOST_DATA'], 'C:/Qt/data')
        with patch.object(qt_kits, 'WINDOWS', True):
            kit, = qt_kits.discover([], [prefix])
            self.assertIn('MinGW', kit.error)

    def test_bad_queries_do_not_hide_working_kit(self):
        good = self.kit('good')
        bad = self.kit('bad')
        qmake = bad / 'bin/qmake'
        for error in ('QT_INSTALL_PREFIX:/usr', subprocess.TimeoutExpired('qmake', 5),
                      PermissionError('denied'), subprocess.CalledProcessError(1, 'qmake')):
            with self.subTest(error=error):
                self.outputs[qmake] = error
                with self.assertRaises(RuntimeError):
                    qt_kits.query_qt(qmake)
                self.assertEqual([k.prefix for k in qt_kits.discover([], [bad, good]) if not k.error], [good])
