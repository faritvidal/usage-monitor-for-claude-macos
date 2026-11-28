"""
API Client
===========

Reads Claude Code OAuth credentials and communicates with the
Anthropic API.  This is the only module that handles credentials.

On macOS Claude Code stores its OAuth credentials in the login
Keychain (generic password ``Claude Code-credentials``, with a
config-dir hash suffix when ``CLAUDE_CONFIG_DIR`` is set).  They are
read through the system ``security`` tool - the same tool Claude Code
writes them with, so no Keychain access prompt is shown.  The
``.credentials.json`` file in the config directory remains a fallback
(older Claude Code versions, or setups without a Keychain).

Network communication exclusively with ``api.anthropic.com``.
Credentials used only in HTTP Authorization headers.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import requests

from .i18n import T

__all__ = ['API_URL_USAGE', 'API_URL_PROFILE', 'CLAUDE_CONFIG_DIR', 'CLAUDE_CREDENTIALS', 'keychain_service_names', 'read_access_token', 'api_headers', 'fetch_usage', 'fetch_profile']

# API endpoints & credentials
API_URL_USAGE = 'https://api.anthropic.com/api/oauth/usage'
API_URL_PROFILE = 'https://api.anthropic.com/api/oauth/profile'
CLAUDE_CONFIG_DIR = Path(os.environ.get('CLAUDE_CONFIG_DIR', '')) if os.environ.get('CLAUDE_CONFIG_DIR') else Path.home() / '.claude'
CLAUDE_CREDENTIALS = CLAUDE_CONFIG_DIR / '.credentials.json'
_FALLBACK_USER_AGENT = 'claude-code/2.1.332'

_SECURITY = '/usr/bin/security'
_KEYCHAIN_SERVICE = 'Claude Code-credentials'

# The poll loop re-reads the token every second to notice account
# switches; a short cache keeps that from spawning ``security`` each time
# while still reacting to a switch within a couple of seconds.
_KEYCHAIN_TTL = 2.0
_keychain_lock = threading.Lock()
_keychain_cache: tuple[float, str | None] | None = None


def keychain_service_names() -> list[str]:
    """Return the Keychain service names Claude Code may use for this config dir.

    Claude Code names the item ``Claude Code-credentials`` for the default
    config directory and appends ``-<first 8 hex digits of sha256(dir)>``
    when ``CLAUDE_CONFIG_DIR`` is set.  Both the given and the normalized
    spelling of the directory are tried, since the hash covers the exact
    string Claude Code saw.
    """
    raw = os.environ.get('CLAUDE_CONFIG_DIR')
    if not raw:
        return [_KEYCHAIN_SERVICE]

    names = []
    for spelling in (raw, raw.rstrip('/'), str(Path(raw).expanduser().resolve())):
        digest = hashlib.sha256(spelling.encode('utf-8')).hexdigest()[:8]
        name = f'{_KEYCHAIN_SERVICE}-{digest}'
        if name not in names:
            names.append(name)
    return names


def _token_from_json(text: str) -> str | None:
    """Extract ``claudeAiOauth.accessToken`` from a credentials JSON document."""
    creds = json.loads(text)
    oauth = creds.get('claudeAiOauth') if isinstance(creds, dict) else None
    return oauth.get('accessToken') or None if isinstance(oauth, dict) else None


def _read_keychain_token_uncached() -> str | None:
    for service in keychain_service_names():
        try:
            proc = subprocess.run(
                [_SECURITY, 'find-generic-password', '-s', service, '-w'],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=5,
            )
        except Exception:
            return None
        if proc.returncode != 0:
            continue  # 44: no such item
        try:
            token = _token_from_json(proc.stdout.strip())
        except ValueError:
            continue
        if token:
            return token
    return None


def _read_keychain_token() -> str | None:
    """Return the access token stored in the macOS Keychain, or None."""
    global _keychain_cache
    if sys.platform != 'darwin':
        return None
    with _keychain_lock:
        now = time.monotonic()
        if _keychain_cache is not None and now - _keychain_cache[0] < _KEYCHAIN_TTL:
            return _keychain_cache[1]
        token = _read_keychain_token_uncached()
        _keychain_cache = (now, token)
        return token


def _read_file_token() -> str | None:
    """Return the access token from ``.credentials.json``, or None."""
    if not CLAUDE_CREDENTIALS.exists():
        return None

    try:
        return _token_from_json(CLAUDE_CREDENTIALS.read_text())
    except (OSError, ValueError):
        # OSError also covers a read racing a concurrent write (the file is
        # rewritten on token rotation/account switch); treat it as "no token
        # right now" rather than letting it crash a caller.
        return None


def read_access_token() -> str | None:
    """Read the current access token: macOS Keychain first, then the credentials file."""
    return _read_keychain_token() or _read_file_token()


def api_headers() -> dict[str, str] | None:
    """Return auth headers for the Anthropic OAuth API, or None."""
    token = read_access_token()
    if not token:
        return None

    return {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
        'User-Agent': _user_agent(),
        'anthropic-beta': 'oauth-2025-04-20',
    }


def fetch_usage() -> dict[str, Any]:
    """Fetch usage data from the Anthropic OAuth usage API."""
    headers = api_headers()
    if not headers:
        return {'error': T['no_token']}

    try:
        resp = requests.get(API_URL_USAGE, headers=headers, timeout=10)
        resp.raise_for_status()
        return _merge_scoped_limits(resp.json())
    except requests.ConnectionError:
        return {'error': T['connection_error']}
    except requests.HTTPError as e:
        code = e.response.status_code if e.response is not None else 0
        server_msg = _extract_server_message(e.response)
        extra: dict[str, Any] = {}
        if server_msg:
            extra['server_message'] = server_msg

        if code == 401:
            return {**extra, 'error': T['auth_expired'], 'auth_error': True}
        if code == 429:
            retry = _parse_retry_after(e.response)
            if retry is not None:
                extra['retry_after'] = retry
            return {**extra, 'error': T['http_error'].format(code=429), 'rate_limited': True}
        if 500 <= code < 600:
            return {**extra, 'error': T['server_error'].format(code=code)}
        return {**extra, 'error': T['http_error'].format(code=code or '?')}
    except Exception:
        return {'error': T['connection_error']}


def fetch_profile() -> dict[str, Any] | None:
    """Fetch account profile from the Anthropic OAuth profile API."""
    headers = api_headers()
    if not headers:
        return None

    try:
        resp = requests.get(API_URL_PROFILE, headers=headers, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


# Helpers


def _merge_scoped_limits(data: dict[str, Any]) -> dict[str, Any]:
    """Expose model-scoped limits from the ``limits`` array as quota fields.

    Newer usage responses carry per-model weekly limits only inside the
    ``limits`` array (via ``scope.model``), no longer as top-level fields
    like ``seven_day_sonnet``.  To keep them visible without hardcoding any
    field name, each active scoped limit is mapped onto a synthetic quota
    field that the existing field-name auto-detection understands.

    The period prefix is derived from the response, not assumed: the
    non-scoped limit of the same ``group`` shares its ``resets_at`` with an
    existing top-level quota field, whose name supplies the prefix (e.g. a
    weekly limit scoped to Fable becomes ``seven_day_fable``).  Inactive
    scoped limits (no reset window) are still surfaced at 0% so the model's
    limit is visible before it is first used; an existing top-level field is
    never overwritten (it carries higher-precision data).

    Parameters
    ----------
    data : dict
        Raw usage API response.

    Returns
    -------
    dict
        The response with synthetic quota fields added for any model-scoped
        limits not already present as top-level fields.
    """
    limits = data.get('limits')
    if not isinstance(limits, list):
        return data

    # resets_at -> existing top-level quota field name (the prefix source)
    reset_to_field: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(value, dict) and value.get('utilization') is not None:
            resets_at = value.get('resets_at')
            if resets_at:
                reset_to_field.setdefault(resets_at, key)

    # group -> period prefix, via the non-scoped limit's shared reset time
    group_prefix: dict[str, str] = {}
    for limit in limits:
        if not isinstance(limit, dict) or limit.get('scope'):
            continue
        group = limit.get('group')
        resets_at = limit.get('resets_at')
        if group and resets_at and resets_at in reset_to_field:
            group_prefix.setdefault(group, reset_to_field[resets_at])

    merged = dict(data)
    for limit in limits:
        if not isinstance(limit, dict):
            continue
        model = (limit.get('scope') or {}).get('model') or {}
        display_name = model.get('display_name')
        prefix = group_prefix.get(limit.get('group'))
        if not display_name or not prefix:
            continue

        field = f'{prefix}_{_model_slug(display_name)}'
        if merged.get(field) is not None:
            continue
        merged[field] = {'utilization': float(limit.get('percent') or 0), 'resets_at': limit.get('resets_at')}

    return merged


def _model_slug(display_name: str) -> str:
    """Convert a model display name into a field-name suffix (e.g. ``'Fable'`` -> ``'fable'``)."""
    cleaned = ''.join(char if char.isalnum() else ' ' for char in display_name.lower())
    return '_'.join(cleaned.split())


def _user_agent() -> str:
    """Return the User-Agent string with the installed Claude Code version."""
    from .claude_cli import CLAUDE_CLI_PATH, cli_version

    version = cli_version(CLAUDE_CLI_PATH)
    return f'claude-code/{version}' if version else _FALLBACK_USER_AGENT


def _extract_server_message(response: requests.Response | None) -> str | None:
    """Extract ``error.message`` from a JSON error response body.

    Strips the trailing "Please try again later." suffix that the API
    appends to some error messages - the app retries automatically, so
    the advice would be misleading.
    """
    if response is None:
        return None
    try:
        msg = response.json().get('error', {}).get('message') or None
        if msg:
            for suffix in (' Please try again later.', ' Please try again later'):
                if msg.endswith(suffix):
                    msg = msg[:-len(suffix)]
            msg = msg.strip()
        return msg or None
    except Exception:
        return None


def _parse_retry_after(response: requests.Response | None) -> int | None:
    """Parse the ``Retry-After`` header as an integer number of seconds."""
    if response is None:
        return None
    raw = response.headers.get('Retry-After')
    if raw is None:
        return None
    try:
        return max(int(raw), 0)
    except (ValueError, TypeError):
        return None
