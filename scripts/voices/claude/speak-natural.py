#!/usr/bin/env python3
"""speak-natural.py TEXTFILE NEURAL_VOICE [APPLE_VOICE]

Speak a text file with a Microsoft neural voice (edge-tts: free, no API key,
needs internet). Added 2026-09-17 because Peter said the stock Apple voice
"sounds too robotic" and asked for "more natural, but female".

The text is split at sentence ends into ~350-char chunks; chunk N+1 is
synthesised while chunk N plays, so speech starts after about one second
instead of after the whole answer has been rendered. If synthesis fails (no
network, service down, edge-tts missing) the rest of the answer stays silent:
no backup voice since 2026-11-18 (voice-desk no-fallback edit; Peter 2026-11-13: "no
fallback voice for every claude session"). APPLE_VOICE only marks a Chinese answer.

Run detached by speak-response.sh. SIGTERM/SIGHUP stop playback at once.
"""
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile

def find_edge_tts():
    """edge-tts wherever it is installed: $EDGE_TTS, PATH, any user-site Python, Homebrew."""
    import glob, shutil
    cands = [os.environ.get("EDGE_TTS", ""), shutil.which("edge-tts") or ""]
    cands += sorted(glob.glob(os.path.expanduser("~/Library/Python/*/bin/edge-tts")), reverse=True)
    cands += ["/opt/homebrew/bin/edge-tts", "/usr/local/bin/edge-tts"]
    for c in cands:
        if c and os.access(c, os.X_OK):
            return c
    return ""


EDGE_TTS = find_edge_tts()
# 2026-10-12: Microsoft moved the Edge voice service to a new address on 2026-10-10 and
# the edge-tts CLI (7.2.8) still dials the old one, which now refuses everything with
# 403 -- so every reply fell back to the robotic Apple voice. edge_tts_newhost.py is the
# same library pointed at the new address (shared with the Telegram bots); it runs under
# this interpreter, which has edge-tts installed. The plain CLI stays as the fallback for
# the day the library ships its own fix and the helper is removed.
EDGE_NEWHOST = os.path.expanduser("~/.local/bin/edge_tts_newhost.py")
REAL_AFPLAY = os.environ.get("VOICE_DESK_REAL_AFPLAY", "/usr/bin/afplay")


def pick_player():
    """2026-11-09 (Voice Desk step 4): join the speech queue so Claude never talks over another agent.
    ~/bin/afplay is Voice Desk's stand-in (install_speechq.sh): it waits its turn, plays with the real afplay
    and falls back to it by itself if Voice Desk is missing. The off switch ~/.voice_desk/speech/off, or no
    stand-in installed, means the old behaviour: play straight with the real afplay."""
    state = os.environ.get("VOICE_DESK_STATE") or os.path.expanduser("~/.voice_desk")
    stand_in = os.environ.get("VOICE_DESK_AFPLAY_STANDIN") or os.path.expanduser("~/bin/afplay")
    if not os.path.exists(os.path.join(state, "speech", "off")) and os.access(stand_in, os.X_OK):
        return stand_in
    return REAL_AFPLAY


AFPLAY = pick_player()
PLAY_ENV = dict(os.environ, VOICE_DESK_SPEAKER="claude")      # the queue lists this voice as Claude
CHUNK_CHARS = 350

textfile = sys.argv[1]
neural = sys.argv[2] if len(sys.argv) > 2 else ""
apple = sys.argv[3] if len(sys.argv) > 3 else ""

try:
    with open(textfile, encoding="utf-8", errors="replace") as fh:
        text = fh.read().strip()
except OSError:
    sys.exit(0)
if not text:
    sys.exit(0)

tmpdir = tempfile.mkdtemp(prefix="speak-natural-")
children = []


def cleanup():
    shutil.rmtree(tmpdir, ignore_errors=True)


def stop(*_):
    for p in list(children):
        try:
            p.terminate()
        except Exception:
            pass
    cleanup()
    os._exit(0)


for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, stop)


def chunks(t):
    """Split at sentence ends (English and Chinese punctuation), pack to ~CHUNK_CHARS."""
    parts = re.split(r"(?<=[.!?])\s+|(?<=[。！？])", t)
    out, cur = [], ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if cur and len(cur) + len(p) + 1 > CHUNK_CHARS:
            out.append(cur)
            cur = p
        else:
            cur = (cur + " " + p) if cur else p
    if cur:
        out.append(cur)
    return out or [t]


def synth(i, chunk):
    path = os.path.join(tmpdir, f"{i}.mp3")
    if os.path.isfile(EDGE_NEWHOST):
        cmd = [sys.executable, EDGE_NEWHOST, "--voice", neural, "--text", chunk, "--write-media", path]
    else:
        cmd = [EDGE_TTS, "--voice", neural, "--text", chunk, "--write-media", path]
    # Since Oct 2026 Microsoft's free service refuses roughly half of all requests with 429 "too many
    # requests" and accepts the same request a moment later. One refusal used to hand the rest of the
    # answer to the robotic Mac voice. Now Jenny gets five tries before anything else is used.
    import time
    for attempt in range(5):
        if attempt:
            time.sleep(0.8 * attempt)
        try:
            # 2026-11-11: the service started hanging instead of refusing; a 60 s wait x 5 tries
            # meant minutes of silence, and the next answer cancelled this one before any backup
            # voice spoke. A hang now gets 15 s and goes straight to the local voice.
            r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)
            if r.returncode == 0 and os.path.exists(path) and os.path.getsize(path) > 0:
                if attempt:
                    log(f"chunk {i}: Jenny OK on try {attempt + 1}")
                return path
            err = (r.stderr or b"").decode(errors="replace").strip().splitlines()[-1:] or [""]
            log(f"chunk {i}: Jenny try {attempt + 1} failed: {err[0][:120]}")
        except subprocess.TimeoutExpired:
            log(f"chunk {i}: Jenny try {attempt + 1} hung 15 s; using the local voice")
            return None
        except Exception as e:
            log(f"chunk {i}: Jenny try {attempt + 1} error: {e}")
    return None


def fallback_say(remaining):
    """No backup voice (voice-desk no-fallback edit, 2026-11-18; brief decision 6: "no fallback voice for every
    claude session"). This used to hand the rest to Apple `say`; now the rest of the answer stays silent and the
    log says so. The name is kept so every caller below reads as before."""
    log(f"voice failed: the remaining {len(remaining)} chars stay silent (no backup voice)")
    cleanup()
    os._exit(0)


LOG = os.path.expanduser("~/Library/Logs/speak-natural.log")
KOKORO_PY = os.path.expanduser("~/.local/share/claude-voice/venv/bin/python")   # own home since 2026-11-11
KOKORO_SAY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kokoro_say.py")


def log(msg):
    try:
        import time as _t
        with open(LOG, "a") as fh:
            fh.write(f"{_t.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def fallback_local(remaining):
    """No backup voice (voice-desk no-fallback edit, 2026-11-18): this used to speak the rest with Kokoro af_heart,
    then Apple `say`. Now the rest stays silent; see fallback_say."""
    fallback_say(remaining)


# 2026-11-11 (Peter: "perfect go ahead"): English answers use Kokoro, the local voice, by default --
# no internet, so no throttling or hangs. Microsoft stays for Chinese (apple voice set) and for English
# only if voice-defaults.conf says ENGLISH_ENGINE="edge". Kokoro failing hands the rest to `say` itself.
KOKORO_HOME = os.path.expanduser("~/.local/share/claude-voice")
KOKORO_VENV_PY = os.path.join(KOKORO_HOME, "venv", "bin", "python")
KOKORO_SPEAK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kokoro_speak.py")


def conf_value(key, default):
    """ENGLISH_ENGINE / KOKORO_VOICE_EN from voice-defaults.conf (Voice Desk's agents.toml writes them)."""
    try:
        conf = open(os.environ.get("VOICE_DEFAULTS_CONF") or os.path.expanduser("~/.claude/voice-defaults.conf"),
                    encoding="utf-8").read()
        m = re.search(r'^\s*' + key + r'="?([A-Za-z0-9_\-]+)', conf, re.M)
        return m.group(1) if m else default
    except OSError:
        return default


if not apple and conf_value("ENGLISH_ENGINE", "edge") == "kokoro" and os.access(KOKORO_VENV_PY, os.X_OK) \
        and os.path.isfile(KOKORO_SPEAK):
    k = subprocess.Popen([KOKORO_VENV_PY, KOKORO_SPEAK, textfile, AFPLAY, conf_value("KOKORO_VOICE_EN", "af_heart")],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    children.append(k)
    rc = k.wait()
    children.remove(k)
    if rc == 0:
        cleanup()
        sys.exit(0)
    log(f"kokoro_speak exited {rc}; falling back")
    fallback_say(text)

parts = chunks(text)
if not neural or not (EDGE_TTS or os.path.isfile(EDGE_NEWHOST)):
    fallback_local(text)

nxt = synth(0, parts[0])
if nxt is None:
    fallback_local(text)

for i, chunk in enumerate(parts):
    player = subprocess.Popen([AFPLAY, nxt], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=PLAY_ENV)
    children.append(player)
    if i + 1 < len(parts):
        nxt = synth(i + 1, parts[i + 1])
    player.wait()
    children.remove(player)
    if i + 1 < len(parts) and nxt is None:
        fallback_local(" ".join(parts[i + 1:]))

cleanup()
