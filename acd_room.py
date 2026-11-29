"""Agent Control Desk: the ONE place that starts another program, and the only program it starts is the Team
Room's own command (`team-room add ...` / `team-room kick ...`, and `team-room peter ...` for Peter's spoken lines).

Why it exists: Peter's rule is that every Team Room change applies to the terminal room and the Telegram group
together. The Team Room's own add / kick already does both in one step (it makes the next room, saves the member
list, and switches the Telegram side). So the desk never edits the member list and never switches the add-on by
itself; it asks the Team Room to do it, here, and acd_edit.py checks both doors afterwards.

Nothing in the add / kick path is reached unless the desk is armed (acd_edit.set_team_room returns its dry run
first). It restarts nothing and sends nothing.

The one other thing the desk may ask (Peter 2026-11-29, card t_afc3bc04, "hello team room"): `peter`, Peter's own
line in the one live room, the same three things he can do in the room app: `peter say <words>` (post his words as
HIS line, never as Jarvis), `peter continue` (/continue) and `peter stop` (/stop). Nothing else: no setup, no post
as Jarvis, no new room. peter_lines() runs it and hands back each line the Team Room prints, as it prints it, so the
listener can read each agent's reply aloud as soon as it lands.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Callable, Iterator, Optional

Runner = Callable[[list], tuple]        # (the Team Room command's words) -> (exit code, what it printed)
ALLOWED = ("add", "kick", "peter")      # the only things the desk may ask the Team Room to do
PETER_VERBS = ("say", "continue", "stop")   # what `peter` may be: Peter's own line, /continue, /stop

# Hermes says one of these when the running system did not reload its add-ons after an add-on was switched.
_RESTART_SAID = re.compile(r"restart (it|the gateway)|restart_required|hermes gateway restart", re.I)


def says_restart(text: str) -> bool:
    """True when what the Team Room printed says the Telegram side still needs a restart to take effect."""
    text = str(text or "")
    return bool(_RESTART_SAID.search(text)) and "no restart" not in text.lower()


def allowed(words: list) -> bool:
    """add / kick, or `peter say|continue|stop`: anything else is never run."""
    if not words or words[0] not in ALLOWED:
        return False
    return words[0] != "peter" or (len(words) > 1 and words[1] in PETER_VERBS)


def default_runner(command: Optional[Path]) -> Runner:
    def run(words: list) -> tuple:
        if not allowed(words):
            return 2, "the desk only asks the Team Room to add, kick or post Peter's own line; nothing was run"
        if not command or not Path(command).exists():
            return 127, "the Team Room's own command was not found; nothing was run"
        try:
            done = subprocess.run([str(command), *[str(w) for w in words]], capture_output=True, text=True,
                                  timeout=240, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as exc:
            return 126, f"the Team Room's own command could not run ({str(exc)[:120]})"
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    return run


def peter_words(verb: str, text: str = "", wait: float = 900) -> list:
    """The Team Room command's words for one of Peter's three actions (JSON lines out)."""
    words = ["peter", verb, "--json"]
    if verb != "stop":
        words += ["--wait", str(int(max(0, wait)))]
    if verb == "say":
        words += ["--", " ".join(str(text or "").split())]   # after "--": words that start with "-" stay words
    return words


def peter_lines(command: Optional[Path], verb: str, text: str = "", wait: float = 900,
                on_start: Callable[[subprocess.Popen], None] = lambda p: None) -> Iterator[dict]:
    """Run `team-room peter <verb> --json ...` and yield each JSON line it prints, as soon as it prints it. Every
    failure is one {"type": "error", "why": ...} line; nothing is retried. `on_start` gets the running program, so
    the caller can end it ("team room stop"). The program is ended if it runs `wait` + 60 seconds."""
    words = peter_words(verb, text, wait)
    if not allowed(words):
        yield {"type": "error", "why": f"the desk does not ask the Team Room to {verb!r}; nothing was run"}
        return
    if verb == "say" and not words[-1]:
        yield {"type": "error", "why": "nothing to say; nothing was posted"}
        return
    if not command or not Path(command).exists():
        yield {"type": "error", "why": "the Team Room's own command was not found; nothing was run"}
        return
    try:
        proc = subprocess.Popen([str(command), *words], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL, text=True, bufsize=1)
    except OSError as exc:
        yield {"type": "error", "why": f"the Team Room's own command could not run ({str(exc)[:120]})"}
        return
    on_start(proc)
    guard = threading.Timer(max(0, wait) + 60, proc.terminate)
    guard.daemon = True
    guard.start()
    said = False
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            raw = raw.strip()
            if not raw:
                continue
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if isinstance(line, dict) and line.get("type"):
                said = True
                yield line
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.terminate()
        if not said:
            err = (proc.stderr.read() if proc.stderr else "") or ""
            tail = err.strip().splitlines()[-1] if err.strip() else f"exit code {proc.returncode}"
            yield {"type": "error", "why": f"the Team Room's own command said nothing ({tail[:160]})"}
    finally:
        guard.cancel()
        if proc.poll() is None:
            proc.terminate()
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
