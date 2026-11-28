"""
Idle Detection Tests
=====================

Unit tests for Quartz-based idle and lock detection.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import usage_monitor_for_claude.idle as idle


class _IdleState:
    """Reset the module's lazy probe state around each test."""

    def setUp(self):
        for name, value in (
            ('_seconds_since_last_event', None), ('_idle_unavailable', False),
            ('_session_dictionary', None), ('_lock_unavailable', False),
        ):
            patcher = patch.object(idle, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class TestGetIdleSeconds(_IdleState, unittest.TestCase):

    def test_returns_quartz_value(self):
        func = MagicMock(return_value=42.5)
        with patch.object(idle, '_seconds_since_last_event', func):
            self.assertEqual(idle.get_idle_seconds(), 42.5)
        func.assert_called_once_with(0, 0xFFFFFFFF)

    def test_negative_clamped_to_zero(self):
        with patch.object(idle, '_seconds_since_last_event', MagicMock(return_value=-1.0)):
            self.assertEqual(idle.get_idle_seconds(), 0.0)

    def test_call_failure_returns_zero(self):
        with patch.object(idle, '_seconds_since_last_event', MagicMock(side_effect=OSError)):
            self.assertEqual(idle.get_idle_seconds(), 0.0)

    def test_non_macos_latches_unavailable(self):
        with patch.object(idle.sys, 'platform', 'linux'):
            self.assertEqual(idle.get_idle_seconds(), 0.0)
            self.assertTrue(idle._idle_unavailable)

    def test_load_failure_latches(self):
        with patch.object(idle.sys, 'platform', 'darwin'), \
             patch.object(idle.ctypes, 'CDLL', side_effect=OSError) as cdll:
            self.assertEqual(idle.get_idle_seconds(), 0.0)
            self.assertEqual(idle.get_idle_seconds(), 0.0)
        cdll.assert_called_once()

    def test_loads_coregraphics(self):
        lib = MagicMock()
        lib.CGEventSourceSecondsSinceLastEventType.return_value = 3.0
        with patch.object(idle.sys, 'platform', 'darwin'), \
             patch.object(idle.ctypes, 'CDLL', return_value=lib) as cdll:
            self.assertEqual(idle.get_idle_seconds(), 3.0)
        cdll.assert_called_once_with(idle._COREGRAPHICS)


class TestIsWorkstationLocked(_IdleState, unittest.TestCase):

    def _locked(self, session):
        func = MagicMock(return_value=session)
        with patch.object(idle, '_session_dictionary', func):
            return idle.is_workstation_locked()

    def test_unlocked(self):
        self.assertFalse(self._locked({'kCGSSessionOnConsoleKey': True}))

    def test_locked(self):
        self.assertTrue(self._locked({'CGSSessionScreenIsLocked': True, 'kCGSSessionOnConsoleKey': True}))

    def test_switched_out_user_counts_as_locked(self):
        self.assertTrue(self._locked({'kCGSSessionOnConsoleKey': False}))

    def test_no_session_counts_as_locked(self):
        self.assertTrue(self._locked(None))

    def test_probe_exception_is_unlocked(self):
        with patch.object(idle, '_session_dictionary', MagicMock(side_effect=RuntimeError)):
            self.assertFalse(idle.is_workstation_locked())

    def test_without_quartz_is_unlocked(self):
        with patch.dict('sys.modules', {'Quartz': None}):
            self.assertFalse(idle.is_workstation_locked())
            self.assertTrue(idle._lock_unavailable)


if __name__ == '__main__':
    unittest.main()
