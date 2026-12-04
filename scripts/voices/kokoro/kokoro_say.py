#!/usr/bin/env python3
"""kokoro_say.py TEXTFILE OUT [VOICE] -- one English line made by Kokoro, the local voice (no internet).

Shared by everything that speaks with a Kokoro voice:
  * speak-natural.py (Claude's spoken replies) when its streaming player cannot run,
  * Voice Desk, for any agent whose voice in agents.toml is a Kokoro name (af_heart, am_adam, bf_emma ...),
  * a Hermes profile, as a `type: command` tts provider: {input_path} {output_path} {voice}.
OUT ending in .wav is written as WAV; any other ending (.ogg, .mp3) is converted with ffmpeg.
British voices (bf_/bm_) use British pronunciation. Exit 0 only when OUT exists and is not empty.

Since 2026-11-11 the model lives in its own home, ~/.local/share/claude-voice (model + Python env),
not in the tax project. Run it with ~/.local/share/claude-voice/venv/bin/python.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
import wave

warnings.filterwarnings("ignore")
HOME = os.environ.get("CLAUDE_VOICE_HOME") or os.path.expanduser("~/.local/share/claude-voice")

text = open(sys.argv[1], encoding="utf-8", errors="replace").read().strip()
out = sys.argv[2]
voice = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else "af_heart"
if not text:
    sys.exit(1)

from kokoro_onnx import Kokoro
import numpy as np

k = Kokoro(os.path.join(HOME, "kokoro-v1.0.onnx"), os.path.join(HOME, "voices-v1.0.bin"))
lang = "en-gb" if voice[:1] == "b" else "en-us"
samples, rate = k.create(text, voice=voice, speed=1.0, lang=lang)
pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()

wav = out if out.lower().endswith(".wav") else tempfile.mktemp(suffix=".wav")
with wave.open(wav, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm)
if wav != out:
    ff = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    r = subprocess.run([ff, "-loglevel", "error", "-y", "-i", wav, out], capture_output=True)
    os.remove(wav)
    if r.returncode != 0:
        sys.exit(2)
sys.exit(0 if os.path.exists(out) and os.path.getsize(out) > 0 else 3)
