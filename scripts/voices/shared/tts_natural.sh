#!/bin/bash
# Natural spoken replies for every Hermes profile (tts.providers.natural, type: command).
# Tries each voice in ORDER until one produces audio:
#   edge   - Microsoft Edge neural voice (Jenny/Ava...), free. Dialled through Microsoft's
#            NEW address via ~/.local/bin/edge_tts_newhost.py: Microsoft moved the service
#            on 2026-10-10 and the stock edge-tts library still dials the old one (403).
#   google - Google Gemini TTS voice "Kore" (warm female, nearest to Jenny/Ava). Key from
#            the profile's .env, else ~/.hermes/.env (GOOGLE_API_KEY). Free tier.
#   mac    - macOS `say`: an installed Premium/Enhanced English voice, else Samantha.
#            Last resort only; this is the robotic voice nobody wants.
# A voice that fails is skipped for 10 minutes so every sentence doesn't pay for the retry.
#
# Usage: tts_natural.sh <text_file> <output_file> [edge_voice] [order]
# Profile is taken from HERMES_PROFILE_DIR if set, else from the output path, else default.
set -u
in="$1"; out="$2"; voice="${3:-en-US-JennyNeural}"; order="${4:-edge google mac}"
google_voice="${GOOGLE_TTS_VOICE:-Kore}"
# Language switch (Peter, 2026-10-27): if the text is mostly CJK, speak it with a natural
# Taiwanese-Mandarin voice instead of the English one. Google "Sulafat" is Peter's pick for
# Kylie's Chinese voice (the Edge zh-TW voices sounded robotic to him); Edge HsiaoYu is the
# free fallback, then macOS Mei-Jia. Override with ZH_GOOGLE_VOICE / ZH_EDGE_VOICE.
if [ "$(LC_ALL=C tr -cd '\200-\377' < "$in" | wc -c)" -gt "$(LC_ALL=C tr -cd 'A-Za-z' < "$in" | wc -c)" ]; then
  zh=1; google_voice="${ZH_GOOGLE_VOICE:-Sulafat}"; voice="${ZH_EDGE_VOICE:-zh-TW-HsiaoYuNeural}"; order="google edge mac"
  google_prefix="Speak warmly and naturally in Taiwanese Mandarin, like a friendly travel agent: "
else
  zh=0; google_prefix=""
fi
prof="${HERMES_PROFILE_DIR:-}"
if [ -z "$prof" ]; then
  case "$out" in */.hermes/profiles/*) prof="${out%%/profiles/*}/profiles/$(echo "${out#*/profiles/}" | cut -d/ -f1)";; *) prof="$HOME/.hermes";; esac
fi
newhost="$HOME/.local/bin/edge_tts_newhost.py"
ffmpeg=/opt/homebrew/bin/ffmpeg; [ -x "$ffmpeg" ] || ffmpeg=$(command -v ffmpeg)
state="$HOME/.hermes/cache/tts_fallback"; mkdir -p "$state"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT

# A Python that has edge-tts: the system framework one first (known good), else the newest Hermes env.
py_with_edge() {
  local c
  for c in /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 \
           $(ls -td "$HOME"/.hermes/installs/*/environments/*/venv/bin/python 2>/dev/null) \
           /usr/local/bin/python3; do
    [ -x "$c" ] && "$c" -c 'import edge_tts' 2>/dev/null && { echo "$c"; return 0; }
  done
  return 1
}

recently_failed() { [ -n "$(find "$state/$1.down" -mmin -10 2>/dev/null)" ]; }
mark() { if [ "$2" = ok ]; then rm -f "$state/$1.down"; else touch "$state/$1.down"; fi; }

try_edge() {
  local py; py="$(py_with_edge)" || return 1
  [ -f "$newhost" ] || return 1
  "$py" "$newhost" --voice "$voice" --file "$in" --write-media "$tmp/a.mp3" >/dev/null 2>&1 \
    && [ -s "$tmp/a.mp3" ] && src="$tmp/a.mp3"
}

try_google() {
  local key f
  for f in "$prof/.env" "$HOME/.hermes/.env"; do
    key="$(grep -E '^(GOOGLE|GEMINI)_API_KEY=' "$f" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '"'"'"' ')"
    [ -n "$key" ] && break
  done
  [ -n "$key" ] || return 1
  jq -n --rawfile t "$in" --arg v "$google_voice" --arg p "$google_prefix" \
     '{contents:[{parts:[{text:($p + $t)}]}],
       generationConfig:{responseModalities:["AUDIO"],speechConfig:{voiceConfig:{prebuiltVoiceConfig:{voiceName:$v}}}}}' > "$tmp/req.json"
  curl -sf --max-time 45 -H "x-goog-api-key: $key" -H "Content-Type: application/json" -d @"$tmp/req.json" \
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent" \
    | jq -r '.candidates[0].content.parts[0].inlineData.data // empty' | base64 -D > "$tmp/a.pcm" 2>/dev/null
  [ -s "$tmp/a.pcm" ] && "$ffmpeg" -loglevel error -y -f s16le -ar 24000 -ac 1 -i "$tmp/a.pcm" "$tmp/a.wav" \
    && src="$tmp/a.wav"
}

try_mac() {
  local v
  if [ "$zh" = 1 ]; then
    v="$(/usr/bin/say -v '?' | grep -E 'zh_TW' | grep -E '\((Premium|Enhanced)\)' | head -1 | sed -E 's/ +zh_TW +#.*//; s/ +\(Chinese.*//')"
    /usr/bin/say -v "${v:-Mei-Jia}" -r 185 -f "$in" -o "$tmp/a.aiff" && src="$tmp/a.aiff"; return
  fi
  v="$(/usr/bin/say -v '?' | grep -E 'en_(US|GB|AU)' | grep -E '\((Premium|Enhanced)\)' | head -1 \
       | sed -E 's/ +en_[A-Z]{2} +#.*//; s/ +\(English.*//')"
  /usr/bin/say -v "${v:-Samantha}" -r 185 -f "$in" -o "$tmp/a.aiff" && src="$tmp/a.aiff"
}

src=""
for v in $order; do
  if [ "$v" != mac ] && recently_failed "$v"; then continue; fi
  if "try_$v"; then mark "$v" ok; break; fi
  echo "$v voice failed, trying next" >&2
  mark "$v" down
done
[ -n "$src" ] || exit 1
"$ffmpeg" -loglevel error -y -i "$src" "$out"
