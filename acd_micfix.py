"""Repair a Hermes window whose microphone is stuck: restart that window on its home session (brief 2026-11-25).

Peter 2026-11-25: yes to "when a window reports a stuck microphone, restart that window on its home session".
Proven by hand that morning on Kylie's window: her microphone was stuck INSIDE the running Hermes program ("Audio input
stream did not open within 5.0s ... the audio driver is still busy with the previous stream"; /voice off + /voice on did
not clear it). Typing /quit closed Hermes (~20 s later the pane was back at a shell prompt in the same folder, with
Hermes' own `hermes -c "<session title>" -p <profile>` line on screen); typing that line reopened the SAME session and
Ctrl+B recorded again. NEVER Ctrl+C.

Two halves:
  offer()     when the desk offers the repair (the voice check calls it, read-only): the agent's last "hello" ended
              "mic-stuck" twice in a row, or its window's own Hermes log says "mic unavailable" / "did not open within";
              only what happened since the window's Hermes program started and since its last good recording counts
              (a restarted window, or one that recorded fine since, is not offered again).
  Repair      the repair itself, exactly the hand steps: the pane must hold this profile's Hermes window and be idle
              (no turn running, nothing typed and unsent); type /quit; wait up to QUIT_WAIT_SEC for the program to end
              and a shell prompt (if not, stop and say so: nothing is killed); read the resume line Hermes printed (or
              build `hermes -c "<title>" -p <profile>` from the session record); type it; wait for the title
              "Hermes — <profile>", the voice bar and a new live chat; check the session id is the same. Each step is
              logged (~/.voice_desk/micfix.log) and said on screen.
              dry=True (an unarmed desk) only READS: it shows the steps and whether it would go ahead now.

Everything it touches goes through Hands, so the tests drive it with a fake herdr and fake Hermes records. The real
hands type into a window only through panes._type_line (send-text, then Enter); no other key is ever sent.

    .venv/bin/python acd_micfix.py <profile>       a dry run for one agent: the steps, and what it sees now (read-only)
"""
from __future__ import annotations

import datetime as dt
import os
import re
import shlex
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

STUCK_IN_A_ROW = 2               # "mic-stuck" this many times in a row offers the repair
QUIT_WAIT_SEC = 60               # Hermes took ~20 s to close on 2026-11-25
BACK_WAIT_SEC = 120              # a Hermes window starting up (MCP servers, voice) takes a while
POLL_SEC = 1.0
LOG_NAME = "micfix.log"
HERMES_LOG_BYTES = 300_000       # how much of the end of the profile's logs/errors.log is read
STUCK_WORDS = ("mic unavailable", "did not open within")    # Hermes' own words (cli_voice_mixin / tools.voice_mode)
OK_STATES = ("voice-idle", "conversation", "off")            # idle: a drawn input box, no turn, not recording
VOICE_BAR = ("voice-idle", "conversation")
STATE_WORDS = {
    "busy": "a turn is running in it", "recording": "it is recording right now",
    "transcribing": "it is turning speech into text right now", "unclear": "no input box could be seen in it",
    "gone": "it could not be read",
}
_PROFILE = re.compile(r"^[\w-]+$")


def short(sid: str) -> str:
    return sid if len(sid) <= 16 else sid[:14] + "…"


# ---- when the repair is offered (read-only; the voice check calls this) -------------------------------------------
_HLOG = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:[,.]\d+)? +\w+ +(.*)$")


def _stamp(text: str) -> float:
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return 0.0


def stuck_lines(log_text: str, since: float) -> list:
    """[(when, the words)] of the Hermes log lines newer than `since` that say the microphone would not open."""
    out = []
    for raw in (log_text or "").splitlines():
        m = _HLOG.match(raw)
        if not m:
            continue
        at, msg = _stamp(m.group(1)), m.group(2)
        if at > since and any(w in msg for w in STUCK_WORDS):
            out.append((at, msg))
    return out


def offer(tries: list, log_text: str, since: float, name: str) -> str:
    """Why the desk offers to restart this agent's window ("" = it does not).

    tries: the agent's "hello" attempts from the listener's log (acd_voicewatch.Attempt, oldest first).
    since: when the window's Hermes program started (0 = not known: then its own log is not used, an old line could
    be from an earlier program). Only what came after `since` AND after the newest good recording counts."""
    good = max((a.at for a in tries if a.ok), default=0.0)
    cut = max(since, good)
    done = [a for a in tries if a.at > cut and a.ok is not None]
    n = 0
    for a in reversed(done):
        if a.result != "mic-stuck":
            break
        n += 1
    if n >= STUCK_IN_A_ROW:
        last = done[-1]
        return (f"\"hello {name}\" ended mic-stuck {n} times in a row (the window showed REC but its microphone never "
                f"opened" + (f"; last: {last.took}" if last.took else "") + ")")
    hits = stuck_lines(log_text, cut) if since else []
    if hits:
        at, msg = hits[-1]
        said = msg.split("mic unavailable:", 1)[-1].strip() if "mic unavailable:" in msg else msg.split(": ", 1)[-1]
        times = len({int(t) for t, _ in hits})          # Hermes logs one failure twice (voice_mode, then cli)
        more = f" ({times} times since the window started)" if times > 1 else ""
        return (f"{name}'s window logged at {dt.datetime.fromtimestamp(at):%H:%M} that its microphone would not open: "
                f"\"{said[:110]}\"{more}")
    return ""


# ---- what the window shows ------------------------------------------------------------------------------------------
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SGR = re.compile(r"\x1b\[([0-9;]*)m")
# the prompt glyphs in front of the input line: "❯", "🎤", "☤ ❯", "⚕" ... (never typed text)
_PROMPT = re.compile(r"^[\s\u2190-\u2BFF\U0001F000-\U0001FAFF\uFE0F]*")
# what Hermes writes on an EMPTY input line (cli_tui_mixin._tui_placeholder_text; en.yaml). Used only when the read
# has no colours to tell the grey italic hint from typed text.
PLACEHOLDERS = ("type or ctrl+b to record", "recording...", "transcribing...", "msg=interrupt", "type to redirect",
                "type to steer", "type to queue", "ctrl+s to restore:", "ctrl+s to browse", "processing command",
                "type 1/2/3", "type your answer")


def _italic_split(row: str) -> list:
    """[(character, italic?)] of one row with its colour codes."""
    out, italic, i = [], False, 0
    while i < len(row):
        m = _SGR.match(row, i)
        if m:
            codes = [c for c in m.group(1).split(";") if c != ""] or ["0"]
            for c in codes:
                if c in ("0", "23"):
                    italic = False
                elif c == "3":
                    italic = True
            i = m.end()
            continue
        m = _ANSI.match(row, i)
        if m:
            i = m.end()
            continue
        out.append((row[i], italic))
        i += 1
    return out


def unsent(ansi_tail: Optional[str]) -> Optional[str]:
    """What is typed on the window's input line and not sent: "" nothing, the text, or None when it cannot be told
    (no input box seen). Hermes draws its hint on an empty line in grey italics; typed text is plain. A read without
    colours falls back to Hermes' own hint words; anything else counts as typing (the repair then refuses)."""
    if ansi_tail is None:
        return None
    import panes
    pairs = [(_ANSI.sub("", r), r) for r in ansi_tail.splitlines()]
    pairs = [(p, a) for p, a in pairs if p.strip()]
    above, _footer, rule = panes._split("\n".join(p for p, _ in pairs))
    if rule is None or len(pairs) <= len(above) + 1:
        return None
    plain, raw = pairs[len(above) + 1]
    m = _PROMPT.match(plain)
    lead = len(m.group(0)) if m else 0
    rest = plain[lead:].strip()
    if not rest:
        return ""
    if "\x1b[" in raw:
        chars = _italic_split(raw)[lead:]
        typed = "".join(c for c, it in chars if not it).strip()
        return typed
    low = rest.lower()
    return "" if any(low.startswith(p) for p in PLACEHOLDERS) else rest


_RESUME_ID = re.compile(r"hermes --resume (\S+)(?: -p ([\w-]+))?")
_RESUME_TITLE = re.compile(r"hermes -c \"([^\"\n]*)\"(?: -p ([\w-]+))?")
_SAFE_TITLE = re.compile(r"^[^\"$`\\!\n\r]*$")


def printed_resume(tail: Optional[str]) -> tuple[str, str, str]:
    """(session id, session title, profile) from the resume lines Hermes prints when it closes; "" where not seen.
    The newest lines win (an older exit further up the screen is not this one)."""
    sid = title = prof = ""
    for row in (tail or "").splitlines():
        s = _ANSI.sub("", row).strip()
        m = _RESUME_ID.search(s)
        if m:
            sid, prof = m.group(1), m.group(2) or prof
            title = ""                                   # a newer exit summary starts here
            continue
        m = _RESUME_TITLE.search(s)
        if m:
            title, prof = m.group(1), m.group(2) or prof
    return sid, title, prof


_PROMPT_END = re.compile(r"[%$#>❯]\s*$")


def at_shell(tail: Optional[str]) -> bool:
    """Does the pane show a shell prompt again (Hermes' exit lines, then the prompt; no Hermes input box)?"""
    import panes
    rows = [_ANSI.sub("", r).rstrip() for r in (tail or "").splitlines() if _ANSI.sub("", r).strip()]
    if not rows:
        return False
    if panes.state_of("\n".join(rows)) in ("voice-idle", "conversation", "recording", "transcribing", "busy"):
        return False
    return bool(_PROMPT_END.search(rows[-1])) or any("Resume this session with" in r for r in rows[-14:])


def titled_for(title: str, profile: str) -> bool:
    import panes
    return profile.lower() in [m.lower() for m in panes._TITLE.findall(title or "")]


# ---- the hands: every read and the one way to type ------------------------------------------------------------------
@dataclass(frozen=True)
class Chat:
    pid: int
    session: str
    began: float = 0.0


@dataclass
class Hands:
    find_all: Callable[[str], list]                  # profile -> [(pane, how)] best first (panes.find_all)
    screen: Callable[[str], Optional[str]]           # pane -> the bottom rows, plain (None = cannot be read)
    screen_ansi: Callable[[str], Optional[str]]      # pane -> the same with colours (the hint is grey italics)
    title: Callable[[str], str]                      # pane -> its title now
    type_line: Callable[[str, str], None]            # pane, text -> typed, then Enter. The ONLY thing sent.
    chats: Callable[[str], list]                     # profile -> [Chat] its live terminal chats (Hermes' own record)
    alive: Callable[[int], bool]                     # pid -> still running?
    session_title: Callable[[str, str], Optional[str]]   # profile, session id -> its title ("" none, None no record)
    turning: Callable[[str, str], bool]              # profile, session id -> a reply runs in it (Hermes' turn lease)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


# ---- the repair -----------------------------------------------------------------------------------------------------
@dataclass
class Outcome:
    ok: bool                         # the window is back, on the same session, voice bar showing
    said: str                        # one plain sentence: what happened
    steps: list = field(default_factory=list)       # every step, in order, as logged
    dry: bool = False
    went: bool = False               # True once /quit was typed (the window was touched)


@dataclass(frozen=True)
class Ready:
    """What the checks before /quit found."""
    pane: str
    chat: Chat
    title: str                       # the session's title ("" none)
    state: str


def steps_words(name: str, profile: str) -> list:
    """The repair, step by step, as the dry run and the confirm box say it."""
    return [
        f"1. Check that the window holds {name}'s Hermes program (title \"Hermes — {profile}\"), that no turn is "
        "running and that nothing is typed and unsent in it. If any of that fails, stop: nothing is pressed.",
        f"2. Type /quit and Enter into {name}'s window (never Ctrl+C).",
        f"3. Wait up to {QUIT_WAIT_SEC} s for Hermes to close and the window to show a shell prompt. If it does not, "
        "stop and say so: the program is never killed.",
        f"4. Read the resume line Hermes printed (hermes -c \"<title>\" -p {profile}), or build it from the session "
        "record, and type it.",
        f"5. Wait up to {BACK_WAIT_SEC} s for the title \"Hermes — {profile}\" and the voice bar, then check that the "
        "window is on the SAME session as before.",
    ]


class Repair:
    def __init__(self, hands: Hands, log_path: Optional[Path] = None,
                 on_step: Optional[Callable[[str], None]] = None) -> None:
        self.hands, self.log_path, self.on_step = hands, log_path, on_step
        self.steps: list = []

    def say(self, profile: str, text: str) -> None:
        self.steps.append(text)
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.log_path.open("a", encoding="utf-8") as f:
                    f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {profile}: {text}\n")
            except OSError:
                pass
        if self.on_step is not None:
            try:
                self.on_step(text)
            except Exception:                        # noqa: BLE001  the screen never stops the repair
                pass

    # -- step 1: may it go ahead? (READ ONLY)
    def check(self, profile: str, name: str) -> tuple[Optional[Ready], str]:
        h = self.hands
        if not _PROFILE.match(profile or ""):
            return None, f"\"{profile}\" is not a profile name the desk can type safely"
        hits = [(str(p), str(how)) for p, how in (h.find_all(profile) or [])]
        titled = [(p, how) for p, how in hits if how in ("title", "title+")]
        if not titled:
            return None, (f"no window titled \"Hermes — {profile}\" is open" +
                          (f" (a pane only labelled for {name} is not enough: {hits[0][0]})" if hits else ""))
        if len(titled) > 1:
            return None, (f"{len(titled)} windows are titled for {name} (" + ", ".join(p for p, _ in titled)
                          + "); the desk does not guess which one to restart")
        pane = titled[0][0]
        if not titled_for(h.title(pane), profile):
            return None, f"the window {pane} is no longer titled \"Hermes — {profile}\""
        chats = h.chats(profile)
        if not chats:
            return None, f"Hermes has no record of a live terminal chat for {name}, so its session is not known"
        if len(chats) > 1:
            return None, (f"{len(chats)} terminal chats of {name} are open, so the desk cannot tell which session the "
                          "window holds (it does not guess)")
        chat = chats[0]
        import panes
        tail = h.screen(pane)
        state = panes.state_of(tail)
        if state not in OK_STATES:
            return None, f"{name}'s window is not idle: {STATE_WORDS.get(state, state)}"
        if h.turning(profile, chat.session):
            return None, f"a turn is running in {name}'s session right now"
        typed = unsent(h.screen_ansi(pane))
        if typed is None:
            return None, f"the desk could not see {name}'s input line, so it cannot tell whether something is typed"
        if typed:
            return None, (f"something is typed in {name}'s window and not sent (\"{typed[:40]}\"); a restart would "
                          "lose it")
        title = h.session_title(profile, chat.session)
        if title is None:
            return None, f"the session {short(chat.session)} has no record in {name}'s session list"
        return Ready(pane, chat, title, state), ""

    def run(self, profile: str, name: str, dry: bool = False) -> Outcome:
        h = self.hands
        self.steps = []
        ready, why = self.check(profile, name)
        if dry:
            for s in steps_words(name, profile):
                self.steps.append(s)
            now = (f"Right now it would go ahead: window {ready.pane}, Hermes program {ready.chat.pid}, session "
                   f"{short(ready.chat.session)}" + (f" \"{ready.title}\"" if ready.title else "") + "."
                   if ready is not None else f"Right now it would stop at step 1: {why}.")
            self.steps.append(now)
            return Outcome(False, "Dry run: nothing was pressed or typed. " + now, list(self.steps), dry=True)
        if ready is None:
            self.say(profile, f"Not started: {why}. Nothing was pressed or typed.")
            return Outcome(False, f"Not started: {why}.", list(self.steps))
        pane, chat = ready.pane, ready.chat
        self.say(profile, f"Checked: window {pane} holds {name}'s Hermes program ({chat.pid}), idle, nothing typed; "
                          f"session {short(chat.session)}" + (f" \"{ready.title}\"" if ready.title else "") + ".")
        # -- step 2
        h.type_line(pane, "/quit")
        self.say(profile, "Typed /quit and Enter.")
        # -- step 3
        start = h.clock()
        tail = None
        while True:
            gone = not h.alive(chat.pid)
            tail = h.screen(pane)
            if gone and at_shell(tail):
                break
            waited = h.clock() - start
            if waited >= QUIT_WAIT_SEC:
                what = ("Hermes is still running" if not gone else
                        "Hermes ended but no shell prompt showed")
                self.say(profile, f"Stopped: {what} {QUIT_WAIT_SEC} s after /quit. Nothing was killed and nothing "
                                  "more was typed.")
                return Outcome(False, f"Stopped: {what} {QUIT_WAIT_SEC} s after /quit; nothing was killed. "
                                      f"Look at {name}'s window.", list(self.steps), went=True)
            h.sleep(POLL_SEC)
        self.say(profile, f"Hermes closed after {h.clock() - start:.0f} s; the window shows a shell prompt.")
        # -- step 4
        p_sid, p_title, p_prof = printed_resume(tail)
        expect = chat.session
        if p_sid and p_sid != chat.session:
            self.say(profile, f"Hermes' own exit line names session {short(p_sid)}, the record said "
                              f"{short(chat.session)}: the window is reopened on {short(p_sid)}, the one it was on.")
            expect = p_sid
        if p_prof and p_prof != profile:
            self.say(profile, f"Stopped: Hermes' exit line is for profile {p_prof}, not {profile}. Nothing more was "
                              "typed; the window is at a shell prompt.")
            return Outcome(False, f"Stopped after /quit: the exit line named profile {p_prof}. {name}'s window is at "
                                  "a shell prompt; nothing more was typed.", list(self.steps), went=True)
        if p_title and _SAFE_TITLE.match(p_title):
            cmd, how = f"hermes -c \"{p_title}\" -p {profile}", "the resume line Hermes printed"
        elif p_title:
            cmd, how = f"hermes -c {shlex.quote(p_title)} -p {profile}", "the resume line Hermes printed (quoted)"
        elif p_sid:
            cmd, how = f"hermes --resume {shlex.quote(p_sid)} -p {profile}", "the resume line Hermes printed"
        elif ready.title:
            cmd, how = f"hermes -c {shlex.quote(ready.title)} -p {profile}", "the session record"
            if _SAFE_TITLE.match(ready.title):
                cmd = f"hermes -c \"{ready.title}\" -p {profile}"
        else:
            cmd, how = f"hermes --resume {shlex.quote(chat.session)} -p {profile}", "the session record"
        h.type_line(pane, cmd)
        self.say(profile, f"Typed {cmd} (from {how}).")
        # -- step 5
        start = h.clock()
        titled = bar = False
        new: Optional[Chat] = None
        state = ""
        while True:
            titled = titled_for(h.title(pane), profile)
            import panes
            state = panes.state_of(h.screen(pane))
            bar = state in VOICE_BAR
            fresh = [c for c in h.chats(profile) if c.pid != chat.pid]
            new = fresh[0] if len(fresh) == 1 else new
            if titled and bar and new is not None:
                break
            if h.clock() - start >= BACK_WAIT_SEC:
                missing = [w for w, ok in (("the title \"Hermes — " + profile + "\"", titled),
                                           ("the voice bar", bar), ("a new live Hermes chat", new is not None)) if not ok]
                self.say(profile, f"Not back after {BACK_WAIT_SEC} s: no " + ", no ".join(missing)
                         + f" (the window reads: {STATE_WORDS.get(state, state)}). Nothing more was typed.")
                return Outcome(False, f"{name}'s window did not come back in {BACK_WAIT_SEC} s (no "
                               + ", no ".join(missing) + "). Look at the window; nothing more was typed.",
                               list(self.steps), went=True)
            h.sleep(POLL_SEC)
        self.say(profile, f"Back after {h.clock() - start:.0f} s: titled \"Hermes — {profile}\", voice bar showing, "
                          f"Hermes program {new.pid}.")
        # -- the session
        if new.session != expect:
            self.say(profile, f"DIFFERENT session: the window reopened on {short(new.session)}, not "
                              f"{short(expect)}. Nothing was archived or changed.")
            return Outcome(False, f"{name}'s window is back, but on a different session ({short(new.session)}, not "
                                  f"{short(expect)}). Nothing was archived or changed.", list(self.steps), went=True)
        self.say(profile, f"Same session {short(new.session)}: the conversation is kept.")
        return Outcome(True, f"{name}'s window was restarted on the same session ({short(new.session)}"
                             + (f" \"{ready.title}\"" if ready.title else "") + "); its microphone starts fresh.",
                       list(self.steps), went=True)


# ---- the real hands -------------------------------------------------------------------------------------------------
def hermes_root() -> Path:
    return Path(os.environ.get("ACD_HERMES_HOME") or Path(os.environ.get(
        "HERMES_PROFILES_DIR", Path.home() / ".hermes/profiles")).parent)


def live_chats(root: Path, profile: str, procs: Optional[Callable[[list], dict]] = None) -> list:
    """[Chat] the profile's live terminal chats (acd_sessions.read_chats: Hermes' record checked against ps)."""
    import acd_sessions as HS
    procs = procs or HS.real_procs
    seen: dict = {}

    def remember(pids: list) -> dict:
        got = procs(pids)
        seen.update(got)
        return got
    chats = HS.read_chats(root / "profiles" / profile, remember)
    return [Chat(c.pid, c.session, float((seen.get(c.pid) or ("", 0.0))[1] or 0.0)) for c in chats]


def window_since(root: Path, profile: str, procs: Optional[Callable[[list], dict]] = None) -> float:
    """When the window's Hermes program started (0 = not known: no chat, or two)."""
    try:
        chats = live_chats(root, profile, procs)
    except Exception:                                # noqa: BLE001
        return 0.0
    return chats[0].began if len(chats) == 1 else 0.0


def hermes_log(root: Path, profile: str) -> str:
    """The end of the profile's own warnings log (Hermes writes "mic unavailable" there)."""
    import acd_voicewatch as VW
    return VW.tail_of(root / "profiles" / profile / "logs" / "errors.log", HERMES_LOG_BYTES)


def real_hands(root: Optional[Path] = None) -> Hands:
    import json
    import sqlite3

    import acd_sessions as HS
    import panes
    root = root or hermes_root()

    def title(pane: str) -> str:
        try:
            r = panes._herdr("pane", "list")
            for p in json.loads(r.stdout)["result"]["panes"]:
                if p.get("pane_id") == pane:
                    return str(p.get("terminal_title_stripped") or p.get("terminal_title") or "")
        except Exception:                            # noqa: BLE001
            pass
        return ""

    def session_title(profile: str, sid: str) -> Optional[str]:
        try:
            got = HS.read_sessions(root / "profiles" / profile / "state.db", (sid,)).get(sid)
        except (OSError, sqlite3.Error):
            return None
        return None if got is None else got.title

    return Hands(
        find_all=panes.find_all,
        screen=lambda pane: panes.screen_tail(pane, lines=40),
        screen_ansi=lambda pane: panes.screen_tail(pane, lines=panes.STATE_LINES, ansi=True),
        title=title,
        type_line=panes._type_line,
        chats=lambda profile: live_chats(root, profile),
        alive=lambda pid: bool(HS.real_procs([pid])),
        session_title=session_title,
        turning=lambda profile, sid: sid in HS.read_live_turns(root / "profiles" / profile / "state.db", time.time()))


def log_path() -> Path:
    import settings as S
    return S.STATE_DIR / LOG_NAME


def main(argv: list) -> int:
    """A dry run for one agent, from the command line: READ ONLY."""
    import settings as S
    if not argv:
        print(__doc__)
        return 2
    profile = argv[0]
    name = str(S.HERMES_DISPLAY_NAMES.get(profile) or profile)
    out = Repair(real_hands()).run(profile, name, dry=True)
    print("\n".join(out.steps))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
