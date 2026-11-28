"""
Notifications
==============

macOS notifications through AppleScript's ``display notification``
(``osascript``), with stderr as the last-resort fallback.

``osascript`` needs no entitlement, signing identity or permission
prompt, and works for an unsigned app as well as when running from
source.  The notification is attributed to "Script Editor" in
Notification Center; allow notifications for it in System Settings >
Notifications if none appear.

Text is passed as ``osascript`` arguments, never spliced into the
script, so quotes in a message cannot break or inject AppleScript.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import threading

__all__ = ['init', 'notify']

_OSASCRIPT = '/usr/bin/osascript'

_DEFAULT_APP_NAME = 'Usage Monitor for Claude'

_SCRIPT = (
    'on run argv',
    'display notification (item 2 of argv) with title (item 1 of argv) subtitle (item 3 of argv)',
    'end run',
)

_app_name = _DEFAULT_APP_NAME
_available = False


def init(app_name: str) -> bool:
    """Prepare notifications under *app_name* (shown as the subtitle).

    Safe to call more than once.  Failure is not fatal - ``notify``
    falls back to stderr.

    Returns
    -------
    bool
        True when ``osascript`` is available.
    """
    global _app_name, _available
    _app_name = app_name or _DEFAULT_APP_NAME
    _available = sys.platform == 'darwin' and shutil.which(_OSASCRIPT) is not None
    return _available


def notify(title: str, message: str) -> None:
    """Show a notification without blocking the caller."""
    if not _available and not init(_app_name):
        print(f'[notification] {title}: {message}', file=sys.stderr)
        return

    # osascript takes a few hundred milliseconds to start; never make the
    # poll loop wait for it.
    threading.Thread(target=_display, args=(title, message), daemon=True).start()


def _display(title: str, message: str) -> None:
    command = [_OSASCRIPT]
    for line in _SCRIPT:
        command += ['-e', line]
    command += [title or _app_name, message, _app_name if title else '']
    try:
        proc = subprocess.run(
            command, timeout=10,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if proc.returncode == 0:
            return
    except Exception:
        pass
    print(f'[notification] {title}: {message}', file=sys.stderr)
