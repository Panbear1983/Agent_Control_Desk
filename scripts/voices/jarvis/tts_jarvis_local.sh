#!/bin/bash
# Jarvis voice: the Agent Control Desk's copy of ~/.hermes/profiles/orchestrator/scripts/tts_jarvis_local.sh, taken
# 2026-12-04 (portability brief 2026-11-25, JOB 1). Behaviour unchanged: local Kokoro ONLY, at 1.2x. No Microsoft, no
# Jenny, no substitute voice (Peter 2026-11-11). If Kokoro fails this exits 1 (the line stays silent) and logs it; it
# never speaks in another voice. Differences from the original: the Kokoro script and the shared speaker come from
# this repository (scripts/voices/kokoro/kokoro_say.py, speak_any.py), and the log goes to the desk's own folder when
# Jarvis's profile is not on this Mac. The original stays in his profile for his Telegram voice.
# Usage: tts_jarvis_local.sh <text_file> <output_file> [voice]
set -u
in="$1"; out="$2"; voice="${3:-am_puck}"
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
# voice-desk: any bank voice (shared speaker), 2026-11-18 (Peter: "yes" to the full voice list for every agent). Jarvis's own Kokoro voices
# (am_/af_/bm_/bf_) are made here as before; any other voice in the bank is made by Voice Desk's shared speaker
# (speak_any.py), exactly that voice and nothing else. If it fails the line stays silent (exit 1): it is never
# turned into am_puck or any other stand-in voice.
native=1; case "$voice" in am_*|af_*|bm_*|bf_*) ;; *) native=0;; esac
if [ -n "${JARVIS_TTS_LOG:-}" ]; then LOG="$JARVIS_TTS_LOG"
elif [ -d "$HOME/.hermes/profiles/orchestrator" ]; then LOG="$HOME/.hermes/profiles/orchestrator/logs/tts_voice_used.log"
else LOG="${VOICE_DESK_STATE:-$HOME/.voice_desk}/logs/tts_jarvis.log"; fi
mkdir -p "$(dirname "$LOG")"
# text that is mostly Chinese cannot be spoken by an English Kokoro voice: stay silent, do not use Microsoft
if [ "$(LC_ALL=C tr -cd '\200-\377' < "$in" | wc -c)" -gt "$(LC_ALL=C tr -cd 'A-Za-z' < "$in" | wc -c)" ]; then
  echo "$(date +%T) non-English line, silent (no Microsoft fallback)" >> "$LOG"; exit 1
fi
SPEED="${JARVIS_TTS_SPEED:-1.2}"
if [ "$native" = 0 ]; then
  SA="${VOICE_DESK_SPEAK_ANY:-$REPO/speak_any.py}"
  SPY="${VOICE_DESK_SPEAK_PY:-$REPO/.venv/bin/python}"
  if [ -x "$SPY" ] && [ -f "$SA" ] && "$SPY" "$SA" "$in" "$out" "$voice" "$SPEED" 2>>"$LOG" && [ -s "$out" ]; then
    echo "$(date +%T) shared speaker:$voice x$SPEED" >> "$LOG"; exit 0
  fi
  echo "$(date +%T) SHARED SPEAKER FAILED for $voice, line stays silent" >> "$LOG"; exit 1
fi
KPY="${VOICE_DESK_KOKORO_PY:-$HOME/.local/share/claude-voice/venv/bin/python}"
KSAY="$REPO/scripts/voices/kokoro/kokoro_say.py"
FF=/opt/homebrew/bin/ffmpeg; [ -x "$FF" ] || FF=$(command -v ffmpeg)
if [ -x "$KPY" ] && "$KPY" "$KSAY" "$in" "$out" "$voice" 2>/dev/null && [ -s "$out" ]; then
  if [ "$SPEED" != "1.0" ] && [ -n "$FF" ]; then
    tmpf="$out.speed.${out##*.}"
    if "$FF" -loglevel error -y -i "$out" -filter:a "atempo=$SPEED" "$tmpf" && [ -s "$tmpf" ]; then mv "$tmpf" "$out"; else rm -f "$tmpf"; echo "$(date +%T) speed-up failed, normal speed used" >> "$LOG"; fi
  fi
  echo "$(date +%T) kokoro:$voice x$SPEED" >> "$LOG"; exit 0
fi
echo "$(date +%T) KOKORO FAILED, line stays silent" >> "$LOG"; exit 1
