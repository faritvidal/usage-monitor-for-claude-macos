"""
Verbose Diagnostics
====================

Collects and prints system and runtime diagnostics when the app is
launched with ``--verbose``.  Helps users diagnose startup failures
without needing to instrument a Python installation.
"""
from __future__ import annotations

import importlib.metadata
import locale
import os
import platform
import sys
from pathlib import Path

__all__ = ['setup_console', 'print_startup_diagnostics', 'print_runtime_diagnostics']

def setup_console() -> bool:
    """Ensure diagnostics are visible.

    Run the bundled binary from Terminal to see them, e.g.
    ``"/Applications/Usage Monitor for Claude.app/Contents/MacOS/Usage Monitor for Claude" --verbose``;
    stdout/stderr are then attached to the terminal, so this is a no-op
    kept for API compatibility with the entry point.
    """
    return True


def _section(title: str) -> None:
    """Print a section header."""
    print(f'\n  {title}')
    print(f'  {"-" * len(title)}')


def _row(label: str, value: str, indent: int = 4) -> None:
    """Print a key-value row with aligned columns."""
    print(f'{" " * indent}{label + ":":<22s} {value}')


def _package_version(name: str) -> str:
    """Get installed package version, or 'not found'."""
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return 'not found'


def _macos_version() -> str:
    """Return the macOS product version, e.g. ``'14.5'``."""
    version = platform.mac_ver()[0]
    return f'macOS {version}' if version else 'unknown'


def _runtime_versions() -> list[tuple[str, str]]:
    """Collect PyObjC framework versions."""
    rows: list[tuple[str, str]] = []
    try:
        import objc
        rows.append(('PyObjC', getattr(objc, '__version__', 'unknown')))
    except ImportError:
        return [('PyObjC', 'not found')]

    for label, module in (('AppKit', 'AppKit'), ('WebKit', 'WebKit'), ('Quartz', 'Quartz')):
        try:
            __import__(module)
            rows.append((label, 'available'))
        except Exception:
            rows.append((label, 'not found'))
    return rows


def _redact_home(path_str: str) -> str:
    """Replace the user's home directory with ``~`` to avoid exposing the username.

    Boundary-aware, so a sibling directory whose name merely starts with
    the home path is not partially redacted.
    """
    home = str(Path.home())

    if path_str == home:
        return '~'
    if path_str.startswith(home + os.sep):
        return '~' + path_str[len(home):]

    return path_str


def _credentials_status() -> list[tuple[str, str]]:
    """Report where credentials were found (never reads their content)."""
    import subprocess

    from .api import keychain_service_names

    rows: list[tuple[str, str]] = []
    found_service = None
    for service in keychain_service_names():
        try:
            # Without -w only the item's attributes are printed - no secret.
            proc = subprocess.run(
                ['/usr/bin/security', 'find-generic-password', '-s', service],
                capture_output=True, timeout=5,
            )
        except Exception:
            break
        if proc.returncode == 0:
            found_service = service
            break
    rows.append(('Keychain', f'found ({found_service})' if found_service else f'NOT FOUND ({", ".join(keychain_service_names())})'))

    config_dir = Path(os.environ.get('CLAUDE_CONFIG_DIR', '')) if os.environ.get('CLAUDE_CONFIG_DIR') else Path.home() / '.claude'
    cred_path = config_dir / '.credentials.json'
    display_path = _redact_home(str(cred_path))
    rows.append(('File', f'found ({display_path})' if cred_path.exists() else f'not found ({display_path})'))
    return rows


def _cli_discovery() -> str:
    """Report the discovered Claude CLI path and whether it exists."""
    try:
        from .claude_cli import CLAUDE_CLI_PATH
    except Exception as exc:
        return f'error: {exc}'

    status = 'found' if CLAUDE_CLI_PATH.is_file() else 'NOT FOUND'
    return f'{status} ({_redact_home(str(CLAUDE_CLI_PATH))})'


def print_startup_diagnostics() -> None:
    """Print system and environment diagnostics before the UI starts."""
    from . import __version__

    print(f'\n  Usage Monitor for Claude v{__version__} - Verbose Mode')
    print(f'  {"=" * 48}')

    # System
    _section('System')
    _row('OS', _macos_version())
    _row('Kernel', f'{platform.system()} {platform.release()}')
    _row('Architecture', platform.machine())

    # Python
    _section('Python')
    _row('Version', sys.version.split()[0])
    _row('Executable', _redact_home(sys.executable))
    frozen = getattr(sys, 'frozen', False)
    _row('Frozen', str(frozen))
    if frozen:
        _row('Bundle dir', _redact_home(str(getattr(sys, '_MEIPASS', 'unknown'))))

    # Locale
    _section('Locale')
    sys_locale = locale.getlocale()
    _row('System locale', f'{sys_locale[0]}, {sys_locale[1]}' if sys_locale[0] else 'not set')
    _row('Filesystem encoding', sys.getfilesystemencoding())
    _row('Default encoding', sys.getdefaultencoding())
    _row('CLAUDE_CONFIG_DIR', _redact_home(os.environ.get('CLAUDE_CONFIG_DIR', '')) or '(not set)')

    # Runtimes
    _section('Runtimes')
    for label, version in _runtime_versions():
        _row(label, version)

    # Dependencies
    _section('Dependencies')
    for pkg in ('Pillow', 'requests'):
        _row(pkg, _package_version(pkg))

    # Credentials
    _section('Credentials')
    for label, value in _credentials_status():
        _row(label, value)

    # Claude CLI
    _section('Claude CLI')
    _row('Binary', _cli_discovery())

    print()


def print_runtime_diagnostics() -> None:
    """Print diagnostics that are only available after the GUI stack has loaded."""
    _section('Runtime (post-init)')

    try:
        from AppKit import NSScreen
        screens = NSScreen.screens() or []
        _row('Screens', str(len(screens)))
        for index, screen in enumerate(screens):
            frame = screen.frame()
            _row(f'Screen {index}', f'{frame.size.width:.0f}x{frame.size.height:.0f} @{screen.backingScaleFactor():.0f}x')
    except Exception as exc:
        _row('Screens', f'error: {exc}')

    print()
