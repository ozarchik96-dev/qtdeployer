"""Find native Qt kits without depending on the compiler or build tools."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

WINDOWS = sys.platform == 'win32'
MODULES = ('Qt5', 'Qt5Core', 'Qt5Gui', 'Qt5Widgets', 'Qt5Network', 'Qt5Svg',
           'Qt5PrintSupport', 'Qt5LinguistTools')


@dataclass(frozen=True)
class Kit:
    prefix: Path
    version: str
    error: str = ''


def query_qt(qmake: str | Path) -> dict[str, str]:
    try:
        output = subprocess.check_output([qmake, '-query'], text=True, timeout=5,
                                         stderr=subprocess.PIPE)
    except (OSError, subprocess.SubprocessError, UnicodeError) as error:
        raise RuntimeError(f'{qmake}: {error}') from error
    qt = dict(line.split(':', 1) for line in output.splitlines() if ':' in line)
    if not qt.get('QT_VERSION'):
        raise RuntimeError(f'{qmake}: -query did not report QT_VERSION')
    return qt


def _x64(library):
    with library.open('rb') as stream:
        if WINDOWS:
            header = stream.read(64)
            if not header.startswith(b'MZ') or len(header) < 64:
                return False
            stream.seek(int.from_bytes(header[60:64], 'little'))
            return stream.read(6) == b'PE\0\0\x64\x86'
        header = stream.read(20)
        return header.startswith(b'\x7fELF\x02\x01') and header[18:20] == b'\x3e\0'


def validate_qt(qt, extra_modules=()):
    if not re.fullmatch(r'5\.15\.\d+', qt['QT_VERSION']):
        raise RuntimeError(f'Expected Qt 5.15.x, got {qt["QT_VERSION"]}')
    spec = qt.get('QMAKE_XSPEC') or qt.get('QMAKE_SPEC', '')
    if WINDOWS and spec != 'win32-g++':
        raise RuntimeError(f'Expected MinGW Qt, got {spec}')
    if not WINDOWS and spec not in ('linux-g++', 'linux-g++-64'):
        raise RuntimeError(f'Expected Linux GCC Qt, got {spec}')
    for key in ('QT_INSTALL_LIBS', 'QT_INSTALL_BINS', 'QT_INSTALL_PLUGINS'):
        if not qt.get(key):
            raise RuntimeError(f'qmake did not report {key}')
    libs = Path(qt['QT_INSTALL_LIBS'])
    cmake = libs / 'cmake'
    missing = [m for m in (*MODULES, *extra_modules) if not (cmake / m / (m + 'Config.cmake')).is_file()]
    if missing:
        raise RuntimeError(f'Missing Qt development modules in {cmake}: {", ".join(missing)}. See README.md.')
    core = Path(qt['QT_INSTALL_BINS']) / 'Qt5Core.dll' if WINDOWS else libs / 'libQt5Core.so.5'
    if not core.is_file():
        raise RuntimeError(f'Missing Qt library: {core}')
    if not _x64(core):
        raise RuntimeError(f'Not an x86-64 Qt library: {core}')
    return cmake, core, Path(qt['QT_INSTALL_PLUGINS'])


def _paths(key):
    return (Path(p.strip('"')) for p in os.environ.get(key, '').split(os.pathsep) if p)


def _prefix_bins(prefix):
    yield prefix / 'bin'
    # Distribution packages may share /usr but ship separate qmake executables.
    if not WINDOWS and prefix == Path('/usr'):
        for pattern in ('lib/qt[56]/bin', 'lib64/qt[56]/bin', 'lib/*-linux-*/qt[56]/bin'):
            yield from prefix.glob(pattern)


def _root_bins(root):
    yield from _prefix_bins(root)
    for pattern in ('*/bin', '*.*/*/bin', '[Qq]t*/*.*/*/bin'):
        yield from root.glob(pattern)


def _system_bins():
    if WINDOWS:
        bases = [Path(f'{drive}:/') for drive in 'CDEF']
        bases.extend(Path(os.environ[k]) for k in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')
                     if os.environ.get(k))
    else:
        for prefix in (Path('/usr'), Path('/usr/local')):
            yield from _prefix_bins(prefix)
        bases = [Path('/opt'), Path('/usr/local')]
    for base in bases:
        for root in base.glob('[Qq]t*'):
            yield from _root_bins(root)


def _creator_bins(home):
    if WINDOWS:
        configs = [Path(os.environ[k]) for k in ('APPDATA', 'LOCALAPPDATA') if os.environ.get(k)]
    else:
        configs = [Path(os.environ.get('XDG_CONFIG_HOME', home / '.config'))]
    for config in configs:
        try:
            xml = ET.parse(config / 'QtProject/qtcreator/qtversion.xml')
        except (OSError, ET.ParseError):
            continue
        for node in xml.iter('value'):
            if node.get('key') == 'QMakePath' and node.text:
                path = Path(node.text.strip())
                if path.is_absolute():
                    yield path.parent


def _bins(roots, cached):
    for prefix in cached:
        yield from _prefix_bins(prefix)
    yield from _paths('PATH')
    for key in ('QTDIR', 'CMAKE_PREFIX_PATH'):
        for prefix in _paths(key):
            yield from _prefix_bins(prefix)
    for config in _paths('Qt5_DIR'):
        if config.parent.name == 'cmake':
            lib = config.parent.parent
            yield from _prefix_bins(lib.parent if lib.name in ('lib', 'lib64') else lib.parent.parent)
    home = Path.home()
    yield from _creator_bins(home)
    for root in roots:
        yield from _root_bins(root)
    for base in (home, home / '.local', home / 'opt'):
        for root in base.glob('[Qq]t*'):
            yield from _root_bins(root)
    yield from _system_bins()


def _inspect(bins, extra_modules=()):
    seen = set()
    for directory in bins:
        directory = directory.absolute()
        if directory in seen:
            continue
        seen.add(directory)
        for name in ('qmake', 'qmake-qt5', 'qmake5', 'qmake6', 'qmake-qt6'):
            qmake = directory / (name + '.exe' if WINDOWS else name)
            if not qmake.is_file():
                continue
            # Do not resolve qmake symlinks: qtchooser uses argv[0].
            prefix = directory.parent
            qt = {}
            try:
                qt = query_qt(qmake)
                prefix = Path(qt.get('QT_INSTALL_PREFIX') or prefix).resolve()
                validate_qt(qt, extra_modules)
            except (RuntimeError, OSError) as error:
                yield Kit(prefix, qt.get('QT_VERSION', ''), str(error)), qt
            else:
                yield Kit(prefix, qt['QT_VERSION']), qt


def qt_for_prefix(prefix: Path | None, extra_modules=()) -> dict[str, str]:
    """Use only the requested prefix, or search PATH when none was selected."""
    bins = _prefix_bins(prefix.resolve()) if prefix else _paths('PATH')
    errors = []
    for kit, qt in _inspect(bins, extra_modules):
        if not kit.error:
            return qt
        errors.append(kit.error)
    reason = '; '.join(errors) or f'qmake not found in {prefix or "PATH"}'
    raise RuntimeError(f'{reason}. Specify --qt or run init.')


def discover(roots, cached) -> list[Kit]:
    kits = {}
    for kit, _ in _inspect(_bins(roots, cached)):
        key = kit.prefix, kit.version
        if key not in kits or kits[key].error:
            kits[key] = kit
    return list(kits.values())
