"""Esther's voice: the Agent Control Desk's copy of her Hermes speaking script (esther_tts.py in her profile).

Usage: esther_tts.py <input_text_file> <output_file> [voice]

Copied 2026-12-04 (portability brief 2026-11-25, JOB 1). Same behaviour as the original: the same Kokoro voice,
blends and pronunciation rules (esther_voice.py, a copy of the tax project's voice module), the same warm voice
service on 127.0.0.1:8795, the same hand-over of a voice that is not one of hers to the shared speaker, and the file
type follows the output name (.ogg, .wav, .mp3). What differs is only WHERE things are:

    the Python         the one running this file: the desk's own voice environment (~/.voice_desk/voice-env, made by
                       scripts/voices/make_env.sh), not the tax project's
    the voice module   esther_voice.py next to this file, not the tax project
    the model files    voice_copies.kokoro_dir() (~/.voice_desk/kokoro or ~/.local/share/claude-voice), not the tax project
    the shared speaker speak_any.py in this repository

The original in Esther's profile stays untouched: Hermes uses it for her Telegram voice bubbles.
ESTHER_VOICE_PORT moves the voice service; ESTHER_VOICE_SERVICE=off makes the voice here, in this process, without
asking or starting the service (the desk's silent test uses that, so no background process is left behind).
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))                       # esther_voice.py
sys.path.insert(1, str(REPO))                       # voice_copies.py (standard library only)
import voice_copies  # noqa: E402

PY = sys.executable
SERVER = HERE / "esther_voice_server.py"
PORT = int(os.environ.get("ESTHER_VOICE_PORT") or 8795)
URL = f"http://127.0.0.1:{PORT}/speak"
SERVICE = os.environ.get("ESTHER_VOICE_SERVICE", "on").lower() != "off"


MAGIC = {"ogg": b"OggS", "wav": b"RIFF", "mp3": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")}


def via_service(text: str, voice: str, fmt: str) -> bytes | None:
    try:
        body = json.dumps({"text": text, "voice": voice, "format": fmt}).encode()
        req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=110) as r:
            data = r.read()
        return data if data.startswith(MAGIC.get(fmt, b"OggS")) else None
    except Exception:
        return None


def start_service() -> None:
    subprocess.Popen([PY, str(SERVER)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True,
                     env={**os.environ, "ESTHER_VOICE_PORT": str(PORT)})


ENCODE = {"ogg": ["-af", "adelay=400:all=1", "-c:a", "libopus", "-b:a", "48k", "-application", "voip", "-f", "ogg"],
          "wav": ["-af", "adelay=200:all=1", "-c:a", "pcm_s16le", "-f", "wav"],
          "mp3": ["-af", "adelay=200:all=1", "-c:a", "libmp3lame", "-b:a", "64k", "-f", "mp3"]}


def model_dir() -> Path:
    return voice_copies.kokoro_dir() or voice_copies.kokoro_dirs()[0]     # none found: the Voice says what is missing


def in_process(text: str, voice: str, fmt: str) -> bytes:
    from esther_voice import Voice
    v = Voice(model_dir(), voice=voice or None, max_chars=100_000)
    audio, _ = v.ogg(text)
    p = subprocess.run([v._ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", *ENCODE.get(fmt, ENCODE["ogg"]), "pipe:1"],
                       input=audio, capture_output=True, timeout=120)
    return p.stdout if p.returncode == 0 and p.stdout.startswith(MAGIC.get(fmt, b"OggS")) else audio


# voice-desk: any bank voice (shared speaker), 2026-11-18 (Peter: "yes" to the full voice list for every agent). A voice that is one
# of Esther's own (alloy, heart, the blends ...: esther_voice.py VOICES) is made here exactly as before. Any other
# voice in the bank (am_adam, bm_george, en-US-AvaNeural ...) is made by the desk's shared speaker (speak_any.py),
# exactly that voice: it is never turned into alloy. If it fails nothing is written and this exits 1: the line stays
# silent.
SPEAK_ANY = os.environ.get("VOICE_DESK_SPEAK_ANY") or str(REPO / "speak_any.py")
SPEAK_PY = os.environ.get("VOICE_DESK_SPEAK_PY") or str(REPO / ".venv/bin/python")


def wants_shared_speaker(voice: str) -> bool:
    """True when the voice is not one of Esther's own (no voice at all means her default: hers)."""
    if not voice:
        return False
    try:
        from esther_voice import resolve
    except Exception:
        return voice.endswith("Neural")          # her table cannot be read: a Microsoft name is surely not hers
    return resolve(voice) is None


def via_shared_speaker(src: Path, dst: Path, voice: str) -> int:
    try:
        r = subprocess.run([SPEAK_PY, SPEAK_ANY, str(src), str(dst), voice], capture_output=True, timeout=170)
    except (OSError, subprocess.TimeoutExpired):
        return 1
    return 0 if r.returncode == 0 and dst.exists() and dst.stat().st_size > 0 else 1


def main() -> int:
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    voice = (sys.argv[3] if len(sys.argv) > 3 else "").strip()
    if wants_shared_speaker(voice):
        return via_shared_speaker(src, dst, voice)
    text = src.read_text(encoding="utf-8")
    # The file type follows the name Hermes asks for: .ogg for a Telegram voice bubble, .wav or .mp3 for the
    # Mac's own player in the terminal, which cannot play Ogg/Opus properly (it stops less than halfway).
    fmt = dst.suffix.lower().lstrip(".") or "ogg"
    if fmt not in ENCODE:
        fmt = "ogg"
    audio = via_service(text, voice, fmt) if SERVICE else None
    if audio is None:
        if SERVICE:
            start_service()
        audio = in_process(text, voice, fmt)
    dst.write_bytes(audio)
    return 0


if __name__ == "__main__":
    sys.exit(main())
