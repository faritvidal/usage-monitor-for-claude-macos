"""
Idle Detection
===============

Detects user inactivity and screen lock state on macOS.

Idle time comes from Quartz Event Services
(``CGEventSourceSecondsSinceLastEventType``), called through ctypes on
the CoreGraphics framework - no extra dependency and no Accessibility
permission needed.  Lock state comes from the Quartz session dictionary
(``CGSSessionScreenIsLocked``) via PyObjC.

Both probes are best effort: when unavailable they degrade to "not
idle" / "not locked", and the failure is latched so the probe never
reruns.
"""
from __future__ import annotations

import ctypes
import sys

__all__ = ['get_idle_seconds', 'is_workstation_locked']

_COREGRAPHICS = '/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics'

# kCGEventSourceStateCombinedSessionState / kCGAnyInputEventType
_COMBINED_SESSION_STATE = 0
_ANY_INPUT_EVENT_TYPE = 0xFFFFFFFF

# The resolved CGEventSourceSecondsSinceLastEventType function once
# loaded, None before; _idle_unavailable latches a failed load.
_seconds_since_last_event = None
_idle_unavailable = False


def _init_idle() -> None:
    global _seconds_since_last_event, _idle_unavailable
    if _seconds_since_last_event is not None or _idle_unavailable:
        return
    if sys.platform != 'darwin':
        _idle_unavailable = True
        return
    try:
        cg = ctypes.CDLL(_COREGRAPHICS)
        func = cg.CGEventSourceSecondsSinceLastEventType
        func.argtypes = [ctypes.c_int32, ctypes.c_uint32]
        func.restype = ctypes.c_double
        _seconds_since_last_event = func
    except Exception:
        _idle_unavailable = True


def get_idle_seconds() -> float:
    """Return seconds since the last keyboard, mouse or trackpad input.

    Returns
    -------
    float
        Idle duration in seconds, or 0.0 when it cannot be determined.
    """
    _init_idle()
    if _seconds_since_last_event is None:
        return 0.0
    try:
        seconds = float(_seconds_since_last_event(_COMBINED_SESSION_STATE, _ANY_INPUT_EVENT_TYPE))
    except Exception:
        return 0.0
    return seconds if seconds > 0 else 0.0


# Quartz.CGSessionCopyCurrentDictionary once imported, None before;
# _lock_unavailable latches a failed import.
_session_dictionary = None
_lock_unavailable = False


def _get_session_dictionary_func():
    global _session_dictionary, _lock_unavailable
    if _session_dictionary is not None or _lock_unavailable:
        return _session_dictionary
    try:
        from Quartz import CGSessionCopyCurrentDictionary
        _session_dictionary = CGSessionCopyCurrentDictionary
    except Exception:
        _lock_unavailable = True
    return _session_dictionary


def is_workstation_locked() -> bool:
    """Return True if the screen is locked (or the login window is showing).

    Returns
    -------
    bool
        True if the session appears to be locked.
    """
    func = _get_session_dictionary_func()
    if func is None:
        return False
    try:
        session = func()
    except Exception:
        return False
    if not session:
        # No GUI session (e.g. fast user switching moved the user to the
        # background) - nobody is looking at the screen.
        return True
    try:
        if session.get('CGSSessionScreenIsLocked'):
            return True
        # Fast user switching: the session exists but is not on console.
        on_console = session.get('kCGSSessionOnConsoleKey')
        return on_console is not None and not bool(on_console)
    except Exception:
        return False
