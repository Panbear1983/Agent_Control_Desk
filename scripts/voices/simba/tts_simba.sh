#!/bin/bash
# Simba's voice for her Hermes profile (tts provider simba_local): the Agent Control Desk's copy of
# ~/.hermes/profiles/simba/scripts/tts_simba.sh, taken 2026-12-04 (portability brief 2026-11-25, JOB 1).
# The desk itself does not run this file (it runs scripts/voices/simba/simba_voice.py when Simba's switch is on);
# it is here so a new Mac can give Simba's profile the same script. Behaviour unchanged: her own Voice Desk recipe
# (Kokoro am_fenrir plus the scratchy effect from agents.toml) ONLY, no substitute voice (Peter 2026-11-11): if it
# fails this exits 1, the line stays silent, and it is logged. Differences from the original: the paths come from
# this repository and the desk's own voice Python (~/.voice_desk/voice-env), not the tax project's.
# Usage: tts_simba.sh <text_file> <output_file> [voice]
set -u
in="$1"; out="$2"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
LOG="${SIMBA_TTS_LOG:-$HOME/.hermes/profiles/simba/logs/tts_voice_used.log}"; mkdir -p "$(dirname "$LOG")"
PY="${VOICE_DESK_VOICE_PY:-${VOICE_DESK_VOICE_ENV:-$HOME/.voice_desk/voice-env}/bin/python}"
S="$REPO/scripts/voices/simba/simba_voice.py"
TOML="${VOICE_DESK_AGENTS:-$REPO/agents.toml}"
read -r voice effect < <(TOML="$TOML" python3 - <<'PY'
import tomllib,os
d=tomllib.load(open(os.environ['TOML'],'rb'))['agents']['simba']
print(d.get('voice','am_fenrir'), d.get('effect','16'))
PY
)
case "$out" in *.ogg|*.mp3|*.wav) ;; *) out="$out" ;; esac
if [ -x "$PY" ] && "$PY" "$S" "$in" "$out" "$voice" "$effect" 2>>"$LOG" && [ -s "$out" ]; then
  echo "$(date +%T) simba_tts:$voice effect=$effect" >> "$LOG"; exit 0
fi
echo "$(date +%T) SIMBA VOICE FAILED, line stays silent" >> "$LOG"; exit 1
