"""Esther's warm voice service: the Agent Control Desk's copy of esther_voice_server.py from her Hermes profile.

Keeps the Kokoro voice model loaded so each spoken sentence takes a fraction of a second instead of ~3 s of model
loading. Listens on 127.0.0.1 only (never the network). Started on demand by esther_tts.py next to this file and exits
by itself after IDLE_EXIT seconds with no requests. POST /speak  body = JSON {"text": ..., "voice": ...}
-> audio in the requested "format": ogg (Telegram), wav or mp3 (local playback), with a little silence in front so a
waking speaker doesn't swallow the first word.

Copied 2026-12-04 (portability brief 2026-11-25, JOB 1); behaviour unchanged. It uses esther_voice.py next to this
file and the model files voice_copies.kokoro_dir() finds, instead of the tax project. Same port as the original
(8795, ESTHER_VOICE_PORT moves it): whichever of the two is running serves both, with the same voice. If one is
already listening this exits at once.
"""
import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(1, str(HERE.parents[2]))
import voice_copies  # noqa: E402
from esther_voice import DEFAULT_VOICE, Voice  # noqa: E402

PORT = int(os.environ.get("ESTHER_VOICE_PORT") or 8795)
IDLE_EXIT = 30 * 60
# Hermes already splits long replies into pieces of at most tts.providers.esther.max_text_length, so the
# Telegram bot's own 3,000-character "the rest is in the text message" cut-off must never apply here.
VOICE = Voice(voice_copies.kokoro_dir() or voice_copies.kokoro_dirs()[0], voice=DEFAULT_VOICE, max_chars=100_000)
LOCK = threading.Lock()
last_used = time.time()


# The file type depends on who will play it. Telegram wants Ogg/Opus for a voice bubble. The Mac's own
# player (afplay, used by Hermes in the terminal) plays Ogg/Opus WRONG: a 4.7 s clip ends after 2 s, so
# every spoken sentence was cut short (found 2026-10-14). It plays WAV and MP3 correctly.
ENCODE = {"ogg": ["-af", "adelay=400:all=1", "-c:a", "libopus", "-b:a", "48k", "-application", "voip", "-f", "ogg"],
          "wav": ["-af", "adelay=200:all=1", "-c:a", "pcm_s16le", "-f", "wav"],
          "mp3": ["-af", "adelay=200:all=1", "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"]}
MAGIC = {"ogg": b"OggS", "wav": b"RIFF", "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")}


def encode(ogg: bytes, fmt: str) -> bytes:
    fmt = fmt if fmt in ENCODE else "ogg"
    p = subprocess.run([VOICE._ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", *ENCODE[fmt], "pipe:1"],
                       input=ogg, capture_output=True, timeout=120)
    return p.stdout if p.returncode == 0 and p.stdout.startswith(MAGIC[fmt]) else ogg


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")

    def do_POST(self):
        global last_used
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            with LOCK:                                     # one synthesis at a time: Kokoro is not re-entrant
                last_used = time.time()
                audio, _ = VOICE.ogg(req["text"], (req.get("voice") or "").strip() or None)
            fmt = (req.get("format") or "ogg").lower()
            audio = encode(audio, fmt)
            self.send_response(200); self.send_header("Content-Type", f"audio/{fmt}")
            self.send_header("Content-Length", str(len(audio))); self.end_headers(); self.wfile.write(audio)
        except Exception as e:
            msg = f"{type(e).__name__}: {e}".encode()[:500]
            self.send_response(500); self.end_headers(); self.wfile.write(msg)


def idle_watch(server):
    while True:
        time.sleep(60)
        if time.time() - last_used > IDLE_EXIT:
            server.shutdown(); return


if __name__ == "__main__":
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(0)                                        # already running
    VOICE.load()                                           # only once the port is ours (the original loads first)
    threading.Thread(target=idle_watch, args=(srv,), daemon=True).start()
    srv.serve_forever()
