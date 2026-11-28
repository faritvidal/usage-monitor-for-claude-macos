"""
Popup Tests
=============

Unit tests for popup data helpers (_usage_entries, _snapshot_to_dict,
_init_config) and the GTK window layer (pin/drag state, report_height,
dismissal, update loop, positioning) with all gi seams mocked.
"""
from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from usage_monitor_for_claude.cache import CacheSnapshot
import usage_monitor_for_claude.popup as popup_mod
from usage_monitor_for_claude.popup import (
    UsagePopup, _ANCHOR_GAP, _MARGIN, _PopupApi, _init_config, _parse_hex_color, _snapshot_to_dict, _usage_entries,
)


def _snap(
    usage=None, profile=None, last_success_time=None,
    refreshing=False, last_error=None, version=1,
) -> CacheSnapshot:
    """Build a CacheSnapshot with convenient defaults."""
    return CacheSnapshot(
        usage=usage or {},
        profile=profile,
        last_success_time=last_success_time,
        refreshing=refreshing,
        last_error=last_error,
        version=version,
    )


# ---------------------------------------------------------------------------
# _usage_entries
# ---------------------------------------------------------------------------

class TestUsageEntries(unittest.TestCase):
    """Tests for _usage_entries - extracts labelled tuples from usage dict."""

    def test_returns_entries_for_active_fields(self):
        """Returns entries only for non-null fields with utilization."""
        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T00:00:00Z'},
            'seven_day': {'utilization': 10, 'resets_at': '2026-01-07T00:00:00Z'},
            'seven_day_sonnet': None,
        }
        entries = _usage_entries(usage)
        self.assertEqual(len(entries), 2)

    def test_labels_use_popup_label(self):
        """Each entry's label is generated via popup_label."""
        from usage_monitor_for_claude.formatting import popup_label

        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T00:00:00Z'},
            'seven_day': {'utilization': 10, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        entries = _usage_entries(usage)
        labels = [e[0] for e in entries]
        self.assertEqual(labels, [popup_label('five_hour'), popup_label('seven_day')])

    def test_periods_derived_from_field_name(self):
        """Period is derived from the field name via field_period."""
        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T00:00:00Z'},
            'seven_day': {'utilization': 10, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        entries = _usage_entries(usage)
        periods = [e[2] for e in entries]
        self.assertEqual(periods, [5 * 3600, 7 * 24 * 3600])

    def test_data_extraction(self):
        """Entry data is pulled from the correct usage dict keys."""
        five_hour = {'utilization': 42, 'resets_at': '2026-01-01T00:00:00Z'}
        seven_day = {'utilization': 10, 'resets_at': '2026-01-07T00:00:00Z'}
        usage = {'five_hour': five_hour, 'seven_day': seven_day}

        entries = _usage_entries(usage)
        self.assertEqual(len(entries), 2)
        self.assertIs(entries[0][1], five_hour)
        self.assertIs(entries[1][1], seven_day)

    def test_entry_includes_field_key(self):
        """Each entry's 4th element is the raw API field name."""
        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T00:00:00Z'},
            'seven_day_opus': {'utilization': 10, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        entries = _usage_entries(usage)
        keys = [e[3] for e in entries]
        self.assertEqual(keys, ['five_hour', 'seven_day_opus'])

    def test_empty_usage_returns_empty(self):
        """Empty usage dict returns no entries."""
        self.assertEqual(_usage_entries({}), [])

    def test_all_null_fields_returns_empty(self):
        """All-null fields return no entries."""
        usage = {'five_hour': None, 'seven_day': None, 'seven_day_sonnet': None}
        self.assertEqual(_usage_entries(usage), [])

    def test_null_utilization_skipped(self):
        """Fields with utilization None are skipped."""
        usage = {
            'five_hour': {'utilization': None, 'resets_at': '2026-01-01T05:00:00Z'},
            'seven_day': {'utilization': 20, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        entries = _usage_entries(usage)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][1]['utilization'], 20)

    @patch('usage_monitor_for_claude.popup.POPUP_FIELDS', ['fve_hour', 'seven_day'])
    def test_misspelled_popup_field_skipped(self):
        """Misspelled popup_fields entry is skipped, valid one shown."""
        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T05:00:00Z'},
            'seven_day': {'utilization': 20, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        entries = _usage_entries(usage)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][1]['utilization'], 20)

    @patch('usage_monitor_for_claude.popup.POPUP_FIELDS', ['seven_day_sonnet'])
    def test_popup_field_pointing_to_null_skipped(self):
        """popup_fields entry pointing to a null field produces no entries."""
        usage = {'seven_day_sonnet': None, 'five_hour': {'utilization': 42, 'resets_at': ''}}
        entries = _usage_entries(usage)
        self.assertEqual(entries, [])

    def test_non_dict_values_in_usage_ignored(self):
        """Non-dict values (like error strings) in usage are ignored."""
        usage = {
            'error': 'server down',
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T05:00:00Z'},
        }
        entries = _usage_entries(usage)
        self.assertEqual(len(entries), 1)

    def test_extra_usage_not_shown_as_bar(self):
        """extra_usage is excluded from dynamic bars (different structure)."""
        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T05:00:00Z'},
            'extra_usage': {'is_enabled': True, 'monthly_limit': 1000, 'used_credits': 500, 'utilization': 50},
        }
        entries = _usage_entries(usage)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0][1]['utilization'], 42)


# ---------------------------------------------------------------------------
# _snapshot_to_dict
# ---------------------------------------------------------------------------

class TestSnapshotToDict(unittest.TestCase):
    """Tests for _snapshot_to_dict - converts CacheSnapshot to popup JSON."""

    # -- profile --

    def test_no_profile(self):
        """Profile is None when snapshot has no profile."""
        result = _snapshot_to_dict(_snap(), installations=[])
        self.assertIsNone(result['profile'])

    def test_profile_extraction(self):
        """Email and plan are extracted from nested account/organization dicts."""
        profile = {
            'account': {'email': 'test@example.com'},
            'organization': {'organization_type': 'pro_team'},
        }
        result = _snapshot_to_dict(_snap(profile=profile), installations=[])
        self.assertEqual(result['profile']['email'], 'test@example.com')
        self.assertEqual(result['profile']['plan'], 'Pro Team')

    def test_empty_profile_hidden(self):
        """Empty profile dict from API is treated as absent (no broken UI)."""
        result = _snapshot_to_dict(_snap(profile={}), installations=[])
        self.assertIsNone(result['profile'])

    def test_profile_missing_nested_keys(self):
        """Present but incomplete profile defaults missing fields to empty strings."""
        result = _snapshot_to_dict(_snap(profile={'account': {}}), installations=[])
        self.assertEqual(result['profile']['email'], '')
        self.assertEqual(result['profile']['plan'], '')

    def test_profile_with_null_account_and_organization(self):
        """A profile carrying account/organization as null must not crash the popup."""
        result = _snapshot_to_dict(_snap(profile={'account': None, 'organization': None}), installations=[])
        self.assertEqual(result['profile']['email'], '')
        self.assertEqual(result['profile']['plan'], '')

    # -- usage bars --

    def test_no_usage_data(self):
        """Empty usage dict produces empty usage list."""
        result = _snapshot_to_dict(_snap(), installations=[])
        self.assertEqual(result['usage'], [])

    def test_skips_entries_without_utilization(self):
        """Entries with None utilization are omitted."""
        usage = {'five_hour': {'utilization': None}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(result['usage'], [])

    def test_skips_missing_entries(self):
        """Missing usage keys produce no bar entries."""
        usage = {'five_hour': None}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(result['usage'], [])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='5h 0m')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_usage_bar_fields(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Each usage bar dict has all required fields with correct types."""
        usage = {'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        self.assertEqual(len(result['usage']), 1)
        bar = result['usage'][0]
        self.assertEqual(bar['pct_text'], '42%')
        self.assertAlmostEqual(bar['fill_pct'], 0.42)
        self.assertFalse(bar['warn'])
        self.assertIsNone(bar['marker_rel'])
        self.assertEqual(bar['reset_text'], '5h 0m')
        self.assertEqual(bar['dividers'], [])

    def test_field_with_null_resets_at(self):
        """An inactive scoped limit (resets_at None) renders a 0% bar with no reset text."""
        usage = {'seven_day_fable': {'utilization': 0.0, 'resets_at': None}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        self.assertEqual(len(result['usage']), 1)
        bar = result['usage'][0]
        self.assertEqual(bar['key'], 'seven_day_fable')
        self.assertEqual(bar['pct_text'], '0%')
        self.assertEqual(bar['fill_pct'], 0.0)
        self.assertEqual(bar['reset_text'], '')
        self.assertEqual(bar['dividers'], [])
        self.assertIsNone(bar['marker_rel'])
        self.assertFalse(bar['warn'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=30.0)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='3h 30m')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[0.5])
    def test_warn_when_usage_ahead_of_time(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Bar is marked warn when utilization exceeds elapsed percentage."""
        usage = {'five_hour': {'utilization': 60, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        bar = result['usage'][0]
        self.assertTrue(bar['warn'])
        self.assertAlmostEqual(bar['marker_rel'], 0.3)

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=80.0)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='1h 0m')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_no_warn_when_usage_behind_time(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Bar is not warn when utilization is below elapsed percentage."""
        usage = {'five_hour': {'utilization': 40, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        bar = result['usage'][0]
        self.assertFalse(bar['warn'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=50.0)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='2h 30m')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_no_warn_when_equal(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Exactly equal usage and elapsed is not a warning (strictly greater)."""
        usage = {'five_hour': {'utilization': 50, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertFalse(result['usage'][0]['warn'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_warn_at_100_without_time_period(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Bar at 100% is warn even when no time period (time_pct is None)."""
        usage = {'five_hour': {'utilization': 100, 'resets_at': ''}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertTrue(result['usage'][0]['warn'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=100.0)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_warn_at_100_when_time_also_100(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Bar at 100% is warn even when elapsed time is also 100% (strict > would miss this)."""
        usage = {'five_hour': {'utilization': 100, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertTrue(result['usage'][0]['warn'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_fill_pct_clamped_to_0_1(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Fill percentage is clamped between 0.0 and 1.0, and over-quota is always warn."""
        usage = {'five_hour': {'utilization': 150, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(result['usage'][0]['fill_pct'], 1.0)
        self.assertTrue(result['usage'][0]['warn'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_zero_utilization(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Zero utilization produces 0% text and 0.0 fill."""
        usage = {'five_hour': {'utilization': 0, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        # utilization 0 is falsy, so `or 0` kicks in - entry is still shown
        bar = result['usage'][0]
        self.assertEqual(bar['pct_text'], '0%')
        self.assertAlmostEqual(bar['fill_pct'], 0.0)

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_multiple_usage_entries(self, _mock_dividers, _mock_time_until, _mock_elapsed):
        """Multiple usage types each produce a bar entry."""
        usage = {
            'five_hour': {'utilization': 10, 'resets_at': '2026-01-01T05:00:00Z'},
            'seven_day': {'utilization': 20, 'resets_at': '2026-01-07T00:00:00Z'},
            'seven_day_sonnet': {'utilization': 30, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(len(result['usage']), 3)
        pcts = [b['pct_text'] for b in result['usage']]
        self.assertEqual(pcts, ['10%', '20%', '30%'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_usage_bar_includes_field_key(self, _mock_div, _mock_tu, _mock_ep):
        """Each usage bar dict carries its API field name for compact hiding."""
        usage = {
            'five_hour': {'utilization': 10, 'resets_at': '2026-01-01T05:00:00Z'},
            'seven_day_opus': {'utilization': 30, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        keys = [bar['key'] for bar in result['usage']]
        self.assertEqual(keys, ['five_hour', 'seven_day_opus'])

    @patch('usage_monitor_for_claude.popup.POPUP_FIELDS', ['typo_field', 'seven_day'])
    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_misspelled_popup_field_skipped_in_dict(self, _mock_div, _mock_tu, _mock_ep):
        """Misspelled popup_fields entry produces no bar, valid one shown."""
        usage = {
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T05:00:00Z'},
            'seven_day': {'utilization': 20, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(len(result['usage']), 1)
        self.assertEqual(result['usage'][0]['pct_text'], '20%')

    def test_all_null_fields_no_bars(self):
        """All-null quota fields produce no usage bars."""
        usage = {'five_hour': None, 'seven_day': None, 'seven_day_sonnet': None}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(result['usage'], [])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_non_dict_values_in_response_ignored(self, _mock_div, _mock_tu, _mock_ep):
        """Non-dict values in the API response are not shown as bars."""
        usage = {
            'error': 'temporary',
            'rate_limited': True,
            'five_hour': {'utilization': 42, 'resets_at': '2026-01-01T05:00:00Z'},
        }
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(len(result['usage']), 1)
        self.assertEqual(result['usage'][0]['pct_text'], '42%')

    # -- extra usage --

    def test_no_extra_usage(self):
        """Extra is None when no extra_usage key in usage dict."""
        result = _snapshot_to_dict(_snap(), installations=[])
        self.assertIsNone(result['extra'])

    def test_extra_usage_disabled(self):
        """Extra is None when extra usage is not enabled."""
        usage = {'extra_usage': {'is_enabled': False, 'monthly_limit': 1000, 'used_credits': 500}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertIsNone(result['extra'])

    def test_extra_usage_enabled_no_used_credits_key(self):
        """Extra is None when used_credits is absent, even if enabled."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': 1000}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertIsNone(result['extra'])

    @patch('usage_monitor_for_claude.popup.format_credits', side_effect=lambda c, *_: f'${c / 100:.2f}')
    def test_extra_usage_zero_limit_shows_no_cap_variant(self, _mock_credits):
        """A zero monthly limit shows the no-cap spent text instead of hiding the section."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': 0, 'used_credits': 0}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        extra = result['extra']
        self.assertIsNotNone(extra)
        self.assertFalse(extra['has_limit'])
        self.assertEqual(extra['pct_text'], '')
        self.assertIn('$0.00', extra['spent_text'])

    @patch('usage_monitor_for_claude.popup.format_credits', side_effect=lambda c, *_: f'${c / 100:.2f}')
    def test_extra_usage_null_limit_shows_no_cap_variant(self, _mock_credits):
        """A null monthly_limit (uncapped pay-as-you-go credits) shows what has been spent."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': None, 'used_credits': 2981}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        extra = result['extra']
        self.assertIsNotNone(extra)
        self.assertFalse(extra['has_limit'])
        self.assertIn('$29.81', extra['spent_text'])

    @patch('usage_monitor_for_claude.popup.format_credits', side_effect=lambda c, *_: f'${c / 100:.2f}')
    def test_extra_usage_calculation(self, _mock_credits):
        """Extra usage computes percentage and formatted text correctly."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': 10000, 'used_credits': 2500}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        extra = result['extra']
        self.assertIsNotNone(extra)
        self.assertTrue(extra['has_limit'])
        self.assertEqual(extra['pct_text'], '25%')
        self.assertAlmostEqual(extra['fill_pct'], 0.25)
        self.assertIn('$25.00', extra['spent_text'])
        self.assertIn('$100.00', extra['spent_text'])

    @patch('usage_monitor_for_claude.popup.format_credits', side_effect=lambda c, *_: f'${c / 100:.2f}')
    def test_extra_usage_fill_clamped(self, _mock_credits):
        """Extra usage fill is clamped to 1.0 when over limit."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': 1000, 'used_credits': 2000}}
        result = _snapshot_to_dict(_snap(usage=usage), installations=[])
        self.assertEqual(result['extra']['fill_pct'], 1.0)

    # -- installations --

    def test_installations_passthrough(self):
        """Pre-computed installations list is passed through unchanged."""
        installs = [{'name': 'VS Code', 'version': '1.0.0'}]
        result = _snapshot_to_dict(_snap(), installations=installs)
        self.assertEqual(result['installations'], installs)

    @patch('usage_monitor_for_claude.popup.find_installations')
    def test_installations_auto_detected(self, mock_find):
        """When installations is None, find_installations() is called."""
        inst = MagicMock()
        inst.name = 'Cursor'
        inst.version = '2.0.0'
        mock_find.return_value = [inst]

        result = _snapshot_to_dict(_snap(), installations=None)
        mock_find.assert_called_once()
        self.assertEqual(result['installations'], [{'name': 'Cursor', 'version': '2.0.0'}])

    # -- status --

    def test_status_error_when_no_usage(self):
        """Shows error text when there's no usage data but there's an error."""
        result = _snapshot_to_dict(_snap(usage={}, last_error='Connection failed'), installations=[])
        self.assertEqual(result['status']['text'], 'Connection failed')
        self.assertTrue(result['status']['is_error'])

    def test_status_error_truncated(self):
        """Error messages are truncated to 120 characters."""
        long_error = 'x' * 200
        result = _snapshot_to_dict(_snap(usage={}, last_error=long_error), installations=[])
        self.assertEqual(len(result['status']['text']), 120)

    def test_status_refreshing_when_no_usage_no_error(self):
        """Shows refreshing status when no usage data and no error."""
        from usage_monitor_for_claude.i18n import T

        result = _snapshot_to_dict(_snap(usage={}, last_error=None), installations=[])
        self.assertEqual(result['status']['text'], T['status_refreshing'])
        self.assertFalse(result['status']['is_error'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_status_live_mode_keys(self, _mock_div, _mock_tu, _mock_ep):
        """Live mode status contains all required keys for the JS timer."""
        usage = {'five_hour': {'utilization': 50, 'resets_at': '2026-01-01T05:00:00Z'}}
        result = _snapshot_to_dict(
            _snap(usage=usage, last_success_time=1000.0, refreshing=True, last_error='Server down'),
            installations=[], next_poll_time=1180.0,
        )
        self.assertEqual(set(result['status'].keys()), {'last_success_time', 'next_poll_time', 'refreshing', 'error'})

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_status_error_truncated_in_live_mode(self, _mock_div, _mock_tu, _mock_ep):
        """Error messages are truncated to 120 characters in live mode."""
        usage = {'five_hour': {'utilization': 50, 'resets_at': '2026-01-01T05:00:00Z'}}
        long_error = 'x' * 200
        result = _snapshot_to_dict(
            _snap(usage=usage, last_error=long_error),
            installations=[],
        )
        self.assertEqual(len(result['status']['error']), 120)

    # -- top-level dict structure --

    def test_all_top_level_keys_present(self):
        """Result always has profile, usage, extra, installations, status."""
        result = _snapshot_to_dict(_snap(), installations=[])
        self.assertEqual(set(result.keys()), {'profile', 'usage', 'extra', 'installations', 'status'})


# ---------------------------------------------------------------------------
# _init_config
# ---------------------------------------------------------------------------

class TestBarColorLevels(unittest.TestCase):
    """Tests for bar_color_levels tinting of the popup usage bars."""

    _LEVELS = [(0.0, '#1ea03c'), (70.0, '#e6aa28'), (90.0, '#c81e1e')]

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_each_bar_colored_by_its_own_pct(self, _mock_div, _mock_tu, _mock_ep):
        """Every bar's fill_color follows the level for that bar's own pct."""
        usage = {
            'five_hour': {'utilization': 75, 'resets_at': '2026-01-01T05:00:00Z'},
            'seven_day': {'utilization': 20, 'resets_at': '2026-01-07T00:00:00Z'},
            'seven_day_sonnet': {'utilization': 95, 'resets_at': '2026-01-07T00:00:00Z'},
        }
        with patch('usage_monitor_for_claude.popup.BAR_COLOR_LEVELS', self._LEVELS):
            result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        colors = [bar['fill_color'] for bar in result['usage']]
        self.assertEqual(colors, ['#e6aa28', '#1ea03c', '#c81e1e'])

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=30.0)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_levels_supersede_warn_fill(self, _mock_div, _mock_tu, _mock_ep):
        """A bar ahead of the elapsed time gets its level color, not the warn red."""
        usage = {'five_hour': {'utilization': 60, 'resets_at': '2026-01-01T05:00:00Z'}}
        with patch('usage_monitor_for_claude.popup.BAR_COLOR_LEVELS', self._LEVELS):
            result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        bar = result['usage'][0]
        self.assertTrue(bar['warn'])  # data flag still reported
        self.assertEqual(bar['fill_color'], '#1ea03c')  # level for pct=60 wins

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_below_lowest_threshold_uses_base_bar_fg(self, _mock_div, _mock_tu, _mock_ep):
        """A pct below the lowest threshold falls back to the base bar_fg."""
        from usage_monitor_for_claude.settings import BAR_FG

        usage = {'five_hour': {'utilization': 20, 'resets_at': '2026-01-01T05:00:00Z'}}
        with patch('usage_monitor_for_claude.popup.BAR_COLOR_LEVELS', [(50.0, '#c81e1e')]):
            result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        self.assertEqual(result['usage'][0]['fill_color'], BAR_FG)

    @patch('usage_monitor_for_claude.popup.elapsed_pct', return_value=None)
    @patch('usage_monitor_for_claude.popup.time_until', return_value='')
    @patch('usage_monitor_for_claude.popup.divider_positions', return_value=[])
    def test_unset_levels_leave_fill_color_none(self, _mock_div, _mock_tu, _mock_ep):
        """Without configured levels fill_color is None - JS keeps bar_fg/warn."""
        usage = {'five_hour': {'utilization': 95, 'resets_at': '2026-01-01T05:00:00Z'}}
        with patch('usage_monitor_for_claude.popup.BAR_COLOR_LEVELS', None):
            result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        self.assertIsNone(result['usage'][0]['fill_color'])

    @patch('usage_monitor_for_claude.popup.format_credits', side_effect=lambda c, *_: f'${c / 100:.2f}')
    def test_extra_usage_bar_colored_by_its_pct(self, _mock_credits):
        """The extra-usage bar follows the same levels for its own pct."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': 10000, 'used_credits': 9500}}
        with patch('usage_monitor_for_claude.popup.BAR_COLOR_LEVELS', self._LEVELS):
            result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        self.assertEqual(result['extra']['fill_color'], '#c81e1e')

    @patch('usage_monitor_for_claude.popup.format_credits', side_effect=lambda c, *_: f'${c / 100:.2f}')
    def test_uncapped_extra_usage_has_no_fill_color(self, _mock_credits):
        """The no-limit extra variant shows no bar, so no level color either."""
        usage = {'extra_usage': {'is_enabled': True, 'monthly_limit': None, 'used_credits': 2981}}
        with patch('usage_monitor_for_claude.popup.BAR_COLOR_LEVELS', self._LEVELS):
            result = _snapshot_to_dict(_snap(usage=usage), installations=[])

        self.assertIsNone(result['extra']['fill_color'])


class TestInitConfig(unittest.TestCase):
    """Tests for _init_config - builds the JS init() config object."""

    def test_top_level_keys(self):
        """Config has colors, t (translations), app_version, compact_hide, and data."""
        config = _init_config(_snap())
        self.assertEqual(set(config.keys()), {'colors', 't', 'app_version', 'compact_hide', 'data'})

    @patch('usage_monitor_for_claude.popup.COMPACT_HIDE', ['account', 'seven_day_opus'])
    def test_compact_hide_from_settings(self):
        """compact_hide is taken from the COMPACT_HIDE setting."""
        config = _init_config(_snap())
        self.assertEqual(config['compact_hide'], ['account', 'seven_day_opus'])

    def test_colors_from_settings(self):
        """Color values come from settings module constants."""
        from usage_monitor_for_claude.settings import BAR_BG, BAR_DIVIDER, BAR_FG, BAR_FG_WARN, BAR_MARKER, BG, FG, FG_DIM, FG_HEADING, FG_LINK

        config = _init_config(_snap())
        colors = config['colors']
        self.assertEqual(colors['bg'], BG)
        self.assertEqual(colors['fg'], FG)
        self.assertEqual(colors['fg_dim'], FG_DIM)
        self.assertEqual(colors['fg_heading'], FG_HEADING)
        self.assertEqual(colors['fg_link'], FG_LINK)
        self.assertEqual(colors['bar_bg'], BAR_BG)
        self.assertEqual(colors['bar_fg'], BAR_FG)
        self.assertEqual(colors['bar_fg_warn'], BAR_FG_WARN)
        self.assertEqual(colors['bar_divider'], BAR_DIVIDER)
        self.assertEqual(colors['bar_marker'], BAR_MARKER)

    def test_translations_from_i18n(self):
        """Translation values come from the T dict."""
        from usage_monitor_for_claude.i18n import T

        config = _init_config(_snap())
        t = config['t']
        self.assertEqual(t['title'], T['popup_title'])
        self.assertEqual(t['account'], T['account'])
        self.assertEqual(t['email'], T['email'])
        self.assertEqual(t['plan'], T['plan'])
        self.assertEqual(t['usage'], T['usage'])
        self.assertEqual(t['extra_usage'], T['extra_usage'])
        self.assertEqual(t['claude_code'], T['claude_code'])
        self.assertEqual(t['changelog'], T['changelog'])
        self.assertEqual(t['pin_popup'], T['pin_popup'])
        self.assertEqual(t['unpin_popup'], T['unpin_popup'])
        self.assertEqual(t['status_updated_s'], T['status_updated_s'])
        self.assertEqual(t['status_updated'], T['status_updated'])
        self.assertEqual(t['status_refreshing'], T['status_refreshing'])
        self.assertEqual(t['status_next_update'], T['status_next_update'])
        self.assertEqual(t['duration_hm'], T['duration_hm'])
        self.assertEqual(t['duration_m'], T['duration_m'])
        self.assertEqual(t['duration_s'], T['duration_s'])

    def test_app_version(self):
        """app_version matches the package version."""
        from usage_monitor_for_claude import __version__

        config = _init_config(_snap())
        self.assertEqual(config['app_version'], __version__)

    def test_data_is_snapshot_to_dict_output(self):
        """The data key contains the output of _snapshot_to_dict."""
        snap = _snap(profile={'account': {'email': 'a@b.com'}, 'organization': {}})
        config = _init_config(snap)
        self.assertEqual(config['data']['profile']['email'], 'a@b.com')
        self.assertEqual(set(config['data'].keys()), {'profile', 'usage', 'extra', 'installations', 'status'})


# ---------------------------------------------------------------------------
# Pin state
# ---------------------------------------------------------------------------

class _Rect:
    """Minimal NSRect stand-in with origin/size attributes."""

    def __init__(self, x, y, width, height):
        self.origin = MagicMock(x=x, y=y)
        self.size = MagicMock(width=width, height=height)


class _FakeWindow:
    """Records frame changes like an NSPanel would."""

    def __init__(self, x=0, y=0, width=340, height=400):
        self.frame_rect = (x, y, width, height)

    def frame(self):
        return _Rect(*self.frame_rect)

    def setFrame_display_(self, rect, _display):
        self.frame_rect = rect

    def setFrameTopLeftPoint_(self, point):
        x, top = point
        _ox, _oy, width, height = self.frame_rect
        self.frame_rect = (x, top - height, width, height)


def _popup(**attrs):
    """Build a UsagePopup without running __init__ (no window, no thread)."""
    popup = object.__new__(UsagePopup)
    defaults = dict(
        _pinned=False, _moved_by_drag=False, _dragging=False, _drag_offset=(0.0, 0.0),
        _last_drag_target=None, _css_scale=1.0, _geometry_lock=threading.Lock(),
        _last_height=0, _shown=False, _shown_at=0.0, _had_focus=False, _saved_position=None,
        _restored=False, _window=None, _webview=None, _delegate=None, _click_monitor=None,
        _anchor=None, _running=True, _closed=threading.Event(),
    )
    defaults.update(attrs)
    for name, value in defaults.items():
        setattr(popup, name, value)
    popup._api = _PopupApi(popup)
    return popup


def _rect_patch():
    return patch.object(popup_mod, 'NSMakeRect', side_effect=lambda x, y, w, h: (x, y, w, h))


# One 1440x900 screen with a 25 pt menu bar; the visible frame excludes it.
_SCREEN = ((0, 0, 1440, 900), (0, 0, 1440, 875))


class TestParseHexColor(unittest.TestCase):

    def test_long_form(self):
        self.assertEqual(_parse_hex_color('#ff0000'), (1.0, 0.0, 0.0))

    def test_short_form(self):
        self.assertEqual(_parse_hex_color('#0f0'), (0.0, 1.0, 0.0))

    def test_invalid(self):
        self.assertIsNone(_parse_hex_color('blue'))
        self.assertIsNone(_parse_hex_color('#zzzzzz'))


class TestPinAndDrag(unittest.TestCase):
    """Pin state and header drag in Cocoa coordinates."""

    def test_set_pinned(self):
        popup = _popup()
        self.assertTrue(popup._set_pinned(True))
        self.assertFalse(popup._set_pinned(False))

    def test_begin_drag_records_offset_from_top_left(self):
        popup = _popup(_window=_FakeWindow(100, 400, 340, 300))  # top edge at 700
        popup._pointer_position = MagicMock(return_value=(150.0, 690.0))
        self.assertTrue(popup._begin_drag())
        self.assertEqual(popup._drag_offset, (50.0, -10.0))
        self.assertTrue(popup._dragging)

    def test_begin_drag_without_window(self):
        self.assertFalse(_popup()._begin_drag())

    def test_drag_moves_top_left_with_pointer(self):
        window = _FakeWindow(100, 400, 340, 300)
        popup = _popup(_window=window)
        popup._pointer_position = MagicMock(return_value=(150.0, 690.0))
        popup._begin_drag()
        popup._pointer_position.return_value = (250.0, 590.0)
        self.assertTrue(popup._drag())
        self.assertEqual(popup._window_top_left(), (200, 600))
        self.assertEqual(popup._last_drag_target, (200, 600))
        self.assertTrue(popup._moved_by_drag)

    def test_drag_self_heals_without_begin(self):
        popup = _popup(_window=_FakeWindow(0, 0, 340, 300))
        popup._pointer_position = MagicMock(return_value=(10.0, 290.0))
        self.assertTrue(popup._drag())
        self.assertTrue(popup._dragging)

    def test_end_drag_saves_last_target(self):
        popup = _popup(_dragging=True, _last_drag_target=(200, 600))
        with patch.object(popup_mod, 'state') as state:
            popup._end_drag()
        state.save_popup_position.assert_called_once_with(200, 600)
        self.assertFalse(popup._dragging)

    def test_click_without_move_saves_nothing(self):
        popup = _popup(_dragging=True, _last_drag_target=None)
        with patch.object(popup_mod, 'state') as state:
            popup._end_drag()
        state.save_popup_position.assert_not_called()


class TestDismissal(unittest.TestCase):

    def _shown_popup(self, **attrs):
        popup = _popup(_shown=True, _shown_at=time.monotonic() - 5, **attrs)
        popup._close = MagicMock()
        return popup

    def test_focus_out_closes(self):
        popup = self._shown_popup()
        popup._on_focus_out()
        popup._close.assert_called_once_with()

    def test_focus_out_ignored_when_pinned(self):
        popup = self._shown_popup(_pinned=True)
        popup._on_focus_out()
        popup._close.assert_not_called()

    def test_focus_out_ignored_while_dragging(self):
        popup = self._shown_popup(_dragging=True)
        popup._on_focus_out()
        popup._close.assert_not_called()

    def test_focus_out_ignored_during_grace(self):
        popup = self._shown_popup()
        popup._shown_at = time.monotonic()
        popup._on_focus_out()
        popup._close.assert_not_called()

    def test_focus_out_before_shown_ignored(self):
        popup = self._shown_popup()
        popup._shown = False
        popup._on_focus_out()
        popup._close.assert_not_called()

    def test_outside_click_closes_unless_pinned(self):
        popup = self._shown_popup()
        popup._on_outside_click(None)
        popup._close.assert_called_once_with()
        pinned = self._shown_popup(_pinned=True)
        pinned._on_outside_click(None)
        pinned._close.assert_not_called()

    def test_escape_closes_unless_pinned(self):
        popup = self._shown_popup()
        popup._on_escape()
        popup._close.assert_called_once_with()
        pinned = self._shown_popup(_pinned=True)
        pinned._on_escape()
        pinned._close.assert_not_called()

    def test_close_sets_event_and_schedules_destroy(self):
        popup = _popup(_window=MagicMock())
        with patch.object(popup_mod.cocoa, 'on_main') as on_main:
            popup._close()
        self.assertTrue(popup._closed.is_set())
        self.assertFalse(popup._running)
        on_main.assert_called_once_with(popup._destroy_window)

    def test_destroy_removes_handler_and_monitor(self):
        window, webview, monitor = MagicMock(), MagicMock(), object()
        popup = _popup(_window=window, _webview=webview, _click_monitor=monitor)
        with patch.object(popup_mod, 'NSEvent') as ns_event:
            popup._destroy_window()
        ns_event.removeMonitor_.assert_called_once_with(monitor)
        webview.configuration.return_value.userContentController.return_value \
            .removeScriptMessageHandlerForName_.assert_called_once_with('bridge')
        window.setDelegate_.assert_called_once_with(None)
        window.orderOut_.assert_called_once_with(None)
        self.assertIsNone(popup._window)
        self.assertIsNone(popup._webview)


class TestBridgeContract(unittest.TestCase):
    """The pywebview-compatible bridge on top of WKScriptMessageHandler."""

    def _bridge_popup(self):
        popup = _popup(_window=MagicMock(), _webview=MagicMock())
        popup._evaluate_js = MagicMock()
        return popup

    @staticmethod
    def _message(text):
        message = MagicMock()
        message.body.return_value = text
        return message

    def test_dispatches_and_settles(self):
        popup = self._bridge_popup()
        popup._on_bridge_message(self._message('{"id": 7, "method": "set_pinned", "args": [true]}'))
        self.assertTrue(popup._pinned)
        popup._evaluate_js.assert_called_once_with('window.__bridgeSettle(7, true, true)')

    def test_unknown_method_ignored_but_settled(self):
        popup = self._bridge_popup()
        popup._on_bridge_message(self._message('{"id": 1, "method": "__class__", "args": []}'))
        popup._evaluate_js.assert_called_once_with('window.__bridgeSettle(1, true, null)')

    def test_failure_rejects(self):
        popup = self._bridge_popup()
        popup._api.close = MagicMock(side_effect=RuntimeError)
        popup._on_bridge_message(self._message('{"id": 2, "method": "close", "args": []}'))
        popup._evaluate_js.assert_called_once_with('window.__bridgeSettle(2, false, null)')

    def test_malformed_json_ignored(self):
        popup = self._bridge_popup()
        popup._on_bridge_message(self._message('not json'))
        popup._evaluate_js.assert_not_called()

    def test_bridge_script_matches_method_set(self):
        for method in popup_mod._BRIDGE_METHODS:
            self.assertIn(f"'{method}'", popup_mod._BRIDGE_SCRIPT)
        self.assertIn('window.webkit.messageHandlers.bridge.postMessage', popup_mod._BRIDGE_SCRIPT)

    def test_evaluate_js_raises_without_window(self):
        popup = _popup()
        with self.assertRaises(RuntimeError):
            popup._evaluate_js('1')

    def test_evaluate_js_runs_on_main(self):
        popup = _popup(_window=MagicMock(), _webview=MagicMock())
        with patch.object(popup_mod.cocoa, 'on_main', side_effect=lambda func, *args: func(*args)):
            popup._evaluate_js('init({})')
        popup._webview.evaluateJavaScript_completionHandler_.assert_called_once_with('init({})', None)


class TestReportHeight(unittest.TestCase):

    def test_first_report_positions_and_shows(self):
        popup = _popup()
        popup._resize_and_position = MagicMock()
        popup._show_window = MagicMock(side_effect=lambda: setattr(popup, '_shown', True))
        popup._api.report_height(321)
        popup._resize_and_position.assert_called_once_with(321)
        popup._show_window.assert_called_once_with()

    def test_same_height_ignored(self):
        popup = _popup(_last_height=321, _shown=True)
        popup._resize_and_position = MagicMock()
        popup._api.report_height(321)
        popup._resize_and_position.assert_not_called()

    def test_zero_ignored(self):
        popup = _popup()
        popup._resize_and_position = MagicMock()
        popup._api.report_height(0)
        popup._resize_and_position.assert_not_called()

    def test_later_report_does_not_show_again(self):
        popup = _popup(_last_height=300, _shown=True)
        popup._resize_and_position = MagicMock()
        popup._show_window = MagicMock()
        popup._api.report_height(350)
        popup._resize_and_position.assert_called_once_with(350)
        popup._show_window.assert_not_called()


class TestTrayPosition(unittest.TestCase):

    def _position(self, anchor, screens=(_SCREEN,), width=340, height=300):
        popup = _popup(_anchor=anchor)
        popup._screens = MagicMock(return_value=list(screens))
        return popup._tray_position(width, height)

    def test_centered_below_icon(self):
        x, top = self._position((700, 875, 30, 25))
        self.assertEqual(x, round(715 - 170))
        self.assertEqual(top, 875 - _ANCHOR_GAP)

    def test_clamped_at_right_edge(self):
        x, _top = self._position((1420, 875, 20, 25))
        self.assertEqual(x, 1440 - 340 - _MARGIN)

    def test_clamped_at_left_edge(self):
        x, _top = self._position((0, 875, 20, 25))
        self.assertEqual(x, _MARGIN)

    def test_picks_screen_containing_icon(self):
        second = ((1440, 0, 1920, 1080), (1440, 0, 1920, 1055))
        x, top = self._position((3300, 1055, 30, 25), screens=(_SCREEN, second))
        self.assertEqual(x, 3360 - 340 - _MARGIN)
        self.assertEqual(top, 1055 - _ANCHOR_GAP)

    def test_without_anchor_uses_top_right(self):
        x, top = self._position(None)
        self.assertEqual((x, top), (1440 - 340 - _MARGIN, 875 - _ANCHOR_GAP))


class TestResizeAndPosition(unittest.TestCase):

    def _popup(self, **attrs):
        popup = _popup(_window=_FakeWindow(), **attrs)
        popup._screens = MagicMock(return_value=[_SCREEN])
        return popup

    def test_places_below_icon(self):
        popup = self._popup(_anchor=(700, 875, 30, 25))
        with _rect_patch():
            popup._resize_and_position(300)
        x, y, width, height = popup._window.frame_rect
        self.assertEqual((width, height), (340, 300))
        self.assertEqual(y + height, 875 - _ANCHOR_GAP)

    def test_height_change_keeps_top_edge(self):
        popup = self._popup(_anchor=(700, 875, 30, 25))
        with _rect_patch():
            popup._resize_and_position(300)
            popup._shown = True
            popup._resize_and_position(420)
        _x, y, _width, height = popup._window.frame_rect
        self.assertEqual(height, 420)
        self.assertEqual(y + height, 875 - _ANCHOR_GAP)

    def test_saved_position_restored(self):
        popup = self._popup(_saved_position=(100, 600))
        with _rect_patch():
            popup._resize_and_position(300)
        self.assertEqual(popup._window.frame_rect, (100, 300, 340, 300))
        self.assertTrue(popup._restored)

    def test_saved_position_clamped_into_screen(self):
        popup = self._popup(_saved_position=(1300, 200))
        with _rect_patch():
            popup._resize_and_position(300)
        x, y, _w, _h = popup._window.frame_rect
        self.assertEqual((x, y), (1440 - 340, 0))

    def test_offscreen_saved_position_falls_back(self):
        popup = self._popup(_saved_position=(5000, 5000), _anchor=(700, 875, 30, 25))
        with _rect_patch():
            popup._resize_and_position(300)
        self.assertIsNone(popup._saved_position)
        self.assertFalse(popup._restored)

    def test_dragged_popup_stays(self):
        popup = self._popup(_moved_by_drag=True)
        popup._window.frame_rect = (50, 100, 340, 300)  # top at 400
        with _rect_patch():
            popup._resize_and_position(350)
        self.assertEqual(popup._window.frame_rect, (50, 50, 340, 350))


class TestConstructorHeadless(unittest.TestCase):

    def test_without_cocoa_returns_immediately(self):
        app = MagicMock()
        with patch.object(popup_mod.cocoa, 'AVAILABLE', False), patch.object(popup_mod, 'state'):
            popup = UsagePopup(app)
        self.assertTrue(popup._closed.is_set())


class TestUpdateLoopResilience(unittest.TestCase):

    def test_transient_failure_does_not_end_loop(self):
        app = MagicMock()
        app._next_poll_time = 1.0
        versions = iter([2, 3])
        snapshots = []

        def snapshot():
            snapshots.append(1)
            return _snap(version=next(versions, 3))

        type(app.cache).snapshot = property(lambda _self: snapshot())
        popup = _popup(app=app, _last_version=1, _CHECK_MS=1)
        calls = []

        def evaluate(script):
            calls.append(script)
            if len(calls) == 1:
                raise RuntimeError('hiccup')
            popup._running = False

        popup._evaluate_js = evaluate
        with patch.object(popup_mod, 'find_installations', return_value=[]):
            popup._update_loop()
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(script.startswith('updateData(') for script in calls))


if __name__ == '__main__':
    unittest.main()
