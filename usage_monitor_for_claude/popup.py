"""
Popup Window
=============

Dark-themed HTML popup window showing account info and usage bars.
Uses a borderless ``NSPanel`` hosting a ``WKWebView`` for smooth CSS
transitions and flexible layout.

The popup assets (``popup.html``/``popup.js``/``popup.css``) come from
the Windows original: they talk to a ``window.pywebview.api`` bridge,
which an injected document-start user script recreates on top of
WebKit's script message handler (the same ``window.webkit.messageHandlers``
API the Linux port uses on WebKitGTK).

The popup opens right below the menu bar icon, closes on Escape, on a
click outside or when it loses key focus - unless pinned.  Holding the
mouse down on the header bar moves it; the dropped position is
remembered for the next popup.

Geometry is in Cocoa screen points with a bottom-left origin.  Positions
are tracked as ``(x, top)`` - the left edge and the *top* edge - so a
height change grows the popup downwards while its header stays put.
"""
from __future__ import annotations

import json
import math
import threading
import time
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__, cocoa, state
from .claude_cli import CHANGELOG_URL, find_installations
from .formatting import divider_positions, elapsed_pct, expand_popup_fields, field_period, format_credits, popup_label, time_until
from .i18n import T
from .settings import (
    BAR_BG, BAR_COLOR_LEVELS, BAR_DIVIDER, BAR_FG, BAR_FG_WARN, BAR_MARKER, BG,
    COMPACT_HIDE, FG, FG_DIM, FG_HEADING, FG_LINK, POPUP_FIELDS,
)

try:
    import objc
    from AppKit import NSApplication, NSColor, NSEvent, NSPanel, NSScreen
    from Foundation import NSURL, NSMakeRect, NSObject
    from WebKit import WKUserScript, WKWebView, WKWebViewConfiguration
except Exception:  # PyObjC unavailable (headless import, other platform)
    objc = None
    NSApplication = None
    NSColor = None
    NSEvent = None
    NSPanel = None
    NSScreen = None
    NSURL = None
    NSMakeRect = None
    NSObject = None
    WKUserScript = None
    WKWebView = None
    WKWebViewConfiguration = None

# Resolved: in the PyInstaller bundle the data folder may be reached
# through a symlink, and WKWebView checks file access against real paths.
_POPUP_DIR = (Path(__file__).parent / 'popup').resolve()

# AppKit / WebKit constants, kept as literals so the module imports
# without PyObjC.
_STYLE_BORDERLESS = 0
_STYLE_NONACTIVATING_PANEL = 1 << 7
_BACKING_BUFFERED = 2
_STATUS_WINDOW_LEVEL = 25
_COLLECTION_CAN_JOIN_ALL_SPACES = 1 << 0
_COLLECTION_FULLSCREEN_AUXILIARY = 1 << 8
_VIEW_WIDTH_SIZABLE = 1 << 1
_VIEW_HEIGHT_SIZABLE = 1 << 4
_EVENT_MASK_LEFT_MOUSE_DOWN = 1 << 1
_EVENT_MASK_RIGHT_MOUSE_DOWN = 1 << 3
_INJECT_AT_DOCUMENT_START = 0
_KEY_CODE_ESCAPE = 53

# Margin between the popup and the screen edges, points.
_MARGIN = 8
# Gap between the menu bar icon and the popup's top edge, points.
_ANCHOR_GAP = 4
# Corner radius matching native macOS popovers, points.
_CORNER_RADIUS = 10.0

# Bridge methods JavaScript may invoke; anything else is ignored.
_BRIDGE_METHODS = frozenset({'close', 'open_url', 'set_pinned', 'begin_drag', 'drag', 'end_drag', 'report_height'})

# Injected at document-start so upstream popup.js finds the pywebview
# bridge it was written against.  Calls post a JSON envelope to the
# 'bridge' message handler and return a Promise settled from Python.
_BRIDGE_SCRIPT = """
(function () {
    if (window.pywebview) { return; }
    var nextId = 1;
    var pending = {};
    function invoke(method, args) {
        return new Promise(function (resolve, reject) {
            var id = nextId++;
            pending[id] = { resolve: resolve, reject: reject };
            window.webkit.messageHandlers.bridge.postMessage(
                JSON.stringify({ id: id, method: method, args: args }));
        });
    }
    window.__bridgeSettle = function (id, ok, value) {
        var entry = pending[id];
        if (!entry) { return; }
        delete pending[id];
        (ok ? entry.resolve : entry.reject)(value);
    };
    var api = {};
    ['close', 'open_url', 'set_pinned', 'begin_drag', 'drag', 'end_drag',
     'report_height'].forEach(function (name) {
        api[name] = function () {
            return invoke(name, Array.prototype.slice.call(arguments));
        };
    });
    window.pywebview = { api: api };
})();
"""

__all__ = ['UsagePopup']

if TYPE_CHECKING:
    from .app import UsageMonitorForClaude
    from .cache import CacheSnapshot


def _parse_hex_color(value: str) -> tuple[float, float, float] | None:
    """Parse ``#rgb``/``#rrggbb`` into 0-1 RGB floats, or None."""
    text = (value or '').strip().lstrip('#')
    if len(text) == 3:
        text = ''.join(char * 2 for char in text)
    if len(text) != 6:
        return None
    try:
        return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Data helpers
# ---------------------------------------------------------------------------

def _bar_fill_color(pct: float) -> str | None:
    """Return the ``bar_color_levels`` CSS fill color for *pct*, or None.

    None when no levels are configured - the popup then keeps the exact
    ``bar_fg``/``bar_fg_warn`` behavior.  With levels configured every
    bar gets an explicit color (the base ``bar_fg`` below the lowest
    threshold), superseding the warn fill switch - the levels are a
    superset of that signal.
    """
    if not BAR_COLOR_LEVELS:
        return None

    color = BAR_FG
    for threshold, level_color in BAR_COLOR_LEVELS:  # sorted by threshold
        if pct >= threshold:
            color = level_color
    return color


def _usage_entries(usage: dict[str, Any]) -> list[tuple[str, dict[str, Any] | None, int | None, str]]:
    """Return ``(label, data, period, field)`` tuples from the given usage data.

    The raw *field* name is included so the popup can hide individual bars
    by field name when the pinned compact view is configured.
    """
    fields = expand_popup_fields(POPUP_FIELDS, usage)
    return [(popup_label(key), usage.get(key), field_period(key), key) for key in fields]


def _snapshot_to_dict(
    snap: CacheSnapshot, installations: list[dict[str, str]] | None = None, next_poll_time: float | None = None,
) -> dict[str, Any]:
    """Convert a CacheSnapshot to a JSON-serializable dict for the popup JS.

    Parameters
    ----------
    snap : CacheSnapshot
        Immutable snapshot of the cache state.
    installations : list or None
        Pre-computed installation list, or None to detect now.
    next_poll_time : float or None
        Unix timestamp of the next scheduled API poll.
    """
    # Profile - truthiness check (not `is not None`): hides the account section when the API
    # returns an empty or incomplete response, instead of rendering empty Email/Plan fields.
    profile = None
    if snap.profile:
        account = snap.profile.get('account') or {}
        org = snap.profile.get('organization') or {}
        profile = {
            'email': account.get('email', ''),
            'plan': org.get('organization_type', '').replace('_', ' ').title(),
        }

    # Usage bars
    usage = []
    if snap.usage:
        for label, entry, period, field in _usage_entries(snap.usage):
            if not entry or entry.get('utilization') is None:
                continue
            pct = entry.get('utilization', 0) or 0
            resets_at = entry.get('resets_at', '')
            time_pct = elapsed_pct(resets_at, period) if period else None
            warn = pct >= 100 or (time_pct is not None and pct > time_pct)
            marker_rel = max(0.0, min(1.0, time_pct / 100)) if time_pct is not None else None

            usage.append({
                'key': field,
                'label': label,
                'pct_text': f'{pct:.0f}%',
                'fill_pct': max(0.0, min(1.0, pct / 100)),
                'warn': warn,
                'fill_color': _bar_fill_color(pct),
                'reset_text': time_until(resets_at) if resets_at else '',
                'dividers': divider_positions(resets_at, period) if period else [],
                'marker_rel': marker_rel,
            })

    # Extra usage
    extra = None
    if snap.usage:
        extra_data = snap.usage.get('extra_usage')
        if extra_data and extra_data.get('is_enabled'):
            used = extra_data.get('used_credits')
            if used is not None:
                limit = extra_data.get('monthly_limit', 0) or 0
                currency = extra_data.get('currency')
                decimal_places = extra_data.get('decimal_places')
                if limit > 0:
                    pct = used / limit * 100
                    extra = {
                        'has_limit': True,
                        'pct_text': f'{pct:.0f}%',
                        'fill_pct': max(0.0, min(1.0, pct / 100)),
                        'fill_color': _bar_fill_color(pct),
                        'spent_text': T['extra_usage_spent'].format(
                            used=format_credits(used, currency, decimal_places),
                            limit=format_credits(limit, currency, decimal_places),
                        ),
                    }
                else:
                    # No monthly cap (e.g. uncapped pay-as-you-go credits) - show
                    # what has been spent without a percentage bar to imply a limit.
                    extra = {
                        'has_limit': False,
                        'pct_text': '',
                        'fill_pct': 0.0,
                        'fill_color': None,
                        'spent_text': T['extra_usage_spent_no_limit'].format(
                            used=format_credits(used, currency, decimal_places),
                        ),
                    }

    # Installations
    if installations is None:
        installations = [{'name': i.name, 'version': i.version} for i in find_installations()]

    # Status - pass raw timestamps for JS live timer; fallback text for initial load
    if not snap.usage:
        if snap.last_error:
            status: dict[str, Any] = {'text': snap.last_error[:120], 'is_error': True}
        else:
            status = {'text': T['status_refreshing'], 'is_error': False, 'refreshing': True}
    else:
        status = {
            'last_success_time': snap.last_success_time,
            'next_poll_time': next_poll_time,
            'refreshing': snap.refreshing,
            'error': snap.last_error[:120] if snap.last_error else None,
        }

    return {
        'profile': profile,
        'usage': usage,
        'extra': extra,
        'installations': installations,
        'status': status,
    }


def _init_config(snap: CacheSnapshot, next_poll_time: float | None = None) -> dict[str, Any]:
    """Build the config object passed to JS ``init()`` after the page loads."""
    return {
        'colors': {
            'bg': BG, 'fg': FG, 'fg_dim': FG_DIM, 'fg_heading': FG_HEADING, 'fg_link': FG_LINK,
            'bar_bg': BAR_BG, 'bar_fg': BAR_FG, 'bar_fg_warn': BAR_FG_WARN, 'bar_divider': BAR_DIVIDER, 'bar_marker': BAR_MARKER,
        },
        't': {
            'title': T['popup_title'], 'account': T['account'], 'email': T['email'], 'plan': T['plan'],
            'usage': T['usage'], 'extra_usage': T['extra_usage'],
            'claude_code': T['claude_code'], 'changelog': T['changelog'],
            'pin_popup': T['pin_popup'], 'unpin_popup': T['unpin_popup'],
            'status_updated_s': T['status_updated_s'], 'status_updated': T['status_updated'],
            'status_next_update': T['status_next_update'], 'status_refreshing': T['status_refreshing'],
            'duration_hm': T['duration_hm'], 'duration_m': T['duration_m'], 'duration_s': T['duration_s'],
        },
        'app_version': __version__,
        'compact_hide': COMPACT_HIDE,
        'data': _snapshot_to_dict(snap, next_poll_time=next_poll_time),
    }


# ---------------------------------------------------------------------------
# JS-callable API
# ---------------------------------------------------------------------------

class _PopupApi:
    """Methods exposed to JavaScript via the injected pywebview-style bridge."""

    def __init__(self, popup: UsagePopup) -> None:
        self._popup = popup

    def close(self) -> None:
        self._popup._close()

    def open_url(self) -> None:
        webbrowser.open(CHANGELOG_URL)

    def set_pinned(self, pinned: bool) -> bool:
        return self._popup._set_pinned(pinned)

    def begin_drag(self) -> bool:
        return self._popup._begin_drag()

    def drag(self) -> bool:
        return self._popup._drag()

    def end_drag(self) -> None:
        self._popup._end_drag()

    def report_height(self, height: int) -> None:
        """Called by JS ResizeObserver when content height changes.

        ``height`` is in CSS pixels; it is converted to the window points
        AppKit sizes windows in before any geometry work, so everything
        below this point speaks a single unit.

        Bridge calls are serialized on the AppKit main thread in production,
        but the geometry lock still guards the whole check-resize-show
        sequence so the contract (no interleaved stale resize, single
        show) holds for any caller thread.
        """
        if not height:
            return

        popup = self._popup
        window_height = popup._to_window_pixels(height)
        with popup._geometry_lock:
            if window_height == popup._last_height:
                return
            popup._last_height = window_height
            popup._resize_and_position(window_height)
            if not popup._shown:
                popup._show_window()



# ---------------------------------------------------------------------------
# Objective-C glue
# ---------------------------------------------------------------------------

def _protocols(*names: str) -> list:
    """Resolve protocol objects by name, skipping any the runtime lacks."""
    found = []
    for name in names:
        try:
            found.append(objc.protocolNamed(name))
        except Exception:
            pass
    return found


if NSPanel is not None and NSObject is not None:
    class _PopupPanel(NSPanel):
        """Borderless panel that can still take key focus (for Escape)."""

        def canBecomeKeyWindow(self):
            return True

        def canBecomeMainWindow(self):
            return False

        def cancelOperation_(self, _sender):
            owner = getattr(self, '_um_owner', None)
            if owner is not None:
                owner._on_escape()

        def keyDown_(self, event):
            if event.keyCode() == _KEY_CODE_ESCAPE:
                owner = getattr(self, '_um_owner', None)
                if owner is not None:
                    owner._on_escape()
                return
            objc.super(_PopupPanel, self).keyDown_(event)

    class _PopupDelegate(
        NSObject,
        protocols=_protocols('NSWindowDelegate', 'WKNavigationDelegate', 'WKScriptMessageHandler'),
    ):
        """Window, navigation and script-message delegate forwarding to Python."""

        def initWithOwner_(self, owner):
            self = objc.super(_PopupDelegate, self).init()
            if self is None:
                return None
            self._owner = owner
            return self

        def windowDidBecomeKey_(self, _notification):
            self._owner._on_focus_in()

        def windowDidResignKey_(self, _notification):
            self._owner._on_focus_out()

        def windowWillClose_(self, _notification):
            self._owner._on_window_destroyed()

        def webView_didFinishNavigation_(self, _webview, _navigation):
            self._owner._on_load_changed()

        def userContentController_didReceiveScriptMessage_(self, _controller, message):
            self._owner._on_bridge_message(message)
else:
    _PopupPanel = None
    _PopupDelegate = None


# ---------------------------------------------------------------------------
# Popup window
# ---------------------------------------------------------------------------

class UsagePopup:
    """Dark-themed HTML popup window showing account info and usage bars."""

    # Design width and placeholder height, in CSS pixels - which WKWebView
    # renders as one point each, so they double as window points.
    WIDTH = 340
    _CHECK_MS = 2000
    _INITIAL_HEIGHT = 400

    # Seconds after showing in which a focus loss is ignored: activating an
    # accessory app can bounce key status once while the panel appears.
    _FOCUS_GRACE = 0.3

    def __init__(self, app: UsageMonitorForClaude) -> None:
        """Create and display a popup window with usage details.

        Blocks the calling thread until the window is closed.  Requires
        the AppKit run loop to be running on the main thread; the window
        itself is built there via :func:`cocoa.on_main`.

        Parameters
        ----------
        app : UsageMonitorForClaude
            Parent application providing ``cache`` for data access.
        """
        self.app = app
        self._running = True
        self._pinned = False
        # True once a header drag moved the popup this session - the popup
        # then stays where the user put it on height changes.
        self._moved_by_drag = False
        self._dragging = False
        self._drag_offset = (0.0, 0.0)
        self._last_drag_target: tuple[int, int] | None = None
        self._closed = threading.Event()
        # WKWebView renders one CSS pixel as one point at any zoom level the
        # user picked in System Settings, so no DPI conversion is needed.
        self._css_scale = 1.0
        # Serializes the resize/show geometry path.
        self._geometry_lock = threading.Lock()
        # 0 means "no height reported yet": the first ResizeObserver report
        # must always count as a change so the window gets positioned and shown.
        self._last_height = 0
        self._shown = False
        self._had_focus = False
        self._shown_at = 0.0
        # Position (x, top) saved when a previous popup was dragged; restored
        # on the first placement when it still touches a screen.
        self._saved_position = state.load_popup_position()
        self._restored = False
        self._window: Any = None
        self._webview: Any = None
        self._delegate: Any = None
        self._click_monitor: Any = None
        self._anchor: tuple[float, float, float, float] | None = None
        snap = app.cache.snapshot
        self._last_version = snap.version

        self._api = _PopupApi(self)

        if not cocoa.AVAILABLE or WKWebView is None or _PopupPanel is None:
            self._closed.set()
            return

        app._current_popup = self
        try:
            cocoa.on_main(self._build_window)
            self._closed.wait()
        finally:
            if getattr(app, '_current_popup', None) is self:
                app._current_popup = None

    # Window construction (main thread)

    def _build_window(self) -> None:
        """Create the panel and its web view on the main thread."""
        try:
            self._anchor = self._anchor_frame()
            width = self._window_width()
            height = self._to_window_pixels(self._INITIAL_HEIGHT)
            rect = NSMakeRect(0, 0, width, height)

            delegate = _PopupDelegate.alloc().initWithOwner_(self)

            config = WKWebViewConfiguration.alloc().init()
            controller = config.userContentController()
            controller.addUserScript_(WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
                _BRIDGE_SCRIPT, _INJECT_AT_DOCUMENT_START, True,
            ))
            controller.addScriptMessageHandler_name_(delegate, 'bridge')

            webview = WKWebView.alloc().initWithFrame_configuration_(rect, config)
            webview.setNavigationDelegate_(delegate)
            webview.setAutoresizingMask_(_VIEW_WIDTH_SIZABLE | _VIEW_HEIGHT_SIZABLE)
            try:
                # Transparent until the page paints its own background - no
                # white flash on the first frame.
                webview.setValue_forKey_(False, 'drawsBackground')
            except Exception:
                pass

            panel = _PopupPanel.alloc().initWithContentRect_styleMask_backing_defer_(
                rect, _STYLE_BORDERLESS | _STYLE_NONACTIVATING_PANEL, _BACKING_BUFFERED, False,
            )
            panel._um_owner = self
            panel.setLevel_(_STATUS_WINDOW_LEVEL)
            panel.setOpaque_(False)
            panel.setBackgroundColor_(NSColor.clearColor())
            panel.setHasShadow_(True)
            panel.setHidesOnDeactivate_(False)
            panel.setReleasedWhenClosed_(False)
            panel.setCollectionBehavior_(_COLLECTION_CAN_JOIN_ALL_SPACES | _COLLECTION_FULLSCREEN_AUXILIARY)
            panel.setDelegate_(delegate)

            # A layer-backed container clips the web view to rounded corners.
            container = panel.contentView()
            container.setWantsLayer_(True)
            layer = container.layer()
            if layer is not None:
                layer.setCornerRadius_(_CORNER_RADIUS)
                layer.setMasksToBounds_(True)
                rgb = _parse_hex_color(BG)
                if rgb is not None:
                    try:
                        layer.setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(*rgb, 1.0).CGColor())
                    except Exception:
                        pass  # cosmetic only: the page paints the same color
            webview.setFrame_(container.bounds())
            container.addSubview_(webview)

            self._delegate = delegate
            self._webview = webview
            self._window = panel

            # Kept off screen until the first height report positions it.
            html = NSURL.fileURLWithPath_(str(_POPUP_DIR / 'popup.html'))
            folder = NSURL.fileURLWithPath_isDirectory_(str(_POPUP_DIR), True)
            webview.loadFileURL_allowingReadAccessToURL_(html, folder)
        except Exception:
            self._close()

    def _on_load_changed(self, *_args: Any) -> None:
        """Inject the init config once the page finished loading."""
        config = _init_config(self.app.cache.snapshot, next_poll_time=self.app._next_poll_time)
        try:
            self._evaluate_js(f'init({json.dumps(config)})')
        except Exception:
            pass

    # Bridge plumbing

    def _on_bridge_message(self, message: Any) -> None:
        """Dispatch one JS bridge call and settle its Promise."""
        try:
            payload = json.loads(self._message_text(message))
            method = payload.get('method', '')
            args = payload.get('args') or []
            call_id = payload.get('id')
        except Exception:
            return

        ok = True
        result: Any = None
        try:
            if method in _BRIDGE_METHODS:
                result = getattr(self._api, method)(*args)
        except Exception:
            ok = False

        if call_id is None:
            return
        try:
            self._evaluate_js(f'window.__bridgeSettle({json.dumps(call_id)}, {json.dumps(ok)}, {json.dumps(result)})')
        except Exception:
            pass

    @staticmethod
    def _message_text(message: Any) -> str:
        """Extract the JSON string from a ``WKScriptMessage`` (or a plain string)."""
        body = getattr(message, 'body', None)
        if callable(body):
            return str(body())
        return str(message)

    def _evaluate_js(self, script: str) -> None:
        """Schedule *script* on the popup page (any thread).

        Raises when the window is already gone so callers with retry
        logic (the update loop) can react.
        """
        if self._window is None:
            raise RuntimeError('popup window is not available')
        cocoa.on_main(self._run_js, script)

    def _run_js(self, script: str) -> None:
        webview = self._webview
        if webview is None:
            return
        try:
            webview.evaluateJavaScript_completionHandler_(script, None)
        except Exception:
            pass

    # Dismissal

    def _on_focus_in(self) -> None:
        if self._shown:
            self._had_focus = True

    def _on_focus_out(self) -> None:
        """Close on focus loss unless pinned (or mid-drag on the header)."""
        if not self._shown or self._pinned or self._dragging:
            return
        if time.monotonic() - self._shown_at < self._FOCUS_GRACE:
            return
        self._close()

    def _on_outside_click(self, _event: Any = None) -> None:
        """Close on a click in another app unless pinned."""
        if self._shown and not self._pinned and not self._dragging:
            self._close()

    def _on_escape(self) -> None:
        """Close on Escape unless pinned."""
        if self._shown and not self._pinned:
            self._close()

    def _on_window_destroyed(self) -> None:
        self._window = None
        self._webview = None
        self._running = False
        self._closed.set()

    def _close(self) -> None:
        self._running = False
        if self._window is not None:
            cocoa.on_main(self._destroy_window)
        self._closed.set()

    def _destroy_window(self) -> None:
        window, self._window = self._window, None
        webview, self._webview = self._webview, None
        monitor, self._click_monitor = self._click_monitor, None
        if monitor is not None:
            try:
                NSEvent.removeMonitor_(monitor)
            except Exception:
                pass
        if webview is not None:
            try:
                # The content controller retains its handler - drop it, or
                # every popup ever opened would stay alive.
                webview.configuration().userContentController().removeScriptMessageHandlerForName_('bridge')
                webview.setNavigationDelegate_(None)
                webview.stopLoading_(None)
            except Exception:
                pass
        if window is not None:
            try:
                window.setDelegate_(None)
                window.orderOut_(None)
                window.close()
            except Exception:
                pass
        self._delegate = None

    # Pin & drag

    def _set_pinned(self, pinned: bool) -> bool:
        self._pinned = bool(pinned)
        return self._pinned

    def _begin_drag(self) -> bool:
        """Anchor the pointer to the window for a header drag.

        Records the offset between the pointer and the window's top-left
        corner; each drag step then computes the absolute position from
        the current pointer, so out-of-order calls converge instead of
        accumulating drift.
        """
        if self._window is None:
            return False

        pointer_x, pointer_y = self._pointer_position()
        win_x, win_top = self._window_top_left()
        self._drag_offset = (pointer_x - win_x, pointer_y - win_top)
        self._last_drag_target = None
        self._dragging = True
        return True

    def _drag(self) -> bool:
        """Reposition the popup so the pointer keeps its initial grab offset."""
        if self._window is None:
            return False
        # JS enables dragging optimistically on mousedown and may deliver a
        # drag step whose begin_drag message was not settled yet.
        if not self._dragging and not self._begin_drag():
            return False

        pointer_x, pointer_y = self._pointer_position()
        target = (round(pointer_x - self._drag_offset[0]), round(pointer_y - self._drag_offset[1]))
        self._window.setFrameTopLeftPoint_(target)
        self._last_drag_target = target
        self._moved_by_drag = True
        return True

    def _end_drag(self) -> None:
        """End a header drag and remember where the popup was dropped.

        A drag that never moved (a plain header click) saves nothing.
        Saving is best-effort - the state store is silent on failure.
        """
        was_dragging, self._dragging = self._dragging, False
        target, self._last_drag_target = self._last_drag_target, None
        if not was_dragging or target is None:
            return
        state.save_popup_position(*target)

    # Geometry (Cocoa points, bottom-left origin; positions are (x, top))

    @staticmethod
    def _pointer_position() -> tuple[float, float]:
        """Return the pointer position in Cocoa screen coordinates."""
        point = NSEvent.mouseLocation()
        return point.x, point.y

    def _window_top_left(self) -> tuple[float, float]:
        frame = self._window.frame()
        return frame.origin.x, frame.origin.y + frame.size.height

    def _set_frame(self, x: float, top: float, width: int, height: int) -> None:
        self._window.setFrame_display_(NSMakeRect(x, top - height, width, height), True)

    def _anchor_frame(self) -> tuple[float, float, float, float] | None:
        """Return the menu bar icon's screen frame, when the tray exposes it."""
        getter = getattr(getattr(self.app, 'icon', None), 'anchor_frame', None)
        if not callable(getter):
            return None
        try:
            frame = getter()
        except Exception:
            return None
        return tuple(frame) if frame else None  # type: ignore[return-value]

    @staticmethod
    def _screens() -> list[tuple[tuple[float, float, float, float], tuple[float, float, float, float]]]:
        """Return ``(frame, visible_frame)`` for every screen."""
        result = []
        for screen in NSScreen.screens() or []:
            frame, visible = screen.frame(), screen.visibleFrame()
            result.append((
                (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height),
                (visible.origin.x, visible.origin.y, visible.size.width, visible.size.height),
            ))
        return result

    def _monitor_workareas(self) -> list[tuple[float, float, float, float]]:
        """Return every screen's usable area (menu bar and Dock excluded)."""
        return [visible for _frame, visible in self._screens()]

    def _tray_position(self, width: int, height: int) -> tuple[int, int]:
        """Return the ``(x, top)`` placement right below the menu bar icon.

        Centered under the icon and clamped into its screen; without an
        icon frame (hidden icon, no screens) the popup goes to the top
        right corner of the main screen, where menu bar extras live.
        """
        screens = self._screens()
        if not screens:
            return 0, height

        anchor = self._anchor
        if anchor is not None:
            ax, ay, aw, ah = anchor
            center_x, center_y = ax + aw / 2, ay + ah / 2
            visible = screens[0][1]
            for frame, candidate in screens:
                fx, fy, fw, fh = frame
                if fx <= center_x < fx + fw and fy <= center_y < fy + fh:
                    visible = candidate
                    break
            vx, vy, vw, vh = visible
            x = center_x - width / 2
            x = max(vx + _MARGIN, min(x, vx + vw - width - _MARGIN))
            top = min(ay - _ANCHOR_GAP, vy + vh)
            return int(round(x)), int(round(top))

        vx, vy, vw, vh = screens[0][1]
        return int(round(vx + vw - width - _MARGIN)), int(round(vy + vh - _ANCHOR_GAP))

    def _clamp_into_workarea(self, x: float, top: float, width: int, height: int) -> tuple[int, int] | None:
        """Clamp the popup rectangle fully into the screen it overlaps most.

        Returns None when it touches no screen's usable area (e.g. a
        position saved on a since-disconnected display) - the caller then
        falls back to the placement below the menu bar icon.
        """
        bottom = top - height
        best = None
        best_overlap = 0.0
        try:
            for area_x, area_y, area_w, area_h in self._monitor_workareas():
                overlap_w = min(x + width, area_x + area_w) - max(x, area_x)
                overlap_h = min(top, area_y + area_h) - max(bottom, area_y)
                if overlap_w > 0 and overlap_h > 0 and overlap_w * overlap_h > best_overlap:
                    best_overlap = overlap_w * overlap_h
                    best = (area_x, area_y, area_w, area_h)
        except Exception:
            return None

        if best is None:
            return None
        area_x, area_y, area_w, area_h = best
        clamped_x = max(area_x, min(x, area_x + area_w - width))
        clamped_bottom = max(area_y, min(bottom, area_y + area_h - height))
        return int(round(clamped_x)), int(round(clamped_bottom + height))

    def _to_window_pixels(self, css_pixels: int) -> int:
        """Convert a CSS-pixel length into window points (rounded up)."""
        return max(1, math.ceil(css_pixels * self._css_scale))

    def _window_width(self) -> int:
        """Return the popup width in points."""
        return self._to_window_pixels(self.WIDTH)

    def _resize_and_position(self, height: int) -> None:
        """Resize the window and place it below the menu bar icon.

        The first placement prefers the position saved when a previous
        popup was dragged, clamped into its screen; a saved position that
        touches no screen falls back to the spot below the icon.  A popup
        the user dragged this session keeps its top-left corner where it
        was dropped, and a restored one is only pulled back when a new
        height would overflow the screen.
        """
        width = self._window_width()

        if self._moved_by_drag:
            x, top = self._window_top_left()
            self._set_frame(x, top, width, height)
            return

        if not self._shown and self._saved_position is not None:
            placed = self._clamp_into_workarea(*self._saved_position, width, height)
            if placed is not None:
                self._restored = True
                self._set_frame(*placed, width, height)
                return
            self._saved_position = None  # off-screen: icon placement for this open

        if self._restored:
            x, top = self._window_top_left()
            clamped = self._clamp_into_workarea(x, top, width, height) or (x, top)
            self._set_frame(*clamped, width, height)
            return

        x, top = self._tray_position(width, height)
        self._set_frame(x, top, width, height)

    def _show_window(self) -> None:
        """Make the popup visible after the first resize positioned it."""
        self._shown = True
        self._shown_at = time.monotonic()
        cocoa.on_main(self._present_window)
        threading.Thread(target=self._update_loop, daemon=True).start()

    def _present_window(self) -> None:
        window = self._window
        if window is None:
            return
        try:
            app = NSApplication.sharedApplication()
            # Activating the accessory app makes the panel key, so Escape
            # reaches it and switching to another app resigns key status.
            if app.respondsToSelector_('activate'):
                app.activate()
            else:
                app.activateIgnoringOtherApps_(True)
            window.makeKeyAndOrderFront_(None)
        except Exception:
            pass

        if self._click_monitor is None:
            try:
                self._click_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                    _EVENT_MASK_LEFT_MOUSE_DOWN | _EVENT_MASK_RIGHT_MOUSE_DOWN, self._on_outside_click,
                )
            except Exception:
                self._click_monitor = None

    # Live updates

    def _update_loop(self) -> None:
        """Poll for data changes and push updates to the popup."""
        cached_installations = [{'name': i.name, 'version': i.version} for i in find_installations()]
        last_next_poll_time = self.app._next_poll_time
        while self._running:
            time.sleep(self._CHECK_MS / 1000)
            if not self._running:
                break
            try:
                snap = self.app.cache.snapshot
                next_poll_time = self.app._next_poll_time
                if snap.version == self._last_version and next_poll_time == last_next_poll_time:
                    continue
                if snap.version != self._last_version:
                    cached_installations = [{'name': i.name, 'version': i.version} for i in find_installations()]
                data = _snapshot_to_dict(snap, installations=cached_installations, next_poll_time=next_poll_time)
                self._evaluate_js(f'updateData({json.dumps(data)})')
                # Commit the markers only after a successful push, so a failed
                # update is retried on the next tick.
                self._last_version = snap.version
                last_next_poll_time = next_poll_time
            except Exception:
                # A transient failure must not end the update stream - a
                # pinned popup can live for days.
                continue
