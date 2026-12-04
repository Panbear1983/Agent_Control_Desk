"""The desk's doctor: everything the voice needs that lives OUTSIDE this folder, present or missing (read-only).

    .venv/bin/python acd_doctor.py           the full list, grouped, red where something needed is missing
    .venv/bin/python acd_doctor.py --json    the same, for a program

Portability brief 2026-11-25, JOB 1 step 1. Peter asked what a fresh clone of this repository would lose. This answers
it for THIS Mac, item by item: programs, voice engines and model files, each agent's speaking script (the one the desk
runs, and the one Hermes runs for Telegram), the settings files the desk writes into, the desk's own state folder and
scheduled jobs, what the desk changes inside Hermes (Peter's local patches, the per-window voice switch, the herdr
plugin), and the projects the desk only reads (Team Room, Simba's panbear-daily). Something optional that is absent is
said in words ("not installed"), never shown as a green light and never as red.

Exit code 0 = everything needed is present; 1 = something needed is missing. The desk shows the same answer as one
light in its health strip (syshealth.voice_deps). Nothing here starts a program, opens the network or writes a file;
the only reads are small files and folder listings. Secrets are never read: a token file is only checked to exist.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import agents
import hermes_patches as HP
import voice_copies as VC

REPO = Path(__file__).resolve().parent
PRESENT, MISSING, NOT_INSTALLED, INFO = "present", "missing", "not installed", "info"

# Peter's patches that the voice cannot do without (the rest are the vaults): red when one is gone
VOICE_PATCHES = ("cli-voice-fixes", "afplay-ogg-to-wav", "gateway-live-voice-mode", "gateway-telegram-voice-note",
                 "voice-rearm-after-stop", "terminal-voice-switch", "voice-mic-recovery")
# launchd jobs: (label, what it does, needed)
JOBS = (("com.peter.voice-desk-listener", "the listener: \"hello <agent>\" from the microphone", True),
        ("com.peter.voice-desk-receiver", "the phone door (iPhone Shortcut)", False),
        ("com.peter.acd-voicewatch", "the voice check, once a minute", False),
        ("com.peter.voice-desk-watcher", "the watcher that puts drifted settings back", False))


@dataclass(frozen=True)
class Item:
    group: str
    name: str
    where: str
    state: str                       # present / missing / not installed / info
    needed: bool                     # True: red when missing
    note: str = ""

    @property
    def bad(self) -> bool:
        return self.needed and self.state == MISSING


@dataclass(frozen=True)
class Where:
    """Every place the doctor looks. default() reads the same environment variables the desk itself uses, so a test
    (or a fresh clone) can point all of it at a throw-away home folder."""
    home: Path
    repo: Path = REPO
    state: Path = Path()
    hermes_home: Path = Path()
    agents_toml: Path = Path()
    venv: Path = Path()
    hermes_bin: Path = Path()
    herdr_bin: Path = Path()
    launch_agents: Path = Path()
    voicelock: Path = Path("/Library/VoiceLock")
    edge_pythons: tuple = ()
    tools: dict = field(default_factory=dict)        # program name -> path (ffmpeg, afplay, whisper-server, git)

    @classmethod
    def default(cls, home: Optional[Path] = None) -> "Where":
        env = os.environ.get
        h = Path(home or Path.home())
        hermes_home = Path(env("VOICE_DESK_HERMES_HOME") or h / ".hermes")
        ff = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
        return cls(home=h, state=Path(env("VOICE_DESK_STATE") or h / ".voice_desk"), hermes_home=hermes_home,
                   agents_toml=Path(env("VOICE_DESK_AGENTS") or REPO / "agents.toml"),
                   venv=Path(env("VOICE_DESK_VENV") or REPO / ".venv"),
                   hermes_bin=Path(env("VOICE_DESK_HERMES_BIN") or h / ".local/bin/hermes"),
                   herdr_bin=Path(env("VOICE_DESK_HERDR_BIN") or "/opt/homebrew/bin/herdr"),
                   launch_agents=h / "Library/LaunchAgents",
                   voicelock=Path(env("VOICE_DESK_VOICELOCK_DIR") or "/Library/VoiceLock"),
                   edge_pythons=("/Library/Frameworks/Python.framework/Versions/3.11/bin/python3", "/usr/local/bin/python3",
                                 *sorted(glob.glob(str(hermes_home / "installs/*/environments/*/venv/bin/python")))),
                   tools={"ffmpeg": ff, "afplay": "/usr/bin/afplay", "whisper-server": "/opt/homebrew/bin/whisper-server",
                          "git": shutil.which("git") or "/usr/bin/git"})

    def short(self, p) -> str:
        s = str(p)
        return "~" + s[len(str(self.home)):] if s.startswith(str(self.home) + "/") else s


# ---- small helpers -----------------------------------------------------------------------------------------------------
def _is(p) -> bool:
    try:
        return Path(p).exists()
    except OSError:
        return False


def _runnable(p) -> bool:
    return _is(p) and os.access(p, os.X_OK)


def _text(p) -> str:
    try:
        return Path(p).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _item(w: Where, group: str, name: str, path, needed: bool = True, note: str = "", runnable: bool = False,
          optional_words: str = NOT_INSTALLED) -> Item:
    ok = _runnable(path) if runnable else _is(path)
    state = PRESENT if ok else (MISSING if needed else optional_words)
    return Item(group, name, w.short(path), state, needed, note)


def _command_paths(command: str, profile_home: Path) -> list[str]:
    """The files a Hermes `type: command` voice runs: every word that is a path (placeholders left out)."""
    out = []
    for word in command.split():
        if word.startswith("{"):
            continue
        word = word.replace("$HERMES_HOME", str(profile_home)).strip("'\"")
        if word.startswith(("/", "~")):
            out.append(os.path.expanduser(word))
    return out


def tts_command(config_text: str) -> tuple[str, str]:
    """(active tts provider, its `command:` or '') from a profile's config.yaml text, without a YAML library."""
    m = re.search(r"^tts:\n((?:[ \t]+.*\n|[ \t]*\n|#.*\n)*)", config_text + "\n", re.M)
    if not m:
        return "", ""
    block = m.group(1)
    prov = re.search(r"^  provider:\s*(\S+)", block, re.M)
    provider = prov.group(1).strip("'\"") if prov else "edge"
    sect = re.search(rf"^    {re.escape(provider)}:[ \t]*(?:#.*)?\n((?:      .*\n|[ \t]*\n)*)", block, re.M)
    cmd = re.search(r"^\s+command:\s*(.+)$", sect.group(1), re.M) if sect else None
    return provider, (cmd.group(1).strip().strip("'\"") if cmd else "")


# The hidden needs of the ORIGINAL scripts (what they load that their command line does not show)
def _hidden_needs(w: Where, script: str) -> list[tuple[str, Path]]:
    tax = w.home / "Desktop/Peter_Tax/tax_engine"
    if script.endswith("esther_tts.py") and "scripts/voices" not in script:
        return [("her warm voice service", Path(script).with_name("esther_voice_server.py")),
                ("the tax project's voice module", tax / "tax_engine/telegram/voice.py"),
                ("the tax project's copy of the Kokoro model", tax / "data/voice/kokoro-v1.0.onnx")]
    if script.endswith("simba_tts.py"):
        model = Path(os.environ.get("SIMBA_KOKORO_DIR") or tax / "data/voice")
        return [("the Kokoro model simba_tts.py reads", model / "kokoro-v1.0.onnx")]
    if script.endswith("tts_jarvis_local.sh") and "scripts/voices" not in script:
        return [("Claude's Kokoro script", w.home / ".claude/hooks/kokoro_say.py"),
                ("Claude's Kokoro Python", w.home / ".local/share/claude-voice/venv/bin/python")]
    return []


def _edge_python(w: Where) -> Optional[str]:
    """A Python that has edge-tts installed (found by its files: its own site-packages, a virtual environment's, or the
    user's site folder for that Python version; nothing is run)."""
    for py in w.edge_pythons:
        if not _is(py):
            continue
        real = Path(py).resolve()
        roots = [Path(py).parent.parent, real.parent.parent]
        m = re.match(r"python(\d+\.\d+)$", real.name)
        places = [str(r / "lib/python*/site-packages/edge_tts") for r in roots]
        if m:
            places.append(str(w.home / f"Library/Python/{m.group(1)}/lib/python/site-packages/edge_tts"))
        if any(glob.glob(p) for p in places):
            return py
    return None


# ---- the checks --------------------------------------------------------------------------------------------------------
def programs(w: Where) -> list[Item]:
    g = "Programs"
    return [
        _item(w, g, "Hermes (the agents)", w.hermes_bin, runnable=True),
        _item(w, g, "herdr (the agents' windows)", w.herdr_bin, runnable=True),
        _item(w, g, "ffmpeg (audio conversion)", w.tools["ffmpeg"], runnable=True),
        _item(w, g, "afplay (the Mac's player)", w.tools["afplay"], runnable=True),
        _item(w, g, "whisper-server (speech to text)", w.tools["whisper-server"], runnable=True),
        _item(w, g, "whisper's small model", w.home / ".local/share/whisper-models/ggml-small.bin"),
        _item(w, g, "git (puts Hermes patches back)", w.tools["git"], runnable=True),
        _item(w, g, "the desk's own Python (.venv)", w.venv / "bin/python", runnable=True,
              note="python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt"),
    ]


def engines(w: Where, switched: dict) -> list[Item]:
    g = "Voice engines"
    kdir = VC.kokoro_dir()
    edge = _edge_python(w)
    needs_env = any(k in switched for k in ("esther", "simba"))
    return [
        Item(g, "Kokoro model files (local English voices)", w.short(kdir) if kdir else
             ", ".join(w.short(d) for d in VC.kokoro_dirs()), PRESENT if kdir else MISSING, True),
        _item(w, g, "Claude's Kokoro Python (Kokoro voices, Jarvis)", VC.kokoro_python(), runnable=True),
        _item(w, g, "Claude's Kokoro script kokoro_say.py", Path(agents.KOKORO_COMMAND[1]),
              note="repo copy: scripts/voices/kokoro/kokoro_say.py"),
        _item(w, g, "Edge helper (Microsoft voices: Kylie, Gemini, Codex)", w.home / ".local/bin/edge_tts_newhost.py",
              note="repo copy: scripts/voices/shared/edge_tts_newhost.py"),
        Item(g, "a Python with edge-tts", w.short(edge) if edge else "none of " + ", ".join(map(str, w.edge_pythons[:2])),
             PRESENT if edge else MISSING, True),
        _item(w, g, "Hermes' shared voice chain tts_natural.sh", w.hermes_home / "scripts/tts_natural.sh",
              note="repo copy: scripts/voices/shared/tts_natural.sh"),
        _item(w, g, "the shared speaker speak_any.py", w.repo / "speak_any.py"),
        _item(w, g, "the desk's own voice Python (Esther's and Simba's copies)", VC.voice_python(), needed=needs_env,
              runnable=True, optional_words="not made yet",
              note="scripts/voices/make_env.sh" + ("" if needs_env else "; needed once Esther's or Simba's copy is on")),
        _item(w, g, "the speech queue's stand-in player ~/bin/afplay", w.home / "bin/afplay", needed=False,
              note="./install_speechq.sh"),
    ]


def _speaks_with(a: agents.Agent) -> tuple[str, tuple[str, ...]]:
    """(English voice, command) the desk speaks this agent with: the same rule as voices.resolve, without importing
    voices.py (whose settings.py would create the state folder this doctor is meant to look for)."""
    if not a.voice or re.match(r"^[a-z]{2}-[A-Z]{2}-[A-Za-z]+Neural$", a.voice):
        return a.voice or "", ()
    if a.command:
        return a.voice, VC.command_for(a.key, a.command)
    if agents.is_kokoro(a.voice):
        return a.voice, VC.command_for(a.key, agents.KOKORO_COMMAND)
    return a.voice, ()


def agent_items(w: Where, cfg: dict, switched: dict) -> list[Item]:
    out: list[Item] = []
    for a in agents.agents(cfg):
        g = f"Agent: {a.display}"
        voice, command = _speaks_with(a)
        if command:
            through = "the repo copy" if a.key in switched else "its original script"
            out.append(Item(g, f"the desk speaks {a.display} through {through}", " ".join(w.short(c) for c in command),
                            INFO, False, "switch: python -m voice_copies on|off " + a.key if a.key in VC.COPIES else ""))
            for c in command:
                out.append(_item(w, g, "  " + Path(c).name, c))
                for what, p in _hidden_needs(w, c):
                    out.append(_item(w, g, "  " + what, p))
            if a.key in VC.COPIES and a.key not in switched:
                bad = VC.problems(a.key)
                out.append(Item(g, "  its repo copy", " ".join(w.short(c) for c in VC.COPIES[a.key].command()), INFO,
                                False, "ready (switch OFF)" if not bad else "not ready: " + "; ".join(bad)))
        elif voice:
            out.append(Item(g, f"the desk speaks {a.display} with the Microsoft voice {voice}", "Edge helper above",
                            INFO, False))
        if a.profile:
            prof = w.hermes_home / "profiles" / a.profile
            cfg_path = prof / "config.yaml"
            out.append(_item(w, g, "its Hermes settings (config.yaml)", cfg_path,
                             note="the desk writes its voice settings here (voicecfg sync)"))
            provider, command = tts_command(_text(cfg_path))
            if command:
                for p in _command_paths(command, prof):
                    out.append(_item(w, g, f"  its own voice for Telegram and its window ({provider})", p))
                    for what, hp in _hidden_needs(w, p):
                        out.append(_item(w, g, "    " + what, hp))
            elif provider:
                out.append(Item(g, f"  its own voice for Telegram and its window: Hermes' built-in {provider}", "",
                                INFO, False))
        if a.target == "claude":
            for name, f in (("Claude's voice settings voice-defaults.conf", ".claude/voice-defaults.conf"),
                            ("Claude's speaking hook speak-response.sh", ".claude/hooks/speak-response.sh"),
                            ("  its streaming player speak-natural.py", ".claude/hooks/speak-natural.py"),
                            ("  its Kokoro player kokoro_speak.py", ".claude/hooks/kokoro_speak.py")):
                out.append(_item(w, g, name, w.home / f, note="repo copy in scripts/voices/claude" if "hooks" in f else
                                 "written by voicecfg sync from agents.toml"))
            hooked = "speak-response.sh" in _text(w.home / ".claude/settings.json")
            out.append(Item(g, "the hook is switched on in Claude Code's settings", "~/.claude/settings.json",
                            PRESENT if hooked else MISSING, True))
        if a.target == "gemini":
            for name, f in (("Gemini's voice settings voice-defaults.conf", ".gemini/config/hooks/voice-defaults.conf"),
                            ("Gemini's speaking hook speak-response.py", ".gemini/config/hooks/speak-response.py")):
                out.append(_item(w, g, name, w.home / f))
            hooked = "speak-response.py" in _text(w.home / ".gemini/config/hooks.json")
            out.append(Item(g, "the hook is switched on in Gemini's settings", "~/.gemini/config/hooks.json",
                            PRESENT if hooked else MISSING, True))
    return out


def desk_state(w: Where) -> list[Item]:
    g = "The desk's state and scheduled jobs"
    out = [_item(w, g, "the desk's state folder", w.state),
           _item(w, g, "the desk's table of agents (agents.toml)", w.agents_toml),
           _item(w, g, "the phone door's token (only checked to exist)", w.state / "receiver_token", needed=False)]
    for label, what, needed in JOBS:
        out.append(_item(w, g, what, w.launch_agents / f"{label}.plist", needed=needed))
    return out


def hermes_changes(w: Where, light: bool = False) -> list[Item]:
    """What the desk changes or relies on inside Hermes. `light` leaves out the patch-by-patch marker reads (the desk's
    own "Hermes fixes" light already shows those)."""
    g = "What the desk changes inside Hermes"
    out: list[Item] = []
    loc = HP.Locations.with_repo_fallback(w.hermes_home, repo_copy=w.repo / "docs/hermes-patches")
    try:
        patches = HP.load_manifest(loc)
        out.append(Item(g, f"the list of Peter's {len(patches)} local patches to Hermes",
                        w.short(loc.patches), PRESENT, True,
                        "from this repository's copy: the backup folder is empty" if loc.source == "repo copy" else
                        "backup folder; repository copy in docs/hermes-patches"))
    except HP.ManifestError as e:
        patches = []
        out.append(Item(g, "the list of Peter's local patches to Hermes", w.short(loc.patches), MISSING, True, str(e)))
    if loc.source == "backup folder" and patches:
        try:
            ids = [p.id for p in HP.load_manifest(HP.Locations(loc.root, w.repo / "docs/hermes-patches", w.hermes_home))]
            same = ids == [p.id for p in patches]
            out.append(Item(g, "  the repository's copy of that list", "docs/hermes-patches", PRESENT if same else INFO,
                            False, "same patches" if same else "out of date: the backup folder lists other patches"))
        except HP.ManifestError:
            out.append(Item(g, "  the repository's copy of that list", "docs/hermes-patches", NOT_INSTALLED, False))
    if not light:
        for p in patches:
            found = sum(1 for rel, text in p.markers if text in _text(loc.root / rel))
            out.append(Item(g, f"  patch {p.id}", w.short(loc.root), PRESENT if found == len(p.markers) else MISSING,
                            p.id in VOICE_PATCHES, "" if found == len(p.markers) else
                            "python3 hermes_patches.py apply puts back what fits"))
    profiles = sorted({a.profile for a in agents.agents(_cfg(w)) if a.profile})
    plug = [p for p in profiles if _is(w.hermes_home / "profiles" / p / "plugins/herdr-agent-state")]
    out.append(Item(g, "herdr's window plugin in the agents' profiles", "<profile>/plugins/herdr-agent-state",
                    INFO, False, f"{len(plug)} of {len(profiles)}" + (
                        "; not set up for " + ", ".join(sorted(set(profiles) - set(plug))) if len(plug) < len(profiles) else "")))
    switches = [p for p in profiles if _is(w.hermes_home / "profiles" / p / "terminal_voice.json")]
    out.append(Item(g, "the desk's per-window voice switch (terminal_voice.json)", "<profile>/terminal_voice.json",
                    INFO, False, ("set for " + ", ".join(switches)) if switches else "none set (windows follow their own setting)"))
    out.append(Item(g, "Telegram chat voice modes the desk sets", w.short(w.hermes_home / "gateway_voice_mode.json"),
                    INFO, False, "present" if _is(w.hermes_home / "gateway_voice_mode.json") else "none set"))
    import voicescripts
    marked = [n for n, p in (("Jarvis", w.hermes_home / "profiles/orchestrator/scripts/tts_jarvis_local.sh"),
                             ("Esther", w.hermes_home / "profiles/tax_angel_esther/scripts/esther_tts.py"),
                             ("Gemini", w.home / ".gemini/config/hooks/speak-response.py")) if voicescripts.has_mark(p)]
    out.append(Item(g, "outside scripts switched to the shared speaker (voicescripts.py)", "", INFO, False,
                    ", ".join(marked) if marked else "none"))
    return out


def optional(w: Where) -> list[Item]:
    g = "Read by the desk, installed separately"
    team = w.home / "GitHub/Team_Room"
    lock = w.voicelock / "voicelock.py"
    out = [_item(w, g, "Team Room members (members.json)", team / "members.json", needed=False),
           _item(w, g, "Team Room program (team_room.py)", team / "team_room.py", needed=False),
           _item(w, g, "Team Room command (team-room)", w.home / ".local/bin/team-room", needed=False),
           _item(w, g, "Simba's panbear-daily settings (simba.yaml)", w.home / "GitHub/panbear-daily/simba.yaml",
                 needed=False),
           _item(w, g, "Peter's voice lock (voice-lock, Touch ID)", lock, needed=False)]
    if _is(lock):
        out.append(Item(g, "  the voice lock right now", w.short(w.voicelock), INFO, False,
                        "OPEN (voice changes allowed)" if VC.lock_open() else "closed (voice changes are put back)"))
    return out


def _cfg(w: Where) -> dict:
    try:
        return agents.load(w.agents_toml)
    except (OSError, ValueError):
        return {}


def collect(w: Optional[Where] = None, *, light: bool = False) -> list[Item]:
    w = w or Where.default()
    switched = VC.read_switches()
    return (programs(w) + engines(w, switched) + agent_items(w, _cfg(w), switched) + desk_state(w)
            + hermes_changes(w, light=light) + optional(w))


# ---- the desk's light ----------------------------------------------------------------------------------------------------
_light_cache: dict = {}


def light(w: Optional[Where] = None, now: Optional[float] = None, max_age: float = 30) -> tuple[Optional[bool], str, str]:
    """(ok, label, detail) for the desk's health strip: green when everything needed is there, red naming what is not.
    Cached for 30 s (the strip refreshes more often than anything here changes)."""
    w = w or Where.default()
    now = time.time() if now is None else now
    key = repr(w)
    hit = _light_cache.get(key)
    if hit and now - hit[0] < max_age:
        return hit[1]
    items = collect(w, light=True)
    bad = [i for i in items if i.bad]
    needed = [i for i in items if i.needed]
    if bad:
        res = (False, f"voice needs: {len(bad)} missing outside the desk",
               "; ".join(f"{i.group.replace('Agent: ', '')}: {i.name.strip()}" for i in bad[:6])
               + (f"; and {len(bad) - 6} more" if len(bad) > 6 else "") + ". `acd_doctor.py` lists everything")
    else:
        res = (True, f"voice needs: all {len(needed)} present", "acd_doctor.py lists them")
    _light_cache[key] = (now, res)
    return res


# ---- command line --------------------------------------------------------------------------------------------------------
RED, GREEN, GREY, BOLD, END = "\033[31m", "\033[32m", "\033[90m", "\033[1m", "\033[0m"


def render(items: list[Item], color: bool = True) -> str:
    c = (lambda code, s: f"{code}{s}{END}") if color else (lambda code, s: s)
    lines = [c(BOLD, "Agent Control Desk doctor: what the voice needs outside this folder (read-only)")]
    group = None
    for i in items:
        if i.group != group:
            group = i.group
            lines.append("")
            lines.append(c(BOLD, group))
        if i.state == PRESENT:
            mark, word = c(GREEN, "✓"), ""
        elif i.bad:
            mark, word = c(RED, "✗"), c(RED, "  MISSING")
        elif i.state == INFO:
            mark, word = c(GREY, "·"), ""
        else:
            mark, word = c(GREY, "–"), f"  {i.state}"
        note = f"  ({i.note})" if i.note else ""
        lines.append(f"  {mark} {i.name:58} {i.where}{word}{note}")
    bad = [i for i in items if i.bad]
    absent = [i for i in items if not i.needed and i.state not in (PRESENT, INFO)]
    lines.append("")
    if bad:
        lines.append(c(RED, f"{len(bad)} needed thing(s) missing: " + "; ".join(i.name.strip() for i in bad)))
    else:
        lines.append(c(GREEN, f"All {sum(1 for i in items if i.needed)} needed things are present."))
    if absent:
        lines.append(f"Optional, not there: " + "; ".join(f"{i.name.strip()} ({i.state})" for i in absent))
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    items = collect()
    if "--json" in argv:
        print(json.dumps([{**asdict(i), "bad": i.bad} for i in items], indent=1, ensure_ascii=False))
    else:
        print(render(items, color=sys.stdout.isatty()))
    return 1 if any(i.bad for i in items) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
