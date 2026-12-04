"""The agents' speaking scripts, copied into this repository, and the switch that lets the desk use a copy, one agent
at a time (portability brief 2026-11-25, JOB 1 steps 2 and 3).

Until now the desk spoke Jarvis, Esther, Simba, Wanna Buffet and Claude through scripts and Python environments that
live OUTSIDE this folder (a Hermes profile, Claude's hooks, the tax project's Python). A clone of this repository lost
them. The copies live in scripts/voices/<agent>/ and behave the same; the originals stay where they are, untouched,
because the agents keep using them for Telegram and their own windows.

    .venv/bin/python -m voice_copies status          which agent speaks through which script (read-only)
    .venv/bin/python -m voice_copies test jarvis     silent test: the original and the copy each make one line into a
                                                     scratch file; nothing is played. Passes when both made audio of the
                                                     same file type. `test all` does every agent, one after another.
    .venv/bin/python -m voice_copies on jarvis       the desk speaks Jarvis through the repo copy (ONE agent per call)
    .venv/bin/python -m voice_copies off jarvis      back to the original script

The switch is OFF for every agent until someone turns it on. `on` and `off` work only while Peter's voice lock is open
(`voice-lock unlock`, Touch ID: /Library/VoiceLock/unlocked_until is in the future), and `on` runs the silent test
first and refuses when it fails. The switch is one small file, ~/.voice_desk/voice_copies.json; agents.toml is never
changed by it. No file, or a broken file, means every agent uses its original script.

Esther's and Simba's copies run on the desk's own voice Python (~/.voice_desk/voice-env, made by
scripts/voices/make_env.sh from requirements-voice.txt, never committed) instead of the tax project's Python, and read
the Kokoro model from kokoro_dir() (never from the tax project).

Standard library only and no import of settings.py, so the copies themselves can import this module cheaply.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parent
VOICES_DIR = REPO / "scripts" / "voices"
SWITCH_NAME = "voice_copies.json"
MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
TEST_LINE = "This is a silent voice check from the Agent Control Desk."


def state_dir() -> Path:
    return Path(os.environ.get("VOICE_DESK_STATE") or Path.home() / ".voice_desk")


def switch_path() -> Path:
    return state_dir() / SWITCH_NAME


def voice_env() -> Path:
    """The desk's own voice Python environment (Esther's and Simba's copies). Made from requirements-voice.txt."""
    return Path(os.environ.get("VOICE_DESK_VOICE_ENV") or state_dir() / "voice-env")


def voice_python() -> Path:
    return voice_env() / "bin" / "python"


def kokoro_python() -> Path:
    """The Python Claude's Kokoro script runs on (the same default as agents.KOKORO_COMMAND)."""
    return Path(os.path.expanduser(os.environ.get("VOICE_DESK_KOKORO_PY", "~/.local/share/claude-voice/venv/bin/python")))


def kokoro_dirs() -> list[Path]:
    """Where the Kokoro model files are looked for, in order. The tax project's copy is deliberately not on the list."""
    out = [Path(os.environ["VOICE_DESK_KOKORO_DIR"]).expanduser()] if os.environ.get("VOICE_DESK_KOKORO_DIR") else []
    return out + [state_dir() / "kokoro", Path.home() / ".local/share/claude-voice"]


def kokoro_dir() -> Optional[Path]:
    """The first folder that holds both Kokoro model files, or None."""
    return next((d for d in kokoro_dirs() if all((d / f).is_file() for f in MODEL_FILES)), None)


# ---- the copies ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Copy:
    key: str                         # the [agents.<key>] name in agents.toml
    files: tuple[str, ...]           # the copy's files, relative to the repository
    python: str                      # "bash", "voice-env" (the desk's own) or "kokoro" (Claude's Kokoro Python)
    original: str                    # in words: what the desk runs today

    def command(self) -> tuple[str, ...]:
        prog = {"bash": "/bin/bash", "voice-env": str(voice_python()), "kokoro": str(kokoro_python())}[self.python]
        return (prog, str(REPO / self.files[0]))


COPIES: dict[str, Copy] = {c.key: c for c in (
    Copy("jarvis", ("scripts/voices/jarvis/tts_jarvis_local.sh", "scripts/voices/kokoro/kokoro_say.py"), "bash",
         "Jarvis's Hermes profile script tts_jarvis_local.sh"),
    Copy("esther", ("scripts/voices/esther/esther_tts.py", "scripts/voices/esther/esther_voice.py",
                    "scripts/voices/esther/esther_voice_server.py"), "voice-env",
         "Esther's Hermes profile script esther_tts.py on the tax project's Python"),
    Copy("simba", ("scripts/voices/simba/simba_voice.py", "simba_tts.py"), "voice-env",
         "simba_tts.py on the tax project's Python"),
    Copy("wanna_buffet", ("scripts/voices/kokoro/kokoro_say.py",), "kokoro", "Claude's hook kokoro_say.py"),
    Copy("claude", ("scripts/voices/kokoro/kokoro_say.py",), "kokoro", "Claude's hook kokoro_say.py"),
)}


def problems(key: str) -> list[str]:
    """What stops the repo copy for this agent from working on this Mac, in words (empty = ready)."""
    c = COPIES.get(key)
    if c is None:
        return [f"there is no repo copy for {key}"]
    out = [f"{f} is not in the repository" for f in c.files if not (REPO / f).is_file()]
    prog = Path(c.command()[0])
    if not prog.exists():
        out.append(f"{prog} is missing" + (" (run scripts/voices/make_env.sh)" if c.python == "voice-env" else ""))
    if kokoro_dir() is None:
        out.append("no Kokoro model files found in " + ", ".join(str(d) for d in kokoro_dirs()))
    return out


# ---- the switch -----------------------------------------------------------------------------------------------------
def read_switches(path: Optional[Path] = None) -> dict[str, str]:
    """{agent key: when it was switched} for every agent whose repo copy is ON. No file or a broken file = {}."""
    try:
        data = json.loads(Path(path or switch_path()).read_text(encoding="utf-8"))
        on = data.get("repo_copy") or {}
        return {str(k): str(v) for k, v in on.items() if str(k) in COPIES} if isinstance(on, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def command_for(key: str, original: tuple[str, ...]) -> tuple[str, ...]:
    """The command the desk speaks this agent's English lines with: the repo copy when its switch is on, else the
    original (agents.toml `command`, or the shared Kokoro script). Read fresh for every line, like agents.toml."""
    if original and key in COPIES and key in read_switches():
        return COPIES[key].command()
    return original


def voicelock_dir() -> Path:
    return Path(os.environ.get("VOICE_DESK_VOICELOCK_DIR") or "/Library/VoiceLock")


def lock_open(now: Optional[float] = None) -> bool:
    """Peter's voice lock is open (he ran `voice-lock unlock` with Touch ID and the window has not ended)."""
    try:
        until = float((voicelock_dir() / "unlocked_until").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return until > (time.time() if now is None else now)


# ---- the silent test ------------------------------------------------------------------------------------------------
def audio_type(path: Path) -> str:
    """'wav', 'ogg', 'mp3' from the file's first bytes; '' for no file, an empty file or anything else."""
    try:
        head = Path(path).read_bytes()[:12]
    except OSError:
        return ""
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:3] == b"ID3" or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    return ""


def wav_seconds(path: Path) -> Optional[float]:
    """Length of a WAV file. A WAV written through a pipe (Esther's ffmpeg) carries a placeholder length in its header,
    so the frame count is capped by what the file's size can hold."""
    import wave
    try:
        size = Path(path).stat().st_size
        with wave.open(str(path), "rb") as w:
            frame = w.getsampwidth() * w.getnchannels()
            frames = min(w.getnframes(), max(0, size - 44) // max(1, frame))
            return round(frames / float(w.getframerate()), 2)
    except (OSError, EOFError, wave.Error):
        return None


@dataclass
class TestResult:
    key: str
    ok: bool
    original: str                    # file type the original made ('' = nothing)
    copy: str                        # file type the copy made
    detail: str = ""


Runner = Callable[[list, dict, float], int]       # (words, extra environment, timeout) -> exit code


def _run(words: list, extra: dict, timeout: float) -> int:
    try:
        return subprocess.run(words, capture_output=True, timeout=timeout, env={**os.environ, **extra}).returncode
    except (OSError, subprocess.SubprocessError):
        return -1


def agent_entry(key: str, toml: Optional[Path] = None):
    """(original command, English voice, effect) for one agent, from agents.toml (read-only)."""
    sys.path.insert(0, str(REPO))
    import agents                                    # tomllib only
    a = next((x for x in agents.agents(agents.load(toml)) if x.key == key), None)
    if a is None:
        raise KeyError(f"{key} is not in agents.toml")
    original = a.command or (agents.KOKORO_COMMAND if agents.is_kokoro(a.voice) else ())
    return tuple(original), a.voice or "", a.effect


def silent_test(key: str, *, ext: str = "wav", runner: Runner = _run, toml: Optional[Path] = None,
                out_dir: Optional[Path] = None, timeout: float = 170) -> TestResult:
    """Make one line with the original script and one with the repo copy, into scratch files; play nothing. Passes
    when both made a non-empty file of the same audio type. The copy runs Esther's voice in-process (no background
    voice service is left running by the test)."""
    if key not in COPIES:
        return TestResult(key, False, "", "", f"there is no repo copy for {key}")
    original, voice, effect = agent_entry(key, toml)
    if not original:
        return TestResult(key, False, "", "", f"{key} has no script of its own in agents.toml")
    tmp = Path(out_dir or tempfile.mkdtemp(prefix="acd-voicecopy-"))
    tmp.mkdir(parents=True, exist_ok=True)
    txt = tmp / "line.txt"
    txt.write_text(TEST_LINE, encoding="utf-8")
    tail = [voice] + ([effect] if effect else [])
    made = {}
    for which, cmd, extra in (("original", original, {}),
                              ("copy", COPIES[key].command(), {"ESTHER_VOICE_SERVICE": "off"})):
        out = tmp / f"{key}-{which}.{ext}"
        if out.exists():
            out.unlink()
        rc = runner([*cmd, str(txt), str(out), *tail], extra, timeout)
        made[which] = (rc, audio_type(out), out)
    (orc, otype, oout), (crc, ctype, cout) = made["original"], made["copy"]
    secs = ""
    if otype == ctype == "wav":
        secs = f" ({wav_seconds(oout)} s and {wav_seconds(cout)} s)"
    ok = bool(otype) and otype == ctype and orc == 0 and crc == 0
    if ok:
        detail = f"both made {otype}{secs}"
    elif not otype:
        detail = f"the original made no audio (exit {orc}), so there is nothing to compare with"
    elif not ctype:
        detail = f"the repo copy made no audio (exit {crc})"
    else:
        detail = f"different file types: original {otype or 'none'}, copy {ctype or 'none'}"
    return TestResult(key, ok, otype, ctype, detail + f"; files in {tmp}")


# ---- switching (one agent per call, lock open only) -----------------------------------------------------------------
def _write(path: Path, on: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"about": "Agent Control Desk: agents whose voice the desk makes with the repository's "
                                        "copy of their script (voice_copies.py). Absent = the original script.",
                               "repo_copy": on}, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def switch(key: str, on: bool, *, lock: Callable[[], bool] = lock_open,
           test: Callable[[str], TestResult] = silent_test, path: Optional[Path] = None) -> tuple[bool, str]:
    """Turn one agent's repo copy on or off. Refused while the voice lock is closed; `on` also needs the copy ready and
    its silent test passed. Every other agent's switch is left exactly as it was."""
    if key not in COPIES:
        return False, f"There is no repo copy for {key}. Agents with one: {', '.join(COPIES)}."
    if not lock():
        return False, ("Nothing changed: the voice lock is closed. Peter opens it with `voice-lock unlock` (Touch ID), "
                       "then this can run.")
    path = Path(path or switch_path())
    current = read_switches(path)
    if not on:
        if key not in current:
            return True, f"{key} already speaks through the original script; nothing changed."
        current.pop(key)
        _write(path, current)
        return True, f"{key} speaks through the original script again ({COPIES[key].original})."
    if key in current:
        return True, f"{key} already speaks through the repo copy; nothing changed."
    bad = problems(key)
    if bad:
        return False, f"Nothing changed: the repo copy for {key} is not ready: " + "; ".join(bad)
    res = test(key)
    if not res.ok:
        return False, f"Nothing changed: the silent test failed for {key}: {res.detail}"
    current[key] = time.strftime("%Y-%m-%d %H:%M")
    _write(path, current)
    return True, f"{key} now speaks through the repo copy ({res.detail})."


# ---- command line ---------------------------------------------------------------------------------------------------
def status_lines() -> list[str]:
    on = read_switches()
    out = []
    for key, c in COPIES.items():
        where = f"REPO COPY (since {on[key]})" if key in on else "original"
        bad = problems(key)
        out.append(f"{key:13} speaks through: {where:28} repo copy " + ("ready" if not bad else "NOT ready: " + "; ".join(bad)))
    out.append(f"voice lock: {'OPEN' if lock_open() else 'closed'} (switching needs it open)")
    return out


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "status":
        print("\n".join(status_lines()))
        return 0
    if cmd == "test" and len(argv) == 3:
        keys = list(COPIES) if argv[2] == "all" else [argv[2]]
        results = []
        for k in keys:
            r = silent_test(k)
            results.append(r)
            print(f"{k:13} {'PASS' if r.ok else 'FAIL'}  {r.detail}")
        return 0 if all(r.ok for r in results) else 1
    if cmd in ("on", "off") and len(argv) == 3:
        ok, msg = switch(argv[2], cmd == "on")
        print(msg)
        return 0 if ok else 1
    print("usage: python -m voice_copies status | test <agent>|all | on <agent> | off <agent>   (one agent at a time)")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
