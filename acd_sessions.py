"""One home session per agent: a READ-ONLY picture for the desk (brief 2026-11-25, card 2).

Peter wants ONE conversation per agent, shared by its terminal window, voice and its Telegram private chat. Today
each window is its own fresh session and Telegram is separate. This module only LOOKS: for every Hermes agent it
reads which session its open window is in, which session each Telegram private chat uses, and how many other
saved sessions exist (and which of those look finished). Nothing here archives, deletes, pins, hands off or sends
anything: every database is opened read-only, and the only commands run are `herdr pane list`, `herdr pane
process-info` (which program runs in a window pane) and `ps`.

Where each fact comes from (checked live 2026-11-25, Hermes v0.23):
  the window's session   Hermes' own record of its live terminal chats, <profile>/runtime/active_sessions.json
                         (pid, start time, session), then the terminal's own note of the session it is on now,
                         <profile>/terminal-sessions/tty-dev-<tty> (Hermes rewrites it on /new, /resume and
                         compression). herdr's per-pane session report is NOT used: it named a session that does
                         not exist for Kylie's window and Kylie's session for Wanna Buffet's window (the herdr plugin
                         reports from whatever process runs its hook, so a run started from inside a window can
                         report its own session for that window's pane).
  which chat is the window  (brief 2026-11-25 red boxes, card A) a profile can have more than one live terminal chat:
                         the window, plus a one-shot run of the same profile (Kylie's own test run) or a headless one.
                         herdr's `pane process-info` names the program running in each window pane (its process
                         group and its pids, and the shell whose tty is the pane's); the chat whose pid is that
                         program, or whose tty is the pane's, IS the window. Every other live chat is "another
                         terminal chat is open on it" and never makes the window unknown. A chat with no terminal
                         at all (tty "??") is never the window. With herdr readable and no window pane for the
                         profile, no chat is taken for the window (a one-shot run is not a window). Only two real
                         windows (two panes, each running its own chat) leave it unknown, and the desk says so.
  voice                  types into that same window (live_session.HermesLiveBrain), so it is on the window's session.
  Telegram               the gateway's routing table, gateway_routing in ~/.hermes/state.db (the default store; rows
                         under another, older scope are leftovers and are not read), keys
                         "agent:<profile>:telegram:dm:<chat>" (private) and ":group:" (groups).
  saved sessions         <profile>/state.db, table sessions: the kinds a person picks (terminal chats and Telegram),
                         never archived or hidden ones. Job cards, scheduled jobs, one-shot runs and helpers are
                         automation and are left out.
  board tasks            ~/.hermes/kanban.db: the titles of the cards, and the sessions a RUNNING card holds.

Home, for now: the session the open window is in (voice goes there too); with no window, the Telegram private
chat's. Nothing chooses a home on purpose yet: that, and archiving strays, are a later card (Peter approves).

    .venv/bin/python acd_sessions.py            the picture for every agent, and the strays the desk would archive
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

GREEN, YELLOW, RED, GREY = "green", "yellow", "red", "grey"        # the same words as acd_data's lights
HUMAN_SOURCES = ("cli", "local", "tui", "desktop", "telegram")       # sessions a person opens and picks
TERMINAL_SURFACES = ("cli", "tui")                                   # a live lease from a terminal chat
OLD_SEC = 7 * 24 * 3600          # a saved session untouched this long looks finished
CRUMB_SLACK = 60                 # a terminal note written this long before its chat started is an older chat's
PS_TIMEOUT = 5

ATTACHED, SEPARATE, NOT_OPEN, UNKNOWN, NO_DM = "attached", "separate", "not open", "unknown", "no private chat"
NOT_COMPARED = "not compared"    # Telegram: a private chat exists, but with no home known it is not compared with one
NO_TTY = ("", "??")              # ps's word for a program with no terminal: a headless run, never a window

END_WORDS = {
    "cli_close": "its window was closed",
    "agent_close": "its run finished",
    "new_session": "/new started a fresh one after it",
    "session_reset": "it was reset (/new) and a fresh one took over",
    "startup_orphan_reap": "Hermes closed it after its window went away",
    "ws_orphan_reap": "Hermes closed it after its window went away",
    "cron_complete": "its scheduled job finished",
}


# ---- what the picture holds ---------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Saved:
    """One saved session, as Hermes' own table has it."""
    id: str
    source: str
    title: str = ""
    chat_type: str = ""
    started: float = 0.0
    last: float = 0.0                # last activity (else the start)
    ended: bool = False
    end_reason: str = ""
    messages: int = 0
    parent: str = ""
    pinned: bool = False

    def name(self) -> str:
        """The session as a person would know it: its title, else when it started."""
        if self.title:
            return self.title
        return "untitled, started " + (day(self.started) if self.started else "at an unknown time")


@dataclass(frozen=True)
class Stray:
    session: Saved
    finished: bool                   # looks finished (would be archived by the later card), else still live
    why: str                         # in plain words


@dataclass(frozen=True)
class Held:
    """A saved session that is in use elsewhere: never a stray, never archived."""
    session: Saved
    why: str


@dataclass(frozen=True)
class HomeView:
    profile: str
    name: str
    home: Optional[Saved] = None
    home_why: str = ""
    window: str = UNKNOWN            # attached / separate / not open / unknown
    window_session: Optional[Saved] = None
    window_why: str = ""
    telegram: str = NO_DM            # attached / separate / no private chat / unknown
    telegram_sessions: tuple = ()    # the sessions the private chats use (Saved), one per chat
    telegram_why: str = ""
    groups: tuple = ()               # the sessions the Telegram groups use (Saved)
    strays: tuple = ()               # Stray
    held: tuple = ()                 # Held: in use elsewhere
    error: str = ""                  # the agent's own session table could not be read
    window_panes: tuple = ()         # the herdr panes that look like its window (voice presses Ctrl+B in the first)

    @property
    def finished(self) -> tuple:
        return tuple(s for s in self.strays if s.finished)

    @property
    def live(self) -> tuple:
        return tuple(s for s in self.strays if not s.finished)

    @property
    def status(self) -> str:
        if self.error:
            return GREY
        if SEPARATE in (self.window, self.telegram):
            return RED
        if self.window == UNKNOWN:
            return YELLOW
        if self.home is None:
            return GREY
        if self.window == ATTACHED and self.telegram in (ATTACHED, NO_DM):
            return GREEN
        return YELLOW

    def line(self) -> str:
        """The desk's line: "home session: <title> | window: attached | Telegram: separate | strays: 4"."""
        home = f'"{self.home.name()}"' if self.home else "none yet"
        return (f"home session: {home} | window: {self.window} | Telegram: {self.telegram} | "
                f"strays: {len(self.strays)}")


# ---- small words --------------------------------------------------------------------------------------------------
def day(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%-d %b")


def ago(ts: float, now: float) -> str:
    s = max(0.0, now - ts)
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 2 * 86400:
        return f"{int(s // 3600)} h ago"
    return f"{int(s // 86400)} days ago"


def end_words(reason: str) -> str:
    return END_WORDS.get(reason, f"Hermes marked it ended ({reason})" if reason else "Hermes marked it ended")


def _norm_title(title: str) -> str:
    """"Fix the X #2" -> "fix the x": Hermes numbers a repeated title; a card's title has no number."""
    return re.sub(r"\s+#\d+$", "", (title or "").strip()).strip().lower()


# ---- read-only readers (each one injectable, so the tests use fakes) -----------------------------------------------
def _ro(path: Path) -> sqlite3.Connection:
    """A read-only connection: SQLite itself refuses any write through it."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    return con


def _columns(con: sqlite3.Connection, table: str) -> set:
    return {r[1] for r in con.execute(f"PRAGMA table_info({table})")}


def read_sessions(db: Path, extra_ids: tuple = ()) -> dict:
    """id -> Saved: the person-picked kinds that are not archived or hidden, plus any session named in extra_ids
    (the window's or a chat's, whatever its kind). Raises OSError / sqlite3.Error when the file cannot be read."""
    if not db.exists():
        raise FileNotFoundError(f"{db.name} is not there")
    con = _ro(db)
    try:
        have = _columns(con, "sessions")

        def col(name: str, default: str) -> str:
            return name if name in have else f"{default} AS {name}"
        sel = ", ".join([
            "id", "source", col("title", "NULL"), col("chat_type", "NULL"), "started_at", col("ended_at", "NULL"),
            col("end_reason", "NULL"), col("message_count", "0"), col("parent_session_id", "NULL"),
            col("last_activity_at", "NULL"), col("archived", "0"), col("hidden", "0"), col("pinned", "0")])
        marks = ",".join("?" for _ in HUMAN_SOURCES)
        ids = tuple(i for i in extra_ids if i)
        where = f"(source IN ({marks}) AND archived = 0 AND hidden = 0)"
        if "archived" not in have or "hidden" not in have:
            where = f"(source IN ({marks}))"
        if ids:
            where += f" OR id IN ({','.join('?' for _ in ids)})"
        rows = con.execute(f"SELECT {sel} FROM sessions WHERE {where}", (*HUMAN_SOURCES, *ids)).fetchall()
    finally:
        con.close()
    out = {}
    for r in rows:
        if r["source"] not in HUMAN_SOURCES and r["id"] not in ids:
            continue
        if r["id"] not in ids and (int(r["archived"] or 0) or int(r["hidden"] or 0)):
            continue
        started = float(r["started_at"] or 0)
        out[r["id"]] = Saved(id=r["id"], source=str(r["source"] or ""), title=str(r["title"] or ""),
                             chat_type=str(r["chat_type"] or ""), started=started,
                             last=float(r["last_activity_at"] or started), ended=r["ended_at"] is not None,
                             end_reason=str(r["end_reason"] or ""), messages=int(r["message_count"] or 0),
                             parent=str(r["parent_session_id"] or ""), pinned=bool(int(r["pinned"] or 0)))
    return out


def read_routes(root: Path) -> list:
    """The gateway's live Telegram routes: [(profile, "dm"/"group", session id, updated)], from the default store
    (~/.hermes/state.db) under the live scope (~/.hermes/sessions) only. Read-only."""
    db = root / "state.db"
    if not db.exists():
        raise FileNotFoundError("the gateway's state.db is not there")
    con = _ro(db)
    try:
        rows = con.execute("SELECT session_key, entry_json, updated_at FROM gateway_routing WHERE scope = ? "
                           "AND session_key LIKE 'agent:%:telegram:%'", (str(root / "sessions"),)).fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        parts = str(r["session_key"]).split(":")
        if len(parts) < 5:
            continue
        try:
            entry = json.loads(r["entry_json"])
        except (TypeError, ValueError):
            continue
        sid = str(entry.get("session_id") or "")
        kind = parts[3] if parts[3] in ("dm", "group") else str(entry.get("chat_type") or "")
        if sid and kind in ("dm", "group"):
            out.append((parts[1], kind, sid, float(r["updated_at"] or 0)))
    return out


def read_board(root: Path) -> tuple[set, set]:
    """(normalised titles of every board card, sessions a RUNNING card holds), from ~/.hermes/kanban.db, read-only.
    A board that cannot be read gives two empty sets (nothing is then counted as board work)."""
    db = root / "kanban.db"
    titles, held = set(), set()
    if not db.exists():
        return titles, held
    try:
        con = _ro(db)
        try:
            titles = {_norm_title(t) for (t,) in con.execute("SELECT title FROM tasks") if t}
            running = {r for (r,) in con.execute("SELECT id FROM task_runs WHERE status = 'running'")}
            for run_id, payload in con.execute("SELECT run_id, payload FROM task_events WHERE kind = 'owner_admitted'"):
                if run_id in running:
                    try:
                        sid = (json.loads(payload) or {}).get("session_id")
                    except (TypeError, ValueError):
                        sid = None
                    if sid:
                        held.add(str(sid))
        finally:
            con.close()
    except sqlite3.Error:
        return set(), set()
    return titles, held


def read_live_turns(db: Path, now: float) -> set:
    """Sessions with a reply running right now (Hermes' own turn leases), read-only; empty when not readable."""
    try:
        con = _ro(db)
        try:
            if "session_turn_leases" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master")}:
                return set()
            return {c for (c,) in con.execute("SELECT conversation_id FROM session_turn_leases WHERE expires_at > ?",
                                              (now,))}
        finally:
            con.close()
    except (OSError, sqlite3.Error):
        return set()


@dataclass(frozen=True)
class Chat:
    """One live terminal chat of a profile, from Hermes' own record."""
    pid: int
    session: str                     # the session it is on now (the terminal's note, else the record)
    tty: str = ""
    how: str = ""                    # which of the two said it, in plain words


def read_chats(home: Path, procs: Callable[[list], dict]) -> list:
    """The profile's live terminal chats: entries of runtime/active_sessions.json from a terminal (cli / tui) whose
    process is alive and started when the entry says (a reused pid is not that chat)."""
    try:
        entries = json.loads((home / "runtime" / "active_sessions.json").read_text(encoding="utf-8")).get("entries")
    except (OSError, ValueError, AttributeError):
        return []
    entries = [e for e in (entries or []) if isinstance(e, dict) and str(e.get("surface") or "") in TERMINAL_SURFACES]
    alive = procs([int(e["pid"]) for e in entries if str(e.get("pid", "")).isdigit()]) if entries else {}
    # the terminal's note is kept per terminal: when two live chats share one (a one-shot run started inside the
    # window), the note may be either one's, so neither takes it (card A, 2026-11-25)
    shared = [t for t, _ in alive.values() if t and t != "??"]
    shared = {t for t in shared if shared.count(t) > 1}
    out = []
    for e in entries:
        try:
            pid = int(e.get("pid"))
        except (TypeError, ValueError):
            continue
        got = alive.get(pid)
        if got is None:
            continue
        tty, began = got
        want = e.get("process_start_time")
        if began and isinstance(want, (int, float)) and abs(began - float(want)) > 2:
            continue                                 # the pid was reused by another program
        sid = str((e.get("metadata") or {}).get("live_session_id") or e.get("session_id") or "")
        how = "Hermes' own record of its open terminal chat"
        if tty and tty != "??" and tty not in shared:
            crumb = home / "terminal-sessions" / ("tty-" + re.sub(r"[^A-Za-z0-9._-]", "-", f"dev/{tty}"))
            try:
                note = json.loads(crumb.read_text(encoding="utf-8"))
                if note.get("session_id") and float(note.get("ts") or 0) >= float(e.get("started_at") or 0) - CRUMB_SLACK:
                    if note["session_id"] != sid:
                        how = "the terminal's own note of the session it is on now (it moved since the chat started)"
                    else:
                        how = "Hermes' own record of its open terminal chat and the terminal's own note agree"
                    sid = str(note["session_id"])
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        if sid:
            out.append(Chat(pid, sid, tty, how))
    return out


def real_procs(pids: list) -> dict:
    """pid -> (tty, start time) for the pids that are alive: ONE read-only `ps`."""
    if not pids:
        return {}
    try:
        p = subprocess.run(["ps", "-o", "pid=,tty=,lstart=", "-p", ",".join(str(x) for x in pids)],
                           capture_output=True, text=True, timeout=PS_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    out = {}
    for ln in p.stdout.splitlines():
        bits = ln.split(None, 2)
        if len(bits) < 3 or not bits[0].isdigit():
            continue
        try:
            began = time.mktime(time.strptime(" ".join(bits[2].split()), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            began = 0.0
        out[int(bits[0])] = (bits[1], began)
    return out


def herdr_reader(herdr: Optional[str]) -> Callable[[], list]:
    def read() -> list:
        if not herdr:
            raise RuntimeError("herdr is not known to the desk")
        import acd_mount
        return acd_mount.herdr_panes(herdr)
    return read


@dataclass(frozen=True)
class PaneProc:
    """Which program runs in one herdr pane: its foreground process group, the pids in it, and the pane's tty."""
    pane: str
    group: int = 0                   # the foreground process group (the program the pane is running)
    pids: frozenset = frozenset()    # every pid in that group
    tty: str = ""                    # the pane's terminal, from its shell (empty = not known)


def herdr_proc_reader(herdr: Optional[str]) -> Callable[[str], dict]:
    """pane id -> herdr's own `pane process-info` answer (read-only). Raises RuntimeError in plain words."""
    def read(pane: str) -> dict:
        if not herdr:
            raise RuntimeError("herdr is not known to the desk")
        import acd_mount
        try:
            p = subprocess.run([str(herdr), "pane", "process-info", "--pane", pane], capture_output=True, text=True,
                               timeout=acd_mount.HERDR_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"herdr could not be asked ({type(exc).__name__})") from exc
        if p.returncode:
            raise RuntimeError("herdr could not say what runs in " + pane)
        try:
            return dict(json.loads(p.stdout)["result"]["process_info"])
        except (ValueError, KeyError, TypeError) as exc:
            raise RuntimeError("herdr's answer could not be read") from exc
    return read


def pane_proc(pane: str, info: dict, procs: Callable[[list], dict]) -> PaneProc:
    """herdr's process-info answer as a PaneProc; the pane's tty comes from its shell, through the same `ps`."""
    def num(x: Any) -> int:
        try:
            return int(x)
        except (TypeError, ValueError):
            return 0
    group = num(info.get("foreground_process_group_id"))
    pids = {num(x.get("pid")) for x in (info.get("foreground_processes") or []) if isinstance(x, dict)}
    pids = frozenset(p for p in pids | {group} if p)
    shell, tty = num(info.get("shell_pid")), ""
    if shell:
        got = procs([shell]).get(shell)
        if got and got[0] not in NO_TTY:
            tty = got[0]
    return PaneProc(pane, group, pids, tty)


def the_window(chats: list, proc: PaneProc) -> tuple[Optional["Chat"], str]:
    """(the live chat that IS this pane's program, how it is known), or (None, why not). The program the pane runs
    (its process group) first, then any pid in that group, then the pane's tty; a chat with no terminal never."""
    termed = [c for c in chats if c.tty not in NO_TTY]
    for pick, how in (([c for c in termed if proc.group and c.pid == proc.group], "it is the program the pane runs"),
                      ([c for c in termed if c.pid in proc.pids], "it runs in the pane"),
                      ([c for c in termed if proc.tty and c.tty == proc.tty], "it is on the pane's terminal")):
        if len(pick) == 1:
            return pick[0], how
        if len(pick) > 1:
            return None, f"{len(pick)} terminal chats run in it"
    return None, "none of the live terminal chats runs in it"


def window_panes(panes: list, profile: str) -> list:
    """The herdr panes that look like this profile's Hermes window: the rule voice uses (panes.find_all: "Hermes —
    <profile>" with or without a status mark, else the pane's own label), except that a pane herdr says runs another
    agent (Claude, Codex ...) is never taken for it unless its title is exactly "Hermes — <profile>"."""
    import panes as PN
    want, exact, out = profile.lower(), f"hermes — {profile}".lower(), []
    for p in panes:
        if not isinstance(p, dict) or not p.get("pane_id"):
            continue
        titled = PN._titled(p)
        title = str(p.get("terminal_title_stripped") or p.get("terminal_title") or "").strip().lower()
        other = PN._other_agent(p)
        if title == exact or (want in titled and not other) or (not titled and not other and PN._labelled(p, profile)):
            out.append(str(p["pane_id"]))
    return out


# ---- the picture --------------------------------------------------------------------------------------------------
def view(profile: str, name: str, home_dir: Path, routes: list, board: tuple, chats: list, panes: Any,
         now: float, pane_procs: Optional[Callable[[str], PaneProc]] = None) -> HomeView:
    """One agent's picture. panes: the herdr pane list, or a sentence why herdr could not be asked. pane_procs: pane
    id -> PaneProc (which program runs in it; raises when herdr cannot say), or None when not asked."""
    dm = sorted((r for r in routes if r[0] == profile and r[1] == "dm"), key=lambda r: -r[3])
    groups = [r for r in routes if r[0] == profile and r[1] == "group"]
    ids = tuple({c.session for c in chats} | {r[2] for r in dm} | {r[2] for r in groups})
    try:
        saved = read_sessions(home_dir / "state.db", ids)
    except (OSError, sqlite3.Error) as e:
        return HomeView(profile, name, error=f"{name}'s session list could not be read ({type(e).__name__})")
    titles, board_held = board
    turning = read_live_turns(home_dir / "state.db", now)

    def row(sid: str) -> Saved:
        return saved.get(sid) or Saved(sid, "", title=f"a session Hermes has no row for yet ({sid[:12]}…)")

    # -- the window: the live terminal chat that IS the program in the agent's herdr window
    seen = window_panes(panes, profile) if isinstance(panes, list) else None
    where = (f"herdr window {', '.join(seen)}" if seen else "") if seen is not None else ""
    termed = [c for c in chats if c.tty not in NO_TTY]          # a chat with no terminal is never the window
    found, unread = [], []                                      # [(pane, Chat, how)], panes herdr could not describe
    if seen and chats and pane_procs is not None:
        for pane in seen:
            try:
                proc = pane_procs(pane)
            except Exception:                                   # noqa: BLE001  then Hermes' record alone decides
                unread.append(pane)
                continue
            chat, how = the_window(chats, proc)
            if chat is not None:
                found.append((pane, chat, how))
    asked = bool(seen and chats and pane_procs is not None and not unread)
    win: Optional[Saved] = None
    chat = None
    if len(found) == 1:
        pane, chat, how = found[0]
        win, window = row(chat.session), ATTACHED
        window_why = f"{name}'s window ({pane}) is on \"{win.name()}\": {how}; {chat.how}"
    elif len(found) > 1:
        window = UNKNOWN
        window_why = (f"{len(found)} windows of {name} are open, each on its own session ("
                      + "; ".join(f"{p} on \"{row(c.session).name()}\"" for p, c, _ in found)
                      + "), so the desk cannot tell which one voice lands in (it does not guess)")
    elif asked:
        window = UNKNOWN
        window_why = (f"{name}'s window is open ({where}), but none of the {len(chats)} live terminal "
                      f"chat{'s' if len(chats) != 1 else ''} of {name} runs in it, so its session is not known")
    elif seen == []:
        window = NOT_OPEN
        window_why = f"{name} has no terminal window open"
    elif len(termed) == 1:                                      # herdr could not say what runs in the window
        chat = termed[0]
        win, window = row(chat.session), ATTACHED
        window_why = f"{name}'s window is on \"{win.name()}\": {chat.how}" + (f" ({where})" if where else "")
        if seen is None:
            window_why += f"; herdr could not be asked ({panes})"
    elif len(termed) > 1:
        window = UNKNOWN
        window_why = (f"{len(termed)} terminal chats of {name} are open and the desk could not see which one runs in "
                      "the window, so it cannot tell which one is the window (it does not guess)")
    elif seen:
        window = UNKNOWN
        window_why = (f"{name}'s window is open ({where}), but Hermes has no record of a live terminal chat for this "
                      "agent, so its session is not known")
    else:
        window = NOT_OPEN
        window_why = f"{name} has no terminal window open" + (f" (herdr could not be asked: {panes})"
                                                              if seen is None else "")
    others = [c for c in chats if chat is None or c.pid != chat.pid]
    if others and window in (ATTACHED, NOT_OPEN):              # a one-shot or headless run never changes the window
        n = len(others)
        on = "; ".join(f'"{row(c.session).name()}"' for c in others)
        window_why += (f"; {n} more terminal chat{'s' if n != 1 else ''} of {name} {'are' if n != 1 else 'is'} open "
                       f"(on {on}: a one-shot or headless run, or a terminal herdr does not show), not "
                       + ("the window" if window == ATTACHED else "a window"))

    # -- home: the window's session, else the private chat's
    if win is not None:
        home = win
        home_why = (f"Home is the session {name}'s terminal window is in; voice types into that window, so voice is "
                    "on it too. Nothing chooses a home on purpose yet: this is a picture only")
    elif dm and window == NOT_OPEN:
        home = row(dm[0][2])
        home_why = (f"With no window open, home is the session {name}'s Telegram private chat uses. Nothing chooses "
                    "a home on purpose yet: this is a picture only")
    elif dm:
        home, home_why = None, (f"{name} has no home session yet: the window's session is not known, and the "
                                "Telegram private chat is not taken for home while a window is open")
    else:
        home, home_why = None, (f"{name} has no home session yet: "
                                + ("no window is open" if window == NOT_OPEN else "the window's session is not known")
                                + f" and {name} has no Telegram private chat")
    if home is not None and win is not None and win.id != home.id:
        window = SEPARATE

    # -- Telegram private chats
    tg = tuple(row(r[2]) for r in dm)
    if not dm:
        telegram, telegram_why = NO_DM, f"{name} has no Telegram private chat on the gateway"
    elif home is None:
        telegram = NOT_COMPARED
        telegram_why = (f"{name}'s Telegram private chat is on \"{tg[0].name()}\"; with no home session known it is "
                        "not compared with one")
    else:
        off = [s for s in tg if s.id != home.id]
        if off:
            telegram = SEPARATE
            s = off[0]
            telegram_why = (f"Red: {name}'s Telegram private chat is on a different session, \"{s.name()}\" (last "
                            f"used {ago(s.last, now)}), so what is said on Telegram is not in the window's "
                            "conversation")
            if len(off) > 1:
                telegram_why += f"; {len(off) - 1} more private chat{'s are' if len(off) > 2 else ' is'} on others"
        else:
            telegram, telegram_why = ATTACHED, f"{name}'s Telegram private chat is on the home session too"
    if window == SEPARATE:
        window_why = "Red: " + window_why

    # -- everything else: in use elsewhere, or a stray
    in_use = {home.id if home else "", *(c.session for c in chats), *(r[2] for r in dm), *(r[2] for r in groups)}
    lineage = set()
    for sid in list(in_use):                         # the older parts of a compressed conversation stay with it
        s = saved.get(sid)
        while s is not None and s.parent and s.parent not in lineage:
            parent = saved.get(s.parent)
            if parent is None or "compress" not in parent.end_reason:
                break
            lineage.add(parent.id)
            s = parent
    held, strays = [], []
    for s in sorted(saved.values(), key=lambda x: -x.last):
        if s.id in in_use or s.id in lineage:
            if s.id in {r[2] for r in groups} and s.id not in {r[2] for r in dm} and (not home or s.id != home.id):
                held.append(Held(s, "a Telegram group chat uses it"))
            elif s.id in lineage:
                held.append(Held(s, "an older part of a conversation in use (compressed)"))
            elif s.id in {c.session for c in chats} and (not home or s.id != home.id):
                held.append(Held(s, "another terminal chat is open on it"))
            continue
        if s.source not in HUMAN_SOURCES:
            continue
        if s.pinned:
            held.append(Held(s, "it is pinned"))
        elif s.id in board_held:
            held.append(Held(s, "a running board task holds it"))
        elif s.id in turning:
            held.append(Held(s, "a reply is running in it right now"))
        elif _norm_title(s.title) and _norm_title(s.title) in titles:
            strays.append(Stray(s, True, "its title is a board card's: board work, done there"))
        elif s.ended:
            strays.append(Stray(s, True, end_words(s.end_reason) + f", last used {ago(s.last, now)}"))
        elif now - s.last > OLD_SEC:
            strays.append(Stray(s, True, f"still marked open, but untouched for {int((now - s.last) // 86400)} days"))
        else:
            strays.append(Stray(s, False, f"still open, last used {ago(s.last, now)}"))
    return HomeView(profile, name, home=home, home_why=home_why, window=window, window_session=win,
                    window_why=window_why, telegram=telegram, telegram_sessions=tg, telegram_why=telegram_why,
                    groups=tuple(row(r[2]) for r in groups), strays=tuple(strays), held=tuple(held),
                    window_panes=tuple(seen or ()))


def views(root: Path, profiles: list, names: Optional[dict] = None, *, panes: Optional[Callable[[], list]] = None,
          procs: Callable[[list], dict] = real_procs, now: Optional[float] = None,
          pane_procs: Optional[Callable[[str], dict]] = None) -> dict:
    """profile -> HomeView for every profile given. ONE herdr pane list, ONE ps per profile with a live record, and
    (with pane_procs: pane id -> herdr's process-info answer) one herdr question and one small ps per window pane of an
    agent that has a live terminal chat; read-only database reads. Never raises for one agent's bad file: that agent's
    view carries the error."""
    now = time.time() if now is None else now
    names = names or {}
    try:
        pane_list: Any = panes() if panes is not None else "herdr is not known to the desk"
    except Exception as e:                           # noqa: BLE001  the picture still shows without herdr
        pane_list = str(e)[:120] or type(e).__name__
    try:
        routes = read_routes(root)
        route_error = ""
    except (OSError, sqlite3.Error) as e:
        routes, route_error = [], f"the gateway's Telegram routes could not be read ({type(e).__name__})"
    board = read_board(root)
    asked: dict = {}

    def proc_of(pane: str) -> PaneProc:
        if pane not in asked:
            try:
                if pane_procs is None:
                    raise RuntimeError("the desk does not ask herdr what runs in a window")
                asked[pane] = pane_proc(pane, pane_procs(pane), procs)
            except Exception as e:                   # noqa: BLE001  remembered, so herdr is asked once per pane
                asked[pane] = e
        got = asked[pane]
        if isinstance(got, Exception):
            raise got
        return got
    out = {}
    for profile in profiles:
        name = names.get(profile) or profile
        home_dir = root / "profiles" / profile
        try:
            v = view(profile, name, home_dir, routes, board, read_chats(home_dir, procs), pane_list, now,
                     pane_procs=proc_of if pane_procs is not None else None)
        except Exception as e:                       # noqa: BLE001  one agent's odd file never takes the picture down
            v = HomeView(profile, name, error=f"{name}'s sessions could not be read ({type(e).__name__}: {str(e)[:80]})")
        if route_error and not v.error:
            v = dataclasses.replace(v, telegram=UNKNOWN, telegram_why=route_error)
        out[profile] = v
    return out


def reader(root: Path, herdr: Optional[str]) -> Callable[[list, dict, float], dict]:
    """The desk's reader: (profiles, names, now) -> profile -> HomeView."""
    panes, pane_procs = herdr_reader(herdr), herdr_proc_reader(herdr)
    return lambda profiles, names, now: views(root, profiles, names, panes=panes, now=now, pane_procs=pane_procs)


# ---- words for the desk and the command line ----------------------------------------------------------------------
def cell_words(v: HomeView) -> tuple[str, str]:
    """(the cell's few words, fewer for a narrow column)."""
    n = len(v.strays)
    tail = f" · {n} stray{'s' if n != 1 else ''}"
    if v.error:
        return "cannot be read", "cannot be read"
    if v.telegram == SEPARATE and v.window == SEPARATE:
        return "window + TG separate" + tail, "split"
    if v.telegram == SEPARATE:
        return "TG separate" + tail, "TG separate"
    if v.window == SEPARATE:
        return "window separate" + tail, "window separate"
    if v.window == UNKNOWN:
        return "window ?" + tail, "window ?"
    if v.home is None:
        return "none" + tail, "none"
    if v.window == NOT_OPEN:
        return "TG only" + tail, "TG only"
    return "one session" + tail, "one session"


def detail(v: HomeView) -> list:
    """The strip's sentences, most important first (the strip keeps the first ones when it has to cut)."""
    if v.error:
        return [v.error, "Nothing else can be shown here until it reads again"]
    # the strip's head already says "<name>, Home session: ", so the line goes on from there without saying it twice
    out = [v.line().removeprefix("home session: ")]
    if v.telegram == SEPARATE:
        out.append(v.telegram_why)
    if v.window in (SEPARATE, UNKNOWN):
        out.append(v.window_why)
    n, fin = len(v.strays), len(v.finished)
    if n:
        out.append(f"Strays: {n} other saved session{'s' if n != 1 else ''} ({fin} look{'s' if fin == 1 else ''} "
                   f"finished, {n - fin} still open); nothing is archived or deleted from here; the full list: "
                   "acd_sessions.py")
    else:
        out.append("Strays: no other saved sessions")
    out.append(v.home_why)
    if v.window not in (SEPARATE, UNKNOWN):
        out.append(v.window_why)
    if v.telegram not in (SEPARATE,):
        out.append(v.telegram_why)
    if v.groups:
        out.append(f"Telegram groups: {len(v.groups)} group chat{'s' if len(v.groups) != 1 else ''} keep their own "
                   "sessions (shared with the group; never strays)")
    return out


def report(all_views: dict, now: Optional[float] = None) -> str:
    """The whole picture as plain text, with the strays the desk would archive (a later card, Peter approves)."""
    now = time.time() if now is None else now
    out = [f"One home session per agent: a read-only picture, {dt.datetime.fromtimestamp(now):%a %-d %b %H:%M}.",
           "Nothing was archived, deleted, pinned or sent.", ""]
    archive = []
    for v in all_views.values():
        out.append(f"{v.name} ({v.profile}) [{v.status}]")
        if v.error:
            out += ["  " + v.error, ""]
            continue
        out.append("  " + v.line())
        for s in (v.telegram_why, v.window_why, v.home_why):
            out.append("  - " + s)
        for h in v.held:
            out.append(f"  in use: \"{h.session.name()}\" ({h.session.id}): {h.why}")
        for s in v.strays:
            mark = "would archive" if s.finished else "still open, left alone"
            out.append(f"  stray, {mark}: \"{s.session.name()}\" ({s.session.id}, {s.session.source}): {s.why}")
            if s.finished:
                archive.append((v, s))
        out.append("")
    out.append(f"The desk would archive {len(archive)} stray session{'s' if len(archive) != 1 else ''} "
               "(soft-hide, never delete; a later card, only with Peter's yes):")
    for v, s in archive:
        out.append(f"  {v.profile}\t{s.session.id}\t{s.session.name()}")
    return "\n".join(out)


def main(argv: list) -> int:
    import settings as S
    root = Path(os.environ.get("ACD_HERMES_HOME", Path.home() / ".hermes"))
    names = dict(S.HERMES_DISPLAY_NAMES)
    profiles = sorted(p.name for p in (root / "profiles").iterdir()
                      if p.is_dir() and (p / "state.db").exists()) if (root / "profiles").is_dir() else []
    wanted = [a for a in argv if not a.startswith("-")] or profiles
    print(report(views(root, wanted, names, panes=herdr_reader(S.HERDR_BIN),
                       pane_procs=herdr_proc_reader(S.HERDR_BIN))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
