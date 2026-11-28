#!/bin/sh
# Uninstall Usage Monitor for Claude.
#
#   sudo "/Applications/Usage Monitor for Claude.app/Contents/Resources/uninstall.sh" [--purge]
#
# Removes the app, the installer receipt and the invoking user's
# "start at login" LaunchAgents.  --purge also deletes the saved popup
# position and settings in ~/Library/Application Support.
set -u

APP="/Applications/Usage Monitor for Claude.app"
PKG_ID="io.github.usage-monitor-for-claude"
PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

if [ "$(id -u)" -ne 0 ]; then
    echo "Please run with sudo:" >&2
    echo "  sudo \"$0\"${1:+ $1}" >&2
    exit 1
fi

# The user whose LaunchAgents and settings to clean up.
TARGET_USER="${SUDO_USER:-$(/usr/bin/stat -f %Su /dev/console)}"
TARGET_HOME=$(/usr/bin/dscl . -read "/Users/$TARGET_USER" NFSHomeDirectory 2>/dev/null | /usr/bin/awk '{print $2}')

/usr/bin/pkill -f "Usage Monitor for Claude.app/Contents/MacOS/" 2>/dev/null || true

if [ -n "$TARGET_HOME" ] && [ -d "$TARGET_HOME/Library/LaunchAgents" ]; then
    for agent in "$TARGET_HOME"/Library/LaunchAgents/io.github.usage-monitor-for-claude*.plist; do
        [ -e "$agent" ] || continue
        echo "Removing $agent"
        /bin/rm -f "$agent"
    done
fi

if [ "$PURGE" -eq 1 ] && [ -n "$TARGET_HOME" ]; then
    echo "Removing $TARGET_HOME/Library/Application Support/usage-monitor-for-claude"
    /bin/rm -rf "$TARGET_HOME/Library/Application Support/usage-monitor-for-claude"
fi

# Delete the bundle last: this script lives inside it.
if [ -d "$APP" ]; then
    echo "Removing $APP"
    /bin/rm -rf "$APP"
fi

/usr/sbin/pkgutil --forget "$PKG_ID" >/dev/null 2>&1 || true

echo "Usage Monitor for Claude has been uninstalled."
