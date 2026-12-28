import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QFileSystemWatcher, QPoint, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QTextCursor
from PySide6.QtNetwork import QHostAddress, QTcpServer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QLineEdit, QMessageBox

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build
import gui

LEFT = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
ESCAPE = Qt.Key.Key_Escape


def rows(list_widget):
    return [list_widget.item(i).text() for i in range(list_widget.count())]


def selected(list_widget):
    return sorted(item.text() for item in list_widget.selectedItems())


def click_row(widget, name, modifiers=Qt.KeyboardModifier.NoModifier, *, double=False):
    item = widget.item(rows(widget).index(name))
    widget.scrollToItem(item)
    position = widget.visualItemRect(item).center()
    QTest.mouseClick(widget.viewport(), LEFT, modifiers, position)
    if double:
        QTest.mouseDClick(widget.viewport(), LEFT, modifiers, position)


class BuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance()
        if cls.qt is None and os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
            # Qt fits restored geometry to the virtual screen, including at 150% scaling.
            with tempfile.TemporaryDirectory() as temp:
                config = Path(temp) / 'screen.json'
                config.write_text('{"screens": [{"width": 1920, "height": 1440}]}', encoding='utf-8')
                cls.qt = QApplication(['test_gui', '-platform', f'offscreen:configfile={config}'])
        if cls.qt is None:
            cls.qt = QApplication([])
        gui.theme.apply_theme(cls.qt)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.project = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='VerySlot GUI '))).resolve()
        self.wrapper = self.project / 'portable'
        self.wrapper.mkdir()
        for name in ('build.py', 'qt_kits.py', 'toolchain.py'):
            shutil.copy(build.HERE / name, self.wrapper)
        for name in (*build.BASE, 'veryslot2_table', 'veryslot2_ctrlconst', 'veryslot2_chart', 'veryslot2_logger'):
            module = self.project / name
            module.mkdir()
            (module / 'CMakeLists.txt').touch()
        cache = str(self.project / 'cache')
        self.stack.enter_context(patch.dict(os.environ, XDG_CACHE_HOME=cache, LOCALAPPDATA=cache,
                                            CONAN_HOME=str(self.project / 'conan')))
        self.stack.enter_context(patch.object(QStandardPaths, 'writableLocation',
                                              return_value=str(self.project / 'config')))
        self.stack.enter_context(patch.multiple(build, ROOT=self.project, HERE=self.wrapper))

    def show(self):
        window = gui.Builder()
        self.stack.callback(self.close, window)
        window.show()
        self.qt.processEvents()
        return window

    def close(self, window):
        if window.busy:
            done = QSignalSpy(window.operation_finished)
            window.process.kill()
            self.wait(done)
        if window.isVisible():
            window.close()
        self.qt.processEvents()

    def wait(self, spy):
        self.assertTrue(spy.count() or spy.wait(5000), 'Timed out waiting for Qt signal')

    def run_action(self, window, button):
        done = QSignalSpy(window.operation_finished)
        QTest.mouseClick(button, LEFT)
        self.assertFalse(window.build_button.isEnabled())
        self.wait(done)
        self.assertTrue(window.build_button.isEnabled())
        self.assertEqual(done.count(), 1)
        return window.log.toPlainText()

    def dialog(self, button, *, key=ESCAPE, choice=None, directory=None):
        seen = []

        def respond():
            dialog = self.qt.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                default = dialog.defaultButton()
                seen.append((dialog.windowTitle(), dialog.text(), default.text() if default else ''))
                if choice:
                    QTest.mouseClick(next(b for b in dialog.buttons() if b.text() == choice), LEFT)
                else:
                    QTest.keyClick(dialog, key)
            elif isinstance(dialog, QFileDialog):
                seen.append((dialog.windowTitle(), dialog.testOption(QFileDialog.Option.DontUseNativeDialog)))
                if directory is not None:
                    dialog.findChild(QLineEdit, 'fileNameEdit').setText(str(directory))
                    dialog.accept()
                    if dialog.isVisible():
                        dialog.reject()
                else:
                    QTest.keyClick(dialog, key)

        QTimer.singleShot(0, respond)
        QTest.mouseClick(button, LEFT)
        self.assertEqual(len(seen), 1)
        return seen[0]

    def record_args(self):
        (self.wrapper / 'build.py').write_text('import json, sys\nprint(json.dumps(sys.argv[1:]))\n', encoding='utf-8')

    def args_for(self, window, button):
        return json.loads(self.run_action(window, button).splitlines()[1])

    def test_graphite_layout_and_resizable_log(self):
        window = self.show()
        self.assertEqual(window.windowTitle(), 'VerySlot2 — Builder')
        window.resize(1240, 850)
        self.qt.processEvents()
        top, bottom = window.splitter.sizes()
        self.assertGreater(top, bottom)
        self.assertGreater(bottom, 120)
        handle = window.splitter.handle(1)
        start = handle.rect().center()
        QTest.mousePress(handle, LEFT, pos=start)
        QTest.mouseMove(handle, start - QPoint(0, 60))
        QTest.mouseRelease(handle, LEFT, pos=start)
        self.assertGreater(window.splitter.sizes()[1], bottom)
        start = handle.rect().center()
        QTest.mousePress(handle, LEFT, pos=start)
        QTest.mouseMove(handle, start + QPoint(0, 80))
        QTest.mouseRelease(handle, LEFT, pos=start)
        self.assertLess(window.splitter.sizes()[1], bottom)
        window.resize(840, 620)
        window.work.setEditText(str(self.project / ('long path ' * 35)))
        window.output.setText(str(self.project / ('long deploy path ' * 35)))
        self.qt.processEvents()
        self.assertEqual((window.width(), window.height()), (840, 620))
        for button in window.action_buttons:
            self.assertTrue(button.isVisibleTo(window))
            self.assertTrue(window.rect().contains(button.mapTo(window, button.rect().bottomRight())))
        self.assertLessEqual(abs(window.plugins.available.width() - window.plugins.included.width()), 1)
        self.assertTrue(window.log.isReadOnly())
        self.assertTrue(window.log.font().fixedPitch())

    def test_plugin_rows_allow_larger_application_fonts(self):
        original_font = self.qt.font()
        self.stack.callback(self.qt.setFont, original_font)
        large_font = QFont(original_font)
        large_font.setPointSize(21)
        self.qt.setFont(large_font)
        window = self.show()
        widget = window.plugins.available
        self.assertEqual(widget.font().pointSize(), large_font.pointSize())
        self.assertGreaterEqual(widget.visualItemRect(widget.item(0)).height(),
                                QFontMetrics(widget.font()).height())

    def test_plugin_selection_sorting_and_filter_scoped_transfers(self):
        self.record_args()
        window = self.show()
        picker = window.plugins
        left, right = picker.available, picker.included
        include, remove, include_all, remove_all = picker.transfers
        self.assertEqual(rows(left), ['chart', 'ctrlconst', 'logger', 'table'])
        self.assertTrue(all(not button.text() and not button.toolTip() and button.accessibleName()
                            for button in picker.transfers))
        self.assertNotIn('--plugins', self.args_for(window, window.build_button))

        click_row(left, 'ctrlconst')
        click_row(left, 'table', SHIFT)
        self.assertEqual(selected(left), ['ctrlconst', 'logger', 'table'])
        click_row(left, 'chart')
        click_row(left, 'logger', CTRL)
        self.assertEqual(selected(left), ['chart', 'logger'])
        click_row(left, 'ctrlconst', CTRL)
        click_row(left, 'logger', CTRL)
        QTest.mouseClick(include, LEFT)
        self.assertEqual(rows(right), ['chart', 'ctrlconst'])
        click_row(right, 'chart')
        click_row(right, 'ctrlconst', SHIFT)
        self.assertEqual(selected(right), ['chart', 'ctrlconst'])
        QTest.mouseClick(remove, LEFT)
        self.assertEqual(rows(right), [])

        click_row(left, 'chart', double=True)
        self.assertEqual(rows(right), ['chart'])
        click_row(right, 'chart', double=True)
        self.assertEqual(rows(right), [])
        click_row(left, 'table')
        picker.search.setText('  CHART ')
        self.assertEqual(rows(left), ['chart'])
        QTest.mouseClick(include_all, LEFT)
        picker.search.setText('tab')
        self.assertEqual(selected(left), ['table'])
        QTest.mouseClick(include_all, LEFT)
        picker.search.setText('absent')
        self.assertEqual(rows(left) + rows(right), [])
        self.assertTrue(all(not button.isEnabled() for button in picker.transfers))
        picker.search.setFocus()
        QTest.keyClick(picker.search, ESCAPE)
        self.assertEqual(rows(right), ['chart', 'table'])
        QTest.mouseClick(picker.sort, LEFT)
        self.assertEqual(rows(left), ['logger', 'ctrlconst'])
        self.assertEqual(rows(right), ['table', 'chart'])
        picker.search.setText('  CHART ')
        for button in (window.check_button, window.build_button):
            args = self.args_for(window, button)
            self.assertEqual(args[args.index('--plugins') + 1:], ['chart', 'table'])
        QTest.mouseClick(remove_all, LEFT)
        picker.search.setFocus()
        QTest.keyClick(picker.search, ESCAPE)
        self.assertEqual(rows(right), ['table'])
        QTest.mouseClick(picker.sort, LEFT)
        self.assertEqual(rows(left), ['chart', 'ctrlconst', 'logger'])
        QTest.mouseClick(remove_all, LEFT)
        self.assertNotIn('--plugins', self.args_for(window, window.check_button))

    def test_settings_validate_and_reach_the_cli_without_shell_parsing(self):
        self.record_args()
        saved = self.project / 'Qt Default'
        other = self.project / 'Qt Other'
        build.toolchain.save_cache({'qt': str(saved), 'kits': [
            {'prefix': str(other)}, {'prefix': str(other)}, {'prefix': str(self.project / 'MSVC'), 'error': 'MSVC'},
        ]})
        window = self.show()
        self.assertEqual(window.build_type.currentText(), 'RelWithDebInfo')
        self.assertEqual(window.jobs.currentText(), 'Auto')
        self.assertEqual(window.work.currentText(), 'portable/build')
        self.assertEqual(window.output.placeholderText(), f'portable/dist/{build.SYSTEM}/VerySlot2')
        self.assertEqual([window.qt_kit.itemText(i) for i in range(window.qt_kit.count())],
                         ['Auto-detect', str(saved), str(other)])
        self.assertEqual(self.args_for(window, window.build_button),
                         ['--build-type', 'RelWithDebInfo', '--work-dir', 'portable/build'])
        window.build_type.setCurrentText('Release')
        window.work.setCurrentText('local')
        window.jobs.setEditText('3')
        QTest.mouseClick(window.jobs, LEFT, pos=QPoint(window.jobs.width() - 11, window.jobs.height() // 2))
        self.assertTrue(window.jobs.view().isVisible())
        QTest.keyClick(window.jobs.view(), Qt.Key.Key_Return)
        self.assertEqual(window.jobs.currentText(), 'Auto')
        window.jobs.setEditText('3')
        kit = str(self.project / 'Qt path with spaces')
        window.qt_kit.setEditText(kit)
        self.assertEqual(self.args_for(window, window.configure_button), ['init', '--qt', kit])
        self.assertEqual(window.qt_kit.currentText(), kit)
        self.assertEqual(self.args_for(window, window.check_button),
                         ['--check', '--qt', kit, '--build-type', 'Release', '--work-dir', 'local', '--jobs', '3'])
        window.work.setEditText('  path with spaces  ')
        self.assertEqual(self.dialog(window.work_browse), ('Build Directory', True))
        self.assertEqual(self.dialog(window.qt_browse), ('Qt Kit', True))
        self.assertEqual(window.work.currentText(), '  path with spaces  ')
        self.assertEqual(self.args_for(window, window.build_button),
                         ['--qt', kit, '--build-type', 'Release', '--work-dir', 'path with spaces', '--jobs', '3'])
        window.qt_kit.setEditText('-kit')
        window.work.setEditText('-build')
        self.assertEqual(self.args_for(window, window.build_button),
                         ['--qt=-kit', '--build-type', 'Release', '--work-dir=-build', '--jobs', '3'])
        for invalid in ('0', '-1', '1.5', 'many'):
            with self.subTest(invalid=invalid):
                window.jobs.setEditText(invalid)
                done = QSignalSpy(window.operation_finished)
                title, message, _ = self.dialog(window.build_button)
                self.assertEqual(title, 'Build Settings')
                self.assertIn('positive job count', message)
                self.assertFalse(window.busy)
                self.assertEqual(done.count(), 0)

    def test_reopening_restores_builder_fields_plugins_and_layout(self):
        self.record_args()
        window = self.show()
        window.build_type.setCurrentText('Release')
        window.jobs.setEditText('7')
        window.work.setEditText('  путь к сборке  ')
        kit = str(self.project / 'Custom Qt')
        window.qt_kit.setEditText(kit)
        window.output.setText('custom deploy')
        for plugin in ('table', 'chart'):
            window.plugins.search.setText(plugin)
            QTest.mouseClick(window.plugins.transfers[2], LEFT)
        QTest.mouseClick(window.plugins.sort, LEFT)
        window.resize(1100, 780)
        self.qt.processEvents()
        window.splitter.setSizes([480, 250])
        sizes = window.splitter.sizes()
        self.assertTrue(window.close())

        restored = self.show()
        self.assertEqual(restored.build_type.currentText(), 'Release')
        self.assertEqual(restored.jobs.currentText(), '7')
        self.assertEqual(restored.work.currentText(), '  путь к сборке  ')
        self.assertEqual(restored.qt_kit.currentText(), kit)
        self.assertEqual(restored.output.text(), 'custom deploy')
        self.assertEqual(restored.plugins.search.text(), '')
        self.assertEqual(rows(restored.plugins.included), ['table', 'chart'])
        self.assertEqual((restored.width(), restored.height()), (1100, 780))
        for got, saved_size in zip(restored.splitter.sizes(), sizes):
            self.assertAlmostEqual(got, saved_size, delta=2)
        self.assertEqual(self.args_for(restored, restored.build_button),
                         ['--qt', kit, '--build-type', 'Release', '--work-dir', 'путь к сборке',
                          '--jobs', '7', '--deploy-dir', 'custom deploy', '--plugins', 'chart', 'table'])

        restored.jobs.setEditText('')
        restored.work.setCurrentText('local')
        restored.output.clear()
        self.assertTrue(restored.close())
        cleared = self.show()
        self.assertEqual(cleared.output.text(), '')
        self.assertEqual(cleared.jobs.currentText(), '')
        self.assertEqual(cleared.work.currentText(), 'local')

    def test_restoring_included_plugins_ignores_removed_plugins(self):
        self.record_args()
        window = self.show()
        for plugin in ('table', 'chart'):
            window.plugins.search.setText(plugin)
            QTest.mouseClick(window.plugins.transfers[2], LEFT)
        self.assertTrue(window.close())
        (self.project / 'veryslot2_chart' / 'CMakeLists.txt').unlink()

        restored = self.show()
        self.assertEqual(rows(restored.plugins.included), ['table'])
        self.assertEqual(self.args_for(restored, restored.check_button),
                         ['--check', '--build-type', 'RelWithDebInfo', '--work-dir', 'portable/build',
                          '--plugins', 'table'])
        self.assertTrue(restored.close())
        self.assertEqual(rows(self.show().plugins.included), ['table'])

    def test_preferences_do_not_cross_checkouts(self):
        window = self.show()
        window.output.setText('first deploy')
        self.assertTrue(window.close())

        other = self.project / 'other checkout'
        with patch.multiple(build, ROOT=other, HERE=other / 'portable'):
            window = self.show()
            self.assertEqual(window.output.text(), '')
            window.output.setText('other deploy')
            self.assertTrue(window.close())

        self.assertEqual(self.show().output.text(), 'first deploy')

    def test_deploy_directory_picker_and_typed_paths_reach_build_only(self):
        self.record_args()
        window = self.show()
        deploy = self.project / 'chosen deploy folder'
        deploy.mkdir()
        window.output.setText('  -relative deployment  ')
        self.assertIn('--deploy-dir=-relative deployment', self.args_for(window, window.build_button))
        self.assertNotIn('--deploy-dir', self.args_for(window, window.check_button))
        self.assertEqual(self.args_for(window, window.configure_button), ['init'])
        self.assertEqual(self.dialog(window.output_browse), ('Output Directory', True))
        self.assertEqual(window.output.text(), '  -relative deployment  ')
        self.assertEqual(self.dialog(window.output_browse, directory=deploy), ('Output Directory', True))
        args = self.args_for(window, window.build_button)
        self.assertEqual(args[args.index('--deploy-dir') + 1], str(deploy))
        window.output.clear()
        self.assertNotIn('--deploy-dir', self.args_for(window, window.build_button))

    def test_clean_deploy_confirms_and_deletes_only_custom_output(self):
        window = self.show()
        default = self.wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        deploy = self.project / 'custom deploy folder'
        for path in (default, deploy):
            path.mkdir(parents=True)
            (path / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        window.output.setText(deploy.name)
        _, message, default_button = self.dialog(window.clean_deploy_button)
        self.assertIn(str(deploy), message)
        self.assertEqual(default_button, 'Cancel')
        self.assertTrue(deploy.exists())
        done = QSignalSpy(window.operation_finished)
        self.dialog(window.clean_deploy_button, choice='Delete')
        self.wait(done)
        self.assertFalse(deploy.exists())
        self.assertIn(f'Removed: {deploy}', window.log.toPlainText())
        self.assertTrue(default.exists())

    @unittest.skipIf(build.WINDOWS, 'Launch fixture uses a POSIX executable script')
    def test_run_launches_app_from_selected_output_directory(self):
        window = self.show()
        self.assertIsNotNone(getattr(window, 'run_button', None), 'Missing Run VerySlot2 button')
        cases = [
            ('', self.wrapper / 'dist' / build.SYSTEM / 'VerySlot2'),
            ('custom deploy folder', self.project / 'custom deploy folder'),
        ]
        for value, output in cases:
            with self.subTest(output=output):
                output.mkdir(parents=True)
                program = output / 'VerySlot2'
                program.write_bytes(b'#!/bin/sh\nmkdir launched\n')
                program.chmod(0o755)
                watcher = QFileSystemWatcher([str(output)])
                launched = QSignalSpy(watcher.directoryChanged)
                window.output.setText(value)
                QTest.mouseClick(window.run_button, LEFT)
                self.wait(launched)
                self.assertTrue((output / 'launched').is_dir())
                self.assertFalse(window.busy)

    def test_run_reports_missing_or_unlaunchable_app(self):
        window = self.show()
        self.assertIsNotNone(getattr(window, 'run_button', None), 'Missing Run VerySlot2 button')
        output = self.project / 'custom deploy folder'
        program = output / ('VerySlot2.exe' if build.WINDOWS else 'VerySlot2')
        window.output.setText(str(output))
        title, message, _ = self.dialog(window.run_button)
        self.assertEqual(title, 'Run VerySlot2')
        self.assertIn(str(program), message)
        self.assertIn('Build & Deploy', message)

        output.mkdir()
        program.write_bytes(b'not an executable')
        title, message, _ = self.dialog(window.run_button)
        self.assertEqual(title, 'Run VerySlot2')
        self.assertIn(str(program), message)
        self.assertNotIn('not found', message)
        self.assertTrue(window.build_button.isEnabled())

    def test_invalid_qt_path_reports_real_cli_error_and_unlocks_window(self):
        window = self.show()
        missing_qt = self.project / 'Missing Qt kit'
        window.qt_kit.setEditText(str(missing_qt))
        window.jobs.setEditText('invalid')
        text = self.run_action(window, window.configure_button)
        self.assertIn(f'qmake not found in {missing_qt}', text)
        self.assertEqual(window.status.text(), 'Failed (exit code 1)')
        self.assertTrue(window.check_button.isEnabled())

    def test_removed_plugin_reports_real_cli_error_and_unlocks_window(self):
        window = self.show()
        QTest.mouseClick(window.plugins.transfers[2], LEFT)
        (self.project / 'veryslot2_table/CMakeLists.txt').unlink()
        self.assertIn('Plugin table not available', self.run_action(window, window.check_button))
        self.assertFalse((self.wrapper / 'dist').exists())

    def test_cleanup_confirms_absolute_paths_and_deletes_only_its_target(self):
        window = self.show()
        work = self.project / 'work with spaces'
        tree = work / f'{build.SYSTEM}-Release-1'
        tree.mkdir(parents=True)
        (tree / '.veryslot2-build').write_text(self.wrapper.as_posix(), encoding='utf-8')
        output = self.wrapper / 'dist' / build.SYSTEM / 'VerySlot2'
        output.mkdir(parents=True)
        (output / 'qt.conf').write_text(build.QT_CONFIG, encoding='utf-8')
        window.jobs.setEditText('invalid')
        window.work.setEditText('work with spaces')
        for button, key in ((window.clean_build_button, Qt.Key.Key_Return), (window.clean_deploy_button, ESCAPE)):
            _, message, default = self.dialog(button, key=key)
            self.assertIn(str(work if button is window.clean_build_button else output), message)
            self.assertEqual(default, 'Cancel')
            self.assertFalse(window.busy)
            self.assertTrue(tree.is_dir() and output.is_dir())
        done = QSignalSpy(window.operation_finished)
        self.dialog(window.clean_build_button, choice='Delete')
        self.wait(done)
        self.assertFalse(tree.exists())
        self.assertTrue(output.exists())
        self.assertIn('Removed:', window.log.toPlainText())
        window.work.setEditText(str(self.project))
        previous_log = window.log.toPlainText()
        title, message, _ = self.dialog(window.clean_build_button)
        self.assertEqual(title, 'Clean Build')
        self.assertIn('protected work directory', message)
        self.assertEqual(window.log.toPlainText(), previous_log)
        done = QSignalSpy(window.operation_finished)
        self.dialog(window.clean_deploy_button, choice='Delete')
        self.wait(done)
        self.assertFalse(output.exists())
        self.assertIn('Removed:', window.log.toPlainText())
        self.assertTrue(all(button.isEnabled() for button in window.action_buttons))

    def test_running_build_blocks_cleanup_and_streams_boundaries_in_order(self):
        server = QTcpServer()
        self.assertTrue(server.listen(QHostAddress.SpecialAddress.LocalHost))
        self.stack.callback(server.close)
        child = f'''
import os, socket
with socket.create_connection(('127.0.0.1', {server.serverPort()}), timeout=5) as gate:
    os.write(2, b'Warning: one\\nstream \\xe2')
    gate.recv(1)
    os.write(1, b'\\x82\\xac\\r')
    gate.recv(1)
    os.write(2, b'\\nerror: two\\rfinal partial')
'''
        (self.wrapper / 'build.py').write_text(child, encoding='utf-8')
        window = self.show()
        done = QSignalSpy(window.operation_finished)
        updates = QSignalSpy(window.log.textChanged)
        QTest.mouseClick(window.build_button, LEFT)
        while 'Warning: one\n' not in window.log.toPlainText():
            self.assertTrue(updates.wait(5000))
        peer = server.nextPendingConnection()
        self.assertIsNotNone(peer)
        before = window.log.toPlainText()
        self.assertFalse(window.output.isEnabled())
        for button in (window.clean_build_button, window.clean_deploy_button, window.run_button):
            self.assertFalse(button.isEnabled())
            QTest.mouseClick(button, LEFT)
        self.assertEqual(window.log.toPlainText(), before)
        modal = []
        def dismiss_close_message():
            dialog = self.qt.activeModalWidget()
            modal.append(dialog.text())
            dialog.accept()
        QTimer.singleShot(0, dismiss_close_message)
        self.assertFalse(window.close())
        self.assertEqual(modal, ['Wait for the current operation to finish.'])
        self.assertTrue(window.log.isEnabled() and window.splitter.handle(1).isEnabled())
        peer.write(b'x')
        while 'stream €\n' not in window.log.toPlainText():
            self.assertTrue(updates.wait(5000))
        peer.write(b'x')
        self.wait(done)
        log = window.log.toPlainText()
        self.assertIn('Warning: one\nstream €\nerror: two\nfinal partial\nBuild deployed\n', log)
        colors = []
        for text in ('Warning: one', 'stream €', 'error: two'):
            cursor = window.log.document().find(text)
            colors.append(cursor.charFormat().foreground().color())
        self.assertEqual(colors[0], QColor('#F2C744'))
        self.assertEqual(colors[2], QColor('#F06B62'))
        self.assertNotIn(colors[1], (colors[0], colors[2]))
        self.assertTrue(all(button.isEnabled() for button in window.action_buttons))

    def test_failed_process_start_reenables_actions_and_logs_result(self):
        window = self.show()
        done = QSignalSpy(window.operation_finished)
        with patch.object(gui.sys, 'executable', str(self.project / 'absent-python')):
            QTest.mouseClick(window.check_button, LEFT)
        self.wait(done)
        self.assertEqual(window.status.text(), 'Could not start builder')
        self.assertIn('Could not start builder', window.log.toPlainText())
        self.assertTrue(all(button.isEnabled() for button in window.action_buttons))

    def test_crashed_process_drains_output_and_unlocks_once(self):
        (self.wrapper / 'build.py').write_text(
            'import time\nprint("before crash", flush=True)\ntime.sleep(30)\n', encoding='utf-8')
        window = self.show()
        done = QSignalSpy(window.operation_finished)
        updates = QSignalSpy(window.log.textChanged)
        QTest.mouseClick(window.build_button, LEFT)
        while 'before crash\n' not in window.log.toPlainText():
            self.assertTrue(updates.wait(5000))
        window.process.kill()
        self.wait(done)
        self.assertEqual(done.count(), 1)
        self.assertEqual(window.status.text(), 'Builder crashed')
        self.assertIn('before crash\nBuilder crashed\n', window.log.toPlainText())
        self.assertTrue(all(button.isEnabled() for button in window.action_buttons))

    def test_log_preserves_selection_ending_at_the_live_tail_in_either_direction(self):
        window = self.show()
        log = window.log
        log.feed(b'first line\n')
        log.flush()
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                cursor = QTextCursor(log.document())
                start, end = 0, log.document().characterCount() - 1
                cursor.setPosition(end if reverse else start)
                cursor.setPosition(start if reverse else end, QTextCursor.MoveMode.KeepAnchor)
                log.setTextCursor(cursor)
                text = cursor.selectedText()
                log.feed(b'second line\n')
                log.flush()
                self.assertEqual(log.textCursor().selectedText(), text)
                self.assertEqual(log.textCursor().position() < log.textCursor().anchor(), reverse)

    def test_log_keeps_selection_and_view_and_limits_output(self):
        window = self.show()
        log = window.log
        log.feed(''.join(f'row {i}\n' for i in range(250)).encode())
        log.flush()
        cursor = log.document().find('row 30')
        log.setTextCursor(cursor)
        bar = log.verticalScrollBar()
        bar.setValue(20)
        log.feed(b'follow-up\n')
        log.flush()
        self.assertEqual(bar.value(), 20)
        self.assertEqual(log.textCursor().selectedText(), 'row 30')
        bar.setValue(bar.maximum())
        log.feed(''.join(f'new {i}\n' for i in range(5200)).encode())
        log.flush()
        self.assertEqual(bar.value(), bar.maximum())
        self.assertEqual(log.document().blockCount(), 5000)
        self.assertNotIn('row 0\n', log.toPlainText())
        self.assertTrue(log.toPlainText().endswith('new 5199\n'))
