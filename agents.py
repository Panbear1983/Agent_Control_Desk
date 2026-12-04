"""Read agents.toml: every agent's names, voices and voice-mode settings in one file.

Standard library only (tomllib); this module imports nothing from Voice Desk except voicebank (itself standard
library only, imported when a voice name is not one of the known Kokoro names), so settings.py, voices.py and
voicecfg.py can all use it.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

PATH = Path(os.environ.get("VOICE_DESK_AGENTS", Path(__file__).resolve().parent / "agents.toml"))

# Kokoro, the local voice (no internet; Peter 2026-11-11: Claude's default, and a choice for any agent).
# The 28 English voices in kokoro-v1.0: af_/am_ American female/male, bf_/bm_ British female/male.
KOKORO_VOICES = (
    "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova", "af_river",
    "af_sarah", "af_sky", "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx",
    "am_puck", "am_santa", "bf_alice", "bf_emma", "bf_isabella", "bf_lily", "bm_daniel", "bm_fable", "bm_george",
    "bm_lewis")
# The shared script that speaks any of them: <python> <script> <text file> <out file> <voice>
KOKORO_COMMAND = (os.path.expanduser(os.environ.get("VOICE_DESK_KOKORO_PY", "~/.local/share/claude-voice/venv/bin/python")),
                  os.path.expanduser(os.environ.get("VOICE_DESK_KOKORO_SCRIPT", "~/.claude/hooks/kokoro_say.py")))


def is_kokoro(voice: Optional[str]) -> bool:
    """An English Kokoro voice: one of the names above, or any English (af_/am_/bf_/bm_) voice in a Kokoro voice
    file that is really installed (voicebank.py), so a newly installed voice is accepted when picked, not only listed
    (2026-11-14 review of the command-center stage 1). The names above stay valid when no voice file can be read."""
    if not voice:
        return False
    if voice in KOKORO_VOICES:
        return True
    if not (len(voice) > 3 and voice[0] in "ab" and voice[1] in "fm" and voice[2] == "_"):
        return False                                # an Edge name or anything else: no need to read the voice files
    import voicebank                                # standard library only, imports nothing from Voice Desk either
    return voice in voicebank.english_kokoro_names()


KNOBS = ("auto_tts", "silence_duration", "silence_threshold", "barge_in", "barge_in_grace_seconds")


@dataclass(frozen=True)
class Agent:
    key: str                         # the [agents.<key>] name
    target: str                      # brain target: "claude", "gemini", "codex" or "hermes:<profile>"
    display: str                     # the name spoken back
    names: tuple[str, ...]           # every spelling whisper produces for it
    voice: Optional[str] = None
    voice_zh: Optional[str] = None
    speed: Optional[float] = None
    command: tuple[str, ...] = ()    # a non-Edge voice is spoken through this script, and only by it
    effect: Optional[str] = None     # the script's sound effect, passed after the voice (Simba: a recipe such as "16")
    knobs: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    voices_extra: dict = field(default_factory=dict)    # more languages: {"ja": "ja-JP-NanamiNeural"}
    voice_override: str = "auto"     # "auto" = follow the reply's language; "en", "zh" or an extra code pins it
    quiet_hours: dict = field(default_factory=dict)     # place -> "22:00-07:00" (stored and shown only)
    english_only: bool = False       # speaks English only: no Mandarin voice, a Chinese line stays silent (Simba)
    # Peter 2026-11-11: its own voice only, silent if it fails. Since the dashboard iteration of 2026-11-13 this is
    # how EVERY agent speaks (there is no fallback voice anywhere); the flag is still read so old lines stay valid.
    no_fallback: bool = False

    @property
    def profile(self) -> Optional[str]:
        return self.target.split(":", 1)[1] if self.target.startswith("hermes:") else None


class NoDesk(FileNotFoundError):
    """There is no agents.toml yet (a fresh clone): said in words, still a FileNotFoundError for every caller."""


def load(path: Optional[Path] = None) -> dict:
    p = path or PATH
    try:
        fh = open(p, "rb")
    except FileNotFoundError as exc:
        raise NoDesk(exc.errno, f"No list of agents at {p}: run ./acd.sh --setup for a blank desk, or copy "
                                "agents.example.toml to agents.toml", str(p)) from None
    with fh:
        return tomllib.load(fh)


def _agent(key: str, raw: dict) -> Agent:
    target = f"hermes:{raw['profile']}" if "profile" in raw else raw["target"]
    return Agent(
        key=key, target=target, display=raw["display"], names=tuple(raw.get("names", ())),
        voice=raw.get("voice"), voice_zh=raw.get("voice_zh"), speed=raw.get("speed"),
        command=tuple(os.path.expanduser(c) for c in raw.get("command", ())),
        effect=raw.get("effect"),
        knobs={k: raw[k] for k in KNOBS if k in raw}, raw=raw,
        voices_extra=dict(raw.get("voices_extra") or {}), voice_override=str(raw.get("voice_override") or "auto"),
        quiet_hours=dict(raw.get("quiet_hours") or {}), english_only=raw.get("english_only") is True, no_fallback=raw.get("no_fallback") is True,
    )


def agents(cfg: dict) -> list[Agent]:
    return [_agent(k, v) for k, v in cfg.get("agents", {}).items()]


def names(cfg: dict) -> dict[str, tuple[str, tuple[str, ...]]]:
    """target -> (spoken name, spellings): the shape settings.NAMES always had."""
    return {a.target: (a.display, a.names) for a in agents(cfg)}


def greetings(cfg: dict) -> list[str]:
    return list(cfg["shared"]["greetings"])


def whisper_prompt(cfg: dict) -> str:
    return cfg["shared"]["whisper_prompt"]


# The Team room by voice (Peter 2026-11-29, card t_afc3bc04): "hello team room" + one prompt goes into the one live
# Team room as Peter's line. Not an agent: no voice of its own, never a sticky line, never a phone lane.
TEAM_ROOM_DEFAULTS: dict[str, Any] = {
    "greetings": ("hello", "hallo", "hullo", "helo"),
    "names": ("team room",),
    "continue_words": ("continue",),
    "stop_words": ("stop",),
    "prompt_sec": 10.0,
    "wait_sec": 900.0,
}


def team_room(cfg: dict) -> dict[str, Any]:
    """agents.toml [team_room], every key filled in from TEAM_ROOM_DEFAULTS (no block = the defaults)."""
    raw = cfg.get("team_room") if isinstance(cfg.get("team_room"), dict) else {}
    out: dict[str, Any] = {}
    for key, default in TEAM_ROOM_DEFAULTS.items():
        value = raw.get(key, default)
        if isinstance(default, tuple):
            value = tuple(str(v) for v in value) if isinstance(value, (list, tuple)) and value else default
        else:
            value = float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 \
                else default
        out[key] = value
    return out


def shared(cfg: dict) -> dict[str, Any]:
    return cfg.get("shared", {})


def mic(cfg: dict) -> dict[str, Any]:
    """[shared.mic] as the settings.py constant names (pre_roll_sec -> PRE_ROLL_SEC)."""
    return {k.upper(): v for k, v in shared(cfg).get("mic", {}).items()}


def _spelled(phrase: str, spellings: dict[str, list[str]]) -> list[str]:
    """Every spelling of a phrase: "that's all" -> that's all, that is all, that’s all."""
    out = [phrase]
    for word, forms in spellings.items():
        out = [p.replace(word, f, 1) for p in out for f in (forms if word in p else [word])]
    return out


def end_phrases(cfg: dict) -> list[str]:
    """voice.stop_phrases for every Hermes profile, generated from [shared.end_phrases]:
    always + "<lead-in>, <phrase>" for every phrase, lead-in and spelling. Hermes matches them as
    a set, so voicecfg compares sets and only the strings matter, not their order."""
    ep = shared(cfg).get("end_phrases", {})
    out = list(ep.get("always", []))
    for phrase in ep.get("phrases", []):
        for lead in ep.get("lead_ins", [""]):
            for p in _spelled(phrase, ep.get("spellings", {})):
                s = f"{lead}, {p}" if lead else p
                if s not in out:
                    out.append(s)
    return out
