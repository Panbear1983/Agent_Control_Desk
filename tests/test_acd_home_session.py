"""Offline tests: one home session per agent, the READ-ONLY picture on the desk (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-25-acd-voice-activation-fix-and-session-picture.md, card 2).

    1. per agent      the session its open window is in (Hermes' own record of the live terminal chat, then the
                      terminal's own note), the session each Telegram private chat uses (the gateway's routing table,
                      live scope only), how many other saved sessions exist, which look finished and which are live
    2. the desk line  "home session: <title> | window: attached | Telegram: separate | strays: N", red where Telegram
                      or the window sits on a different session, with plain reasons; drawn by a headless desk
    3. nothing moves  no key changes anything; every database is opened read-only; the throw-away world's files are
                      byte for byte the same afterwards; the strays the desk WOULD archive are listed, never archived

Made-up session ids, titles, chat ids and pids only; fake herdr and fake `ps` answers. Nothing reads Peter's files.

    .venv/bin/python -m unittest tests.test_acd_home_session -v
"""
import asyncio
import dataclasses
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_sessions as HS  # noqa: E402

H = 3600.0
DAY = 24 * H

SESSIONS_SQL = """
CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT NOT NULL, chat_type TEXT, title TEXT, parent_session_id TEXT,
    started_at REAL NOT NULL, ended_at REAL, end_reason TEXT, message_count INTEGER DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0, last_activity_at REAL, pinned INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0);
CREATE TABLE session_turn_leases (conversation_id TEXT PRIMARY KEY, holder TEXT NOT NULL, acquired_at REAL NOT NULL,
    expires_at REAL NOT NULL);
"""
LIVE = "/sessions"               # the live scope is <hermes home>/sessions; anything else is an old leftover


def S(sid, source="cli", title="", last=-H, ended=None, chat_type=None, parent=None, archived=0, hidden=0, pinned=0,
      started=None):
    """One session row; times are seconds relative to now (negative = in the past)."""
    return dict(id=sid, source=source, title=title, last=last, ended=ended, chat_type=chat_type, parent=parent,
                archived=archived, hidden=hidden, pinned=pinned, started=last - H if started is None else started)


def write_sessions(db: Path, now: float, rows: list, turning: tuple = ()) -> None:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.executescript(SESSIONS_SQL)
    for r in rows:
        ended_at, reason = (None, None) if r["ended"] is None else (now + r["last"], r["ended"])
        con.execute("INSERT INTO sessions (id, source, chat_type, title, parent_session_id, started_at, ended_at, "
                    "end_reason, message_count, archived, last_activity_at, pinned, hidden) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (r["id"], r["source"], r["chat_type"], r["title"] or None, r["parent"], now + r["started"],
                     ended_at, reason, 4, r["archived"], now + r["last"], r["pinned"], r["hidden"]))
    for sid in turning:
        con.execute("INSERT INTO session_turn_leases VALUES (?, 'gw', ?, ?)", (sid, now - 10, now + 300))
    con.commit()
    con.close()


def lease(home: Path, now: float, *chats) -> None:
    """Hermes' own record of live terminal chats: chats = (pid, session, started relative to now, surface)."""
    (home / "runtime").mkdir(parents=True, exist_ok=True)
    entries = [{"lease_id": f"lease-{pid}", "metadata": {"live_session_id": sid}, "pid": pid,
                "process_start_time": now + began - 1, "session_id": sid, "started_at": now + began,
                "surface": surface, "updated_at": now + began} for pid, sid, began, surface in chats]
    (home / "runtime" / "active_sessions.json").write_text(json.dumps({"entries": entries}), encoding="utf-8")


def crumb(home: Path, tty: str, sid: str, ts: float) -> None:
    """The terminal's own note of the session it is on now (Hermes writes it on start, /new, /resume, compression)."""
    (home / "terminal-sessions").mkdir(parents=True, exist_ok=True)
    (home / "terminal-sessions" / f"tty-dev-{tty}").write_text(json.dumps({"session_id": sid, "cwd": "/x", "ts": ts}),
                                                               encoding="utf-8")


def routes(root: Path, now: float, rows: list) -> None:
    """The gateway's routing table in the default store: rows = (scope, key, session id)."""
    con = sqlite3.connect(root / "state.db")
    con.execute("CREATE TABLE gateway_routing (scope TEXT NOT NULL DEFAULT '', session_key TEXT NOT NULL, "
                "entry_json TEXT NOT NULL, updated_at REAL NOT NULL, PRIMARY KEY (scope, session_key))")
    for i, (scope, key, sid) in enumerate(rows):
        kind = key.split(":")[3]
        con.execute("INSERT INTO gateway_routing VALUES (?,?,?,?)",
                    (str(root) + scope if scope.startswith("/") else scope, key,
                     json.dumps({"session_id": sid, "chat_type": kind, "platform": "telegram"}), now - i))
    con.commit()
    con.close()


def board(root: Path, titles: list, running_holds: list) -> None:
    con = sqlite3.connect(root / "kanban.db")
    con.executescript("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT);"
                      "CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT);"
                      "CREATE TABLE task_events (id INTEGER PRIMARY KEY, task_id TEXT, run_id INTEGER, kind TEXT, "
                      "payload TEXT);")
    for i, t in enumerate(titles):
        con.execute("INSERT INTO tasks VALUES (?,?,'done')", (f"t_{i}", t))
    for i, sid in enumerate(running_holds, start=1):
        con.execute("INSERT INTO task_runs VALUES (?, 't_0', 'running')", (i,))
        con.execute("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES ('t_0', ?, 'owner_admitted', ?)",
                    (i, json.dumps({"session_id": sid, "db": "x"})))
    con.execute("INSERT INTO task_runs VALUES (99, 't_1', 'done')")
    con.execute("INSERT INTO task_events (task_id, run_id, kind, payload) VALUES ('t_1', 99, 'owner_admitted', ?)",
                (json.dumps({"session_id": "s-done-card"}),))
    con.commit()
    con.close()


PANES = [{"pane_id": "wH:pT", "terminal_title_stripped": "Hermes — assistant", "label": "Kylie (Assistant)"},
         {"pane_id": "wH:pR", "terminal_title_stripped": "✳ Hermes — orchestrator", "label": "Jarvis"},
         {"pane_id": "wH:pX", "terminal_title_stripped": "Hermes — simba", "label": "Simba"},
         {"pane_id": "wH:pP", "terminal_title_stripped": "", "label": "Wanna Buffet (wanna-buffet)"},
         {"pane_id": "wV:p1", "terminal_title_stripped": "Hermes — assistant notes", "label": "x",
          "agent": "claude", "agent_session": {"agent": "claude", "value": "c-1"}}]
NAMES = {"assistant": "Kylie", "orchestrator": "Jarvis", "simba": "Simba", "tax_angel_esther": "Esther",
         "wanna-buffet": "Wanna Buffet", "builder": "Builder"}
PROFILES = ["orchestrator", "assistant", "tax_angel_esther", "wanna-buffet", "simba", "builder"]


def hermes_world(now: float) -> SimpleNamespace:
    """A throw-away Hermes home with five agents in five different states (Builder has no session table at all)."""
    root = Path(tempfile.mkdtemp(prefix="acd-home-"))
    P = root / "profiles"
    # Kylie: her window is on one session, her Telegram private chat on another (today's picture)
    write_sessions(P / "assistant" / "state.db", now, [
        S("s-k-window", "oneshot", "Plan the week", last=-H, parent="s-k-older"),
        S("s-k-older", "cli", "Plan the week, part one", last=-30 * DAY, ended="compression"),
        S("s-k-dm", "telegram", "Trip questions", last=-600, chat_type="dm"),
        S("s-k-group", "telegram", "Team chatter", last=-2 * H, chat_type="group"),
        S("s-k-closed", "cli", "Fix the printer", last=-3 * DAY, ended="cli_close"),
        S("s-k-open", "cli", "Draft a reply", last=-2 * H),
        S("s-k-old", "cli", "", last=-20 * DAY, started=-21 * DAY),
        S("s-k-card", "cli", "Build the trip log #2", last=-H),
        S("s-k-reset", "telegram", "Older trip chat", last=-14 * DAY, ended="session_reset", chat_type="dm"),
        S("s-k-pinned", "cli", "Keep this one", last=-40 * DAY, pinned=1),
        S("s-k-held", "local", "Held by a card", last=-H),
        S("s-k-turning", "cli", "Answering now", last=-60),
        S("s-k-archived", "cli", "Archived already", last=-50 * DAY, archived=1),
        S("s-k-hidden", "tui", "Bot Chat", last=-50 * DAY, hidden=1),
        S("s-k-cron", "cron", "Nightly job", last=-H),
        S("s-k-kanban", "kanban", "A card's own run", last=-H),
        S("s-k-oneshot", "oneshot", "A one-shot run", last=-H),
        S("s-k-sub", "subagent", "A helper", last=-H)], turning=("s-k-turning",))
    lease(P / "assistant", now, (4101, "s-k-window", -2 * DAY, "cli"))
    crumb(P / "assistant", "ttys041", "s-k-window", now - 2 * DAY + 5)
    # Jarvis: window and Telegram on ONE session
    write_sessions(P / "orchestrator" / "state.db", now, [
        S("s-j-home", "local", "Morning plan", last=-300),
        S("s-j-old", "cli", "Last week", last=-9 * DAY, ended="new_session")])
    lease(P / "orchestrator", now, (4102, "s-j-first", -DAY, "cli"))
    crumb(P / "orchestrator", "ttys040", "s-j-home", now - 3 * H)          # /resume in the window moved it here
    # Simba: two terminal chats are open, so the desk cannot tell which one is the window
    write_sessions(P / "simba" / "state.db", now, [S("s-s-a", "cli", "One", last=-H), S("s-s-b", "cli", "Two")])
    lease(P / "simba", now, (4103, "s-s-a", -H, "cli"), (4104, "s-s-b", -H, "tui"))
    # Esther: her window is closed (the record's process is gone): home is her Telegram chat
    write_sessions(P / "tax_angel_esther" / "state.db", now, [
        S("s-e-dm", "telegram", "Tax questions", last=-DAY, chat_type="dm"),
        S("s-e-window", "local", "Status reply", last=-2 * DAY, ended="cli_close")])
    lease(P / "tax_angel_esther", now, (4105, "s-e-window", -2 * DAY, "cli"))
    # Wanna Buffet: a window is open (found by its label), but the record's pid now belongs to another program
    write_sessions(P / "wanna-buffet" / "state.db", now, [S("s-w-dm", "telegram", "Markets", chat_type="dm")])
    lease(P / "wanna-buffet", now, (4106, "s-w-window", -DAY, "cli"))
    (P / "builder").mkdir(parents=True)
    routes(root, now, [
        (LIVE, "agent:assistant:telegram:dm:1001", "s-k-dm"),
        (LIVE, "agent:assistant:telegram:group:-2002:1001", "s-k-group"),
        ("/old/home/sessions", "agent:assistant:telegram:dm:1001", "s-k-reset"),     # a leftover scope: not read
        (LIVE, "agent:orchestrator:telegram:dm:1001", "s-j-home"),
        (LIVE, "agent:tax_angel_esther:telegram:dm:1001", "s-e-dm"),
        (LIVE, "agent:wanna-buffet:telegram:dm:1001", "s-w-dm"),
        (LIVE, "agent:wanna_buffet:telegram:dm:1001", "s-w-elsewhere")])           # not this profile's name
    board(root, ["Build the trip log", "Something else"], running_holds=["s-k-held"])
    procs = {4101: ("ttys041", now - 2 * DAY - 1), 4102: ("ttys040", now - DAY - 1), 4103: ("ttys001", now - H - 1),
             4104: ("ttys002", now - H - 1), 4106: ("ttys003", now - 400 * DAY)}     # 4105 is gone

    def fake_ps(pids: list) -> dict:
        return {p: procs[p] for p in pids if p in procs}

    def reader(profiles, names, at):
        return HS.views(root, profiles, names, panes=lambda: PANES, procs=fake_ps, now=at)
    return SimpleNamespace(root=root, now=now, reader=reader, procs=procs, ps=fake_ps)


def picture(hw, profiles=PROFILES):
    return HS.views(hw.root, profiles, NAMES, panes=lambda: PANES, procs=hw.ps, now=hw.now)


# ---- 1. what the picture reads ------------------------------------------------------------------------------------
class ThePicture(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.hw = hermes_world(self.now)
        self.v = picture(self.hw)

    def test_kylie_window_and_telegram_on_two_sessions_is_red(self):
        k = self.v["assistant"]
        self.assertEqual(k.window, HS.ATTACHED)
        self.assertEqual(k.home.id, "s-k-window", "home is the window's session, whatever kind of row it is")
        self.assertEqual(k.telegram, HS.SEPARATE)
        self.assertEqual([s.id for s in k.telegram_sessions], ["s-k-dm"], "the old scope's route is not read")
        self.assertEqual(k.status, HS.RED)
        self.assertEqual(k.line(), 'home session: "Plan the week" | window: attached | Telegram: separate | strays: 5')
        self.assertIn('Telegram private chat is on a different session, "Trip questions"', k.telegram_why)
        self.assertIn("wH:pT", k.window_why, "the window voice uses is named")
        self.assertNotIn("wV:p1", k.window_why, "a Claude pane whose title mentions the profile is not her window")
        self.assertEqual(HS.cell_words(k), ("TG separate · 5 strays", "TG separate"))

    def test_strays_finished_and_live_and_what_is_never_a_stray(self):
        k = self.v["assistant"]
        why = {s.session.id: (s.finished, s.why) for s in k.strays}
        self.assertEqual(set(why), {"s-k-closed", "s-k-open", "s-k-old", "s-k-card", "s-k-reset"})
        self.assertEqual(why["s-k-closed"], (True, "its window was closed, last used 3 days ago"))
        self.assertEqual(why["s-k-open"], (False, "still open, last used 2 h ago"))
        self.assertEqual(why["s-k-old"], (True, "still marked open, but untouched for 20 days"))
        self.assertEqual(why["s-k-card"][0], True)
        self.assertIn("board card", why["s-k-card"][1])
        self.assertIn("reset", why["s-k-reset"][1])
        self.assertEqual((len(k.finished), len(k.live)), (4, 1))
        held = {h.session.id: h.why for h in k.held}
        self.assertEqual(held, {"s-k-group": "a Telegram group chat uses it",
                                "s-k-older": "an older part of a conversation in use (compressed)",
                                "s-k-pinned": "it is pinned",
                                "s-k-held": "a running board task holds it",
                                "s-k-turning": "a reply is running in it right now"})
        named = {s.session.id for s in k.strays} | set(held) | {k.home.id, "s-k-dm"}
        for never in ("s-k-archived", "s-k-hidden", "s-k-cron", "s-k-kanban", "s-k-oneshot", "s-k-sub"):
            self.assertNotIn(never, named, "archived, hidden and automation sessions are not counted")
        old = next(s for s in k.strays if s.session.id == "s-k-old")
        self.assertTrue(old.session.name().startswith("untitled, started "))

    def test_jarvis_one_session_follows_the_terminals_note_after_resume(self):
        j = self.v["orchestrator"]
        self.assertEqual((j.window, j.telegram, j.status), (HS.ATTACHED, HS.ATTACHED, HS.GREEN))
        self.assertEqual(j.home.id, "s-j-home", "the terminal's own note wins over the record's first session")
        self.assertIn("moved since the chat started", j.window_why)
        self.assertEqual([s.session.id for s in j.strays], ["s-j-old"])
        self.assertEqual(HS.cell_words(j)[0], "one session · 1 stray")
        self.assertNotIn("s-j-first", {s.session.id for s in j.strays} | {h.session.id for h in j.held})

    def test_two_open_terminal_chats_are_never_guessed(self):
        s = self.v["simba"]
        self.assertEqual((s.window, s.home, s.status), (HS.UNKNOWN, None, HS.YELLOW))
        self.assertIn("2 terminal chats of Simba are open", s.window_why)
        self.assertEqual(HS.cell_words(s)[1], "window ?")

    def test_a_closed_window_leaves_telegram_as_home(self):
        e = self.v["tax_angel_esther"]
        self.assertEqual((e.window, e.telegram, e.home.id, e.status), (HS.NOT_OPEN, HS.ATTACHED, "s-e-dm", HS.YELLOW))
        self.assertIn("no terminal window open", e.window_why)
        self.assertEqual([x.session.id for x in e.strays], ["s-e-window"])
        self.assertEqual(HS.cell_words(e)[1], "TG only")

    def test_a_reused_pid_is_not_the_window_and_a_labelled_pane_without_a_record_is_unknown(self):
        w = self.v["wanna-buffet"]
        self.assertEqual((w.window, w.status), (HS.UNKNOWN, HS.YELLOW))
        self.assertIn("wH:pP", w.window_why)
        self.assertIn("no record of a live terminal chat", w.window_why)
        self.assertEqual(w.telegram_sessions[0].id, "s-w-dm", "wanna_buffet (another name) is not her route")

    def test_an_agent_without_a_session_table_says_so_and_the_rest_still_shows(self):
        b = self.v["builder"]
        self.assertEqual(b.status, HS.GREY)
        self.assertIn("could not be read", b.error)
        self.assertEqual(HS.cell_words(b)[0], "cannot be read")
        self.assertEqual(len(self.v), len(PROFILES))

    def test_a_note_older_than_the_chat_is_another_chats_and_is_not_used(self):
        home = self.hw.root / "profiles" / "orchestrator"
        crumb(home, "ttys040", "s-j-old", self.now - 3 * DAY)          # written before this chat started
        j = picture(self.hw, ["orchestrator"])["orchestrator"]
        self.assertEqual(j.window_session.id, "s-j-first", "the record's own session, not an older chat's note")
        self.assertTrue(j.window_session.title.startswith("a session Hermes has no row for yet (s-j-first"))

    def test_herdr_that_cannot_be_asked_is_said_and_the_record_still_counts(self):
        def broken():
            raise RuntimeError("herdr could not be asked (FileNotFoundError)")
        v = HS.views(self.hw.root, ["assistant"], NAMES, panes=broken, procs=self.hw.ps, now=self.now)["assistant"]
        self.assertEqual(v.window, HS.ATTACHED)
        self.assertIn("herdr could not be asked", v.window_why)

    def test_unreadable_routes_make_telegram_unknown_not_attached(self):
        (self.hw.root / "state.db").unlink()
        v = picture(self.hw, ["orchestrator"])["orchestrator"]
        self.assertEqual(v.telegram, HS.UNKNOWN)
        self.assertIn("Telegram routes could not be read", v.telegram_why)
        self.assertNotEqual(v.status, HS.GREEN)


# ---- 3. nothing moves -----------------------------------------------------------------------------------------------
class NothingMoves(unittest.TestCase):
    def test_reading_the_picture_and_the_report_writes_nothing(self):
        now = time.time()
        hw = hermes_world(now)
        before = F.tree_hashes(hw.root)
        got = picture(hw)
        text = HS.report(got, now)
        self.assertEqual(F.tree_hashes(hw.root), before, "every file byte for byte the same, no new file")
        self.assertIn("Nothing was archived, deleted, pinned or sent.", text)

    def test_the_databases_are_opened_read_only(self):
        hw = hermes_world(time.time())
        con = HS._ro(hw.root / "profiles" / "assistant" / "state.db")
        with self.assertRaises(sqlite3.OperationalError):
            con.execute("DELETE FROM sessions")
        con.close()

    def test_the_report_lists_only_finished_strays_to_archive(self):
        now = time.time()
        hw = hermes_world(now)
        text = HS.report(picture(hw), now)
        tail = text.split("The desk would archive", 1)[1]
        self.assertTrue(tail.startswith(" 6 stray sessions"), tail[:60])     # Kylie 4, Jarvis 1, Esther 1
        for sid in ("s-k-closed", "s-k-old", "s-k-card", "s-k-reset", "s-j-old", "s-e-window"):
            self.assertIn(sid, tail)
        for sid in ("s-k-open", "s-k-pinned", "s-k-held", "s-k-turning", "s-k-group", "s-k-dm", "s-k-window"):
            self.assertNotIn(sid, tail, f"{sid} is live or in use: never on the archive list")
        self.assertIn("still open, left alone", text)

    def test_real_ps_reads_this_process(self):
        got = HS.real_procs([os.getpid()])
        self.assertIn(os.getpid(), got)
        self.assertLessEqual(got[os.getpid()][1], time.time() + 1)


# ---- 2. the desk line ------------------------------------------------------------------------------------------------
def desk_world():
    w = F.edit_world(armed=False)
    hw = hermes_world(w.now)
    w.paths = dataclasses.replace(w.paths, homes=hw.reader)
    return w, hw


class TheDeskRow(unittest.TestCase):
    def test_the_row_sits_first_in_where_it_shows_up_and_only_when_read(self):
        w, _hw = desk_world()
        snap = F.edit_collect(w)
        keys = [r.key for r in acd.rows_of(snap)]
        self.assertEqual(keys[keys.index("section:presence") + 1], "home")
        kylie = F.agent(snap, "assistant")
        cell = acd.cell_at("home", kylie)
        self.assertEqual((cell.status, cell.words, cell.setting), (D.RED, "TG separate · 5 strays", ""))
        said = acd.strip_text(acd.Row("home", acd.HOME_ROW), kylie, cell, 200).plain.replace("\n", " ")
        self.assertIn('Kylie, Home session: "Plan the week" | window: attached | Telegram: separate | strays: 5', said)
        self.assertEqual(said.count("ome session"), 1, "the strip says it once")
        other = next(o for o in snap.others if o.name == "Claude") if snap.others else None
        if other is not None:
            self.assertTrue(acd.cell_at("home", other).blank, "Claude, Gemini and Codex have no Hermes session")
        plain = dataclasses.replace(w.paths, homes=None)
        snap2 = D.collect(plain, yaml_loader=F.lines_loader, now=w.now)
        self.assertNotIn("home", [r.key for r in acd.rows_of(snap2)], "a desk that did not read it has no row")

    def test_a_failing_picture_never_takes_the_desk_down(self):
        w, _hw = desk_world()

        def broken(profiles, names, now):
            raise OSError("disk gone")
        w.paths = dataclasses.replace(w.paths, homes=broken)
        snap = F.edit_collect(w)
        self.assertIn("the home session picture could not be read (OSError)", snap.problems)
        self.assertNotIn("home", [r.key for r in acd.rows_of(snap)])


class TheDeskOnScreen(unittest.IsolatedAsyncioTestCase):
    async def test_a_headless_desk_shows_kylies_line_and_enter_changes_nothing(self):
        from tests.test_acd_round3 import keep, screen_lines, strip
        from tests.test_acd_table import make_app, show
        w, hw = desk_world()
        before, hbefore = F.tree_hashes(w.root), F.tree_hashes(hw.root)
        app = make_app(w)
        async with app.run_test(size=(200, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            self.assertTrue(screen.go("home", "Kylie"))
            screen.show_strip()
            await pilot.pause()
            row, col, cell = screen.at()
            self.assertEqual((row.key, col.name, cell.status), ("home", "Kylie", D.RED))
            said = strip(app)
            self.assertIn('Kylie, Home session: "Plan the week" | window: attached | Telegram: separate | strays: 5',
                          said)
            self.assertIn("Red: Kylie's Telegram private chat is on a different session", said)
            drawn = "\n".join(screen_lines(app))
            self.assertIn("Home session", drawn)
            self.assertIn("TG separate", drawn)
            self.assertTrue(screen.go("home", "Jarvis"))
            await pilot.pause()
            self.assertEqual(screen.at()[2].status, D.GREEN)
            self.assertTrue(screen.go("home", "Kylie"))
            await pilot.pause()
            depth = len(app.screen_stack)
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(len(app.screen_stack), depth, "Enter opens nothing on this row")
            self.assertIn("Nothing to change here: a read-only picture", strip(app))
            keep("home_session_kylie_200x60", app)
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing")
        self.assertEqual(F.tree_hashes(hw.root), hbefore, "Hermes' (fake) files are untouched")


if __name__ == "__main__":
    unittest.main()
