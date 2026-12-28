"""Per-user tools for portable/build.py. Only prepare() may install software."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile

WINDOWS = sys.platform == 'win32'
SYSTEM = 'windows' if WINDOWS else 'linux'
QT_VERSION = '5.15.2'


def home():
    if WINDOWS:
        base = os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local'
    else:
        base = os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache'
    return Path(base).resolve() / 'veryslot2' / SYSTEM


def load_cache():
    file = home() / 'config.json'
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        raise ValueError(f'Cannot read {file}; run init to rebuild it') from exc

    def absolute(value):
        return isinstance(value, str) and Path(value).is_absolute()

    if not (isinstance(data, dict) and ('qt' not in data or absolute(data['qt']))
            and isinstance(data.get('paths', []), list) and all(map(absolute, data.get('paths', [])))
            and isinstance(data.get('kits', []), list)
            and all(isinstance(k, dict) and absolute(k.get('prefix')) for k in data.get('kits', []))):
        raise ValueError(f'Invalid paths in {file}; run init to rebuild it')
    return data


def save_cache(data):
    directory = home()
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
        tmp.write(json.dumps(data, indent=2, ensure_ascii=False).encode('utf-8'))
    file = Path(tmp.name)
    try:
        file.replace(directory / 'config.json')
    finally:
        file.unlink(missing_ok=True)


def activate(paths):
    dirs = [str(p) for p in paths if Path(p).is_dir()]
    if dirs:
        dirs.extend(os.get_exec_path())
        os.environ['PATH'] = os.pathsep.join(dict.fromkeys(dirs))


def compatible(tool, version):
    if tool == 'conan':
        return bool(re.search(r'\b2\.\d+\.', version))
    if tool == 'cmake':
        match = re.search(r'cmake version (\d+)\.(\d+)', version)
        return bool(match and tuple(map(int, match.groups())) >= (3, 24))
    return bool(version.strip())


def _version(exe, option='--version'):
    try:
        return subprocess.check_output([exe, option], text=True, stderr=subprocess.DEVNULL,
                                       timeout=20).strip()
    except (OSError, subprocess.SubprocessError):
        return ''


def _pip(packages):
    root = home() / 'venv'
    python = root / ('Scripts/python.exe' if WINDOWS else 'bin/python')
    # Failed ensurepip on Debian leaves a Python executable but no pip.
    if not python.is_file() or not (python.parent / ('pip.exe' if WINDOWS else 'pip')).is_file():
        try:
            subprocess.run([sys.executable, '-m', 'venv', root], check=True)
        except subprocess.CalledProcessError as exc:
            hint = '' if WINDOWS else ' On Ubuntu: sudo apt install python3-venv'
            raise RuntimeError(f'Cannot create {root}.{hint}') from exc
    subprocess.run([python, '-m', 'pip', 'install', *packages], check=True, cwd=home())
    activate([python.parent])
    return python


def _mingw(directories):
    for directory in directories:
        compiler = directory / 'g++.exe'
        if (compiler.is_file() and _version(compiler, '-dumpfullversion').startswith('8.1.')
                and _version(compiler, '-dumpmachine') == 'x86_64-w64-mingw32'
                and all((directory / (name + '.exe')).is_file()
                        for name in ('gcc', 'objdump', 'strip', 'windres'))):
            return directory
    return None


def prepare(qt, paths):
    """Reuse installed tools before downloading missing components into our cache."""
    root = home()
    sdk = root / 'Qt'
    scripts = root / 'venv' / ('Scripts' if WINDOWS else 'bin')
    download_qt = qt is None
    if download_qt:
        qt = sdk / QT_VERSION / ('mingw81_64' if WINDOWS else 'gcc_64')
    tools = qt.parent.parent / 'Tools'
    user_scripts = sysconfig.get_path('scripts', scheme=sysconfig.get_preferred_scheme('user'))
    candidates = [Path(p) for p in paths] + [scripts, Path(sysconfig.get_path('scripts')),
                                            Path(user_scripts), tools / 'CMake/bin', tools / 'Ninja']
    candidates.extend(Path(p.strip('"')) for p in os.get_exec_path() if p)
    directories = list(dict.fromkeys(p.resolve() for p in candidates if p.is_dir()))
    if WINDOWS:
        compiler = _mingw([tools / 'mingw810_64/bin', sdk / 'Tools/mingw810_64/bin', *directories])
    else:
        missing = [t for t in ('gcc', 'g++', 'objdump', 'strip') if not shutil.which(t)]
        if missing:
            raise RuntimeError(f'Missing: {", ".join(missing)}. On Ubuntu: sudo apt install build-essential binutils')

    packages = {'cmake': 'cmake>=3.24,<4', 'ninja': 'ninja', 'conan': 'conan>=2,<3'}
    if not WINDOWS:
        packages['patchelf'] = 'patchelf'
    selected = []
    missing = []
    for name, package in packages.items():
        for directory in directories:
            exe = directory / (name + '.exe' if WINDOWS else name)
            if exe.is_file() and compatible(name, _version(exe)):
                selected.append(directory)
                break
        else:
            missing.append(package)

    if download_qt or (WINDOWS and not compiler):
        missing.append('aqtinstall>=3,<4')
    if missing:
        python = _pip(missing)
        selected.insert(0, python.parent)
        aqt = [python, '-m', 'aqt']
        if download_qt:
            arch = 'win64_mingw81' if WINDOWS else 'gcc_64'
            runtime = ['x86_64', 'd3dcompiler_47', 'opengl32sw'] if WINDOWS else ['icu']
            try:
                subprocess.run([*aqt, 'install-qt', SYSTEM, 'desktop', QT_VERSION, arch, '-O', sdk,
                                '--archives', 'qtbase', 'qttools', 'qtsvg', 'qtserialbus', 'qtserialport',
                                *runtime], check=True, cwd=root)
            except subprocess.CalledProcessError as exc:
                raise RuntimeError(f'Qt installation failed in {sdk}. See aqt output above. '
                                   'Run init again after resolving the error; installed kits will be rechecked.') from exc
        if WINDOWS and not compiler:
            subprocess.run([*aqt, 'install-tool', 'windows', 'desktop', 'tools_mingw',
                            'qt.tools.win64_mingw810', '-O', sdk], check=True, cwd=root)
            compiler = _mingw([sdk / 'Tools/mingw810_64/bin'])
            if not compiler:
                raise RuntimeError(f'Cannot find MinGW 8.1 x64 under {sdk}')
    if WINDOWS:
        selected.insert(0, compiler)
    paths = list(dict.fromkeys(map(str, selected)))
    activate(paths)
    return qt, paths
