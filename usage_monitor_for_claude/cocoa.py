"""
Cocoa Runtime
==============

Thin wrapper around the AppKit application object and its main run
loop, shared by the menu bar icon, the popup and the entry point.

AppKit must only be touched from the main thread.  The poll loop and
the popup's update loop run on worker threads, so every UI mutation
goes through :func:`on_main`, which queues the call on the main run
loop - the Cocoa counterpart of ``GLib.idle_add`` in the Linux port.

PyObjC is imported lazily and guarded: without it (e.g. running the
test suite on another platform) :data:`AVAILABLE` is ``False`` and
:func:`on_main` simply calls the function inline.
"""
from __future__ import annotations

import sys
from typing import Any, Callable

__all__ = ['AVAILABLE', 'init_app', 'is_main_thread', 'on_main', 'run_event_loop', 'stop_event_loop']

try:
    from AppKit import NSApplication, NSEvent
    from Foundation import NSThread
    from PyObjCTools import AppHelper
    AVAILABLE = True
except Exception:  # PyObjC missing (non-macOS test runs, broken install)
    NSApplication = None
    NSEvent = None
    NSThread = None
    AppHelper = None
    AVAILABLE = False

# NSApplicationActivationPolicyAccessory: no Dock icon, no app menu -
# the app lives only in the menu bar (LSUIElement does the same for the
# bundled .app; setting it here also covers running from source).
_ACTIVATION_POLICY_ACCESSORY = 1

# NSEventTypeApplicationDefined - a no-op event posted to wake the run
# loop so a pending stop() takes effect immediately.
_EVENT_APPLICATION_DEFINED = 15


def init_app() -> Any:
    """Create the shared ``NSApplication`` as a menu-bar-only (accessory) app."""
    if not AVAILABLE:
        return None
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(_ACTIVATION_POLICY_ACCESSORY)
    return app


def is_main_thread() -> bool:
    """Return True on the AppKit main thread (always True without PyObjC)."""
    if not AVAILABLE:
        return True
    return bool(NSThread.isMainThread())


def _safe_call(func: Callable, args: tuple) -> None:
    try:
        func(*args)
    except Exception:
        # A Python exception escaping into the Objective-C run loop would
        # abort the whole app - a failed UI update must not.
        if '--verbose' in sys.argv:
            import traceback
            traceback.print_exc()


def on_main(func: Callable, *args: Any) -> None:
    """Run *func(*args)* on the main run loop (any thread, never blocks).

    Without PyObjC the call happens inline, so headless code paths and
    tests behave synchronously.
    """
    if not AVAILABLE:
        func(*args)
        return
    AppHelper.callAfter(_safe_call, func, args)


def run_event_loop() -> None:
    """Run the AppKit main loop until :func:`stop_event_loop` is called.

    ``NSApp.run()`` is used instead of ``AppHelper.runEventLoop`` because
    the latter ends in ``NSApp.terminate_`` - which exits the process and
    would skip the restart logic in the entry point.
    """
    if not AVAILABLE:
        return
    NSApplication.sharedApplication().run()


def _stop_now() -> None:
    app = NSApplication.sharedApplication()
    app.stop_(None)
    # stop: only takes effect after the next event is processed - post a
    # dummy one so the loop returns right away.
    event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
        _EVENT_APPLICATION_DEFINED, (0.0, 0.0), 0, 0.0, 0, None, 0, 0, 0,
    )
    app.postEvent_atStart_(event, True)


def stop_event_loop() -> None:
    """Make :func:`run_event_loop` return (any thread)."""
    if not AVAILABLE:
        return
    on_main(_stop_now)
