# Usage Monitor for Claude (macOS)

**Monitor your Claude rate limits in real time - right from your Mac's menu bar.**

A macOS port of [Usage Monitor for Claude](https://github.com/jens-duttke/usage-monitor-for-claude) by [Jens Duttke](https://github.com/jens-duttke), built on the [Linux port](https://github.com/jorgealonsodev/usage-monitor-for-claude-linux). A native menu bar app (AppKit + WebKit through PyObjC) that shows your Claude usage at a glance. Rate limits are shared across claude.ai, Claude Code, Claude Code Cowork, and the IDE extensions for VS Code and JetBrains - always know how much of your session and weekly limits (Sonnet, Opus, Fable, Cowork, and any future quota types) you have left.

![Detail popup showing account info and usage bars](screenshot.png)

## Quick start

1. Download the `.pkg` for your Mac from [Releases](https://github.com/faritvidal/usage-monitor-for-claude-macos/releases):

   | Mac | File |
   |---|---|
   | Apple silicon (M1 and later) | `UsageMonitorForClaude-<version>-arm64.pkg` |
   | Intel | `UsageMonitorForClaude-<version>-x86_64.pkg` |

   Not sure? Apple menu > **About This Mac**: "Chip: Apple M..." means Apple silicon.

2. Double-click the `.pkg` and follow the installer. The app is installed into `/Applications` and starts right away.

3. Look for the **C** icon with two bars in the menu bar. **Click** it for the usage popup, **right-click** (or Control-click) it for the menu. That's it - it authenticates through your existing [Claude Code](https://docs.anthropic.com/en/docs/claude-code) login, no API key needed.

To start it at every login, right-click the icon and enable **Start with the system**.

### "The package cannot be opened" / "unidentified developer"

Release builds without a Developer ID signature are blocked by Gatekeeper on first open. Open **System Settings > Privacy & Security**, scroll down to the message about the package, and click **Open Anyway** (on macOS 14 and earlier, Control-click the `.pkg` and choose **Open** also works). Only the installer is affected: once installed, the app runs normally.

## Features

- **Zero configuration** - authenticates through your existing Claude Code login (read from the macOS Keychain)
- **Live menu bar icon** - two [configurable usage bars](docs/configuration.md#tray-icon-bars) or [stacked percentages](docs/configuration.md#tray-icon-bars), following Light/Dark mode, with optional [color levels by usage](docs/configuration.md#tray-icon-color-levels) (traffic-light style)
- **Detail popup** - opens right below the icon; account info, reset countdowns, extra usage, and a bar for [every active quota type](docs/configuration.md#popup-fields); drag it by its header (the position is remembered), pin it open, or trim it to a [compact view](docs/configuration.md#compact-pinned-view)
- **Claude Code versions** - shows the installed version per environment (CLI, VS Code, Cursor, Windsurf, [remote installs](docs/configuration.md#claude-cli-command))
- **Smart alerts** - [per-quota thresholds](docs/configuration.md#alert-thresholds), time-aware mode, reset notifications, and absolute-spend alerts for extra usage
- **[Event commands](docs/event-commands.md)** - run any shell command on quota reset, threshold crossing, startup, or on demand from the menu
- **Time marker** on every bar - see whether usage is ahead of or behind the clock; bars that outpace it turn red
- **Automatic token refresh** - renews the OAuth token via `claude update` in the background
- **Adaptive polling** - faster during active usage, paused when idle or the screen is locked, aligned to quota resets
- **Multi-account** - one instance per account via `--config-dir="<path>"`, each with its own menu bar icon and settings
- **13 languages** - follows your macOS language
- **[Customizable](docs/configuration.md)** - polling, colors, thresholds, fields, and more via one optional JSON file

## Requirements

- macOS 11 (Big Sur) or later, Apple silicon or Intel
- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) installed and logged in (run `claude` once in Terminal and sign in)

The installed app bundles its own Python runtime - nothing else to install.

## How the macOS port works

| Concern | macOS implementation |
|---|---|
| Menu bar icon & menu | `NSStatusItem` + `NSMenu` - left-click opens the popup, right-click the menu |
| Detail popup | Borderless `NSPanel` with a `WKWebView` running the original HTML/CSS/JS popup; closes on Escape, a click elsewhere or focus loss (unless pinned) |
| Credentials | Keychain item `Claude Code-credentials` via `/usr/bin/security`, falling back to `~/.claude/.credentials.json` |
| Notifications | `osascript` `display notification` (listed as "Script Editor" in System Settings > Notifications) |
| Idle / lock detection | Quartz `CGEventSourceSecondsSinceLastEventType` and the session's `CGSSessionScreenIsLocked` |
| Start at login | LaunchAgent in `~/Library/LaunchAgents` |
| Settings & state | `~/Library/Application Support/usage-monitor-for-claude/` |
| Language | macOS preferred language (System Settings > General > Language & Region) |

## Configuration

Place an optional `usage-monitor-settings.json` in `~/Library/Application Support/usage-monitor-for-claude/` - see [docs/configuration.md](docs/configuration.md) for every option, and [docs/event-commands.md](docs/event-commands.md) for event commands. After editing, choose **Restart** from the menu.

### Multiple accounts

Start one instance per Claude config directory:

```bash
open -n -a "Usage Monitor for Claude" --args --config-dir="$HOME/.claude-work"
```

### Diagnostics

Run the app binary from Terminal to see startup diagnostics:

```bash
"/Applications/Usage Monitor for Claude.app/Contents/MacOS/Usage Monitor for Claude" --verbose
```

## Troubleshooting

- **No usage, "no token" warning** - log in with `claude` in Terminal. The app looks for the `Claude Code-credentials` Keychain item; `--verbose` shows whether it was found.
- **No notifications** - allow notifications for **Script Editor** in System Settings > Notifications.
- **Icon hidden behind the notch** - on MacBooks with a notch, too many menu bar items push some out of view. Remove or rearrange items (Command-drag) to make room.

## Uninstall

```bash
sudo "/Applications/Usage Monitor for Claude.app/Contents/Resources/uninstall.sh"
```

Add `--purge` to also remove the saved popup position and settings folder.

## Running from source

```bash
git clone https://github.com/faritvidal/usage-monitor-for-claude-macos.git
cd usage-monitor-for-claude-macos
python3 -m pip install -r requirements.txt
python3 -m usage_monitor_for_claude
```

Run the tests with `python3 -m unittest discover -s tests`.

## Building the installer

On a Mac (Xcode Command Line Tools installed: `xcode-select --install`):

```bash
./build.sh
```

This creates a virtual environment, runs the tests, bundles the app with [PyInstaller](https://pyinstaller.org), and writes `dist/UsageMonitorForClaude-<version>-<arch>.pkg` for the architecture of the Python used (`PYTHON=/path/to/python3 ./build.sh` to pick one). Set `DEVELOPER_ID_APPLICATION`, `DEVELOPER_ID_INSTALLER` and `NOTARY_PROFILE` to sign and notarize - see the header of [build.sh](build.sh).

The [release workflow](.github/workflows/release.yml) builds both the Apple silicon and the Intel package on GitHub-hosted macOS runners for every pull request, and publishes them as a release when a `v<version>` tag is pushed.

## Privacy

See [PRIVACY.md](PRIVACY.md). The app talks only to `api.anthropic.com`, never writes your credentials, and has no telemetry.

## License

This port is licensed under the [GNU GPL v3](LICENSE). It is derived from MIT-licensed work by Jens Duttke and the Linux port's contributors; their notice is kept in [LICENSE-MIT-upstream](LICENSE-MIT-upstream) - see [NOTICE](NOTICE). The bundled DejaVu fonts are under the [Bitstream Vera license](usage_monitor_for_claude/fonts/LICENSE-DejaVu.txt).
