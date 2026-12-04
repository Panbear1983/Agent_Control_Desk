"""First run of the Agent Control Desk on a Mac: `./acd.sh --setup` (portability brief 2026-11-25, JOB 2).

Someone else clones this repository and wants to use it. This checks the Mac, says plainly what to install, makes
what the desk needs that is still missing, then offers the desk's own n key ("add an agent") for a Hermes profile:

    ./acd.sh --setup            check, make what is missing (asking first where it matters), offer to add an agent
    ./acd.sh --setup --check    only check and say what is missing; nothing is written

What it checks: macOS, a Python new enough for the desk (3.11 or newer), Hermes (the `hermes` program and its
profiles), herdr (the terminal the agents' windows run in), the desk's own Python environment (.venv with the
packages in requirements.txt) and a microphone. Also, for the voice only: whisper-server and ffmpeg.

What it makes, and only when it is not there yet (an existing file or folder is never changed):

    agents.toml                 a blank desk: the [shared] part of agents.example.toml, no agents
    ~/.voice_desk, its acd/     the desk's state folders
    .venv                       only when you say yes (uv, else python3 -m venv), from requirements.txt

What it offers, each with a yes/no question whose answer is no unless you type y:

    Peter's Hermes patches      `hermes_patches.py apply` (backup first, only patches that fit cleanly, never forced)
    the desk's armed switch     so the n key really writes the new agent (otherwise the desk is a dry run)
    the desk itself             opened so you can press n and add your first Hermes agent

It never restarts anything, never changes an agent's own files and never reads a secret. Standard library only, so
it runs before the desk's Python environment exists.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

REPO = Path(__file__).resolve().parent
EXAMPLE = "agents.example.toml"
AGENTS_MARK = "# ---- the agents"          # agents.example.toml: everything above this line is the blank desk
BLANK_HINT = "Mute, unmute. Team room."     # the blank desk's whisper hint words: the example's made-up names left out
MIN_PYTHON = (3, 11)
NEEDED_PACKAGES = ("textual", "numpy", "sounddevice")     # requirements.txt

OK, MISSING, UNKNOWN = "ok", "missing", "unknown"


@dataclass(frozen=True)
class Check:
    name: str
    state: str                  # ok / missing / unknown
    found: str                  # what was found, in words
    fix: str = ""               # what to install or do, in words (shown when not ok)
    needed: bool = True         # False: only the voice needs it; the desk opens without it

    @property
    def bad(self) -> bool:
        return self.needed and self.state == MISSING


@dataclass(frozen=True)
class Mac:
    """Every place setup looks or writes. default() reads the same environment variables the desk and its doctor use,
    so a test (or a trial run) can point all of it at a throw-away home folder."""
    home: Path
    repo: Path = REPO
    state: Path = Path()
    hermes_home: Path = Path()
    agents_toml: Path = Path()
    venv: Path = Path()
    hermes_bin: Optional[str] = None
    herdr_bin: Optional[str] = None
    system: str = ""
    python: tuple = ()
    tools: dict = field(default_factory=dict)          # whisper-server, ffmpeg -> path or None
    audio: Optional[Callable[[], Optional[list]]] = None   # () -> input device names, or None when it cannot tell

    @classmethod
    def default(cls, home: Optional[Path] = None) -> "Mac":
        env = os.environ.get
        h = Path(home or Path.home())
        return cls(home=h, state=Path(env("VOICE_DESK_STATE") or h / ".voice_desk"),
                   hermes_home=Path(env("VOICE_DESK_HERMES_HOME") or h / ".hermes"),
                   agents_toml=Path(env("VOICE_DESK_AGENTS") or REPO / "agents.toml"),
                   venv=Path(env("VOICE_DESK_VENV") or REPO / ".venv"),
                   hermes_bin=_program("hermes", env("VOICE_DESK_HERMES_BIN"), h / ".local/bin/hermes"),
                   herdr_bin=_program("herdr", env("VOICE_DESK_HERDR_BIN"), Path("/opt/homebrew/bin/herdr")),
                   system=platform.system(), python=tuple(sys.version_info[:3]),
                   tools={"whisper-server": _program("whisper-server", None, Path("/opt/homebrew/bin/whisper-server")),
                          "ffmpeg": _program("ffmpeg", None, Path("/opt/homebrew/bin/ffmpeg"))},
                   audio=input_devices)

    def short(self, p) -> str:
        s = str(p)
        return "~" + s[len(str(self.home)):] if s.startswith(str(self.home) + "/") else s


def _program(name: str, given: Optional[str], usual: Path) -> Optional[str]:
    """A program's path: the one given (an environment variable), else on PATH, else its usual place; None = none."""
    for p in ([given] if given else []) + [shutil.which(name), str(usual)]:
        if p and Path(p).is_file() and os.access(p, os.X_OK):
            return p
    return None


def input_devices() -> Optional[list]:
    """The Mac's microphones by name, from System Information (read-only; no recording, no permission asked).
    None = it could not tell."""
    try:
        out = subprocess.run(["/usr/sbin/system_profiler", "SPAudioDataType", "-json"], capture_output=True,
                             text=True, timeout=20).stdout
        items = json.loads(out)["SPAudioDataType"][0]["_items"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
        return None
    return [str(i.get("_name") or "a microphone") for i in items if isinstance(i, dict) and i.get("coreaudio_device_input")]


def hermes_profiles(mac: Mac) -> list[str]:
    """The Hermes profiles on this Mac (folder names under ~/.hermes/profiles), sorted."""
    try:
        return sorted(p.name for p in (mac.hermes_home / "profiles").iterdir()
                      if p.is_dir() and not p.name.startswith("."))
    except OSError:
        return []


def venv_python(mac: Mac) -> Path:
    return mac.venv / "bin" / "python"


def venv_missing_packages(mac: Mac) -> Optional[list]:
    """The packages from requirements.txt the desk's Python cannot import; None = there is no desk Python."""
    py = venv_python(mac)
    if not (py.is_file() and os.access(py, os.X_OK)):
        return None
    missing = []
    for name in NEEDED_PACKAGES:
        try:
            r = subprocess.run([str(py), "-c", f"import {name}"], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return None
        if r.returncode != 0:
            missing.append(name)
    return missing


# ---- the checks -------------------------------------------------------------------------------------------------------
def checks(mac: Mac) -> list[Check]:
    out = []
    is_mac = mac.system == "Darwin"
    out.append(Check("macOS", OK if is_mac else MISSING, "this is macOS" if is_mac else f"this is {mac.system or 'not macOS'}",
                     "The desk runs on a Mac only (it uses the Mac's voices, microphone and launchd)."))
    v = ".".join(str(n) for n in mac.python)
    new_enough = tuple(mac.python[:2]) >= MIN_PYTHON
    out.append(Check("Python 3.11 or newer", OK if new_enough else MISSING, f"Python {v}",
                     "Install Python 3.11 or newer (for example with uv: https://docs.astral.sh/uv/, or python.org)."))
    profiles = hermes_profiles(mac)
    if mac.hermes_bin:
        found = (f"the hermes program, and {len(profiles)} profile{'s' if len(profiles) != 1 else ''}"
                 if profiles else "the hermes program, but no profiles yet")
        out.append(Check("Hermes", OK, found,
                         "" if profiles else "Make your first agent with Hermes (hermes profile create <name>)."))
    else:
        out.append(Check("Hermes", MISSING, "no hermes program",
                         "Install Hermes Agent (https://hermes-agent.nousresearch.com/docs) and make a profile for "
                         "your first agent. The desk shows and changes Hermes agents."))
    out.append(Check("herdr", OK if mac.herdr_bin else MISSING,
                     "the herdr program" if mac.herdr_bin else "no herdr program",
                     "Install herdr (the terminal the agents' windows run in): brew install herdr. Without it the desk "
                     "cannot see or reach the agents' windows."))
    missing = venv_missing_packages(mac)
    if missing is None:
        out.append(Check("the desk's Python environment", MISSING, f"no {mac.short(mac.venv)}",
                         "Setup can make it now (it asks first): uv venv, or python3 -m venv, then the packages in "
                         "requirements.txt."))
    elif missing:
        out.append(Check("the desk's Python environment", MISSING, f"{mac.short(mac.venv)} lacks {', '.join(missing)}",
                         f"{mac.short(venv_python(mac))} -m pip install -r requirements.txt"))
    else:
        out.append(Check("the desk's Python environment", OK, f"{mac.short(mac.venv)} with {', '.join(NEEDED_PACKAGES)}"))
    mics = mac.audio() if mac.audio else None
    if mics is None:
        out.append(Check("a microphone", UNKNOWN, "could not tell (System Information did not answer)",
                         "Check System Settings > Sound > Input.", needed=False))
    elif mics:
        out.append(Check("a microphone", OK, ", ".join(mics[:3]) + (" and more" if len(mics) > 3 else ""),
                         "macOS asks once for permission to use it, the first time the listener listens."))
    else:
        out.append(Check("a microphone", MISSING, "no microphone found",
                         "Plug in a headset or check System Settings > Sound > Input. The desk itself opens "
                         "without one; talking to the agents needs it.", needed=False))
    for name, words in (("whisper-server", "turns speech into text: brew install whisper-cpp"),
                        ("ffmpeg", "reads and writes sound files: brew install ffmpeg")):
        path = mac.tools.get(name)
        out.append(Check(f"{name} (for the voice)", OK if path else MISSING, "found" if path else "not installed",
                         words, needed=False))
    return out


def render_checks(items: list[Check]) -> str:
    lines = []
    for c in items:
        mark = {OK: "ok  ", MISSING: "MISSING" if c.needed else "not yet", UNKNOWN: "?   "}[c.state]
        lines.append(f"  {mark:8} {c.name}: {c.found}")
        if c.state != OK and c.fix:
            lines.append(f"           -> {c.fix}")
    return "\n".join(lines)


# ---- the blank desk ---------------------------------------------------------------------------------------------------
def blank_desk_text(example_text: str, now: Optional[_dt.datetime] = None) -> str:
    """The [shared] part of agents.example.toml with no agents: a desk that opens, listens and has nobody on it yet."""
    now = now or _dt.datetime.now()
    start_m = re.search(r"^\[shared\][ \t]*$", example_text, re.M)       # the table line, not a mention in a comment
    end_m = re.search("^" + re.escape(AGENTS_MARK), example_text, re.M)
    start, end = (start_m.start() if start_m else -1), (end_m.start() if end_m else -1)
    if start < 0 or end < 0 or end < start:
        raise ValueError(f"{EXAMPLE} has no [shared] part or no '{AGENTS_MARK}' line")
    head = (f"# Agent Control Desk: your own list of agents. Made blank by ./acd.sh --setup on {now:%Y-%m-%d}.\n"
            f"# It stays on this Mac (not in git). {EXAMPLE} explains every line; the desk's n key adds an agent.\n\n")
    shared = re.sub(r'^whisper_prompt = .*$', f'whisper_prompt = "{BLANK_HINT}"   # add each agent\'s spoken name',
                    example_text[start:end].rstrip(), count=1, flags=re.M)
    text = head + shared + "\n\n# ---- the agents (none yet: press n on the desk) " + "-" * 50 + "\n"
    cfg = tomllib.loads(text)
    if cfg.get("agents") or "shared" not in cfg:
        raise ValueError("the blank desk would not be blank")
    return text


def make_blank_desk(mac: Mac, now: Optional[_dt.datetime] = None) -> tuple[bool, str]:
    """(made it, words). An existing agents.toml is never changed, not even read beyond its name."""
    if mac.agents_toml.exists():
        return False, f"{mac.short(mac.agents_toml)} is already there: left exactly as it is."
    text = blank_desk_text((mac.repo / EXAMPLE).read_text(encoding="utf-8"), now)
    mac.agents_toml.parent.mkdir(parents=True, exist_ok=True)
    with open(mac.agents_toml, "x", encoding="utf-8") as fh:       # "x": never over a file that appeared meanwhile
        fh.write(text)
    return True, f"Made a blank desk: {mac.short(mac.agents_toml)} (no agents yet)."


def state_folders(mac: Mac) -> list[Path]:
    return [mac.state, mac.state / "acd"]


def make_state_folders(mac: Mac) -> list[Path]:
    """The desk's state folders that were missing and are now made (an existing folder is left alone)."""
    made = []
    for p in state_folders(mac):
        if not p.exists():
            p.mkdir(parents=True)
            made.append(p)
    return made


def desk_profiles(mac: Mac) -> set:
    """The Hermes profiles already on the desk (agents.toml), read-only; empty when it cannot be read."""
    try:
        cfg = tomllib.loads(mac.agents_toml.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(b.get("profile")) for b in (cfg.get("agents") or {}).values() if isinstance(b, dict) and b.get("profile")}


def addable_profiles(mac: Mac) -> list[str]:
    on = desk_profiles(mac)
    return [p for p in hermes_profiles(mac) if p not in on]


def venv_commands(mac: Mac) -> list[list[str]]:
    """How the desk's Python environment is made: uv when it is there, else this Python's own venv and pip."""
    uv = shutil.which("uv")
    req = str(mac.repo / "requirements.txt")
    if uv:
        return [[uv, "venv", "--python", sys.executable, str(mac.venv)],
                [uv, "pip", "install", "--python", str(venv_python(mac)), "-r", req]]
    return [[sys.executable, "-m", "venv", str(mac.venv)],
            [str(venv_python(mac)), "-m", "pip", "install", "-r", req]]


def armed_file(mac: Mac) -> Path:
    return mac.state / "acd" / "armed.json"          # acd_edit.EditPaths.armed_file


# hermes_patches.STATE_WORDS, as `hermes_patches.py check` prints them (one line per patch)
FITS = "missing, fits (can be put back)"
PATCH_WORDS = (("in", "in"), (FITS, "missing and fit"), ("partly there", "partly there"),
               ("missing, conflicts", "conflict with this Hermes"), ("its saved diff is gone", "have no diff"))


def patch_counts(check_output: str) -> str:
    """`hermes_patches.py check` in one line: how many patches are in, can be put back, or need a person."""
    counts: dict = {}
    for line in check_output.splitlines():
        parts = line.split(None, 1)
        if len(parts) < 2 or parts[0].startswith(("patch", "Hermes")):
            continue
        word = parts[1].split(" — ")[0].split("  [")[0].strip()
        for start, label in PATCH_WORDS:
            if word == start or (start != "in" and word.startswith(start)):
                counts[label] = counts.get(label, 0) + 1
                break
    total = sum(counts.values())
    if not total:
        return "the patch check gave no answer: " + (check_output.strip().splitlines() or ["(nothing)"])[-1][:200]
    return f"{total} patches: " + ", ".join(f"{n} {label}" for label, n in counts.items()) + \
        ("" if counts.get("in", 0) == total else " (details: .venv/bin/python hermes_patches.py check)")


def is_armed(mac: Mac) -> bool:
    try:
        return json.loads(armed_file(mac).read_text(encoding="utf-8")).get("armed") is True
    except (OSError, ValueError, AttributeError):
        return False


# ---- the conversation -------------------------------------------------------------------------------------------------
def ask(question: str, read: Callable[[str], str] = input) -> bool:
    """A yes/no question; only y or yes is yes. No answer (end of input) is no."""
    try:
        return read(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print()
        return False


def run(argv: list[str], *, mac: Optional[Mac] = None, read: Callable[[str], str] = input,
        runner: Callable = subprocess.run, now: Optional[_dt.datetime] = None) -> int:
    """`./acd.sh --setup [--check]`. Returns 0 when the desk can open, 1 when something it needs is still missing,
    and 3 when the person chose to open the desk now (acd.sh then opens it)."""
    mac = mac or Mac.default()
    only_check = "--check" in argv
    print("Agent Control Desk: first-run setup" + (" (check only: nothing is written)" if only_check else ""))
    print()
    print("This Mac:")
    items = checks(mac)
    print(render_checks(items))
    print()
    if only_check:
        made_desk = mac.agents_toml.exists()
        print(f"  {'ok  ' if made_desk else 'not yet':8} the desk's list of agents: "
              + (mac.short(mac.agents_toml) if made_desk else "none yet (setup makes a blank one)"))
        return 1 if any(c.bad for c in items) or not made_desk else 0

    if not (mac.repo / EXAMPLE).is_file():
        print(f"{EXAMPLE} is missing from this folder, so no blank desk can be made. Nothing was written.")
        return 1
    _, words = make_blank_desk(mac, now)
    print(words)
    made = make_state_folders(mac)
    print("Made the desk's state folders: " + ", ".join(mac.short(p) for p in made) if made
          else f"The desk's state folders are already there ({mac.short(mac.state)}): left as they are.")

    if venv_missing_packages(mac) is None:
        cmds = venv_commands(mac)
        print()
        print("The desk needs its own Python environment. Setup would run:")
        for c in cmds:
            print("    " + " ".join(c))
        if ask("Make it now (it downloads the packages)?", read):
            for c in cmds:
                if runner(c).returncode != 0:
                    print("That did not work; nothing else was tried. Run the lines above by hand to see why.")
                    break
            else:
                print(f"Made {mac.short(mac.venv)}.")
        else:
            print("Left out. Run the lines above when you are ready.")
    py = venv_python(mac)
    has_py = py.is_file() and os.access(py, os.X_OK)

    if mac.hermes_bin and has_py and (mac.repo / "hermes_patches.py").is_file():
        print()
        hermes_code = Path(os.environ.get("VOICE_DESK_HERMES_AGENT") or mac.hermes_home / "hermes-agent")
        if not (hermes_code / ".git").exists():
            print(f"Hermes patches (the voice fixes in docs/hermes-patches): left out, because Hermes' own program "
                  f"folder is not where the desk looks ({mac.short(hermes_code)}, a git checkout). The desk opens "
                  "without them; see docs/restore.md.")
        else:
            print("Hermes patches: the voice fixes this desk relies on (docs/hermes-patches) go into Hermes' own "
                  "program files only when each one fits cleanly, with a backup first. Checking which are in:")
            r = runner([str(py), str(mac.repo / "hermes_patches.py"), "check"], capture_output=True, text=True)
            print("    " + patch_counts(r.stdout or ""))
            if FITS in (r.stdout or ""):
                if ask("Put the missing ones that fit into Hermes now?", read):
                    a = runner([str(py), str(mac.repo / "hermes_patches.py"), "apply"], capture_output=True, text=True)
                    print("    " + "\n    ".join((a.stdout or "").strip().splitlines()))
                    print("Restart Hermes yourself when it suits you: setup never restarts anything.")
                else:
                    print("Left out. Later: .venv/bin/python hermes_patches.py apply")

    print()
    bad = [c for c in items if c.bad and c.name != "the desk's Python environment"]
    if bad or not has_py:
        print("Still to do before the desk can open: " + ", ".join(
            [c.name for c in bad] + ([] if has_py else ["the desk's Python environment"])) + ". Then run "
              "./acd.sh --setup again.")
        return 1
    profiles = addable_profiles(mac)
    if not profiles:
        print("Your desk is ready. There is no Hermes profile to add yet: make one with Hermes, then open the desk "
              "(./acd.sh) and press n.")
        return 0
    print(f"Hermes profiles on this Mac that are not on the desk yet: {', '.join(profiles)}.")
    print("The desk adds one with its n key: you pick the profile, its name, what it answers to and its voice.")
    if not is_armed(mac):
        print("The desk changes nothing until it is armed (every change is otherwise a dry run, shown in full).")
        if ask("Arm it now, so n really adds the agent (switch it off any time: acd_edit.py disarm)?", read):
            r = runner([str(py), str(mac.repo / "acd_edit.py"), "arm"], capture_output=True, text=True)
            print("Armed." if r.returncode == 0 and is_armed(mac) else
                  "Could not arm it: " + ((r.stdout or "") + (r.stderr or "")).strip()[-300:])
    if ask("Open the desk now to add your first agent (press n)?", read):
        return 3
    print("Later: ./acd.sh --armed, then press n." if is_armed(mac) else "Later: ./acd.sh, then press n.")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
