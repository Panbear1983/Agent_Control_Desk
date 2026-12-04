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
in="$1"; out="$2"; voice="${3:-en-US-AvaNeural}"; order="${4:-edge}"   # Peter 2026-11-11: Ava only, no Jenny, Google or Mac fallback even if config omits them
# Peter 2026-10-21: two default voices, picked per message by its script. CJK text -> the Taiwan
# Mandarin voice (HsiaoChen is Ava's nearest zh-TW sibling); anything else keeps the configured voice.
# Override with ZH_VOICE in the profile .env. Mixed text counts as Chinese once ~1 in 4 chars is CJK.
zh_voice="${ZH_VOICE:-zh-TW-HsiaoChenNeural}"
is_zh=0
if command -v python3 >/dev/null; then
  is_zh="$(python3 - "$in" <<'PY'
import sys,re
t=open(sys.argv[1],encoding='utf-8',errors='ignore').read()
letters=[c for c in t if c.isalpha()]
cjk=sum(1 for c in letters if '\u4e00'<=c<='\u9fff' or '\u3400'<=c<='\u4dbf' or '\u3000'<=c<='\u303f' or '\uff00'<=c<='\uffef')
print(1 if letters and cjk*4>=len(letters) else 0)
PY
)"
fi
[ "$is_zh" = 1 ] && voice="$zh_voice"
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
  jq -n --rawfile t "$in" '{contents:[{parts:[{text:$t}]}],generationConfig:{responseModalities:["AUDIO"],
      speechConfig:{voiceConfig:{prebuiltVoiceConfig:{voiceName:"Kore"}}}}}' > "$tmp/req.json"
  curl -sf --max-time 45 -H "x-goog-api-key: $key" -H "Content-Type: application/json" -d @"$tmp/req.json" \
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-tts:generateContent" \
    | jq -r '.candidates[0].content.parts[0].inlineData.data // empty' | base64 -D > "$tmp/a.pcm" 2>/dev/null
  [ -s "$tmp/a.pcm" ] && "$ffmpeg" -loglevel error -y -f s16le -ar 24000 -ac 1 -i "$tmp/a.pcm" "$tmp/a.wav" \
    && src="$tmp/a.wav"
}

try_mac() {
  local v
  if [ "$is_zh" = 1 ]; then
    v="$(/usr/bin/say -v '?' | grep -E 'zh_TW' | head -1 | sed -E 's/ +zh_TW.*//')"
    /usr/bin/say -v "${v:-Meijia}" -r 185 -f "$in" -o "$tmp/a.aiff" && src="$tmp/a.aiff"
    return
  fi
  v="$(/usr/bin/say -v '?' | grep -E 'en_(US|GB|AU)' | grep -E '\((Premium|Enhanced)\)' | head -1 \
       | sed -E 's/ +en_[A-Z]{2} +#.*//; s/ +\(English.*//')"
  /usr/bin/say -v "${v:-Samantha}" -r 185 -f "$in" -o "$tmp/a.aiff" && src="$tmp/a.aiff"
}

src=""
# Assistant profile: Peter wants Ava for the whole session and no mid-session voice switching.
# Ava (edge) is never skipped by the 10-minute "down" marker and is retried up to 5 times with
# backoff (~10 s total) before any fallback voice is used for that sentence.
for v in $order; do
  if [ "$v" = edge ]; then
    for wait in 0 1 2 3 4; do
      sleep "$wait"
      if try_edge; then break; fi
    done
    [ -n "$src" ] && break
    echo "edge voice failed after retries, trying next" >&2
    continue
  fi
  if [ "$v" != mac ] && recently_failed "$v"; then continue; fi
  if "try_$v"; then mark "$v" ok; break; fi
  echo "$v voice failed, trying next" >&2
  mark "$v" down
done
[ -n "$src" ] || exit 1
"$ffmpeg" -loglevel error -y -i "$src" "$out"
