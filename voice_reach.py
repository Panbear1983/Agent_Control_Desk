"""Voice to a closed window: where a spoken "hello <agent>" goes (brief 2026-11-25 red boxes, card B).

Peter wants voice to reach an agent's conversation even when no window is open. The switchboard (listener.py
hand_off) presses Ctrl+B in the agent's Hermes window; with no window it says "<name>'s window is not open". Per agent
there is now a setting, OFF (window) by default:

    voice reaches: window       today's behaviour, and the default for every agent
    voice reaches: background   the window first while it can be read; only when the window is CLOSED or
                                UNREADABLE, the agent's home session is resumed headless:
                                    hermes -p <profile> chat -r <home session> -Q --query-file -
                                and the reply is spoken in the agent's own voice (one voice, no fallback; a voice
                                that fails is silence)

Proven by Claude Code 2026-11-25 (Hermes v0.23): a second process on a session another process holds is REFUSED
("SESSION_NOT_OWNED"), so a background turn can never collide with an open window; resuming after the other process
ended works with the history kept. So when the refusal comes back, voice says "<name>'s session is open in a window I
cannot read" and nothing else is tried.

Where each thing lives (never in the repo):
    ~/.voice_desk/voice_reach.json   the setting: {"assistant": "background"}. A missing file, a missing agent or an odd
                                     value all mean "window". Only the desk writes it (acd_reach.py: armed, confirm box,
                                     backup, read back, undo); the listener reads it at every "hello <name>".
    ~/.voice_desk/voice_homes.json   the home session: the session each agent's window last held. The voice check
                                     (acd_voicewatch.py, once a minute) writes it while a window is open and its session
                                     is known (acd_sessions: the live terminal chat that runs in the window pane); it is
                                     kept when the window closes, which is the point. Session ids only, never titles.

    .venv/bin/python voice_reach.py                      every agent's setting, home session and where voice goes now
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

WINDOW, BACKGROUND = "window", "background"
MODES = (WINDOW, BACKGROUND)
FILE_NAME = "voice_reach.json"
HOMES_FILE = "voice_homes.json"
HOMES_VERSION = 1
NOT_OWNED = "SESSION_NOT_OWNED"              # Hermes' refusal when another process holds the session
NOT_FOUND = "session not found"
SESSION_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")      # a session id that is safe on a command line

# where voice goes, as acd_voicewatch reads the window (open / not open / unreadable / unknown)
TO_WINDOW, TO_BACKGROUND, TO_NOWHERE = "window", "background", "nowhere"


def setting_path() -> Path:
    import settings as S
    return S.STATE_DIR / FILE_NAME


def homes_path() -> Path:
    import settings as S
    return S.STATE_DIR / HOMES_FILE


def short(sid: str) -> str:
    return sid if len(sid) <= 16 else sid[:14] + "…"


def read_modes(path: Path) -> dict:
    """profile -> "window" | "background". Only the two words count; anything else (or no file) is "window"."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return modes_of(data)


def modes_of(data) -> dict:
    """The setting from the file's parsed JSON (read_modes without the file)."""
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v).strip().lower() for k, v in data.items()
            if isinstance(v, str) and str(v).strip().lower() in MODES}


def mode_for(profile: str, modes: dict) -> str:
    return modes.get(profile, WINDOW)


# ---- the home session: the session the window last held ----------------------------------------------------------
def read_home_records(path: Path) -> dict:
    """profile -> {"session": id, "seen_at": when the window was last seen on it}. Odd entries are left out."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    homes = data.get("homes") if isinstance(data, dict) else None
    if not isinstance(homes, dict):
        return {}
    out = {}
    for profile, rec in homes.items():
        if isinstance(rec, dict) and isinstance(rec.get("session"), str) and SESSION_OK.match(rec["session"]):
            try:
                seen = float(rec.get("seen_at") or 0)
            except (TypeError, ValueError):
                seen = 0.0
            out[str(profile)] = {"session": rec["session"], "seen_at": seen}
    return out


def read_homes(path: Path) -> dict:
    """profile -> the session id its window last held."""
    return {p: r["session"] for p, r in read_home_records(path).items()}


def remember_homes(path: Path, seen: dict, now: Optional[float] = None) -> bool:
    """Record the session each window holds now (profile -> session id, only where it is known). Agents not in `seen`
    keep their old record: a closed window's last session is exactly what a background turn needs. Atomic; returns
    True when the file was written."""
    now = time.time() if now is None else now
    seen = {str(p): str(s) for p, s in (seen or {}).items() if isinstance(s, str) and SESSION_OK.match(s)}
    if not seen:
        return False
    homes = read_home_records(path)
    for profile, sid in seen.items():
        homes[profile] = {"session": sid, "seen_at": now}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"version": HOMES_VERSION, "homes": homes}, indent=1) + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return True


# ---- where "hello <name>" goes -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Route:
    to: str                                  # window / background / nowhere
    why: str
    session: str = ""                        # the session a background turn resumes


def route(name: str, mode: str, window: str, home_session: str = "") -> Route:
    """Where "hello <name>" goes. window: acd_voicewatch's word for the window (open / not open / unreadable / unknown).
    A window that can be read always comes first; background is used only when the window is closed or unreadable."""
    if mode != BACKGROUND:
        if window == "not open":
            return Route(TO_NOWHERE, f"voice reaches {name}'s window only, and none is open: it says the window is "
                                     "not open")
        return Route(TO_WINDOW, f"voice presses Ctrl+B in {name}'s window")
    if window in ("open", "unknown"):
        return Route(TO_WINDOW, f"{name}'s window is open, so voice still goes there first")
    if not home_session:
        return Route(TO_NOWHERE, f"{name}'s window is {window} and there is no home session to resume (none recorded "
                                 "yet: the voice check records it while the window is open)")
    return Route(TO_BACKGROUND, f"{name}'s window is {window}: voice resumes the home session in the background",
                 home_session)


@dataclass(frozen=True)
class Reply:
    ok: bool
    say: str                                 # what voice says, in the agent's own voice
    refused: bool = False                    # Hermes refused: another process holds the session
    detail: str = ""                         # for the log: the error line, never spoken


_SKIP = ("session_id:", "session id:", "hermes-refusal-reason:", "hermes_home fallback", "↻ resumed session")


def _answer(out: str) -> str:
    """The reply from `hermes chat -Q` output: the text, without Hermes' own session lines and the warnings it prints
    before the answer ("Warning: Unknown toolsets: mcp", seen live 2026-11-25). On a resume Hermes also prints
    "↻ Resumed session <id> ..." (to stderr, seen live 2026-11-25); it is never spoken, whichever stream it is on."""
    keep = [ln for ln in out.splitlines() if ln.strip() and not ln.lstrip().lower().startswith(_SKIP)]
    while keep and keep[0].startswith("Warning: "):
        keep.pop(0)
    return "\n".join(keep).strip()


def background_turn(profile: str, name: str, session_id: str, text: str, *,
                    run: Callable = subprocess.run, hermes: Optional[str] = None, timeout: Optional[float] = None,
                    note: Optional[str] = None) -> Reply:
    """ONE headless turn on the agent's home session. The words go in on stdin (--query-file -), so nothing in them
    is ever read as an option. Never retried, never moved to another session.

    No --reasoning (unlike brain.HermesBrain's one-shot turns): Hermes v0.23 refuses it on a resume ("creation
    overrides are unsupported on resume. --reasoning differs from this session's launch", seen live 2026-11-25), so
    the session keeps its own thinking level."""
    import settings as S
    if not SESSION_OK.match(session_id or ""):
        return Reply(False, f"I could not reach {name}'s session.", detail=f"not a session id: {session_id[:40]!r}")
    hermes = hermes or S.HERMES_BIN
    note = S.HERMES_VOICE_NOTE if note is None else note
    cmd = [hermes, "-p", profile, "chat", "-r", session_id, "-Q", "--query-file", "-"]
    env = dict(os.environ, VOICE_DESK_LOOP="1")      # the speak-response hooks stay silent: voice speaks it once
    try:
        p = run(cmd, input=text + ("\n\n" + note if note else ""), capture_output=True, text=True,
                timeout=timeout or S.HERMES_TURN_TIMEOUT_SEC, env=env)
    except subprocess.TimeoutExpired:
        return Reply(False, f"{name} took too long to answer.", detail="timed out")
    except OSError as e:
        return Reply(False, f"I could not reach {name}'s session.", detail=f"{type(e).__name__}: {e}")
    both = (p.stdout or "") + "\n" + (p.stderr or "")
    if NOT_OWNED in both:
        return Reply(False, f"{name}'s session is open in a window I cannot read.", refused=True,
                     detail=next((ln.strip() for ln in both.splitlines() if NOT_OWNED in ln), NOT_OWNED))
    if NOT_FOUND in both.lower():
        return Reply(False, f"{name}'s home session is gone.", detail="session not found")
    said = _answer(p.stdout or "")
    if p.returncode != 0 or not said:
        tail = [ln for ln in both.splitlines() if ln.strip()]
        return Reply(False, f"I did not get an answer back from {name}.",
                     detail=f"exit {p.returncode}: " + (tail[-1][:160] if tail else "no output"))
    return Reply(True, said)


def reach(profile: str, name: str, text: str, mode: str, window: str, home_session: str, *,
          turn: Callable[..., Reply] = background_turn,
          speak: Callable[[str, str], None] = lambda text, target: None) -> tuple[Route, Optional[Reply]]:
    """The route and, for background, one turn whose answer (or the refusal line) is spoken in the agent's own voice:
    speak(text, target). Route window / nowhere: nothing here runs. (The listener does the same through Reach, with
    its own speaking and logging.)"""
    r = route(name, mode, window, home_session)
    if r.to != TO_BACKGROUND:
        return r, None
    reply = turn(profile, name, r.session, text)
    speak(reply.say, f"hermes:{profile}")
    return r, reply


@dataclass
class Reach:
    """What the listener asks: the setting, the home session, and one background turn. Every piece can be replaced
    (the tests give a fake `hermes` and throw-away files); the files are found when asked, not when made."""
    setting: Optional[Path] = None
    homes: Optional[Path] = None
    hermes: Optional[str] = None
    run: Callable = subprocess.run

    def mode(self, profile: str) -> str:
        return mode_for(profile, read_modes(self.setting or setting_path()))

    def home(self, profile: str) -> str:
        return read_homes(self.homes or homes_path()).get(profile, "")

    def turn(self, profile: str, name: str, session: str, text: str) -> Reply:
        return background_turn(profile, name, session, text, run=self.run, hermes=self.hermes)


def main(argv: list) -> int:
    import settings as S
    modes = read_modes(setting_path())
    homes = read_home_records(homes_path())
    import acd_voicewatch as VW
    w = VW.read(VW.default_path())
    for profile, name in S.HERMES_DISPLAY_NAMES.items():
        a = w.agent(profile) if w else None
        rec = homes.get(profile)
        home = rec["session"] if rec else ""
        r = route(name, mode_for(profile, modes), a.window if a else "unknown", home)
        seen = time.strftime("%-d %b %H:%M", time.localtime(rec["seen_at"])) if rec and rec["seen_at"] else ""
        print(f"{name} ({profile}): voice reaches {mode_for(profile, modes)}; home session "
              + (f"{short(home)} (window last seen on it {seen})" if home else "not recorded") + f"; now: {r.why}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
