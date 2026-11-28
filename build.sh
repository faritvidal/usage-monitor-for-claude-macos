#!/usr/bin/env bash
# Build "Usage Monitor for Claude.app" and a .pkg installer.  macOS only.
#
#   ./build.sh
#
# Output: dist/UsageMonitorForClaude-<version>-<arch>.pkg
#
# The app bundles its own Python interpreter (PyInstaller), so the
# installed app needs nothing else on the Mac.  The package is built for
# the architecture of the Python running the build (arm64 on Apple
# silicon, x86_64 on Intel).
#
# Optional environment variables:
#   PYTHON                    Python 3.9+ used for the build venv (default: python3)
#   DEVELOPER_ID_APPLICATION  "Developer ID Application: Name (TEAMID)" - signs the app
#                             with the hardened runtime (default: ad-hoc signature)
#   DEVELOPER_ID_INSTALLER    "Developer ID Installer: Name (TEAMID)" - signs the .pkg
#   NOTARY_PROFILE            notarytool keychain profile - notarizes and staples the .pkg
#                             (requires both Developer ID variables)
set -euo pipefail

if [ "$(uname -s)" != "Darwin" ]; then
    echo "build.sh must run on macOS (it uses PyInstaller, iconutil, pkgbuild and productbuild)." >&2
    exit 1
fi

ROOT="$(cd "$(dirname "$0")" && pwd)"
PACKAGING="$ROOT/packaging/macos"
BUILD="$ROOT/build/macos"
DIST="$ROOT/dist"

APP_NAME="Usage Monitor for Claude"
BUNDLE_ID="io.github.usage-monitor-for-claude"
VERSION="$(sed -n "s/^__version__ = '\([^']*\)'.*/\1/p" "$ROOT/usage_monitor_for_claude/__init__.py")"
SHORT_VERSION="$(echo "$VERSION" | sed -E 's/^([0-9]+(\.[0-9]+)*).*/\1/')"
PYTHON="${PYTHON:-python3}"
ARCH="$("$PYTHON" -c 'import platform; print(platform.machine())')"

if [ -z "$VERSION" ]; then
    echo "Could not read __version__" >&2
    exit 1
fi

echo "==> Building $APP_NAME $VERSION ($ARCH)"
rm -rf "$BUILD"
mkdir -p "$BUILD" "$DIST"

# ---------------------------------------------------------------------------
# Python environment
# ---------------------------------------------------------------------------
echo "==> Creating build environment"
"$PYTHON" -m venv "$BUILD/venv"
VENV_PY="$BUILD/venv/bin/python"
"$VENV_PY" -m pip install --quiet --upgrade pip
"$VENV_PY" -m pip install --quiet -r "$ROOT/requirements.txt" -r "$ROOT/requirements-build.txt"

echo "==> Running tests"
(cd "$ROOT" && "$VENV_PY" -m unittest discover -s tests)

# ---------------------------------------------------------------------------
# App icon
# ---------------------------------------------------------------------------
echo "==> Creating app icon"
ICONSET="$BUILD/AppIcon.iconset"
ICONS="$ROOT/packaging/icons"
mkdir -p "$ICONSET"
for size in 16 32 128 256; do
    cp "$ICONS/usage-monitor-for-claude-$size.png" "$ICONSET/icon_${size}x${size}.png"
done
cp "$ICONS/usage-monitor-for-claude-32.png" "$ICONSET/icon_16x16@2x.png"
cp "$ICONS/usage-monitor-for-claude-64.png" "$ICONSET/icon_32x32@2x.png"
cp "$ICONS/usage-monitor-for-claude-256.png" "$ICONSET/icon_128x128@2x.png"
sips -z 512 512 "$ICONS/usage-monitor-for-claude-256.png" --out "$ICONSET/icon_256x256@2x.png" >/dev/null
sips -z 512 512 "$ICONS/usage-monitor-for-claude-256.png" --out "$ICONSET/icon_512x512.png" >/dev/null
iconutil -c icns "$ICONSET" -o "$BUILD/AppIcon.icns"

# ---------------------------------------------------------------------------
# App bundle
# ---------------------------------------------------------------------------
echo "==> Building app bundle"
APP_ICNS="$BUILD/AppIcon.icns" BUNDLE_ID="$BUNDLE_ID" \
    "$VENV_PY" -m PyInstaller --noconfirm --clean --log-level WARN \
    --distpath "$BUILD/app" --workpath "$BUILD/work" \
    "$PACKAGING/usage-monitor-for-claude.spec"

APP="$BUILD/app/$APP_NAME.app"
if [ ! -d "$APP" ]; then
    echo "PyInstaller did not produce $APP" >&2
    exit 1
fi

install -m 755 "$PACKAGING/uninstall.sh" "$APP/Contents/Resources/uninstall.sh"

echo "==> Signing app bundle"
if [ -n "${DEVELOPER_ID_APPLICATION:-}" ]; then
    codesign --force --deep --options runtime --timestamp \
        --entitlements "$PACKAGING/entitlements.plist" \
        --sign "$DEVELOPER_ID_APPLICATION" "$APP"
else
    # Ad-hoc: required for arm64 code to run at all; not a Gatekeeper identity.
    codesign --force --deep --sign - "$APP"
fi
codesign --verify --deep --strict "$APP"

# ---------------------------------------------------------------------------
# Installer package
# ---------------------------------------------------------------------------
echo "==> Building installer package"
PKGROOT="$BUILD/pkgroot"
mkdir -p "$PKGROOT/Applications"
ditto "$APP" "$PKGROOT/Applications/$APP_NAME.app"

COMPONENT_PLIST="$BUILD/component.plist"
pkgbuild --analyze --root "$PKGROOT" "$COMPONENT_PLIST" >/dev/null
# Always install into /Applications - never "upgrade" a copy the user
# moved elsewhere, which is what a relocatable bundle would do.
/usr/libexec/PlistBuddy -c "Set :0:BundleIsRelocatable false" "$COMPONENT_PLIST"

chmod 755 "$PACKAGING/scripts/preinstall" "$PACKAGING/scripts/postinstall"
pkgbuild --root "$PKGROOT" \
    --component-plist "$COMPONENT_PLIST" \
    --identifier "$BUNDLE_ID" \
    --version "$SHORT_VERSION" \
    --install-location / \
    --scripts "$PACKAGING/scripts" \
    "$BUILD/component.pkg"

RESOURCES="$BUILD/resources"
mkdir -p "$RESOURCES"
cp "$PACKAGING/resources/welcome.html" "$PACKAGING/resources/conclusion.html" "$RESOURCES/"
cp "$ROOT/LICENSE" "$RESOURCES/LICENSE.txt"

sed -e "s/__ID__/$BUNDLE_ID/g" -e "s/__VERSION__/$SHORT_VERSION/g" -e "s/__ARCH__/$ARCH/g" \
    "$PACKAGING/distribution.xml" > "$BUILD/distribution.xml"

PKG_OUT="$DIST/UsageMonitorForClaude-$VERSION-$ARCH.pkg"
PRODUCT_ARGS=(--distribution "$BUILD/distribution.xml" --resources "$RESOURCES" --package-path "$BUILD")
if [ -n "${DEVELOPER_ID_INSTALLER:-}" ]; then
    PRODUCT_ARGS+=(--sign "$DEVELOPER_ID_INSTALLER")
fi
productbuild "${PRODUCT_ARGS[@]}" "$PKG_OUT"

if [ -n "${NOTARY_PROFILE:-}" ]; then
    if [ -z "${DEVELOPER_ID_APPLICATION:-}" ] || [ -z "${DEVELOPER_ID_INSTALLER:-}" ]; then
        echo "NOTARY_PROFILE requires DEVELOPER_ID_APPLICATION and DEVELOPER_ID_INSTALLER" >&2
        exit 1
    fi
    echo "==> Notarizing"
    xcrun notarytool submit "$PKG_OUT" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$PKG_OUT"
fi

echo "==> Built: $PKG_OUT"
