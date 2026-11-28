"""
Dialog Tests
=============

Unit tests for the osascript-based modal dialogs.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import usage_monitor_for_claude.dialogs as dialogs


def _available():
    return patch.object(dialogs, '_osascript', return_value='/usr/bin/osascript')


class TestShowError(unittest.TestCase):

    def test_passes_text_as_arguments(self):
        """Message and title travel as argv, never inside the script."""
        with _available(), patch.object(dialogs.subprocess, 'run', return_value=MagicMock(returncode=0)) as run:
            dialogs.show_error('Title "x"', 'Body with "quotes" and \\ backslash')
        command = run.call_args[0][0]
        self.assertEqual(command[0], '/usr/bin/osascript')
        self.assertEqual(command[-2:], ['Body with "quotes" and \\ backslash', 'Title "x"'])
        script = ' '.join(command[1:-2])
        self.assertNotIn('quotes', script)

    def test_falls_back_to_stderr_without_osascript(self):
        with patch.object(dialogs, '_osascript', return_value=None), \
             patch('sys.stderr') as stderr:
            dialogs.show_error('T', 'M')
        written = ''.join(call_args[0][0] for call_args in stderr.write.call_args_list)
        self.assertIn('T: M', written)

    def test_falls_back_to_stderr_on_failure(self):
        with _available(), \
             patch.object(dialogs.subprocess, 'run', return_value=MagicMock(returncode=1)), \
             patch('sys.stderr') as stderr:
            dialogs.show_error('T', 'M')
        self.assertTrue(stderr.write.called)


class TestAskYesNo(unittest.TestCase):

    def _ask(self, returncode=0, stdout='Yes\n', side_effect=None):
        proc = MagicMock(returncode=returncode, stdout=stdout)
        with _available(), patch.object(dialogs.subprocess, 'run', return_value=proc, side_effect=side_effect):
            return dialogs.ask_yes_no('T', 'Replace?')

    def test_yes(self):
        self.assertTrue(self._ask(stdout='Yes\n'))

    def test_no_button_is_cancel(self):
        """'No' is the cancel button: osascript exits non-zero."""
        self.assertFalse(self._ask(returncode=1, stdout=''))

    def test_unexpected_output_is_no(self):
        self.assertFalse(self._ask(stdout='Maybe\n'))

    def test_exception_is_no(self):
        self.assertFalse(self._ask(side_effect=OSError('boom')))

    def test_unavailable_is_no(self):
        with patch.object(dialogs, '_osascript', return_value=None):
            self.assertFalse(dialogs.ask_yes_no('T', 'M'))

    def test_osascript_only_on_macos(self):
        with patch.object(dialogs.sys, 'platform', 'linux'):
            self.assertIsNone(dialogs._osascript())


if __name__ == '__main__':
    unittest.main()
