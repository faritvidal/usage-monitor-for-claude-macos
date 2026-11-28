# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller spec for "Usage Monitor for Claude.app".
# Invoked by build.sh - see there for the environment variables it sets.
import os
import re
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent.parent
PACKAGE = ROOT / 'usage_monitor_for_claude'

VERSION = re.search(r"__version__ = '([^']+)'", (PACKAGE / '__init__.py').read_text(encoding='utf-8')).group(1)
# CFBundleShortVersionString must be numeric: '1.22.0-macos' -> '1.22.0'.
SHORT_VERSION = re.match(r'\d+(?:\.\d+)*', VERSION).group(0)

APP_NAME = 'Usage Monitor for Claude'
BUNDLE_ID = os.environ.get('BUNDLE_ID', 'io.github.usage-monitor-for-claude')

datas = [
    (str(PACKAGE / 'popup'), 'usage_monitor_for_claude/popup'),
    (str(PACKAGE / 'fonts'), 'usage_monitor_for_claude/fonts'),
    (str(PACKAGE / 'notification_logo.png'), 'usage_monitor_for_claude'),
    (str(ROOT / 'locale'), 'locale'),
]

a = Analysis(
    [str(Path(SPECPATH) / 'launcher.py')],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=[
        'objc', 'AppKit', 'Foundation', 'WebKit', 'Quartz', 'PyObjCTools.AppHelper',
    ],
    excludes=['tkinter', 'gi', 'unittest', 'pydoc'],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    argv_emulation=False,
    target_arch=os.environ.get('TARGET_ARCH') or None,
    # Signing happens in build.sh after the uninstaller is added to the bundle.
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=APP_NAME)

app = BUNDLE(
    coll,
    name=f'{APP_NAME}.app',
    icon=os.environ.get('APP_ICNS') or None,
    bundle_identifier=BUNDLE_ID,
    version=SHORT_VERSION,
    info_plist={
        'CFBundleName': APP_NAME,
        'CFBundleDisplayName': APP_NAME,
        'CFBundleShortVersionString': SHORT_VERSION,
        'CFBundleVersion': SHORT_VERSION,
        'LSApplicationCategoryType': 'public.app-category.utilities',
        # Menu bar only: no Dock icon, no app menu.
        'LSUIElement': True,
        'LSMinimumSystemVersion': '11.0',
        'NSHighResolutionCapable': True,
        'NSHumanReadableCopyright': 'Copyright (c) 2026 Jens Duttke and contributors',
    },
)
