"""
macOS Locale
=============

Bridges the macOS language and region preferences to the POSIX locale
world Python uses.

An app started from Finder, the Dock or launchd gets no ``LANG``, so
``locale.getlocale()`` reports nothing and ``setlocale(..., '')`` falls
back to the C locale - the popup would be English and use C time and
currency formats on every Mac.  :func:`ensure_locale_env` derives
``LANG`` from the Region setting, and :func:`preferred_language`
returns the first preferred UI language for the translations.

Kept free of package imports: the entry point calls it before
``settings`` reads the locale at import time.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

__all__ = ['ensure_locale_env', 'preferred_language', 'to_posix_locale']

_LOCALE_ROOT = Path('/usr/share/locale')

# Script subtags that select the Chinese file variant shipped in locale/.
_CHINESE_SCRIPTS = {'hans': 'CN', 'hant': 'TW'}


def to_posix_locale(identifier: str) -> str:
    """Convert an Apple locale/language identifier to ``ll_RR`` form.

    Examples: ``'es-ES'`` -> ``'es_ES'``, ``'en_US@rg=dezzzz'`` ->
    ``'en_US'``, ``'zh-Hans-CN'`` -> ``'zh_CN'``, ``'zh-Hant'`` ->
    ``'zh_TW'``, ``'pt-BR'`` -> ``'pt_BR'``, ``'de'`` -> ``'de'``.
    """
    text = (identifier or '').split('@', 1)[0].strip()
    if not text:
        return ''
    parts = [part for part in re.split(r'[-_]', text) if part]
    language = parts[0].lower()
    rest = parts[1:]

    region = ''
    for part in rest:
        lowered = part.lower()
        if language == 'zh' and lowered in _CHINESE_SCRIPTS:
            # The script, not the region, picks the shipped file variant.
            return f'zh_{_CHINESE_SCRIPTS[lowered]}'
        if len(part) == 4 and part.isalpha():
            continue  # other script subtags carry no region
        if (len(part) == 2 and part.isalpha()) or (len(part) == 3 and part.isdigit()):
            region = part.upper()
            break

    return f'{language}_{region}' if region else language


def _defaults_read(key: str) -> str:
    try:
        proc = subprocess.run(
            ['/usr/bin/defaults', 'read', '-g', key],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return ''
    return proc.stdout if proc.returncode == 0 else ''


def _apple_languages() -> list[str]:
    try:
        from Foundation import NSLocale
        return [str(lang) for lang in (NSLocale.preferredLanguages() or [])]
    except Exception:
        pass
    # Plist array output: ( "es-ES", "en-US" )
    return re.findall(r'"?([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)"?\s*,?\s*$', _defaults_read('AppleLanguages'), re.M)


def _apple_locale() -> str:
    try:
        from Foundation import NSLocale
        return str(NSLocale.currentLocale().localeIdentifier() or '')
    except Exception:
        pass
    return _defaults_read('AppleLocale').strip()


def preferred_language() -> str:
    """Return the first preferred macOS UI language as ``ll_RR``, or ``''``."""
    if sys.platform != 'darwin':
        return ''
    for language in _apple_languages():
        converted = to_posix_locale(language)
        if converted:
            return converted
    return ''


def ensure_locale_env() -> None:
    """Set ``LANG`` from the macOS Region setting when the environment has none.

    Only a locale the system actually ships (``/usr/share/locale``) is
    used; anything else leaves the environment untouched.
    """
    if sys.platform != 'darwin':
        return
    if os.environ.get('LC_ALL') or os.environ.get('LANG'):
        return

    posix = to_posix_locale(_apple_locale())
    if '_' not in posix:
        return
    candidate = f'{posix}.UTF-8'
    if (_LOCALE_ROOT / candidate).is_dir():
        os.environ['LANG'] = candidate
