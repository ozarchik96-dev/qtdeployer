#!/usr/bin/env python3
"""Desktop front end for the VerySlot2 portable builder."""

import codecs
from collections import deque
from functools import partial
from pathlib import Path
import re
import shlex
import subprocess
import sys

try:
    from PySide6.QtCore import (
        QByteArray, QItemSelectionModel, QProcess, QProcessEnvironment, QSettings, QSignalBlocker,
        QStandardPaths, Qt, QTimer, Signal,
    )
    from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeySequence, QShortcut, QTextCharFormat, QTextCursor
    from PySide6.QtWidgets import (
        QAbstractItemView, QApplication, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
        QLabel, QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton,
        QSizePolicy, QSplitter, QVBoxLayout, QWidget,
    )
except ModuleNotFoundError as error:
    if __name__ == '__main__' and error.name == 'PySide6':
        sys.exit('PySide6 is required. Install it with: python -m pip install -r portable/requirements-gui.txt')
    raise

import build
import builder_theme as theme
from builder_actions import BuildSettings, Operation, cached_qt_prefixes, command_args, prepare_cleanup


# Button, pending status, successful result.
OPERATIONS = {
    Operation.CLEAN_BUILD: ('Clean Build', 'Cleaning build…', 'Build cleaned'),
    Operation.CLEAN_DEPLOY: ('Clean Deploy', 'Cleaning deploy…', 'Deploy cleaned'),
    Operation.CONFIGURE: ('Configure Environment', 'Configuring environment…', 'Environment configured'),
    Operation.CHECK: ('Check Environment', 'Checking environment…', 'Environment ready'),
    Operation.BUILD_DEPLOY: ('Build && Deploy', 'Building and deploying…', 'Build deployed'),
}
CLEANUP = {
    Operation.CLEAN_BUILD: 'Delete all managed build trees for this platform under:',
    Operation.CLEAN_DEPLOY: 'Delete the deployed application and its contents:',
}


def _panel(widget):
    widget.setProperty('panel', True)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*(theme.PADDING,) * 4)
    layout.setSpacing(theme.GAP)
    return layout


def _heading(text, role='heading'):
    label = QLabel(text)
    label.setProperty('role', role)
    return label


def _icon_button(name, accessible_name):
    button = QPushButton(icon=theme.icon(name))
    button.setProperty('compact', True)
    button.setAccessibleName(accessible_name)
    return button


class PluginPicker(QFrame):
    def __init__(self, names, *, chosen=(), descending=False):
        super().__init__()
        self._names = tuple(sorted(names, key=lambda name: (name.casefold(), name)))
        self._chosen = set(chosen).intersection(self._names)
        self._descending = descending
        self._busy = False
        layout = _panel(self)
        layout.addWidget(_heading('Plugins'))

        controls = QHBoxLayout()
        controls.setSpacing(theme.GAP)
        self.search = QLineEdit(placeholderText='Search', accessibleName='Search plugins')
        self.search.addAction(theme.icon('search'), QLineEdit.ActionPosition.LeadingPosition)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.search.clear)
        self.sort = QPushButton('Z–A' if descending else 'A–Z', accessibleName='Reverse plugin sort order')
        controls.addWidget(self.search, 1)
        controls.addWidget(self.sort)
        layout.addLayout(controls)

        lists = QGridLayout()
        lists.setSpacing(theme.GAP)
        lists.setColumnStretch(0, 1)
        lists.setColumnStretch(2, 1)
        self.available = QListWidget(accessibleName='Available plugins')
        self.included = QListWidget(accessibleName='Included plugins')
        self._highlights = {self.available: set(), self.included: set()}
        for column, title, source in ((0, 'Available', self.available), (2, 'Included', self.included)):
            lists.addWidget(_heading(title, 'label'), 0, column)
            lists.addWidget(source, 1, column)
            source.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            source.setUniformItemSizes(True)
            source.itemSelectionChanged.connect(partial(self._remember, source))
            source.itemDoubleClicked.connect(partial(self._move_item, source))

        arrows = QVBoxLayout()
        arrows.setSpacing(theme.GAP)
        arrows.addStretch()
        self.transfers = tuple(_icon_button(icon, name) for icon, name in (
            ('right', 'Include selected plugins'), ('left', 'Remove selected plugins'),
            ('double-right', 'Include all visible plugins'), ('double-left', 'Remove all visible plugins'),
        ))
        for i, button in enumerate(self.transfers):
            source = self.available if i % 2 == 0 else self.included
            button.clicked.connect(partial(self._move_rows, source, i >= 2))
            arrows.addWidget(button)
        arrows.addStretch()
        lists.addLayout(arrows, 1, 1)
        layout.addLayout(lists, 1)
        self.search.textChanged.connect(self._render)
        self.sort.clicked.connect(self._reverse_sort)
        self._render()

    def chosen(self):
        return tuple(self._chosen)

    @property
    def descending(self):
        return self._descending

    def set_busy(self, busy):
        self._busy = busy
        self.setEnabled(not busy)
        self._update_arrows()

    def _reverse_sort(self):
        self._descending = not self._descending
        self.sort.setText('Z–A' if self._descending else 'A–Z')
        self._render()

    @staticmethod
    def _items(widget):
        return (widget.item(i) for i in range(widget.count()))

    def _remember(self, source):
        remembered = self._highlights[source]
        # A filter hides rows, not their selection. Only update visible rows.
        for item in self._items(source):
            if item.isSelected():
                remembered.add(item.text())
            else:
                remembered.discard(item.text())
        self._update_arrows()

    def _render(self):
        term = self.search.text().strip().casefold()
        shown = ([], [])
        for name in reversed(self._names) if self._descending else self._names:
            if term in name.casefold():
                shown[name in self._chosen].append(name)
        for source, names in zip((self.available, self.included), shown):
            current_item = source.currentItem()
            current = current_item.text() if current_item else None
            with QSignalBlocker(source):
                source.clear()
                source.addItems(names)
                for item in self._items(source):
                    if item.text() == current:
                        source.selectionModel().setCurrentIndex(source.indexFromItem(item),
                                                                QItemSelectionModel.SelectionFlag.NoUpdate)
                    item.setSelected(item.text() in self._highlights[source])
        self._update_arrows()

    def _update_arrows(self):
        left, right = self.available, self.included
        enabled = (left.selectedItems(), right.selectedItems(), left.count(), right.count())
        for button, has_rows in zip(self.transfers, enabled):
            button.setEnabled(not self._busy and bool(has_rows))

    def _move_item(self, source, item):
        self._move(source, {item.text()})

    def _move_rows(self, source, visible):
        items = self._items(source) if visible else source.selectedItems()
        self._move(source, {item.text() for item in items})

    def _move(self, source, names):
        if self._busy or not names:
            return
        self._highlights[source].difference_update(names)
        if source is self.available:
            self._chosen.update(names)
        else:
            self._chosen.difference_update(names)
        self._render()


class BuildLog(QPlainTextEdit):
    LIMIT = 5000
    _errors = re.compile(r'^\s*(?:error:|fatal error:|build failed:|cmake error\b)|:\s*(?:fatal )?error:', re.I)
    _warnings = re.compile(r'^\s*(?:warning:|cmake warning\b)|:\s*warning:', re.I)

    def __init__(self):
        super().__init__(readOnly=True, accessibleName='Build Log')
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setFixedPitch(True)
        self.setFont(font)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setMaximumBlockCount(self.LIMIT)
        self._normal = QTextCharFormat()
        self._warning = QTextCharFormat()
        self._warning.setForeground(QColor(theme.WARNING))
        self._error = QTextCharFormat()
        self._error.setForeground(QColor(theme.ERROR))
        self._timer = QTimer(self, singleShot=True, interval=16)
        self._timer.timeout.connect(self.flush)
        self._decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._lines = deque(maxlen=self.LIMIT)
        self._partial = ''
        self._skip_lf = False

    def start(self, command):
        self._timer.stop()
        self.clear()
        self._lines.clear()
        self._decoder.reset()
        self._partial = ''
        self._skip_lf = False
        self._append((command,))

    def feed(self, chunk):
        self._decode(chunk)
        if self._lines and not self._timer.isActive():
            self._timer.start()

    def _decode(self, chunk, *, final=False):
        text = self._decoder.decode(chunk, final=final)
        if text:
            if self._skip_lf and text.startswith('\n'):
                text = text[1:]
            self._skip_lf = text.endswith('\r')
            text = text.replace('\r\n', '\n').replace('\r', '\n')
            head, sep, tail = text.rpartition('\n')
            if sep:
                self._lines.extend((self._partial + head).split('\n'))
                self._partial = tail
            else:
                self._partial += tail

    def flush(self):
        if self._lines:
            self._append(self._lines)
            self._lines.clear()

    def finish(self, result, failed):
        self._timer.stop()
        self._decode(b'', final=True)
        if self._partial:
            self._lines.append(self._partial)
            self._partial = ''
        self.flush()
        self._append((result,), self._error if failed else self._normal)

    def _append(self, lines, override=None):
        bar = self.verticalScrollBar()
        follow = bar.value() >= bar.maximum()
        anchor = None if follow else QTextCursor(self.firstVisibleBlock())
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        selection = self.textCursor()
        end = None
        if selection.hasSelection() and selection.selectionEnd() == cursor.position():
            # Qt extends selections at an insertion point. Track the old end separately;
            # it moves back with evicted log blocks, but not forward with appended text.
            end = QTextCursor(cursor)
            end.setKeepPositionOnInsert(True)
        cursor.beginEditBlock()
        for line in lines:
            color = override
            if color is None:
                color = self._error if self._errors.search(line) else (
                    self._warning if self._warnings.search(line) else self._normal)
            cursor.insertText(line, color)
            cursor.insertBlock()
        cursor.endEditBlock()
        if end is not None:
            selection = self.textCursor()
            reverse = selection.position() < selection.anchor()
            start = selection.selectionStart()
            selection.setPosition(end.position() if reverse else start)
            selection.setPosition(start if reverse else end.position(), QTextCursor.MoveMode.KeepAnchor)
            horizontal = self.horizontalScrollBar()
            offset = horizontal.value()
            self.setTextCursor(selection)
            horizontal.setValue(offset)
        bar.setValue(bar.maximum() if follow else anchor.blockNumber())


class Builder(QMainWindow):
    operation_finished = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle('VerySlot2 — Builder')
        self.setMinimumSize(840, 620)
        self.resize(1240, 850)
        self._operation = None
        config = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericConfigLocation))
        config = config / 'veryslot2' / f'builder-{build.SYSTEM}.ini'
        self._preferences = QSettings(str(config), QSettings.Format.IniFormat, self)
        self._preferences.beginGroup(build.ROOT.as_posix())

        body = QWidget()
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(*(theme.PADDING,) * 4)
        self.splitter = QSplitter(Qt.Orientation.Vertical, childrenCollapsible=False, handleWidth=theme.HANDLE_WIDTH)
        layout.addWidget(self.splitter)

        top = QWidget()
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(theme.GAP)
        self.plugins = PluginPicker(build.available_plugins(build.ROOT),
                                    chosen=self._preferences.value('included', [], type=list),
                                    descending=self._preferences.value('descending', False, type=bool))
        self.settings = QFrame()
        self._create_settings()
        top_layout.addWidget(self.plugins, 57)
        top_layout.addWidget(self.settings, 43)
        self.splitter.addWidget(top)

        log_panel = QFrame(minimumHeight=120)
        log_layout = _panel(log_panel)
        self.log = BuildLog()
        self.status = QLabel('Ready')
        theme.status_tone(self.status, 'normal')
        log_layout.addLayout(self._title_row('Build Log', self.status))
        log_layout.addWidget(self.log, 1)
        self.splitter.addWidget(log_panel)
        self.splitter.setSizes([535, 288])
        self._restore_preferences()

        self.process = QProcess(self, processChannelMode=QProcess.ProcessChannelMode.MergedChannels)
        self.process.setStandardInputFile(QProcess.nullDevice())
        self.process.readyReadStandardOutput.connect(self._read_output)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)

    @property
    def busy(self):
        return self._operation is not None

    @staticmethod
    def _title_row(title, aside):
        row = QHBoxLayout()
        row.addWidget(_heading(title))
        row.addStretch()
        row.addWidget(aside)
        return row

    @staticmethod
    def _combo(values, *, editable=False):
        combo = theme.ComboBox(editable=editable)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.addItems(values)
        if editable:
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.setCompleter(None)
        return combo

    def _create_settings(self):
        layout = _panel(self.settings)
        layout.addLayout(self._title_row('Build Settings', _heading(f'{build.SYSTEM.capitalize()} · x64', 'muted')))
        form = QGridLayout()
        form.setSpacing(theme.GAP)
        form.setColumnStretch(1, 1)
        self.build_type = self._combo(['RelWithDebInfo', 'Release'])
        self.jobs = self._combo(['Auto', '1', '2', '4', '8', '16'], editable=True)
        self.work = self._combo(['portable/build', 'local'], editable=True)
        self.qt_kit = self._combo(['Auto-detect', *cached_qt_prefixes()], editable=True)
        self.work_browse = self._browse_button('Build Directory', self.work)
        self.qt_browse = self._browse_button('Qt Kit', self.qt_kit)
        self.output = QLineEdit(placeholderText=build.output_dir().relative_to(build.ROOT).as_posix())
        self.output_browse = self._browse_button('Output Directory', self.output)
        self._preference_combos = {
            'buildType': self.build_type, 'jobs': self.jobs, 'workDir': self.work, 'qtKit': self.qt_kit,
        }
        fields = (
            ('Build Type', self.build_type, None), ('Jobs', self.jobs, None),
            ('Build Directory', self.work, self.work_browse), ('Qt Kit', self.qt_kit, self.qt_browse),
            ('Output Directory', self.output, self.output_browse),
        )
        for i, (title, field, browse) in enumerate(fields):
            row = i * 2
            if i:
                form.setRowStretch(row - 1, 1)
            label = QLabel(title)
            label.setBuddy(field)
            field.setAccessibleName(title)
            form.addWidget(label, row, 0)
            form.addWidget(field, row, 1, 1, 1 if browse else 2)
            if browse:
                form.addWidget(browse, row, 2)
        layout.addLayout(form, 5)
        warning = _heading('The output directory will be replaced during deployment.', 'warning')
        warning.setWordWrap(True)
        layout.addWidget(warning)
        actions = QGridLayout()
        actions.setSpacing(theme.GAP)
        actions.setColumnStretch(0, 1)
        actions.setColumnStretch(1, 1)
        buttons = []
        for row, (operation, (label, _, _)) in enumerate(OPERATIONS.items()):
            button = QPushButton(label)
            if operation in CLEANUP:
                button.setIcon(theme.icon('trash'))
            if operation is Operation.BUILD_DEPLOY:
                button.setProperty('primary', True)
            button.clicked.connect(partial(self._request, operation))
            actions.addWidget(button, row // 2, row % 2, 1, 2 if operation is Operation.BUILD_DEPLOY else 1)
            buttons.append(button)
        (self.clean_build_button, self.clean_deploy_button, self.configure_button,
         self.check_button, self.build_button) = buttons
        self.run_button = QPushButton('Run VerySlot2')
        self.run_button.clicked.connect(self._run_app)
        actions.addWidget(self.run_button, 3, 0, 1, 2)
        self.action_buttons = (*buttons, self.run_button)
        layout.addLayout(actions)
        layout.addStretch(2)

    def _restore_preferences(self):
        preferences = self._preferences
        for key, combo in self._preference_combos.items():
            text = preferences.value(key, combo.currentText(), type=str)
            index = combo.findText(text)
            if index >= 0:
                combo.setCurrentIndex(index)
            elif combo.isEditable():
                combo.setEditText(text)
        self.output.setText(preferences.value('deployDir', '', type=str))
        for key, restore in (('geometry', self.restoreGeometry), ('splitter', self.splitter.restoreState)):
            value = preferences.value(key)
            if isinstance(value, QByteArray):
                restore(value)

    def _save_preferences(self):
        preferences = self._preferences
        for key, combo in self._preference_combos.items():
            preferences.setValue(key, combo.currentText())
        preferences.setValue('deployDir', self.output.text())
        preferences.setValue('included', sorted(self.plugins.chosen()))
        preferences.setValue('descending', self.plugins.descending)
        preferences.setValue('geometry', self.saveGeometry())
        preferences.setValue('splitter', self.splitter.saveState())
        preferences.sync()
        if preferences.status() == QSettings.Status.AccessError:
            self._message('Builder Settings', f'Could not save settings:\n{preferences.fileName()}',
                          QMessageBox.Icon.Warning).exec()

    def _browse_button(self, title, field):
        button = _icon_button('folder', f'Browse {title}')
        button.clicked.connect(partial(self._browse, title, field))
        return button

    def _browse(self, title, field):
        current = (field.text() if field is self.output else field.currentText()).strip()
        if field is self.work:
            try:
                start = build.resolve_work_dir(current, cwd=build.ROOT)
            except (OSError, RuntimeError, ValueError):
                # Older Python raises RuntimeError for symlink loops.
                start = build.ROOT
        elif field is self.output:
            start = build.ROOT / current if current else build.output_dir()
        else:
            start = build.ROOT if current in ('Auto-detect', '') else build.ROOT / current
        directory = QFileDialog.getExistingDirectory(self, title, str(start),
                                                     QFileDialog.Option.DontUseNativeDialog |
                                                     QFileDialog.Option.ShowDirsOnly)
        if directory:
            if field is self.output:
                field.setText(directory)
            else:
                field.setEditText(directory)

    def _message(self, title, text, icon=QMessageBox.Icon.Information):
        return QMessageBox(icon, title, text, parent=self, textFormat=Qt.TextFormat.PlainText)

    def _request(self, operation):
        if self.busy:
            return
        label, _, _ = OPERATIONS[operation]
        if operation in CLEANUP:
            try:
                path, args = prepare_cleanup(operation, work_dir=self.work.currentText(),
                                             deploy_dir=self.output.text())
            except (OSError, ValueError, RuntimeError) as error:
                self._message(label, str(error), QMessageBox.Icon.Warning).exec()
                return
            confirm = self._message(label, f'{CLEANUP[operation]}\n{path}', QMessageBox.Icon.Warning)
            delete = confirm.addButton('Delete', QMessageBox.ButtonRole.DestructiveRole)
            cancel = confirm.addButton(QMessageBox.StandardButton.Cancel)
            confirm.setDefaultButton(cancel)
            confirm.setEscapeButton(cancel)
            confirm.exec()
            if confirm.clickedButton() is not delete:
                return
        else:
            settings = BuildSettings(self.build_type.currentText(), self.jobs.currentText(),
                                     self.work.currentText(), self.qt_kit.currentText(),
                                     self.output.text(), self.plugins.chosen())
            try:
                args = command_args(operation, settings)
            except ValueError as error:
                self._message('Build Settings', str(error), QMessageBox.Icon.Warning).exec()
                return
        self._start(operation, args)

    def _run_app(self):
        if self.busy:
            return
        value = self.output.text().strip()
        try:
            output = build.output_dir(build.ROOT / value if value else None)
            program = output / ('VerySlot2' + build.EXE)
            if not program.is_file():
                message = f'Application not found:\n{program}\n\nRun Build & Deploy first.'
            elif QProcess.startDetached(str(program), [], str(output))[0]:
                return
            else:
                message = f'Could not start the application:\n{program}'
        except (OSError, ValueError, RuntimeError) as error:
            message = str(error)
        self._message(self.run_button.text(), message, QMessageBox.Icon.Warning).exec()

    def _set_busy(self, busy):
        self.plugins.set_busy(busy)
        self.settings.setEnabled(not busy)

    def _start(self, operation, args):
        self._operation = operation
        self._set_busy(True)
        self.status.setText(OPERATIONS[operation][1])
        theme.status_tone(self.status, 'pending')
        invocation = [sys.executable, '-u', str(build.HERE / 'build.py'), *args]
        self.log.start(subprocess.list2cmdline(invocation) if build.WINDOWS else shlex.join(invocation))
        self.process.setWorkingDirectory(str(build.ROOT))
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONIOENCODING', 'utf-8')
        self.process.setProcessEnvironment(environment)
        self.process.start(invocation[0], invocation[1:])

    def _read_output(self):
        self.log.feed(self.process.readAllStandardOutput().data())

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.log.feed(f'Error: {self.process.errorString()}\n'.encode('utf-8'))
            self._finish('Could not start builder', failed=True)

    def _process_finished(self, exit_code, exit_status):
        if exit_status == QProcess.ExitStatus.CrashExit:
            self._finish('Builder crashed', failed=True)
        elif exit_code:
            self._finish(f'Failed (exit code {exit_code})', failed=True)
        elif self._operation is not None:
            self._finish(OPERATIONS[self._operation][2], failed=False)

    def _finish(self, result, *, failed):
        operation = self._operation
        if operation is None:
            return
        self._read_output()
        self.log.finish(result, failed)
        if operation is Operation.CONFIGURE and not failed:
            current = self.qt_kit.currentText()
            self.qt_kit.clear()
            self.qt_kit.addItems(['Auto-detect', *cached_qt_prefixes()])
            self.qt_kit.setEditText(current)
        self.status.setText(result)
        theme.status_tone(self.status, 'error' if failed else 'normal')
        self._operation = None
        self._set_busy(False)
        self.operation_finished.emit()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            self._message('VerySlot2 — Builder', 'Wait for the current operation to finish.').exec()
        else:
            self._save_preferences()
            super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    theme.apply_theme(app)
    window = Builder()
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
