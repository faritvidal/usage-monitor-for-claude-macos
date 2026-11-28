"""
Tray Adapter Tests
===================

Unit tests for the NSStatusItem menu bar adapter.  AppKit is replaced by
mocks, so the tests run on any platform and never touch a real menu bar.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

import usage_monitor_for_claude.tray as tray_mod
from usage_monitor_for_claude.tray import SEPARATOR, MenuItem, TrayIcon


class _FakeTarget:
    """Stand-in for the Objective-C action target class."""

    def __init__(self):
        self.owner = None
        self.callback = None

    @classmethod
    def alloc(cls):
        return cls()

    def initWithOwner_callback_(self, owner, callback):
        self.owner = owner
        self.callback = callback
        return self

    def activate_(self, _sender):
        self.callback()


class _FakeMenuItem:
    def __init__(self, title=''):
        self.title = title
        self.target = None
        self.action = None
        self.enabled = True
        self.hidden = False
        self.state = 0
        self.submenu = None
        self.separator = False

    @classmethod
    def alloc(cls):
        return cls()

    @classmethod
    def separatorItem(cls):
        item = cls('-')
        item.separator = True
        return item

    def initWithTitle_action_keyEquivalent_(self, title, _action, _key):
        self.title = title
        return self

    def setTarget_(self, target):
        self.target = target

    def setAction_(self, action):
        self.action = action

    def setEnabled_(self, value):
        self.enabled = value

    def setHidden_(self, value):
        self.hidden = value

    def setState_(self, value):
        self.state = value

    def setSubmenu_(self, menu):
        self.submenu = menu


class _FakeMenu:
    def __init__(self):
        self.items = []
        self.delegate = None
        self.autoenables = True

    @classmethod
    def alloc(cls):
        return cls()

    def initWithTitle_(self, _title):
        return self

    def setAutoenablesItems_(self, value):
        self.autoenables = value

    def addItem_(self, item):
        self.items.append(item)

    def setDelegate_(self, delegate):
        self.delegate = delegate


def _patch_appkit(available: bool = True):
    """Patch the AppKit names the adapter uses with fakes."""
    status_bar = MagicMock()
    status_bar.systemStatusBar.return_value.thickness.return_value = 24.0
    patches = [
        patch.object(tray_mod.cocoa, 'AVAILABLE', available),
        patch.object(tray_mod.cocoa, 'on_main', side_effect=lambda func, *args: func(*args)),
        patch.object(tray_mod.cocoa, 'stop_event_loop'),
        patch.object(tray_mod, 'NSStatusBar', status_bar),
        patch.object(tray_mod, 'NSMenu', _FakeMenu),
        patch.object(tray_mod, 'NSMenuItem', _FakeMenuItem),
        patch.object(tray_mod, '_ActionTarget', _FakeTarget),
        patch.object(tray_mod, '_ns_image', side_effect=lambda image, size: ('nsimage', image.size, size)),
    ]
    return patches, status_bar


class _AppKitTestCase(unittest.TestCase):
    def setUp(self):
        patches, self.status_bar = _patch_appkit()
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.status_item = self.status_bar.systemStatusBar.return_value.statusItemWithLength_.return_value
        self.button = self.status_item.button.return_value


class TestConstruction(_AppKitTestCase):
    """Creating the status item."""

    def test_creates_square_status_item(self):
        TrayIcon('usage_monitor')
        self.status_bar.systemStatusBar.return_value.statusItemWithLength_.assert_called_once_with(-2.0)

    def test_button_wired_to_click_target(self):
        TrayIcon('usage_monitor')
        self.button.setAction_.assert_called_once_with('statusClicked:')
        self.button.sendActionOn_.assert_called_once_with((1 << 2) | (1 << 4))

    def test_initial_title_sets_tooltip(self):
        TrayIcon('usage_monitor', title='Loading...')
        self.button.setToolTip_.assert_called_with('Loading...')

    def test_initial_icon_applied(self):
        TrayIcon('usage_monitor', icon=Image.new('RGBA', (64, 64)))
        self.button.setImage_.assert_called_once()
        _tag, size, points = self.button.setImage_.call_args[0][0]
        self.assertEqual(size, (64, 64))
        self.assertEqual(points, 20.0)


class TestMenuMapping(_AppKitTestCase):
    """MenuItem data -> NSMenu structure."""

    def _menu(self, items):
        icon = TrayIcon('usage_monitor', menu=items)
        return icon, icon._ns_menu

    def test_autoenable_disabled(self):
        _icon, menu = self._menu([MenuItem('A', lambda: None)])
        self.assertFalse(menu.autoenables)

    def test_separator(self):
        _icon, menu = self._menu([MenuItem('A', lambda: None), SEPARATOR, MenuItem('B', lambda: None)])
        self.assertEqual([item.separator for item in menu.items], [False, True, False])

    def test_callback_invoked_on_activate(self):
        callback = MagicMock()
        _icon, menu = self._menu([MenuItem('A', callback)])
        item = menu.items[0]
        self.assertEqual(item.action, 'activate:')
        item.target.activate_(None)
        callback.assert_called_once_with()

    def test_disabled_and_hidden(self):
        _icon, menu = self._menu([MenuItem('A', lambda: None, enabled=False, visible=False)])
        self.assertFalse(menu.items[0].enabled)
        self.assertTrue(menu.items[0].hidden)

    def test_submenu(self):
        _icon, menu = self._menu([MenuItem('Root', submenu=[MenuItem('Child', lambda: None)])])
        root = menu.items[0]
        self.assertIsNotNone(root.submenu)
        self.assertEqual(root.submenu.items[0].title, 'Child')
        self.assertIsNone(root.action)

    def test_checked_state_initial_and_refresh(self):
        state = {'on': True}
        icon, menu = self._menu([MenuItem('Auto', lambda: None, checked=lambda: state['on'])])
        self.assertEqual(menu.items[0].state, 1)
        state['on'] = False
        icon._on_menu_show()
        self.assertEqual(menu.items[0].state, 0)

    def test_failing_probe_keeps_state(self):
        def probe():
            raise RuntimeError
        icon, menu = self._menu([MenuItem('Auto', lambda: None, checked=probe)])
        icon._on_menu_show()
        self.assertEqual(menu.items[0].state, 0)

    def test_menu_delegate_installed(self):
        icon, menu = self._menu([MenuItem('A', lambda: None)])
        self.assertIs(menu.delegate.owner, icon)

    def test_default_callback_recorded(self):
        default = MagicMock()
        icon, _menu = self._menu([MenuItem('Show', default, default=True), MenuItem('Other', lambda: None)])
        self.assertIs(icon._default_callback, default)


class TestClicks(_AppKitTestCase):
    """Left-click runs the default action, right-click opens the menu."""

    def _icon_with_event(self, event_type, flags=0):
        default = MagicMock()
        icon = TrayIcon('usage_monitor', menu=[MenuItem('Show', default, default=True)])
        app = MagicMock()
        event = app.currentEvent.return_value
        event.type.return_value = event_type
        event.modifierFlags.return_value = flags
        ns_application = MagicMock()
        ns_application.sharedApplication.return_value = app
        patcher = patch.object(tray_mod, 'NSApplication', ns_application)
        patcher.start()
        self.addCleanup(patcher.stop)
        return icon, default

    def test_left_click_runs_default(self):
        icon, default = self._icon_with_event(2)
        icon._on_status_click()
        default.assert_called_once_with()
        self.button.performClick_.assert_not_called()

    def test_right_click_opens_menu(self):
        icon, default = self._icon_with_event(4)
        icon._on_status_click()
        default.assert_not_called()
        self.status_item.setMenu_.assert_any_call(icon._ns_menu)
        self.button.performClick_.assert_called_once_with(None)
        # The menu is detached again so the next left-click reaches us.
        self.assertIsNone(self.status_item.setMenu_.call_args_list[-1][0][0])

    def test_control_click_opens_menu(self):
        icon, default = self._icon_with_event(2, flags=1 << 18)
        icon._on_status_click()
        default.assert_not_called()
        self.button.performClick_.assert_called_once_with(None)


class TestIconMarginApplied(_AppKitTestCase):
    """The margin is presentation only."""

    def test_caller_keeps_original_image(self):
        image = Image.new('RGBA', (64, 64), (255, 0, 0, 255))
        icon = TrayIcon('usage_monitor')
        with patch.object(tray_mod.tray_icon, 'add_icon_margin', side_effect=lambda img: img.copy()) as margin:
            icon.icon = image
        margin.assert_called_once_with(image)
        self.assertIs(icon.icon, image)


class TestLifecycle(_AppKitTestCase):

    def test_stop_removes_item_and_stops_loop(self):
        icon = TrayIcon('usage_monitor')
        icon.stop()
        self.status_bar.systemStatusBar.return_value.removeStatusItem_.assert_called_once_with(self.status_item)
        tray_mod.cocoa.stop_event_loop.assert_called_once_with()

    def test_visible_toggles_status_item(self):
        icon = TrayIcon('usage_monitor')
        icon.visible = False
        self.status_item.setVisible_.assert_called_with(False)
        self.assertFalse(icon.visible)

    def test_title_updates_tooltip(self):
        icon = TrayIcon('usage_monitor')
        icon.title = '42%'
        self.button.setToolTip_.assert_called_with('42%')
        self.assertEqual(icon.title, '42%')

    def test_run_invokes_setup(self):
        icon = TrayIcon('usage_monitor')
        setup = MagicMock()
        icon.run(setup=setup)
        setup.assert_called_once_with(icon)

    def test_anchor_frame(self):
        icon = TrayIcon('usage_monitor')
        frame = self.button.window.return_value.frame.return_value
        frame.origin.x, frame.origin.y, frame.size.width, frame.size.height = 1000.0, 875.0, 30.0, 25.0
        self.assertEqual(icon.anchor_frame(), (1000.0, 875.0, 30.0, 25.0))


class TestHeadlessDegradation(unittest.TestCase):
    """Without AppKit the adapter keeps its state and never raises."""

    def test_no_status_item_without_pyobjc(self):
        with patch.object(tray_mod.cocoa, 'AVAILABLE', False), \
             patch.object(tray_mod, 'NSMenu', None):
            icon = TrayIcon('usage_monitor', icon=Image.new('RGBA', (64, 64)), title='t',
                            menu=[MenuItem('Show', lambda: None, default=True)])
            icon.icon = Image.new('RGBA', (64, 64))
            icon.title = 'x'
            icon.visible = False
            icon.stop()
        self.assertIsNone(icon._status_item)
        self.assertEqual(icon.title, 'x')
        self.assertIsNotNone(icon._default_callback)
        self.assertIsNone(icon.anchor_frame())


class TestNotifyRouting(unittest.TestCase):

    def test_notify_argument_order(self):
        """notify(message, title) keeps pystray's order and routes to notifications.notify(title, message)."""
        with patch.object(tray_mod.cocoa, 'AVAILABLE', False), \
             patch.object(tray_mod, 'NSMenu', None), \
             patch.object(tray_mod.notifications, 'notify') as notify:
            TrayIcon('usage_monitor').notify('Body', 'Title')
        notify.assert_called_once_with('Title', 'Body')


if __name__ == '__main__':
    unittest.main()
