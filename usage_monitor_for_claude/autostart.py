"""
Autostart
==========

Manages "start at login" through a per-user LaunchAgent property list
in ``~/Library/LaunchAgents``.  launchd reads the file at the next
login and starts the app with ``RunAtLoad``; nothing is loaded into the
current session, so toggling the option never starts a second instance.

Each monitor instance (one per Claude config directory) uses its own
label and file name and stores its ``--config-dir`` in the arguments.
"""
from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path

from .instance_id import config_dir_suffix, effective_config_dir, is_default_config_dir

__all__ = ['AUTOSTART_BASE_NAME', 'AUTOSTART_LABEL', 'autostart_file_path', 'is_autostart_enabled', 'set_autostart', 'sync_autostart_path']

AUTOSTART_BASE_NAME = 'usage-monitor-for-claude'
AUTOSTART_LABEL = 'io.github.usage-monitor-for-claude'


def _launch_agents_dir() -> Path:
    """Return the per-user LaunchAgents directory."""
    return Path.home() / 'Library' / 'LaunchAgents'


def _label() -> str:
    """Return the launchd label of this instance."""
    return f'{AUTOSTART_LABEL}{config_dir_suffix()}'


def autostart_file_path() -> Path:
    """Return the per-instance LaunchAgent plist path."""
    return _launch_agents_dir() / f'{_label()}.plist'


def _app_bundle() -> Path | None:
    """Return the enclosing ``.app`` bundle of a frozen build, or None."""
    if not getattr(sys, 'frozen', False):
        return None
    for parent in Path(sys.executable).resolve().parents:
        if parent.suffix == '.app':
            return parent
    return None


def _program_arguments() -> list[str]:
    """Return the launch command for this installation.

    A bundled app is started through ``open -a`` on its bundle, which
    keeps working after the user moves the app and lets LaunchServices
    handle it like a Finder launch.  Running from source stores the
    interpreter with ``-m``.
    """
    bundle = _app_bundle()
    if bundle is not None:
        args = ['/usr/bin/open', '-g', '-a', str(bundle)]
        extra = [] if is_default_config_dir() else [f'--config-dir={effective_config_dir()}']
        if extra:
            args += ['--args', *extra]
        return args

    if getattr(sys, 'frozen', False):
        args = [sys.executable]
    else:
        args = [sys.executable, '-m', 'usage_monitor_for_claude']
    if not is_default_config_dir():
        args.append(f'--config-dir={effective_config_dir()}')
    return args


def _source_root() -> str | None:
    """Return the directory holding the package when running from source."""
    if getattr(sys, 'frozen', False):
        return None
    return str(Path(__file__).resolve().parent.parent)


def _agent() -> dict:
    """Return the LaunchAgent dictionary for this instance."""
    agent: dict = {
        'Label': _label(),
        'ProgramArguments': _program_arguments(),
        'RunAtLoad': True,
        'ProcessType': 'Interactive',
        'LimitLoadToSessionType': 'Aqua',
    }
    root = _source_root()
    if root is not None:
        # The package is not installed into site-packages when run from a
        # checkout; launchd starts with an empty environment.
        agent['EnvironmentVariables'] = {'PYTHONPATH': root}
        agent['WorkingDirectory'] = root
    return agent


def _stored_agent(path: Path) -> dict | None:
    """Return the LaunchAgent dictionary stored in *path*, or ``None``."""
    try:
        with path.open('rb') as handle:
            data = plistlib.load(handle)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def is_autostart_enabled() -> bool:
    """Check whether the app is registered to start at login.

    Returns
    -------
    bool
        ``True`` if this instance's LaunchAgent exists and is not
        marked ``Disabled``.
    """
    data = _stored_agent(autostart_file_path())
    if data is None:
        return False
    return not bool(data.get('Disabled', False))


def set_autostart(enable: bool) -> None:
    """Create or remove the LaunchAgent plist.

    Parameters
    ----------
    enable : bool
        ``True`` to register autostart, ``False`` to remove it.
    """
    path = autostart_file_path()
    if enable:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.plist.tmp')
        with tmp.open('wb') as handle:
            plistlib.dump(_agent(), handle)
        os.replace(tmp, path)
    else:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def sync_autostart_path() -> None:
    """Rewrite the LaunchAgent if the app has been moved.

    Compares the stored ``ProgramArguments`` with the current expected
    ones and silently rewrites the file when they differ.  An agent the
    user disabled is left alone.
    """
    path = autostart_file_path()
    data = _stored_agent(path)
    if data is None or data.get('Disabled'):
        return

    if data.get('ProgramArguments') != _program_arguments():
        set_autostart(True)
