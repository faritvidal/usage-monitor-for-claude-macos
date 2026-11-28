"""
Notification Tests
===================

Unit tests for osascript-based macOS notifications.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import usage_monitor_for_claude.notifications as notifications


class _SyncThread:
    """Runs the target inline so tests can assert on the subprocess call."""

    def __init__(self, target, args=(), daemon=None):
        self._target = target
        self._args = args

    def start(self):
        self._target(*self._args)


class TestInit(unittest.TestCase):

    def test_available_on_macos_with_osascript(self):
        with patch.object(notifications.sys, 'platform', 'darwin'), \
             patch.object(notifications.shutil, 'which', return_value='/usr/bin/osascript'):
            self.assertTrue(notifications.init('App'))
        self.assertEqual(notifications._app_name, 'App')

    def test_unavailable_elsewhere(self):
        with patch.object(notifications.sys, 'platform', 'linux'):
            self.assertFalse(notifications.init('App'))

    def test_empty_name_uses_default(self):
        with patch.object(notifications.sys, 'platform', 'linux'):
            notifications.init('')
        self.assertEqual(notifications._app_name, 'Usage Monitor for Claude')


class TestNotify(unittest.TestCase):

    def setUp(self):
        patcher = patch.object(notifications.threading, 'Thread', _SyncThread)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _notify(self, title, message, returncode=0):
        with patch.object(notifications, '_available', True), \
             patch.object(notifications, '_app_name', 'Usage Monitor for Claude'), \
             patch.object(notifications.subprocess, 'run', return_value=MagicMock(returncode=returncode)) as run:
            notifications.notify(title, message)
        return run

    def test_text_passed_as_arguments(self):
        run = self._notify('Quota "reset"', 'Body')
        command = run.call_args[0][0]
        self.assertEqual(command[0], '/usr/bin/osascript')
        self.assertEqual(command[-3:], ['Quota "reset"', 'Body', 'Usage Monitor for Claude'])

    def test_empty_title_uses_app_name(self):
        run = self._notify('', 'Body')
        self.assertEqual(run.call_args[0][0][-3:], ['Usage Monitor for Claude', 'Body', ''])

    def test_failure_falls_back_to_stderr(self):
        with patch('sys.stderr') as stderr:
            self._notify('T', 'M', returncode=1)
        self.assertTrue(stderr.write.called)

    def test_unavailable_prints_to_stderr(self):
        with patch.object(notifications, '_available', False), \
             patch.object(notifications, 'init', return_value=False), \
             patch.object(notifications.subprocess, 'run') as run, \
             patch('sys.stderr') as stderr:
            notifications.notify('T', 'M')
        run.assert_not_called()
        written = ''.join(call_args[0][0] for call_args in stderr.write.call_args_list)
        self.assertIn('T: M', written)


if __name__ == '__main__':
    unittest.main()
