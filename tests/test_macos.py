"""
macOS Integration Tests
========================

Unit tests for the Keychain credential lookup and the macOS locale bridge.
Subprocess calls are mocked, so the tests run on any platform.
"""
from __future__ import annotations

import hashlib
import json
import os
import unittest
from unittest.mock import MagicMock, patch

import usage_monitor_for_claude.api as api_mod
import usage_monitor_for_claude.macos_locale as macos_locale

_CREDS = json.dumps({'claudeAiOauth': {'accessToken': 'kc-token'}})


class TestKeychainServiceNames(unittest.TestCase):

    def test_default_dir(self):
        with patch.dict('os.environ', {}, clear=False):
            os.environ.pop('CLAUDE_CONFIG_DIR', None)
            self.assertEqual(api_mod.keychain_service_names(), ['Claude Code-credentials'])

    def test_custom_dir_hash_suffix(self):
        with patch.dict('os.environ', {'CLAUDE_CONFIG_DIR': '/Users/me/.claude-work'}):
            names = api_mod.keychain_service_names()
        expected = 'Claude Code-credentials-' + hashlib.sha256(b'/Users/me/.claude-work').hexdigest()[:8]
        self.assertEqual(names[0], expected)
        self.assertEqual(len(names), len(set(names)))


class TestKeychainToken(unittest.TestCase):

    def setUp(self):
        for name, value in (('_keychain_cache', None),):
            patcher = patch.object(api_mod, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(api_mod.sys, 'platform', 'darwin')
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop('CLAUDE_CONFIG_DIR', None)

    def test_reads_token_from_keychain(self):
        proc = MagicMock(returncode=0, stdout=_CREDS + '\n')
        with patch.object(api_mod.subprocess, 'run', return_value=proc) as run:
            self.assertEqual(api_mod.read_access_token(), 'kc-token')
        self.assertEqual(run.call_args[0][0], ['/usr/bin/security', 'find-generic-password', '-s', 'Claude Code-credentials', '-w'])

    def test_result_cached_briefly(self):
        proc = MagicMock(returncode=0, stdout=_CREDS)
        with patch.object(api_mod.subprocess, 'run', return_value=proc) as run:
            api_mod.read_access_token()
            api_mod.read_access_token()
        run.assert_called_once()

    def test_cache_expires(self):
        proc = MagicMock(returncode=0, stdout=_CREDS)
        with patch.object(api_mod.subprocess, 'run', return_value=proc) as run, \
             patch.object(api_mod.time, 'monotonic', side_effect=[100.0, 100.0 + api_mod._KEYCHAIN_TTL + 1]):
            api_mod.read_access_token()
            api_mod.read_access_token()
        self.assertEqual(run.call_count, 2)

    def test_missing_item_falls_back_to_file(self):
        proc = MagicMock(returncode=44, stdout='')
        with patch.object(api_mod.subprocess, 'run', return_value=proc), \
             patch.object(api_mod, '_read_file_token', return_value='file-token'):
            self.assertEqual(api_mod.read_access_token(), 'file-token')

    def test_garbage_item_falls_back_to_file(self):
        proc = MagicMock(returncode=0, stdout='not json')
        with patch.object(api_mod.subprocess, 'run', return_value=proc), \
             patch.object(api_mod, '_read_file_token', return_value=None):
            self.assertIsNone(api_mod.read_access_token())

    def test_security_failure_is_none(self):
        with patch.object(api_mod.subprocess, 'run', side_effect=OSError), \
             patch.object(api_mod, '_read_file_token', return_value=None):
            self.assertIsNone(api_mod.read_access_token())

    def test_not_consulted_off_macos(self):
        with patch.object(api_mod.sys, 'platform', 'linux'), \
             patch.object(api_mod.subprocess, 'run') as run, \
             patch.object(api_mod, '_read_file_token', return_value='file-token'):
            self.assertEqual(api_mod.read_access_token(), 'file-token')
        run.assert_not_called()


class TestToPosixLocale(unittest.TestCase):

    def test_conversions(self):
        cases = {
            'es-ES': 'es_ES', 'en_US@rg=dezzzz': 'en_US', 'zh-Hans-CN': 'zh_CN', 'zh-Hant': 'zh_TW',
            'zh-Hant-HK': 'zh_TW', 'pt-BR': 'pt_BR', 'de': 'de', 'es-419': 'es_419', 'sr-Latn-RS': 'sr_RS', '': '',
        }
        for identifier, expected in cases.items():
            with self.subTest(identifier=identifier):
                self.assertEqual(macos_locale.to_posix_locale(identifier), expected)


class TestPreferredLanguage(unittest.TestCase):

    def test_first_language(self):
        with patch.object(macos_locale.sys, 'platform', 'darwin'), \
             patch.object(macos_locale, '_apple_languages', return_value=['pt-BR', 'en-US']):
            self.assertEqual(macos_locale.preferred_language(), 'pt_BR')

    def test_empty_off_macos(self):
        with patch.object(macos_locale.sys, 'platform', 'linux'):
            self.assertEqual(macos_locale.preferred_language(), '')

    def test_defaults_fallback_parses_plist_array(self):
        output = '(\n    "es-ES",\n    "en-US"\n)\n'
        with patch.dict('sys.modules', {'Foundation': None}), \
             patch.object(macos_locale, '_defaults_read', return_value=output):
            self.assertEqual(macos_locale._apple_languages(), ['es-ES', 'en-US'])


class TestEnsureLocaleEnv(unittest.TestCase):

    def test_sets_lang_from_region(self):
        with patch.object(macos_locale.sys, 'platform', 'darwin'), \
             patch.dict('os.environ', {}, clear=True), \
             patch.object(macos_locale, '_apple_locale', return_value='es_ES@rg=eszzzz'), \
             patch.object(macos_locale.Path, 'is_dir', return_value=True):
            macos_locale.ensure_locale_env()
            self.assertEqual(os.environ.get('LANG'), 'es_ES.UTF-8')

    def test_keeps_existing_lang(self):
        with patch.object(macos_locale.sys, 'platform', 'darwin'), \
             patch.dict('os.environ', {'LANG': 'de_DE.UTF-8'}, clear=True), \
             patch.object(macos_locale, '_apple_locale') as apple:
            macos_locale.ensure_locale_env()
            self.assertEqual(os.environ['LANG'], 'de_DE.UTF-8')
        apple.assert_not_called()

    def test_unknown_locale_left_unset(self):
        with patch.object(macos_locale.sys, 'platform', 'darwin'), \
             patch.dict('os.environ', {}, clear=True), \
             patch.object(macos_locale, '_apple_locale', return_value='xx_YY'), \
             patch.object(macos_locale.Path, 'is_dir', return_value=False):
            macos_locale.ensure_locale_env()
            self.assertNotIn('LANG', os.environ)


if __name__ == '__main__':
    unittest.main()
