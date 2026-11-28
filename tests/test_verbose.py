"""
Verbose Diagnostics Tests
==========================

Unit tests for the --verbose diagnostics: distro detection, home
redaction, credentials status, and the full startup dump.
"""
from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import usage_monitor_for_claude.verbose as verbose


class TestSetupConsole(unittest.TestCase):
    """Tests for setup_console()."""

    def test_returns_true(self):
        """stdout is already attached when run from Terminal - the call is a successful no-op."""
        self.assertTrue(verbose.setup_console())


class TestMacosVersion(unittest.TestCase):
    """Tests for _macos_version()."""

    def test_reports_product_version(self):
        with patch.object(verbose.platform, 'mac_ver', return_value=('14.5', ('', '', ''), 'arm64')):
            self.assertEqual(verbose._macos_version(), 'macOS 14.5')

    def test_unknown_when_not_macos(self):
        with patch.object(verbose.platform, 'mac_ver', return_value=('', ('', '', ''), '')):
            self.assertEqual(verbose._macos_version(), 'unknown')


class TestRedactHome(unittest.TestCase):
    """Tests for _redact_home()."""

    def _redact(self, path_str: str, home: str = '/home/test') -> str:
        with patch.object(Path, 'home', return_value=Path(home)):
            return verbose._redact_home(path_str)

    def test_home_itself(self):
        self.assertEqual(self._redact('/home/test'), '~')

    def test_path_under_home(self):
        self.assertEqual(self._redact('/home/test/.claude/settings.json'), '~/.claude/settings.json')

    def test_path_outside_home_untouched(self):
        self.assertEqual(self._redact('/opt/claude'), '/opt/claude')

    def test_sibling_prefix_not_redacted(self):
        """A sibling dir merely starting with the home path stays intact."""
        self.assertEqual(self._redact('/home/testuser/file'), '/home/testuser/file')


class TestCredentialsStatus(unittest.TestCase):
    """Tests for _credentials_status() (must never read any secret)."""

    def _rows(self, tmp: str, keychain_returncode: int) -> dict:
        proc = MagicMock(returncode=keychain_returncode)
        with patch.dict('os.environ', {'CLAUDE_CONFIG_DIR': tmp}), \
             patch('subprocess.run', return_value=proc) as run:
            rows = dict(verbose._credentials_status())
        for call_args in run.call_args_list:
            # -w would print the password - the probe must never pass it.
            self.assertNotIn('-w', call_args[0][0])
        return rows

    def test_keychain_found(self):
        with TemporaryDirectory() as tmp:
            rows = self._rows(tmp, 0)
        self.assertTrue(rows['Keychain'].startswith('found (Claude Code-credentials-'))

    def test_keychain_not_found(self):
        with TemporaryDirectory() as tmp:
            rows = self._rows(tmp, 44)
        self.assertTrue(rows['Keychain'].startswith('NOT FOUND'))

    def test_file_found(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / '.credentials.json').write_text('{}', encoding='utf-8')
            rows = self._rows(tmp, 44)
        self.assertTrue(rows['File'].startswith('found'))

    def test_file_not_found(self):
        with TemporaryDirectory() as tmp:
            rows = self._rows(tmp, 44)
        self.assertTrue(rows['File'].startswith('not found'))


class TestCliDiscovery(unittest.TestCase):
    """Tests for the CLI discovery row."""

    def test_reports_discovered_path(self):
        status = verbose._cli_discovery()
        self.assertIn('claude', status)
        self.assertTrue(status.startswith(('found', 'NOT FOUND')))


class TestStartupDiagnostics(unittest.TestCase):
    """Tests for print_startup_diagnostics()."""

    def test_prints_all_sections(self):
        """The dump runs to completion and contains every section."""
        out = io.StringIO()
        with redirect_stdout(out):
            verbose.print_startup_diagnostics()
        text = out.getvalue()
        self.assertIn('Verbose Mode', text)
        for section in ('System', 'Python', 'Locale', 'Runtimes', 'Dependencies', 'Credentials', 'Claude CLI'):
            self.assertIn(section, text)
        for row in ('OS', 'Kernel', 'Architecture', 'Keychain', 'CLAUDE_CONFIG_DIR'):
            self.assertIn(row, text)

    def test_does_not_leak_home_path(self):
        """Paths under the home directory are redacted to ~ in the dump."""
        out = io.StringIO()
        with redirect_stdout(out):
            verbose.print_startup_diagnostics()
        self.assertNotIn(str(Path.home() / '.claude'), out.getvalue())


class TestRuntimeDiagnostics(unittest.TestCase):
    """Tests for print_runtime_diagnostics()."""

    def test_runs_without_crashing(self):
        out = io.StringIO()
        with redirect_stdout(out):
            verbose.print_runtime_diagnostics()
        self.assertIn('Runtime (post-init)', out.getvalue())


if __name__ == '__main__':
    unittest.main()
