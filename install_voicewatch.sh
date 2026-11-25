#!/bin/bash
# Installs the voice check as a launchd job: one READ-ONLY look a minute (acd_voicewatch.py --once), no process stays
# alive in between. Each look reads every Hermes window that voice can wake (herdr pane list / read), the listener's
# log and status file, writes ~/.voice_desk/voicewatch.json for the desk, and sends ONE macOS notification when a
# window turns unreadable, "hello <agent>" fails 3 times in a row, or the listener stops (once per streak).
#
#   ./install_voicewatch.sh --print    show the job file; writes and loads nothing
#   ./install_voicewatch.sh            write ~/Library/LaunchAgents/com.peter.acd-voicewatch.plist and load it
#   ./install_voicewatch.sh --remove   unload it and delete that file
set -u
cd "$(dirname "$0")" || exit 1
label=com.peter.acd-voicewatch
plist="$HOME/Library/LaunchAgents/$label.plist"
py="${VOICE_DESK_PYTHON:-$PWD/.venv/bin/python}"

body() {
cat <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array><string>$py</string><string>$PWD/acd_voicewatch.py</string><string>--once</string></array>
  <key>StartInterval</key><integer>60</integer>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Background</string>
  <key>LowPriorityIO</key><true/>
  <key>Nice</key><integer>10</integer>
  <key>WorkingDirectory</key><string>$PWD</string>
  <key>StandardOutPath</key><string>/dev/null</string>
  <key>StandardErrorPath</key><string>$HOME/.voice_desk/voicewatch.err</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$HOME/.local/bin</string>
    <key>HOME</key><string>$HOME</string>
  </dict>
</dict></plist>
PLIST
}

case "${1:-}" in
  --print) body; exit 0 ;;
  --remove)
    launchctl bootout "gui/$(id -u)/$label" 2>/dev/null
    rm -f "$plist" && echo "voice check removed ($label)"
    exit 0 ;;
  "") ;;
  *) echo "usage: $0 [--print | --remove]" >&2; exit 2 ;;
esac

[ -x "$py" ] || { echo "no python at $py (make the .venv first)" >&2; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.voice_desk"
body > "$plist" || exit 1
plutil -lint "$plist" >/dev/null || { echo "the job file is not valid: $plist" >&2; exit 1; }
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null
launchctl bootstrap "gui/$(id -u)" "$plist" && echo "voice check installed and running ($label), one look a minute"
