"""Translate desktop builder settings into CLI operations without Qt."""

import os
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

import build


class Operation(Enum):
    CONFIGURE = auto()
    CHECK = auto()
    BUILD_DEPLOY = auto()
    CLEAN_BUILD = auto()
    CLEAN_DEPLOY = auto()


@dataclass(frozen=True)
class BuildSettings:
    build_type: str
    jobs: str
    work_dir: str
    qt_kit: str
    deploy_dir: str
    plugins: tuple[str, ...]


def _append_path(args, option, path):
    if path.startswith('-'):
        args.append(f'{option}={path}')
    else:
        args.extend((option, path))


def command_args(operation: Operation, settings: BuildSettings) -> list[str]:
    args = {
        Operation.CONFIGURE: ['init'],
        Operation.CHECK: ['--check'],
        Operation.BUILD_DEPLOY: [],
    }[operation]
    kit = settings.qt_kit.strip()
    if kit and kit != 'Auto-detect':
        _append_path(args, '--qt', kit)
    if operation is Operation.CONFIGURE:
        return args

    args.extend(('--build-type', settings.build_type))
    work = settings.work_dir.strip()
    if work:
        _append_path(args, '--work-dir', work)
    jobs = settings.jobs.strip()
    if jobs and jobs != 'Auto':
        try:
            count = int(jobs) if jobs.isascii() and jobs.isdecimal() else 0
        except ValueError:
            count = 0
        if count < 1:
            raise ValueError('Enter a positive job count or Auto.')
        args.extend(('--jobs', str(count)))
    deploy = settings.deploy_dir.strip()
    if operation is Operation.BUILD_DEPLOY and deploy:
        _append_path(args, '--deploy-dir', deploy)
    if settings.plugins:
        args.extend(('--plugins', *sorted(settings.plugins)))
    return args


def prepare_cleanup(operation: Operation, *, work_dir: str, deploy_dir: str) -> tuple[Path, list[str]]:
    if operation is Operation.CLEAN_BUILD:
        path = build.resolve_work_dir(work_dir.strip(), cwd=build.ROOT, for_cleanup=True)
        return path, ['clean', 'build', '--work-dir', str(path)]
    if operation is Operation.CLEAN_DEPLOY:
        deploy = deploy_dir.strip()
        path = build.validate_cleanup_output(build.ROOT / deploy if deploy else None)
        return path, ['clean', 'deploy', '--deploy-dir', str(path)]
    raise ValueError('Choose a cleanup operation.')


def cached_qt_prefixes() -> list[str]:
    try:
        cache = build.toolchain.load_cache()
    except (OSError, ValueError):
        return []
    prefixes = [kit['prefix'] for kit in cache.get('kits', []) if not kit.get('error')]
    if 'qt' in cache:
        prefixes.append(cache['qt'])
    unique = {}
    for value in sorted(prefixes, key=lambda text: (text.casefold(), text)):
        unique.setdefault(Path(os.path.normpath(value)), value)
    return list(unique.values())
