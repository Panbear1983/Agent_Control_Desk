#!/usr/bin/env bash
# Stop hook: speak Claude's final response aloud.
#
# Reads the hook input JSON on stdin, picks the FINAL text of the turn that just
# ended, strips markdown, and hands it to speak-natural.py (Microsoft neural
# voice via edge-tts; Apple `say` is the offline fallback). Runs async (see
# settings.json) so it never blocks the session.
#
# How the text is chosen (rewritten 2026-09-17):
#   1. PRIMARY: Claude Code passes `last_assistant_message` in the Stop hook
#      input -- the turn's final assistant text, straight from the process that
#      produced it. The hooks docs say to use it "instead of reading the
#      transcript". No file race, no guessing.
#   2. FALLBACK (field absent/empty, e.g. an older Claude Code): read the
#      transcript, find the last real user prompt (a `user` row whose content is
#      a string, unlike tool_result rows), and take the LAST text-bearing
#      assistant row after it, once the file has stopped growing for ~1.5 s.
#
# Why "newest unspoken row" was wrong (the selector used 2026-08-26..09-17):
#   It returned the moment it saw ANY unspoken text row. Progress notes written
#   between tool calls ("let me confirm that...") are text rows, and when Stop
#   fires the final answer is often not flushed to disk yet -- so the progress
#   note won, got recorded as spoken, and the real answer was skipped for good.
#   Peter heard the 137-char note and never the 1,219-char answer. Selecting per
#   TURN instead of per ROW fixes it.
#
# Double-speak guard: the state file holds a key for the last spoken message
# (prompt_id + text hash on the primary path, the row uuid on the fallback). A
# Stop that fires twice for one turn stays silent the second time.
#
# Set SPEAK_DRY_RUN=1 to print the chosen text instead of speaking it.
# Set SPEAK_STATE_DIR to point state files at a scratch directory for tests.

# Claude Voice (~/GitHub/Claude_Voice) runs its own headless Claude thread and
# speaks the answer itself; it sets VOICE_DESK_LOOP=1 so this hook stays silent
# there instead of speaking every reply a second time (added 2026-10-15).
[ "${VOICE_DESK_LOOP:-}" = "1" ] && exit 0
# Voice Desk can also type into a LIVE Claude session ("talk to Claude", live_claude.py, 2026-10-25)
# and speaks that answer itself; ~/.voice_desk/live_turn exists while such a turn runs. A flag
# older than 15 minutes is a leftover from a crash and is ignored.
if [ -e "$HOME/.voice_desk/live_turn" ] && [ -n "$(find "$HOME/.voice_desk/live_turn" -mmin -15 2>/dev/null)" ]; then
  exit 0
fi
# While the Claude Voice WINDOW is open its open mic hears this Mac's speakers, so a
# spoken answer from any other Claude session gets transcribed and sent to Claude as
# if Peter had said it (happened 2026-10-15). The window holds an exclusive lock on
# ~/.voice_desk/window.lock for as long as it is open; if we cannot take that lock,
# the window is open and every other session stays silent.
# 2026-10-21 Peter: overlap with the always-on listener is fine ("I'll keep track of it"). Create
# ~/.voice_desk/allow_overlap to let Claude speak while the lock is held; delete it to restore the old silence.
if [ -e "$HOME/.voice_desk/window.lock" ] && [ ! -e "$HOME/.voice_desk/allow_overlap" ]; then
  python3 - "$HOME/.voice_desk/window.lock" <<'PY' || exit 0
import fcntl, sys
f = open(sys.argv[1], "a")
try:
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)      # window open -> hook exits 0 above, stays silent
PY
fi

# Gated on Claude Code voice mode. `/voice` writes voice.enabled to settings.json;
# when voice is off, stay silent. Mirrors Claude's own voice.enabled-first check.
jq -e '(.voice.enabled // .voiceEnabled) == true' "$HOME/.claude/settings.json" \
  >/dev/null 2>&1 || exit 0

payload=$(cat)
transcript=$(printf '%s' "$payload" | jq -r '.transcript_path // empty')
session=$(printf '%s' "$payload" | jq -r '.session_id // "default"')
[ -n "$transcript" ] && [ -f "$transcript" ] || exit 0

statedir="${SPEAK_STATE_DIR:-$HOME/.claude/hooks/state}"
mkdir -p "$statedir"
# session_id can contain path-unsafe chars; keep the filename tame.
safe=$(printf '%s' "$session" | tr -c 'A-Za-z0-9_.-' '_')
statefile="$statedir/last-spoken-$safe"
voicefile="$statedir/say-voice-$safe.txt"
payloadfile="$statedir/last-payload-$safe.json"
# Kept on disk so the next session can see exactly what this hook was handed.
printf '%s' "$payload" > "$payloadfile"

# Natural voices (2026-09-17). Peter: "the stock voice sounds too robotic. Is it
# possible for you to change the voice to more natural, but female voice?"
# Microsoft neural voices via edge-tts (free, no key, needs internet), spoken by
# speak-natural.py sentence by sentence. Apple say stays the offline fallback.
# Other good English female options: en-US-JennyNeural, en-US-AriaNeural,
# en-US-EmmaMultilingualNeural, en-GB-SoniaNeural, en-AU-NatashaNeural.
NEURAL_VOICE_EN="en-US-JennyNeural"
NEURAL_VOICE_ZH="zh-TW-HsiaoChenNeural"
SPEAK_NATURAL="$HOME/.claude/hooks/speak-natural.py"
# Peter's standing choices live in one file; it overrides the defaults above.
VOICE_CONF="${VOICE_DEFAULTS_CONF:-$HOME/.claude/voice-defaults.conf}"
[ -f "$VOICE_CONF" ] && . "$VOICE_CONF"

# NOTE for editors: no backticks anywhere inside this $( ... <<'PYEOF' ) block,
# not even in comments -- bash cannot parse them there. Use \x60 in regexes.
text=$(TRANSCRIPT="$transcript" STATEFILE="$statefile" VOICEFILE="$voicefile" PAYLOADFILE="$payloadfile" python3 <<'PYEOF'
import hashlib, json, os, re, sys, time

transcript  = os.environ["TRANSCRIPT"]
statefile   = os.environ["STATEFILE"]
voicefile   = os.environ["VOICEFILE"]
payloadfile = os.environ["PAYLOADFILE"]
settle_secs = float(os.environ.get("SPEAK_SETTLE_SECS", "1.5"))
max_wait    = float(os.environ.get("SPEAK_MAX_WAIT_SECS", "8"))

try:
    last_spoken = open(statefile).read().strip()
except OSError:
    last_spoken = ""

CHECKPOINT_MARK = "Stop hook feedback"

def load_payload():
    try:
        with open(payloadfile, encoding="utf-8", errors="replace") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}

def blocks_text(blocks):
    return "".join(
        b.get("text", "") for b in blocks
        if isinstance(b, dict) and b.get("type") == "text"
    ).strip()

def payload_text(value):
    """last_assistant_message is documented as a string; tolerate a message
    object or a content-block list in case a future version changes shape."""
    if isinstance(value, dict):
        value = value.get("content", value.get("text", ""))
    if isinstance(value, list):
        return blocks_text(value)
    if isinstance(value, str):
        return value.strip()
    return ""

def is_prompt_row(row):
    """A real user prompt. tool_result rows are also type=user but carry a
    content list of tool_result blocks, so they do not start a turn."""
    if row.get("type") != "user":
        return False
    content = (row.get("message") or {}).get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
    return False

def assistant_text(row):
    content = (row.get("message") or {}).get("content")
    if row.get("type") != "assistant" or not isinstance(content, list):
        return ""
    return blocks_text(content)

def turn_final_text():
    """(uuid, text) of the LAST text-bearing assistant row after the last real
    user prompt -- i.e. the final message of the turn -- plus the file size."""
    prompt_text = ""
    best = None
    try:
        size = os.path.getsize(transcript)
        fh = open(transcript, encoding="utf-8", errors="replace")
    except OSError:
        return None, -1
    with fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("isSidechain"):
                continue                      # subagent chatter, not the answer
            if is_prompt_row(row):
                content = (row.get("message") or {}).get("content")
                prompt_text = content if isinstance(content, str) else json.dumps(content)
                best = None                   # a new turn begins; forget the old one
                continue
            text = assistant_text(row)
            if text:
                best = (row.get("uuid") or "", text)
    if best and CHECKPOINT_MARK in prompt_text:
        return None, size                     # memory-save bookkeeping, stay silent
    return best, size

payload = load_payload()
key = text = None

# A Stop that fires because a blocking Stop hook made Claude continue (the
# mempalace auto-save checkpoint) ends a bookkeeping reply, not an answer.
# Speaking it would also kill the real answer still playing (own-pid kill
# below). stop_hook_active is the documented flag for exactly this case.
if payload.get("stop_hook_active"):
    sys.exit(0)

primary = payload_text(payload.get("last_assistant_message"))
if primary:
    # PRIMARY PATH: the turn's final text, handed over by Claude Code itself.
    prompt_id = str(payload.get("prompt_id") or "")
    digest = hashlib.sha1(primary.encode("utf-8")).hexdigest()[:20]
    key, text = "msg:" + prompt_id + ":" + digest, primary
else:
    # FALLBACK: the transcript, per turn, once it has stopped growing.
    deadline = time.time() + max_wait
    prev = None
    stable_since = time.time()
    best = None
    while True:
        best, size = turn_final_text()
        marker = (best[0] if best else None, size)
        now = time.time()
        if marker != prev:
            prev, stable_since = marker, now
        elif best and now - stable_since >= settle_secs:
            break
        if now >= deadline:
            break
        time.sleep(0.25)
    if best:
        key, text = best

if not text or not key or key == last_spoken:
    sys.exit(0)

# --- make it speakable -------------------------------------------------------
text = re.sub(r"\x60{3}.*?\x60{3}", " ", text, flags=re.S)  # fenced code blocks
text = re.sub(r"^\s*\|.*\|\s*$", "", text, flags=re.M)    # table rows
text = re.sub(r"\x60([^\x60]*)\x60", r"\1", text)          # inline code
text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)      # links -> label
text = re.sub(r"[*_#>|]", "", text)                       # leftover markdown
text = re.sub(r"\s+", " ", text).strip()

# No length cap. The old 600-char limit cut 70% of answers short and chopped
# 13% of them mid-sentence (measured over 221 spoken replies, 2026-08-31),
# because its sentence-boundary search only accepted a break in the last 150
# chars of the window and fell back to a bare word cut otherwise. Peter asked
# for the whole answer, every time. Length is now bounded only by the answer.

if not text:
    sys.exit(0)

# Pick a voice for the whole reply: count Chinese characters against Latin
# letters and use whichever language has more of the text. Traditional
# Chinese specifically -> Meijia (Taiwan Mandarin), the voice Peter uses
# elsewhere. No mid-reply voice switching, per Peter's call.
cjk_count = len(re.findall(r"[一-鿿　-〿＀-￯]", text))
latin_count = len(re.findall(r"[A-Za-z]", text))
voice = "Meijia" if cjk_count > latin_count else ""

try:
    with open(voicefile, "w") as fh:
        fh.write(voice)
except OSError:
    pass

try:
    with open(statefile, "w") as fh:
        fh.write(key)
except OSError:
    pass

sys.stdout.write(text)
PYEOF
)

[ -n "$text" ] || exit 0

voice=$(cat "$voicefile" 2>/dev/null)
if [ "$voice" = "Meijia" ]; then neural="$NEURAL_VOICE_ZH"; else neural="$NEURAL_VOICE_EN"; fi

if [ "${SPEAK_DRY_RUN:-}" = "1" ]; then
  printf 'voice=%s neural=%s\n' "${voice:-default}" "$neural"
  printf '%s\n' "$text"
  exit 0
fi

# Stop only THIS session's previous speech, never anyone else's.
#   `killall say` used to kill every speaking process on the Mac. With ~21 live
#   sessions all running this same global hook, any one of them finishing a turn
#   silenced whatever Peter was actually listening to, mid-word. Track our own
#   pid instead: a new answer here replaces the old answer here, and other
#   sessions are left alone.
#
#   The pid must come from the fork itself, NOT from `pgrep -n -x say`. With many
#   sessions speaking at once, "newest say on the machine" is frequently ANOTHER
#   session's process, so this session would record a stranger's pid and cut that
#   stranger off mid-sentence on its next turn while its own speech ran forever.
pidfile="$statedir/say-pid-$safe"
textfile="$statedir/say-text-$safe.txt"

if [ -f "$pidfile" ]; then
  oldpid=$(cat "$pidfile" 2>/dev/null)
  # Confirm the pid is still OUR say before killing — pids get recycled.
  if [ -n "$oldpid" ]; then
    oldcomm=$(ps -o comm= -p "$oldpid" 2>/dev/null)
    oldargs=$(ps -o args= -p "$oldpid" 2>/dev/null)
    case "$oldcomm|$oldargs" in
      say|*speak-natural.py*) kill "$oldpid" 2>/dev/null ;;
    esac
  fi
fi

printf '%s' "$text" > "$textfile"

# Detach the speech into its own SESSION, not just the background.
#   Speaking used to be `nohup say &` from this script. macOS has NO `setsid`
#   binary, so the documented setsid path never ran and `say` stayed inside the
#   hook's own process group (verified: same pgid). This hook is async, so Claude
#   Code kills it — and therefore the whole group — when its timeout expires.
#   With the 600-char cap removed, answers now run 90s+ of audio, so the kill
#   lands mid-sentence. os.setsid() in a double fork puts `say` in a brand-new
#   session with no shared process group, so nothing upstream can reach it.
#   `say -f` also avoids holding a pipe open to a dead parent.
TEXTFILE="$textfile" PIDFILE="$pidfile" VOICE="$voice" NEURAL="$neural" SPEAKER="$SPEAK_NATURAL" python3 <<'PYDETACH' >/dev/null 2>&1
import os, sys

textfile = os.environ["TEXTFILE"]
pidfile  = os.environ["PIDFILE"]
voice    = os.environ.get("VOICE", "")
neural   = os.environ.get("NEURAL", "")
speaker  = os.environ.get("SPEAKER", "")

# speak-natural.py plays the neural voice and execs `say` itself if it cannot.
say_argv = [sys.executable, speaker, textfile, neural, voice]

r, w = os.pipe()
if os.fork() == 0:                      # child
    os.close(r)
    os.setsid()                         # new session -> new process group leader
    grandchild = os.fork()
    if grandchild == 0:                 # grandchild: becomes the speaker
        os.close(w)
        null = os.open(os.devnull, os.O_RDWR)
        os.dup2(null, 0); os.dup2(null, 1); os.dup2(null, 2)
        try:
            os.execv(say_argv[0], say_argv)
        except Exception:
            pass
        os._exit(127)
    os.write(w, str(grandchild).encode())
    os.close(w)
    os._exit(0)

os.close(w)
os.waitpid(-1, 0)                       # reap the intermediate child immediately
pid = os.read(r, 32).decode().strip()
os.close(r)
if pid:
    with open(pidfile, "w") as fh:
        fh.write(pid)
PYDETACH

exit 0
