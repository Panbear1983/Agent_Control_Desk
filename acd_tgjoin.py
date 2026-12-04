"""Telegram joins the window's session: the window switches to the Telegram private chat's conversation (card C,
stage 2; brief 2026-11-25 red boxes, Jarvis's decision 2026-12-04, option 1).

Why this way round (docs/telegram-joins-the-window-session.md): on the Hermes the agents' windows run, `/handoff
telegram` typed into a window is refused ("not available on the shared gateway yet"), and Telegram's own `/resume`
refuses a window's session unless an admin is named. What Hermes' code does allow: a window typing
`/resume <session>` switches IN PLACE (its program stays open) to that session, and a window may attach to a messaging
session. So the desk types `/resume <the Telegram private chat's session>` into the agent's window. No exit, no
Telegram message, and the desk can undo it itself by typing `/resume <the window's old session>`.

NOT PROVEN LIVE. The attach is read from Hermes' code only (gateway/session_controls.py `resume`,
hermes_cli/cli_commands_mixin.py `_handle_resume_command`). The first live try is Claude Code and Kylie on a named
test session, with Peter's OK at that moment.

Two halves, both through Hands (so the tests drive them with a fake window and a fake Hermes):
  Join.run(undo=False)   check: the picture (acd_sessions, read-only) says the window is on one session and the
                         Telegram private chat on another; exactly one window titled "Hermes — <profile>"; it is idle
                         (no turn in the window's session or the Telegram one, nothing typed and unsent). Keep a note
                         of the window's session now (~/.voice_desk/acd/tgjoin.json, the desk's own folder) for the
                         undo. Type
                         `/resume <Telegram's session>`. Read the picture again for up to JOIN_WAIT_SEC: ok (green)
                         ONLY when the window and the Telegram private chat are on ONE session. Hermes' refusal on the
                         window's screen stops it at once; a window that does not move is said; nothing more is typed.
  Join.run(undo=True)    the note says where the window was; the window must still be on the session the desk moved
                         it to. Type `/resume <old session>`; ok only when the picture shows it back there.
  dry=True               (an unarmed desk) only READS: the steps, and whether it would go ahead right now.

The ONE thing ever typed is that /resume line (panes._type_line: the text, then Enter). Never /handoff, never /quit,
never Ctrl+C, never a message to Telegram.

    .venv/bin/python acd_tgjoin.py <profile>      a dry run for one agent (read-only)
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

JOIN_WAIT_SEC = 30               # a /resume in a window is a database read and one attach: seconds, not minutes
POLL_SEC = 2.0
LOG_NAME = "tgjoin.log"
RECORD_NAME = "tgjoin.json"
# Hermes' own words in the window when /resume does not switch (locales/en.yaml: gateway.resume.switch_failed,
# cli.resume.not_found / already_on / kanban_owned, cli.shared.agent_busy)
REFUSED_WORDS = ("Failed to switch session", "Session not found", "Agent is busy", "Already on that session",
                 "Kanban worker transcript")
RESUMED_WORDS = ("Resumed session",)
_SID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,159}$")    # a session id that is safe to type as it is
_PROFILE = re.compile(r"^[\w-]+$")
NOT_PROVEN = ("Not proven live yet: Hermes' code says a window may join a Telegram chat's conversation, but nobody has "
              "seen it happen. The first live try is Claude Code and Kylie, on a named test session.")


def short(sid: str) -> str:
    return sid if len(sid) <= 16 else sid[:14] + "…"


def named(title: str, sid: str) -> str:
    return f"\"{title}\" ({short(sid)})" if title else short(sid)


# ---- the hands: every read and the one way to type ------------------------------------------------------------------
@dataclass
class Hands:
    find_all: Callable[[str], list]                  # profile -> [(pane, how)] best first (panes.find_all)
    screen: Callable[[str], Optional[str]]           # pane -> the bottom rows, plain (None = cannot be read)
    screen_ansi: Callable[[str], Optional[str]]      # pane -> the same with colours (the hint is grey italics)
    title: Callable[[str], str]                      # pane -> its title now
    type_line: Callable[[str, str], None]            # pane, text -> typed, then Enter. The ONLY thing sent.
    picture: Callable[[str, str], Any]               # profile, name -> acd_sessions.HomeView, read fresh (read-only)
    turning: Callable[[str, str], bool]              # profile, session id -> a reply runs in it (Hermes' turn lease)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


@dataclass
class Outcome:
    ok: bool                         # join: window and Telegram on ONE session (green); undo: window back where it was
    said: str                        # one plain sentence: what happened
    steps: list = field(default_factory=list)
    dry: bool = False
    went: bool = False               # True once the /resume line was typed
    kind: str = ""                   # attached / back / refused / not moved / elsewhere / not started / dry


@dataclass(frozen=True)
class Plan:
    """What the checks before typing found."""
    pane: str
    window_id: str                   # the window's session now
    window_title: str
    target_id: str                   # the session the window is to go to
    target_title: str


# ---- the undo note: where the window was before the desk moved it ---------------------------------------------------
def read_record(path: Optional[Path]) -> dict:
    """profile -> {"old", "old_title", "joined", "joined_title", "at"}; {} when there is none or it cannot be read."""
    if path is None:
        return {}
    try:
        got = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in got.items() if isinstance(v, dict) and v.get("old") and v.get("joined")} \
        if isinstance(got, dict) else {}


def _write_record(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    if read_record(path) != {k: v for k, v in data.items()}:          # read back
        raise OSError("the note did not read back as written")


def undo_for(view: Any, record: dict) -> Optional[dict]:
    """The note to undo with, when the window is still on the session the desk moved it to; else None."""
    rec = record.get(getattr(view, "profile", ""))
    win = getattr(view, "window_session", None)
    if rec and win is not None and win.id == rec.get("joined"):
        return rec
    return None


# ---- what the window and the picture say ---------------------------------------------------------------------------
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def lines_with(text: Optional[str], words: tuple) -> list:
    return [r.strip() for r in _ANSI.sub("", text or "").splitlines() if any(w in r for w in words)]


def one_session(view: Any) -> bool:
    """Green: the window and EVERY Telegram private chat are on ONE session (the picture's own words)."""
    import acd_sessions as HS
    win = getattr(view, "window_session", None)
    return (view is not None and not getattr(view, "error", "") and view.window == HS.ATTACHED and win is not None
            and view.telegram == HS.ATTACHED and bool(view.telegram_sessions)
            and all(s.id == win.id for s in view.telegram_sessions))


def window_on(view: Any) -> str:
    """The session the window is on in this picture ("" = not known)."""
    import acd_sessions as HS
    win = getattr(view, "window_session", None)
    return win.id if view is not None and view.window == HS.ATTACHED and win is not None else ""


def steps_words(name: str, profile: str, undo: bool = False) -> list:
    """The join (or its undo), step by step, as the dry run and the confirm box say it."""
    if undo:
        return [
            f"1. Check that {name}'s window (title \"Hermes — {profile}\") is still on the Telegram chat's conversation "
            "the desk moved it to, that no turn is running and that nothing is typed and unsent in it. If any of that "
            "fails, stop: nothing is typed.",
            f"2. Type /resume <the window's old session> and Enter into {name}'s window. The window stays open; "
            "Telegram is not touched.",
            f"3. Read the picture again for up to {JOIN_WAIT_SEC} s: done only if the window is back on its old "
            "conversation. If Hermes refuses, or the window does not move, say so: nothing more is typed.",
        ]
    return [
        f"1. Check that {name}'s window (title \"Hermes — {profile}\") is on one conversation and {name}'s Telegram "
        "private chat on another, that no turn is running in either and that nothing is typed and unsent in the "
        "window. If any of that fails, stop: nothing is typed.",
        f"2. Keep a note of the window's conversation now ({RECORD_NAME} in the desk's folder), so the undo knows "
        "where to go back to.",
        f"3. Type /resume <the Telegram chat's session> and Enter into {name}'s window. The window stays open (no "
        "/quit, no /handoff) and no message is sent to Telegram.",
        f"4. Read the picture again for up to {JOIN_WAIT_SEC} s: green only if the window and the Telegram private "
        "chat are on ONE session. If Hermes refuses, or the window does not move, say so: nothing more is typed.",
    ]


# ---- the join and its undo -----------------------------------------------------------------------------------------
class Join:
    def __init__(self, hands: Hands, log_path: Optional[Path] = None, record_path: Optional[Path] = None,
                 on_step: Optional[Callable[[str], None]] = None) -> None:
        self.hands, self.log_path, self.record_path, self.on_step = hands, log_path, record_path, on_step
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
            except Exception:                        # noqa: BLE001  the screen never stops the work
                pass

    # -- step 1: may it go ahead? (READ ONLY)
    def check(self, profile: str, name: str, undo: bool = False) -> tuple[Optional[Plan], str]:
        import acd_micfix as MF
        import acd_sessions as HS
        import panes
        h = self.hands
        if not _PROFILE.match(profile or ""):
            return None, f"\"{profile}\" is not a profile name the desk can type safely"
        try:
            v = h.picture(profile, name)
        except Exception as e:                       # noqa: BLE001
            return None, f"the desk could not read {name}'s sessions ({type(e).__name__})"
        if v is None or v.error:
            return None, (v.error if v is not None else f"the desk could not read {name}'s sessions")
        if v.window == HS.NOT_OPEN:
            return None, f"{name} has no terminal window open"
        if v.window != HS.ATTACHED or v.window_session is None:
            return None, f"the desk does not know which session {name}'s window is on ({v.window_why})"
        win = v.window_session
        if undo:
            rec = undo_for(v, read_record(self.record_path))
            if rec is None:
                had = read_record(self.record_path).get(profile)
                if had:
                    return None, (f"{name}'s window is no longer on the conversation the desk moved it to "
                                  f"({named(had.get('joined_title', ''), had['joined'])}); it is on "
                                  f"{named(win.title, win.id)}, so there is nothing for the desk to undo")
                return None, f"the desk has no note of moving {name}'s window, so there is nothing to undo"
            target_id, target_title = str(rec["old"]), str(rec.get("old_title") or "")
        else:
            if v.telegram == HS.NO_DM:
                return None, f"{name} has no Telegram private chat on the gateway"
            if v.telegram == HS.ATTACHED:
                return None, f"{name}'s window and Telegram private chat are already on ONE session: nothing to do"
            if v.telegram != HS.SEPARATE:
                return None, f"the desk cannot compare {name}'s Telegram private chat with the window ({v.telegram_why})"
            ids = list(dict.fromkeys(s.id for s in v.telegram_sessions))
            if len(ids) != 1:
                return None, (f"{name} has {len(ids)} Telegram private chats on different sessions; the desk does not "
                              "guess which one the window should join")
            tg = v.telegram_sessions[0]
            target_id, target_title = tg.id, tg.title
        if not _SID.match(target_id):
            return None, f"the session id {short(target_id)} is not one the desk can type safely"
        hits = [(str(p), str(how)) for p, how in (h.find_all(profile) or [])]
        titled = [p for p, how in hits if how in ("title", "title+")]
        if not titled:
            return None, f"no window titled \"Hermes — {profile}\" is open"
        if len(titled) > 1:
            return None, (f"{len(titled)} windows are titled for {name} (" + ", ".join(titled)
                          + "); the desk does not guess which one to type into")
        pane = titled[0]
        if v.window_panes and pane not in v.window_panes:
            return None, (f"the window titled for {name} ({pane}) is not the one the session picture names "
                          f"({', '.join(v.window_panes)})")
        if not MF.titled_for(h.title(pane), profile):
            return None, f"the window {pane} is no longer titled \"Hermes — {profile}\""
        state = panes.state_of(h.screen(pane))
        if state not in MF.OK_STATES:
            return None, f"{name}'s window is not idle: {MF.STATE_WORDS.get(state, state)}"
        if h.turning(profile, win.id):
            return None, f"a turn is running in {name}'s window's session right now"
        if h.turning(profile, target_id):
            where = "the Telegram chat's" if not undo else "the"
            return None, f"a turn is running in {where} session {short(target_id)} right now"
        typed = MF.unsent(h.screen_ansi(pane))
        if typed is None:
            return None, f"the desk could not see {name}'s input line, so it cannot tell whether something is typed"
        if typed:
            return None, (f"something is typed in {name}'s window and not sent (\"{typed[:40]}\"); the desk would type "
                          "on top of it")
        return Plan(pane, win.id, win.title, target_id, target_title), ""

    def run(self, profile: str, name: str, dry: bool = False, undo: bool = False) -> Outcome:
        h = self.hands
        self.steps = []
        plan, why = self.check(profile, name, undo=undo)
        what = "the undo" if undo else "the join"
        if dry:
            self.steps += steps_words(name, profile, undo)
            if plan is not None:
                now = (f"Right now it would go ahead: window {plan.pane} is on {named(plan.window_title, plan.window_id)}"
                       f"; it would type /resume {plan.target_id} (" +
                       ("back to its old conversation" if undo else "the Telegram private chat's conversation, "
                        + named(plan.target_title, plan.target_id)) + ").")
            else:
                now = f"Right now it would stop at step 1: {why}."
            self.steps.append(now)
            return Outcome(False, "Dry run: nothing was typed or written. " + now, list(self.steps), dry=True,
                           kind="dry")
        if plan is None:
            self.say(profile, f"Not started ({what}): {why}. Nothing was typed.")
            return Outcome(False, f"Not started: {why}.", list(self.steps), kind="not started")
        self.say(profile, f"Checked: window {plan.pane} is idle, nothing typed; it is on "
                          f"{named(plan.window_title, plan.window_id)}; going to {named(plan.target_title, plan.target_id)}.")
        record = read_record(self.record_path)
        if not undo:
            if self.record_path is None:
                self.say(profile, "Stopped: the desk has nowhere to keep the undo note. Nothing was typed.")
                return Outcome(False, "Not started: the desk has nowhere to keep the undo note.", list(self.steps),
                               kind="not started")
            record[profile] = {"old": plan.window_id, "old_title": plan.window_title, "joined": plan.target_id,
                               "joined_title": plan.target_title, "at": time.time()}
            try:
                _write_record(self.record_path, record)
            except OSError as e:
                self.say(profile, f"Stopped: the undo note could not be kept ({e}). Nothing was typed.")
                return Outcome(False, "Not started: the undo note could not be kept, so nothing was typed.",
                               list(self.steps), kind="not started")
            self.say(profile, f"Kept the undo note: the window was on {named(plan.window_title, plan.window_id)}.")
        before = len(lines_with(h.screen(plan.pane), REFUSED_WORDS))
        line = f"/resume {plan.target_id}"
        h.type_line(plan.pane, line)
        self.say(profile, f"Typed {line} and Enter.")
        start = h.clock()
        view, refused, resumed = None, "", False
        while True:
            h.sleep(POLL_SEC)
            tail = h.screen(plan.pane)
            seen = lines_with(tail, REFUSED_WORDS)
            if len(seen) > before:
                refused = seen[-1]
            resumed = resumed or bool(lines_with(tail, RESUMED_WORDS))
            try:
                view = h.picture(profile, name)
            except Exception:                        # noqa: BLE001  one bad read: try again on the next look
                view = None
            on = window_on(view)
            if refused:
                break
            if undo and on == plan.target_id:
                break
            if not undo and one_session(view):
                break
            if h.clock() - start >= JOIN_WAIT_SEC:
                break
        took = h.clock() - start
        on = window_on(view)
        if refused:
            stayed = on == plan.window_id
            self.say(profile, f"Hermes refused in the window: \"{refused[:160]}\". " +
                     ("The window is still on its own conversation." if stayed else
                      f"The picture now shows the window on {short(on) if on else 'an unknown session'}.")
                     + " Nothing more was typed.")
            if not undo and stayed and self.record_path is not None:
                record.pop(profile, None)
                try:
                    _write_record(self.record_path, record)
                except OSError:
                    pass
            return Outcome(False, f"Hermes refused: \"{refused[:120]}\". {name}'s window "
                           + ("stayed on its own conversation" if stayed else "may have moved: look at it")
                           + "; nothing more was typed.", list(self.steps), went=True, kind="refused")
        if undo:
            if on == plan.target_id:
                record.pop(profile, None)
                if self.record_path is not None:
                    try:
                        _write_record(self.record_path, record)
                    except OSError:
                        pass
                self.say(profile, f"Back after {took:.0f} s: the window is on {named(plan.target_title, plan.target_id)}"
                                  " again. The Telegram private chat stays on its own conversation.")
                return Outcome(True, f"{name}'s window is back on its old conversation "
                               f"{named(plan.target_title, plan.target_id)}; Telegram stays on its own.",
                               list(self.steps), went=True, kind="back")
            if on == plan.window_id:
                self.say(profile, f"Not moved after {took:.0f} s: the window is still on the Telegram chat's "
                                  "conversation. Nothing more was typed.")
                return Outcome(False, f"{name}'s window did not move back within {JOIN_WAIT_SEC} s; nothing more was "
                               "typed. Look at the window.", list(self.steps), went=True, kind="not moved")
            self.say(profile, f"The window is now on {short(on) if on else 'a session the desk cannot tell'}, not its "
                              "old conversation. Nothing more was typed.")
            return Outcome(False, f"{name}'s window is on {short(on) if on else 'an unknown session'}, not its old "
                           "conversation; nothing more was typed.", list(self.steps), went=True, kind="elsewhere")
        if one_session(view):
            self.say(profile, f"One session after {took:.0f} s: the window and the Telegram private chat are both on "
                              f"{named(plan.target_title, plan.target_id)}.")
            return Outcome(True, f"{name}'s window and Telegram private chat are on ONE session now, "
                           f"{named(plan.target_title, plan.target_id)}. j on {name}'s column puts the window back on "
                           f"{named(plan.window_title, plan.window_id)}.", list(self.steps), went=True,
                           kind="attached")
        if on == plan.window_id or not on:
            more = " Hermes printed that it resumed, but the picture does not show it." if resumed else ""
            self.say(profile, f"Not attached after {took:.0f} s: the picture still shows the window on "
                              f"{short(on) if on else 'a session it cannot tell'}.{more} Nothing more was typed.")
            return Outcome(False, f"{name}'s window did not join the Telegram chat's conversation within "
                           f"{JOIN_WAIT_SEC} s (the picture still shows it on its own); nothing more was typed. "
                           "Not green.", list(self.steps), went=True, kind="not moved")
        if self.record_path is not None and profile in record:          # the undo goes back from where it really is
            record[profile] = dict(record[profile], joined=on, joined_title="")
            try:
                _write_record(self.record_path, record)
            except OSError:
                pass
        self.say(profile, f"The window moved to {short(on)}, but the picture does not show it on ONE session with the "
                          "Telegram private chat. Not green. Nothing more was typed; j on the column offers the undo.")
        return Outcome(False, f"{name}'s window moved to {short(on)}, but it and the Telegram private chat are not on "
                       "ONE session. Not green; j on the column puts the window back.", list(self.steps), went=True,
                       kind="elsewhere")


# ---- the real hands -------------------------------------------------------------------------------------------------
def real_hands(root: Optional[Path] = None) -> Hands:
    import acd_micfix as MF
    import acd_sessions as HS
    import settings as S
    root = root or MF.hermes_root()
    m = MF.real_hands(root)

    def picture(profile: str, name: str) -> Any:
        return HS.views(root, [profile], {profile: name}, panes=HS.herdr_reader(S.HERDR_BIN),
                        pane_procs=HS.herdr_proc_reader(S.HERDR_BIN))[profile]

    return Hands(find_all=m.find_all, screen=m.screen, screen_ansi=m.screen_ansi, title=m.title,
                 type_line=m.type_line, picture=picture, turning=m.turning)


def desk_folder() -> Path:
    """The desk's own folder (acd_edit.EditPaths.state): where the undo note and the log are kept."""
    import settings as S
    return Path(os.environ.get("ACD_STATE") or S.STATE_DIR / "acd")


def log_path(folder: Optional[Path] = None) -> Path:
    return (folder or desk_folder()) / LOG_NAME


def record_path(folder: Optional[Path] = None) -> Path:
    return (folder or desk_folder()) / RECORD_NAME


def main(argv: list) -> int:
    """A dry run for one agent, from the command line: READ ONLY."""
    import settings as S
    if not argv:
        print(__doc__)
        return 2
    profile = argv[0]
    name = str(S.HERMES_DISPLAY_NAMES.get(profile) or profile)
    hands = real_hands()
    undo = undo_for(hands.picture(profile, name), read_record(record_path())) is not None
    out = Join(hands, record_path=record_path()).run(profile, name, dry=True, undo=undo)
    print("\n".join(out.steps))
    print(NOT_PROVEN)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
