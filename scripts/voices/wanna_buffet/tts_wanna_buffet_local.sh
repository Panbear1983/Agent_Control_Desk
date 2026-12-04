#!/bin/bash
# Wanna Buffet voice, one voice per language and nothing else (Peter 2026-11-11, 2026-11-23):
#   English -> local Kokoro "am_santa" (no internet)
#   Chinese -> Microsoft Edge "zh-CN-YunjianNeural" at -5% (Peter 2026-11-24 ~14:55: the default Chinese voice; YunJhe forbidden forever; agents.toml voice_zh and botffet_voice.json match)
# The language is picked from the text itself, like ~/.hermes/scripts/tts_natural.sh: a line whose
# non-ASCII bytes outnumber its Latin letters is Chinese. There is NO fallback: if the voice for that
# language fails, this exits 1 (the line stays silent) and logs it. Never the Mac voice, never a
# stand-in voice. (2026-11-23: Chinese added for the 爸菲特 bot takeover, kanban t_bad89d31.)
# Usage: tts_wanna_buffet_local.sh <text_file> <output_file> [voice]
set -u
in="$1"; out="$2"; voice="${3:-am_santa}"
case "$voice" in am_*|af_*|bm_*|bf_*) ;; *) voice="am_santa";; esac   # an old Edge name in config must not matter
ZH_VOICE="zh-CN-YunjianNeural"   # Peter 2026-11-24 14:5x: the DEFAULT Chinese voice (Yunjian). YunJhe is forbidden forever.
ZH_RATE="-5%"
LOG="${WB_TTS_LOG:-$HOME/.hermes/profiles/wanna-buffet/logs/tts_voice_used.log}"; mkdir -p "$(dirname "$LOG")"

if [ "$(LC_ALL=C tr -cd '\200-\377' < "$in" | wc -c)" -gt "$(LC_ALL=C tr -cd 'A-Za-z' < "$in" | wc -c)" ]; then
  # Chinese: Edge Yunjian through Microsoft's new address (edge_tts_newhost.py; the stock library's
  # old address answers 403 since 2026-10-10).
  NEWHOST="${WB_EDGE_NEWHOST:-$HOME/.local/bin/edge_tts_newhost.py}"
  FF=/opt/homebrew/bin/ffmpeg; [ -x "$FF" ] || FF=$(command -v ffmpeg)
  py=""
  for c in ${WB_EDGE_PY:-} /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
           $(ls -td "$HOME"/.hermes/installs/*/environments/*/venv/bin/python 2>/dev/null); do
    [ -x "$c" ] && "$c" -c 'import edge_tts' 2>/dev/null && { py="$c"; break; }
  done
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  # 2026-11-24: Microsoft's service fails now and then; the SAME voice is tried up to 3 times (never another voice)
  ok=0
  if [ -n "$py" ] && [ -f "$NEWHOST" ] && [ -n "$FF" ]; then
    for try in 1 2 3; do
      rm -f "$tmp/a.mp3"
      "$py" "$NEWHOST" --voice "$ZH_VOICE" --rate="$ZH_RATE" --file "$in" --write-media "$tmp/a.mp3" >/dev/null 2>&1 \
        && [ -s "$tmp/a.mp3" ] && "$FF" -loglevel error -y -i "$tmp/a.mp3" "$out" && [ -s "$out" ] && { ok=1; break; }
      sleep 2
    done
  fi
  if [ "$ok" = 1 ]; then
    echo "$(date +%T) edge:$ZH_VOICE" >> "$LOG"; exit 0
  fi
  echo "$(date +%T) EDGE $ZH_VOICE FAILED, Chinese line stays silent" >> "$LOG"; exit 1
fi

KPY="${WB_KOKORO_PY:-$HOME/.local/share/claude-voice/venv/bin/python}"; KSAY="${WB_KOKORO_SAY:-$HOME/.claude/hooks/kokoro_say.py}"
if [ -x "$KPY" ] && "$KPY" "$KSAY" "$in" "$out" "$voice" 2>/dev/null && [ -s "$out" ]; then
  echo "$(date +%T) kokoro:$voice" >> "$LOG"; exit 0
fi
echo "$(date +%T) KOKORO FAILED, line stays silent" >> "$LOG"; exit 1
