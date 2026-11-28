"""
Autostart Tests
================

Unit tests for the LaunchAgent-based "start at login" option.
"""
from __future__ import annotations

import os
import plistlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import usage_monitor_for_claude.autostart as autostart


class _Home:
    """Point Path.home() at a temp dir and clear CLAUDE_CONFIG_DIR."""

    def __init__(self, claude_config_dir: str | None = None):
        self._tmp = TemporaryDirectory()
        self._claude = claude_config_dir

    def __enter__(self) -> Path:
        home = Path(self._tmp.__enter__())
        self._patchers = [patch.object(Path, 'home', return_value=home)]
        env = {} if self._claude is None else {'CLAUDE_CONFIG_DIR': self._claude}
        self._patchers.append(patch.dict('os.environ', env))
        for patcher in self._patchers:
            patcher.start()
        if self._claude is None:
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
        return home

    def __exit__(self, *exc):
        for patcher in reversed(self._patchers):
            patcher.stop()
        self._tmp.__exit__(*exc)
        return False


def _load(path: Path) -> dict:
    with path.open('rb') as handle:
        return plistlib.load(handle)


class TestAutostartFilePath(unittest.TestCase):

    def test_default_instance(self):
        with _Home() as home:
            self.assertEqual(
                autostart.autostart_file_path(),
                home / 'Library' / 'LaunchAgents' / 'io.github.usage-monitor-for-claude.plist',
            )

    def test_custom_config_dir_gets_suffix(self):
        with TemporaryDirectory() as claude_dir, _Home(claude_dir) as home:
            path = autostart.autostart_file_path()
            self.assertEqual(path.parent, home / 'Library' / 'LaunchAgents')
            self.assertNotEqual(path.name, 'io.github.usage-monitor-for-claude.plist')
            self.assertTrue(path.name.startswith('io.github.usage-monitor-for-claude_'))


class TestSetAutostart(unittest.TestCase):

    def test_enable_writes_run_at_load_agent(self):
        with _Home():
            autostart.set_autostart(True)
            data = _load(autostart.autostart_file_path())
            self.assertTrue(autostart.is_autostart_enabled())
        self.assertEqual(data['Label'], 'io.github.usage-monitor-for-claude')
        self.assertTrue(data['RunAtLoad'])
        self.assertEqual(data['LimitLoadToSessionType'], 'Aqua')
        self.assertIsInstance(data['ProgramArguments'], list)

    def test_disable_removes_file(self):
        with _Home():
            autostart.set_autostart(True)
            autostart.set_autostart(False)
            self.assertFalse(autostart.autostart_file_path().exists())
            self.assertFalse(autostart.is_autostart_enabled())

    def test_disable_without_file_is_noop(self):
        with _Home():
            autostart.set_autostart(False)

    def test_disabled_key_reports_off(self):
        with _Home():
            path = autostart.autostart_file_path()
            path.parent.mkdir(parents=True)
            with path.open('wb') as handle:
                plistlib.dump({'Label': 'x', 'Disabled': True, 'ProgramArguments': []}, handle)
            self.assertFalse(autostart.is_autostart_enabled())

    def test_corrupt_plist_reports_off(self):
        with _Home():
            path = autostart.autostart_file_path()
            path.parent.mkdir(parents=True)
            path.write_text('not a plist', encoding='utf-8')
            self.assertFalse(autostart.is_autostart_enabled())


class TestProgramArguments(unittest.TestCase):

    def test_source_run_uses_module_and_pythonpath(self):
        with _Home(), patch.object(autostart.sys, 'frozen', False, create=True):
            agent = autostart._agent()
        self.assertEqual(agent['ProgramArguments'][1:], ['-m', 'usage_monitor_for_claude'])
        root = str(Path(autostart.__file__).resolve().parent.parent)
        self.assertEqual(agent['EnvironmentVariables'], {'PYTHONPATH': root})

    def test_app_bundle_uses_open(self):
        exe = '/Applications/Usage Monitor for Claude.app/Contents/MacOS/Usage Monitor for Claude'
        with _Home(), patch.object(autostart.sys, 'frozen', True, create=True), \
             patch.object(autostart.sys, 'executable', exe):
            agent = autostart._agent()
        self.assertEqual(agent['ProgramArguments'], ['/usr/bin/open', '-g', '-a', '/Applications/Usage Monitor for Claude.app'])
        self.assertNotIn('EnvironmentVariables', agent)

    def test_app_bundle_passes_config_dir(self):
        exe = '/Applications/Usage Monitor for Claude.app/Contents/MacOS/Usage Monitor for Claude'
        with TemporaryDirectory() as claude_dir, _Home(claude_dir), \
             patch.object(autostart.sys, 'frozen', True, create=True), \
             patch.object(autostart.sys, 'executable', exe):
            args = autostart._program_arguments()
        self.assertEqual(args[4], '--args')
        self.assertTrue(args[5].startswith('--config-dir='))

    def test_source_run_passes_config_dir(self):
        with TemporaryDirectory() as claude_dir, _Home(claude_dir), \
             patch.object(autostart.sys, 'frozen', False, create=True):
            args = autostart._program_arguments()
        self.assertTrue(args[-1].startswith('--config-dir='))


class TestSyncAutostartPath(unittest.TestCase):

    def test_rewrites_moved_app(self):
        with _Home():
            path = autostart.autostart_file_path()
            path.parent.mkdir(parents=True)
            with path.open('wb') as handle:
                plistlib.dump({'Label': 'x', 'ProgramArguments': ['/old/place'], 'RunAtLoad': True}, handle)
            autostart.sync_autostart_path()
            self.assertEqual(_load(path)['ProgramArguments'], autostart._program_arguments())

    def test_leaves_disabled_agent_alone(self):
        with _Home():
            path = autostart.autostart_file_path()
            path.parent.mkdir(parents=True)
            with path.open('wb') as handle:
                plistlib.dump({'Label': 'x', 'ProgramArguments': ['/old'], 'Disabled': True}, handle)
            autostart.sync_autostart_path()
            self.assertEqual(_load(path)['ProgramArguments'], ['/old'])

    def test_no_file_is_noop(self):
        with _Home():
            autostart.sync_autostart_path()
            self.assertFalse(autostart.autostart_file_path().exists())


if __name__ == '__main__':
    unittest.main()
