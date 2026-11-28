"""
Dialogs
========

Minimal modal dialogs for startup-time errors and questions.

Uses AppleScript's ``display dialog`` through ``osascript``: it works
from any thread and before the AppKit run loop exists (settings are
validated at import time, crashes are reported from the poll thread),
which ``NSAlert`` - main thread only - cannot.  Degrades gracefully:
``show_error`` falls back to stderr and ``ask_yes_no`` answers
``False`` (fail closed).

Text is passed as ``osascript`` arguments, never spliced into the
script, so quotes or backslashes in a message cannot break or inject
AppleScript.

Kept free of package imports so every other module can use it without
import cycles.
"""
from __future__ import annotations

import shutil
import subprocess
import sys

__all__ = ['ask_yes_no', 'show_error']

_OSASCRIPT = '/usr/bin/osascript'

# A modal dialog may legitimately stay open for a long time, but a hung
# osascript must not block the calling thread forever.
_DIALOG_TIMEOUT = 600

_ERROR_SCRIPT = (
    'on run argv',
    'display dialog (item 1 of argv) with title (item 2 of argv) '
    'buttons {"OK"} default button "OK" with icon stop',
    'end run',
)

_QUESTION_SCRIPT = (
    'on run argv',
    'set answer to button returned of (display dialog (item 1 of argv) with title (item 2 of argv) '
    'buttons {(item 4 of argv), (item 3 of argv)} default button (item 4 of argv) '
    'cancel button (item 4 of argv) with icon caution)',
    'return answer',
    'end run',
)

_YES = 'Yes'
_NO = 'No'


def _osascript() -> str | None:
    """Return the ``osascript`` path, or None when it is unavailable."""
    if sys.platform != 'darwin':
        return None
    return _OSASCRIPT if shutil.which(_OSASCRIPT) else None


def _run(script: tuple[str, ...], *args: str) -> subprocess.CompletedProcess[str] | None:
    osascript = _osascript()
    if osascript is None:
        return None
    command = [osascript]
    for line in script:
        command += ['-e', line]
    command += list(args)
    try:
        return subprocess.run(
            command, capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=_DIALOG_TIMEOUT,
        )
    except Exception:
        return None


def show_error(title: str, message: str) -> None:
    """Show a modal error dialog, or print to stderr when that is impossible.

    Parameters
    ----------
    title : str
        Dialog window title.
    message : str
        Error text to display.
    """
    proc = _run(_ERROR_SCRIPT, message, title)
    if proc is None or proc.returncode != 0:
        print(f'{title}: {message}', file=sys.stderr)


def ask_yes_no(title: str, message: str) -> bool:
    """Ask a yes/no question via a modal dialog.

    Returns
    -------
    bool
        ``True`` only when the user clicked Yes.  Without a dialog (or on
        any failure) the answer is ``False`` - the safe default for
        destructive questions like replacing a running instance.
    """
    proc = _run(_QUESTION_SCRIPT, message, title, _YES, _NO)
    if proc is None or proc.returncode != 0:
        return False
    return proc.stdout.strip() == _YES
