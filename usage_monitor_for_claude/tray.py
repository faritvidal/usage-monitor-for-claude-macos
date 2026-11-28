"""
Tray
=====

Menu bar adapter on ``NSStatusItem``, exposing the same minimal surface
the Linux port's AppIndicator adapter offers: a settable PIL icon, a
title (tooltip), a static menu built from plain data, and notification
routing.

Left-click on the menu bar icon runs the menu's default entry (the
usage popup); right-click or Control-click opens the menu.  All AppKit
calls are marshalled to the main run loop via :func:`cocoa.on_main`, so
any thread may set ``icon``/``title``/``visible`` or call ``stop()``.
"""
from __future__ import annotations

import io
from typing import Any, Callable

from . import cocoa, notifications, tray_icon

__all__ = ['SEPARATOR', 'MenuItem', 'TrayIcon']

try:
    import objc
    from AppKit import NSApplication, NSImage, NSMenu, NSMenuItem, NSStatusBar
    from Foundation import NSData, NSObject
except Exception:  # PyObjC unavailable (headless import, other platform)
    objc = None
    NSApplication = None
    NSImage = None
    NSMenu = None
    NSMenuItem = None
    NSStatusBar = None
    NSData = None
    NSObject = None

# AppKit constants, kept as literals so the module imports without PyObjC.
_SQUARE_STATUS_ITEM_LENGTH = -2.0
_EVENT_MASK_LEFT_MOUSE_UP = 1 << 2
_EVENT_MASK_RIGHT_MOUSE_UP = 1 << 4
_EVENT_TYPE_RIGHT_MOUSE_UP = 4
_MODIFIER_FLAG_CONTROL = 1 << 18
_STATE_ON = 1
_STATE_OFF = 0

# Marker object for a menu separator row.
SEPARATOR = object()


class MenuItem:
    """One tray menu entry, described as plain data.

    Parameters
    ----------
    label : str
        Menu entry text.
    callback : callable or None
        Called without arguments on activation.  None for submenu roots.
    submenu : list or None
        Child ``MenuItem``/``SEPARATOR`` entries rendered as a submenu.
    checked : callable or None
        Zero-argument predicate rendering the entry as a check item whose
        state is re-evaluated every time the menu is opened.
    enabled : bool
        Whether the entry is clickable.
    visible : bool
        Whether the entry is shown at all.
    default : bool
        Marks the default action, triggered by a left-click on the icon.
    """

    def __init__(
        self, label: str, callback: Callable[[], Any] | None = None, *,
        submenu: list | None = None, checked: Callable[[], bool] | None = None,
        enabled: bool = True, visible: bool = True, default: bool = False,
    ) -> None:
        self.label = label
        self.callback = callback
        self.submenu = submenu
        self.checked = checked
        self.enabled = enabled
        self.visible = visible
        self.default = default


if NSObject is not None:
    class _ActionTarget(NSObject):
        """Objective-C target forwarding menu and button actions to Python."""

        def initWithOwner_callback_(self, owner, callback):
            self = objc.super(_ActionTarget, self).init()
            if self is None:
                return None
            self._owner = owner
            self._callback = callback
            return self

        def activate_(self, _sender):
            try:
                self._callback()
            except Exception:
                pass

        def statusClicked_(self, _sender):
            try:
                self._owner._on_status_click()
            except Exception:
                pass

        def menuWillOpen_(self, _menu):
            try:
                self._owner._on_menu_show()
            except Exception:
                pass
else:
    _ActionTarget = None


def _ns_image(image: Any, size: float) -> Any:
    """Convert a PIL image into an ``NSImage`` drawn at *size* points."""
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    raw = buffer.getvalue()
    data = NSData.dataWithBytes_length_(raw, len(raw))
    ns_image = NSImage.alloc().initWithData_(data)
    # The 64 px bitmap rendered at ~18 pt stays sharp on Retina displays.
    ns_image.setSize_((size, size))
    return ns_image


class TrayIcon:
    """``NSStatusItem`` menu bar icon with a data-driven menu.

    Parameters
    ----------
    name : str
        Identifier (kept for API parity with the Linux adapter).
    icon : PIL.Image.Image or None
        Initial icon image.
    title : str
        Initial tooltip text.
    menu : list or None
        ``MenuItem``/``SEPARATOR`` entries for the context menu.
    """

    def __init__(self, name: str, icon: Any = None, title: str = '', menu: list | None = None) -> None:
        self._name = name
        self._title = title
        self._icon_image = None
        self._visible = True
        self._status_item = None
        self._ns_menu = None
        self._default_callback: Callable[[], Any] | None = None
        self._check_syncers: list[Callable[[], None]] = []
        # Python-side owners of every Objective-C target: NSMenuItem and
        # NSButton hold their targets weakly, so they must be kept alive here.
        self._targets: list[Any] = []

        if cocoa.AVAILABLE and NSStatusBar is not None:
            # NSStatusItem must be created on the main thread; the app object
            # is constructed there by the entry point.
            self._status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(_SQUARE_STATUS_ITEM_LENGTH)
            button = self._status_item.button()
            click_target = _ActionTarget.alloc().initWithOwner_callback_(self, None)
            self._targets.append(click_target)
            button.setTarget_(click_target)
            button.setAction_('statusClicked:')
            button.sendActionOn_(_EVENT_MASK_LEFT_MOUSE_UP | _EVENT_MASK_RIGHT_MOUSE_UP)
            if title:
                button.setToolTip_(title)
        self._build_menu(menu or [])

        if icon is not None:
            self.icon = icon

    # Public surface used by the application

    @property
    def icon(self) -> Any:
        return self._icon_image

    @icon.setter
    def icon(self, image: Any) -> None:
        """Set the menu bar icon from a PIL image (any thread)."""
        self._icon_image = image
        if image is None or self._status_item is None:
            return
        # The margin is presentation only: callers keep the image they set.
        framed = tray_icon.add_icon_margin(image)
        cocoa.on_main(self._apply_icon, framed)

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, text: str) -> None:
        """Set the tooltip shown when hovering the menu bar icon (any thread)."""
        self._title = text
        if self._status_item is not None:
            cocoa.on_main(self._apply_title, text)

    @property
    def visible(self) -> bool:
        return self._visible

    @visible.setter
    def visible(self, value: bool) -> None:
        self._visible = bool(value)
        if self._status_item is not None:
            cocoa.on_main(self._status_item.setVisible_, self._visible)

    def notify(self, message: str, title: str = '') -> None:
        """Show a notification (argument order kept from pystray)."""
        notifications.notify(title, message)

    def run(self, setup: Callable[[TrayIcon], None] | None = None) -> None:
        """Run the tray lifecycle.

        The AppKit run loop is owned by the entry point, so this only
        invokes *setup* - typically the poll loop - on the calling thread
        and returns when it does.
        """
        if setup is not None:
            setup(self)

    def stop(self) -> None:
        """Remove the menu bar icon and stop the AppKit run loop (any thread)."""
        if self._status_item is not None:
            cocoa.on_main(self._remove_status_item)
        cocoa.stop_event_loop()

    def anchor_frame(self) -> tuple[float, float, float, float] | None:
        """Return the icon's screen frame ``(x, y, width, height)`` in Cocoa points.

        Used by the popup to open right below the icon.  Must be called on
        the main thread.  ``None`` when the icon is hidden or unavailable.
        """
        try:
            window = self._status_item.button().window()
            frame = window.frame()
            return (frame.origin.x, frame.origin.y, frame.size.width, frame.size.height)
        except Exception:
            return None

    # Internals

    def _apply_icon(self, image: Any) -> None:
        thickness = NSStatusBar.systemStatusBar().thickness() or 22.0
        size = max(16.0, thickness - 4.0)
        self._status_item.button().setImage_(_ns_image(image, size))

    def _apply_title(self, text: str) -> None:
        self._status_item.button().setToolTip_(text)

    def _remove_status_item(self) -> None:
        item, self._status_item = self._status_item, None
        if item is not None:
            NSStatusBar.systemStatusBar().removeStatusItem_(item)

    def _on_status_click(self) -> None:
        """Left-click runs the default action; right/Control-click opens the menu."""
        event = NSApplication.sharedApplication().currentEvent() if NSApplication is not None else None
        secondary = False
        if event is not None:
            secondary = (event.type() == _EVENT_TYPE_RIGHT_MOUSE_UP
                         or bool(event.modifierFlags() & _MODIFIER_FLAG_CONTROL))

        if not secondary and self._default_callback is not None:
            self._default_callback()
            return
        self._show_menu()

    def _show_menu(self) -> None:
        """Pop the menu up under the icon (blocks while the menu tracks)."""
        if self._status_item is None or self._ns_menu is None:
            return
        # Attaching the menu only for the duration of one click keeps
        # left-click free for the popup.
        self._status_item.setMenu_(self._ns_menu)
        try:
            self._status_item.button().performClick_(None)
        finally:
            self._status_item.setMenu_(None)

    def _build_menu(self, items: list) -> None:
        """Map the ``MenuItem`` structure onto an ``NSMenu``."""
        self._check_syncers = []
        for item in items:
            if item is not SEPARATOR and item.default:
                self._default_callback = item.callback
        if NSMenu is None:
            return

        menu = self._materialize_menu(items)
        delegate = _ActionTarget.alloc().initWithOwner_callback_(self, None)
        self._targets.append(delegate)
        menu.setDelegate_(delegate)
        self._ns_menu = menu

    def _materialize_menu(self, items: list) -> Any:
        menu = NSMenu.alloc().initWithTitle_('')
        # Without this AppKit re-enables every item that has a target.
        menu.setAutoenablesItems_(False)
        for item in items:
            if item is SEPARATOR:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            menu.addItem_(self._materialize_item(item))
        return menu

    def _materialize_item(self, item: MenuItem) -> Any:
        ns_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(item.label, None, '')

        if item.submenu is not None:
            ns_item.setSubmenu_(self._materialize_menu(item.submenu))
        elif item.callback is not None:
            target = _ActionTarget.alloc().initWithOwner_callback_(self, item.callback)
            self._targets.append(target)
            ns_item.setTarget_(target)
            ns_item.setAction_('activate:')

        if item.checked is not None:
            self._sync_check(ns_item, item.checked)
            self._check_syncers.append(lambda ns=ns_item, probe=item.checked: self._sync_check(ns, probe))

        ns_item.setEnabled_(bool(item.enabled))
        ns_item.setHidden_(not item.visible)
        return ns_item

    def _on_menu_show(self) -> None:
        """Refresh check-item states each time the menu opens."""
        for sync in self._check_syncers:
            sync()

    @staticmethod
    def _sync_check(ns_item: Any, probe: Callable[[], bool]) -> None:
        try:
            state = bool(probe())
        except Exception:
            return
        ns_item.setState_(_STATE_ON if state else _STATE_OFF)
