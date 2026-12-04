#!/usr/bin/env python3
"""kokoro_speak.py TEXTFILE PLAYER [VOICE] -- speak English text with Kokoro, the local voice.

Peter 2026-11-11: Microsoft's free voice hung for good, and he liked the local fallback ("They sound
pretty good ... we can set this voice as a default voice"). Kokoro runs on this Mac with no internet,
so it can't be throttled. Generating a whole answer first meant ~24 s of silence for a normal reply,
so this speaks one piece at a time: piece N+1 is generated while piece N plays, and the first piece
is a single sentence so speech starts in a few seconds.

Lives in its own home (~/.local/share/claude-voice: model + venv), not the tax project.
PLAYER is the afplay to use (Voice Desk's queue stand-in or the real one).
Exit 0 = all spoken. On any failure the rest stays silent and this exits 3 (voice-desk no-fallback edit, 2026-11-18:
no backup voice for any Claude session; it used to hand the rest to macOS `say`).
SIGTERM/SIGHUP/SIGINT stop playback at once (speak-response.sh kills the old reply this way).
"""
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import warnings

warnings.filterwarnings("ignore")

HOME = os.environ.get("CLAUDE_VOICE_HOME") or os.path.expanduser("~/.local/share/claude-voice")
MODEL = os.path.join(HOME, "kokoro-v1.0.onnx")
VOICES = os.path.join(HOME, "voices-v1.0.bin")
PIECE_CHARS = 260

textfile, player = sys.argv[1], sys.argv[2]
voice = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else "af_heart"
text = open(textfile, encoding="utf-8", errors="replace").read().strip()
if not text:
    sys.exit(0)

tmpdir = tempfile.mkdtemp(prefix="kokoro-speak-")
current = []


def stop(*_):
    for p in list(current):
        try:
            p.terminate()
        except Exception:
            pass
    shutil.rmtree(tmpdir, ignore_errors=True)
    os._exit(0)


for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, stop)


def pieces(t):
    """First piece = first sentence (fast start); the rest packed to ~PIECE_CHARS at sentence ends."""
    sents = [s.strip() for s in re.split(r"(?<=[.!?:;])\s+|\n+", t) if s.strip()]
    if not sents:
        return [t]
    out, cur = [sents[0]], ""
    for s in sents[1:]:
        if cur and len(cur) + 1 + len(s) > PIECE_CHARS:
            out.append(cur)
            cur = s
        else:
            cur = (cur + " " + s) if cur else s
    if cur:
        out.append(cur)
    return out


def say_rest(rest):
    """No backup voice: the rest stays silent (exit 3 tells speak-natural.py that Kokoro failed)."""
    shutil.rmtree(tmpdir, ignore_errors=True)
    os._exit(3 if rest.strip() else 0)


parts = pieces(text)
try:
    from kokoro_onnx import Kokoro
    import numpy as np
    import wave
    k = Kokoro(MODEL, VOICES)
except Exception:
    say_rest(text)

ready = queue.Queue(maxsize=2)


def make():
    for i, p in enumerate(parts):
        try:
            samples, rate = k.create(p, voice=voice, speed=1.0, lang="en-gb" if voice[:1] == "b" else "en-us")
            path = os.path.join(tmpdir, f"{i}.wav")
            pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
            with wave.open(path, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm)
            ready.put((i, path))
        except Exception:
            ready.put((i, None))
            return
    ready.put((len(parts), None))


threading.Thread(target=make, daemon=True).start()
env = dict(os.environ, VOICE_DESK_SPEAKER="claude")
while True:
    i, path = ready.get()
    if path is None:
        if i < len(parts):
            say_rest(" ".join(parts[i:]))
        break
    p = subprocess.Popen([player, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    current.append(p)
    p.wait()
    current.remove(p)
    try:
        os.remove(path)
    except OSError:
        pass
shutil.rmtree(tmpdir, ignore_errors=True)
