"""Voice to any session: where a spoken "hello <agent>" goes. DESIGN AND TESTS ONLY: nothing is switched (2026-11-25).

Peter wants voice to reach an agent's conversation even when no window is open. Today the switchboard (listener.py
hand_off) presses Ctrl+B in the agent's Hermes window, and with no window it says "<name>'s window is not open".
This module is the per-agent setting and the background turn that a later step can wire into the listener:

    voice reaches: window       today's behaviour, and the default for every agent
    voice reaches: background   the window first while it can be read; only when the window is CLOSED or
                                UNREADABLE, the home session is resumed headless:
                                    hermes -p <profile> chat -r <home session> -Q --query-file -
                                and the reply is spoken in the agent's own voice

Proven by Claude Code 2026-11-25 (Hermes v0.23): a second process on a session another process holds is REFUSED
("SESSION_NOT_OWNED"), so a background turn can never collide with an open window; resuming after the other process
ended works with the history kept. So when the refusal comes back, voice says "<name>'s session is open in a window I
cannot read" and nothing else is tried.

The setting lives in ~/.voice_desk/voice_reach.json ({"assistant": "background"}); a missing file, a missing agent or
an odd value all mean "window". The desk only SHOWS the setting (session wiring view); nothing here writes it, and
the listener does not read it yet.

    .venv/bin/python voice_reach.py                      every agent's setting and where voice would go now
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

WINDOW, BACKGROUND = "window", "background"
MODES = (WINDOW, BACKGROUND)
FILE_NAME = "voice_reach.json"
NOT_OWNED = "SESSION_NOT_OWNED"              # Hermes' refusal when another process holds the session
NOT_FOUND = "session not found"

# where voice goes, as acd_voicewatch reads the window (open / not open / unreadable / unknown)
TO_WINDOW, TO_BACKGROUND, TO_NOWHERE = "window", "background", "nowhere"


def setting_path() -> Path:
    import settings as S
    return S.STATE_DIR / FILE_NAME


def read_modes(path: Path) -> dict:
    """profile -> "window" | "background". Only the two words count; anything else (or no file) is "window"."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v).strip().lower() for k, v in data.items()
            if isinstance(v, str) and str(v).strip().lower() in MODES}


def mode_for(profile: str, modes: dict) -> str:
    return modes.get(profile, WINDOW)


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
        return Route(TO_NOWHERE, f"{name}'s window is {window} and there is no home session to resume")
    return Route(TO_BACKGROUND, f"{name}'s window is {window}: voice resumes the home session in the background",
                 home_session)


@dataclass(frozen=True)
class Reply:
    ok: bool
    say: str                                 # what voice says, in the agent's own voice
    refused: bool = False                    # Hermes refused: another process holds the session
    detail: str = ""                         # for the log: the error line, never spoken


def _answer(out: str) -> str:
    """The reply from `hermes chat -Q` output: the text, without Hermes' own session lines and the warnings it prints
    before the answer ("Warning: Unknown toolsets: mcp", seen live 2026-11-25)."""
    skip = ("session_id:", "session id:", "hermes-refusal-reason:", "hermes_home fallback")
    keep = [ln for ln in out.splitlines() if ln.strip() and not ln.lstrip().lower().startswith(skip)]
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
    """What the listener would do with Peter's words once "hello <name>" found no readable window (design only).
    Route window / nowhere: nothing here runs (the switchboard does what it does today). Route background: one
    background turn, and its answer (or the refusal line) is spoken in the agent's own voice: speak(text, target)."""
    r = route(name, mode, window, home_session)
    if r.to != TO_BACKGROUND:
        return r, None
    reply = turn(profile, name, r.session, text)
    speak(reply.say, f"hermes:{profile}")
    return r, reply


def main(argv: list) -> int:
    import settings as S
    modes = read_modes(setting_path())
    import acd_voicewatch as VW
    w = VW.read(VW.default_path())
    for profile, name in S.HERMES_DISPLAY_NAMES.items():
        a = w.agent(profile) if w else None
        r = route(name, mode_for(profile, modes), a.window if a else "unknown")
        print(f"{name} ({profile}): voice reaches {mode_for(profile, modes)}; now: {r.why}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
