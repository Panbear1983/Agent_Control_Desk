#!/bin/bash
# SessionStart hook: make Peter's spoken-reply setup come back by itself after any
# reboot, Claude Code update, or settings hiccup. Idempotent, silent when nothing
# is wrong. Peter, 2026-09-17: "every time we either had a system wipe or any update
# that requires reboot, I will always come back to the same voice and the voice is
# always activated."
#
# It (1) re-enables voice mode in settings.json if VOICE_ALWAYS_ON=1,
#    (2) re-registers the Stop hook (speaking) and this SessionStart hook if lost,
#    (3) reinstalls edge-tts in the background if it has vanished.
# Voices themselves are read from ~/.claude/voice-defaults.conf by the Stop hook.

SETTINGS="${VOICE_SETTINGS_FILE:-$HOME/.claude/settings.json}"
CONF="${VOICE_DEFAULTS_CONF:-$HOME/.claude/voice-defaults.conf}"
HOOKS="$HOME/.claude/hooks"
LOG="$HOME/Library/Logs/voice-defaults.log"
STOP_CMD="$HOOKS/speak-response.sh"
START_CMD="$HOOKS/voice-defaults.sh"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

VOICE_ALWAYS_ON=1; VOICE_MODE="hold"
[ -f "$CONF" ] && . "$CONF"
[ -f "$SETTINGS" ] || exit 0
command -v jq >/dev/null 2>&1 || { log "jq missing; cannot check settings"; exit 0; }

changed=""
# (1) voice on. Same keys /voice writes: voice.enabled + legacy voiceEnabled, plus mode.
if [ "$VOICE_ALWAYS_ON" = "1" ]; then
  if ! jq -e '(.voice.enabled // .voiceEnabled) == true and (.voice.mode | type) == "string"' "$SETTINGS" >/dev/null 2>&1; then
    changed="$changed voice-on"
  fi
fi
# (2) hook registrations present?
jq -e --arg c "$STOP_CMD"  '[.hooks.Stop[]?.hooks[]?.command]         | index($c) != null' "$SETTINGS" >/dev/null 2>&1 || changed="$changed stop-hook"
jq -e --arg c "$START_CMD" '[.hooks.SessionStart[]?.hooks[]?.command] | index($c) != null' "$SETTINGS" >/dev/null 2>&1 || changed="$changed sessionstart-hook"

if [ -n "$changed" ]; then
  tmp=$(mktemp "$SETTINGS.XXXXXX")
  jq --arg stop "$STOP_CMD" --arg start "$START_CMD" --arg mode "$VOICE_MODE" --argjson on "$([ "$VOICE_ALWAYS_ON" = "1" ] && echo true || echo false)" '
    (if $on then .voice = ((.voice // {}) + {enabled: true, mode: ((.voice.mode // $mode))}) | .voiceEnabled = true else . end)
    | .hooks = (.hooks // {})
    | (if ([.hooks.Stop[]?.hooks[]?.command] | index($stop)) == null
       then .hooks.Stop = ((.hooks.Stop // []) + [{hooks: [{type: "command", command: $stop, statusMessage: "Speaking response", async: true}]}])
       else . end)
    | (if ([.hooks.SessionStart[]?.hooks[]?.command] | index($start)) == null
       then .hooks.SessionStart = ((.hooks.SessionStart // []) + [{hooks: [{type: "command", command: $start}]}])
       else . end)
  ' "$SETTINGS" > "$tmp" && [ -s "$tmp" ] && jq -e . "$tmp" >/dev/null 2>&1 && mv "$tmp" "$SETTINGS" \
    && log "repaired:$changed" || { rm -f "$tmp"; log "repair FAILED for:$changed (settings left untouched)"; }
fi

# (3) edge-tts present? If not, reinstall quietly in the background; speak-natural.py
#     falls back to Apple say meanwhile, so nothing goes silent.
have_edge=""
for c in "$(command -v edge-tts 2>/dev/null)" "$HOME"/Library/Python/*/bin/edge-tts /opt/homebrew/bin/edge-tts; do
  [ -n "$c" ] && [ -x "$c" ] && { have_edge="$c"; break; }
done
if [ -z "$have_edge" ] && [ ! -f "$HOME/.claude/hooks/state/edge-tts-install.lock" ]; then
  mkdir -p "$HOME/.claude/hooks/state"; touch "$HOME/.claude/hooks/state/edge-tts-install.lock"
  log "edge-tts missing; installing with python3 -m pip --user in background"
  ( python3 -m pip install --user --quiet edge-tts >> "$LOG" 2>&1; rm -f "$HOME/.claude/hooks/state/edge-tts-install.lock" ) &
fi
# (4) Microsoft moved the Edge voice host on 2026-10-10 and the edge-tts library still dials
#     the old one. edge_tts_repair.py rewrites the address inside every installed copy of the
#     library (idempotent, ~0.1s) so a pip reinstall or a new venv can't quietly bring the
#     robotic fallback voice back. Runs in the background; never blocks the session.
REPAIR="$HOME/.local/bin/edge_tts_repair.py"
if [ -f "$REPAIR" ]; then
  ( out=$(python3 "$REPAIR" 2>&1); case "$out" in *FIXED*|*FAIL*) log "edge-tts host repair: $out";; esac ) &
fi
exit 0
