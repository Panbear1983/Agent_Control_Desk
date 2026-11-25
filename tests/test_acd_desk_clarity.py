"""Offline tests: the desk clarity faults Kylie's test run found (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-25-acd-red-boxes-loop.md, CARD A).

    the window       While Kylie's own one-shot test run (a second live terminal chat of the SAME profile) was open, the
                     Home session cell said "window ?": "2 terminal chats of Kylie are open, so the desk cannot tell".
                     Now the window's own session is the one whose program herdr says runs in the window pane (its
                     process group, a pid in it, or the pane's tty); any other chat is "another terminal chat is open
                     on it" and never makes the window unknown. Two real windows: still unknown, and the desk says so.
                     No window: the one-shot run is not taken for one.
    (a) Telegram     the line said "Telegram: unknown" and "no Telegram private chat", then named that private chat's
                     session: it now says one thing.
    (b) drift line   the red "voice settings differ" line showed only the first difference: every one is written out.
    (c) watcher      "Voice Desk watcher not running" with a grey dot: it now says which watcher and what that means.

Made-up session ids, titles, chat ids, pane ids and pids only; a fake herdr (in-process answers, and one throw-away
executable for the real command path) and fake `ps` answers. Nothing reads Peter's files, presses keys or sends.

    .venv/bin/python -m unittest tests.test_acd_desk_clarity -v
"""
import dataclasses
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402
from tests.test_acd_home_session import (DAY, H, LIVE, NAMES, S, board, crumb, lease, routes,  # noqa: E402
                                         write_sessions)

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_sessions as HS  # noqa: E402
import acd_wiring as WR  # noqa: E402

KYLIE = "assistant"
WINDOW_PANE = {"pane_id": "wK:p1", "terminal_title_stripped": "Hermes — assistant", "label": "Kylie (Assistant)",
               # herdr's own session report for the pane names the one-shot run's session: it must not be believed
               "agent_session": {"agent": "hermes", "kind": "id", "value": "s-k-oneshot"}}
SECOND_PANE = {"pane_id": "wK:p2", "terminal_title_stripped": "Hermes — assistant", "label": "Kylie two"}
OTHER_PANE = {"pane_id": "wC:p1", "terminal_title_stripped": "Fix the desk", "label": "Claude",
              "agent": "claude", "agent_session": {"agent": "claude", "value": "c-1"}}


def kylie_world(now: float, *, chats: list, panes: list, info: dict, dm: bool = True) -> SimpleNamespace:
    """A throw-away Hermes home with Kylie only. chats: (pid, session, tty); info: pane -> herdr's process-info answer
    (a pane missing from it makes herdr fail for that pane); every chat process started an hour ago."""
    root = Path(tempfile.mkdtemp(prefix="acd-clarity-"))
    home = root / "profiles" / KYLIE
    write_sessions(home / "state.db", now, [
        S("s-k-window", "cli", "Plan the week", last=-600),
        S("s-k-window2", "cli", "Second window", last=-900),
        S("s-k-oneshot", "oneshot", "Kylie UI test run", last=-60),
        S("s-k-dm", "telegram", "Trip questions", last=-300, chat_type="dm"),
        S("s-k-closed", "cli", "Fix the printer", last=-3 * DAY, ended="cli_close")])
    lease(home, now, *((pid, sid, -H, "cli") for pid, sid, _tty in chats))
    for pid, sid, tty in chats:
        if tty not in HS.NO_TTY:
            crumb(home, tty, sid, now - H + 5)
    routes(root, now, [(LIVE, "agent:assistant:telegram:dm:1001", "s-k-dm")] if dm else [])
    board(root, [], [])
    procs = {pid: (tty, now - H - 1) for pid, _sid, tty in chats}
    for pane, answer in info.items():                    # each pane's shell sits on the pane's own terminal
        procs[answer["shell_pid"]] = (answer.pop("_tty"), now - 2 * DAY)
    asked = []

    def fake_ps(pids: list) -> dict:
        return {p: procs[p] for p in pids if p in procs}

    def fake_process_info(pane: str) -> dict:
        asked.append(pane)
        if pane not in info:
            raise RuntimeError("herdr could not say what runs in " + pane)
        return dict(info[pane])

    def picture(pane_procs=fake_process_info, pane_list=None):
        listed = panes if pane_list is None else pane_list
        return HS.views(root, [KYLIE], NAMES, panes=lambda: listed, procs=fake_ps, now=now,
                        pane_procs=pane_procs)[KYLIE]
    return SimpleNamespace(root=root, now=now, picture=picture, ps=fake_ps, process_info=fake_process_info,
                           asked=asked)


def pane_info(group: int, pids: tuple, shell: int, tty: str) -> dict:
    """herdr's `pane process-info` answer, in its own shape (plus the shell's tty for the fake ps)."""
    return {"pane_id": "x", "foreground_process_group_id": group, "shell_pid": shell, "_tty": tty,
            "foreground_processes": [{"pid": p, "name": "python3.14", "argv0": "python3"} for p in pids]}


def window_and_oneshot(now: float, oneshot_tty: str = "ttys052", **more) -> SimpleNamespace:
    """Kylie's window (pid 5101 on ttys051) plus her own one-shot test run (pid 5190) of the same profile."""
    return kylie_world(now, chats=[(5101, "s-k-window", "ttys051"), (5190, "s-k-oneshot", oneshot_tty)],
                       panes=[WINDOW_PANE, OTHER_PANE], info={"wK:p1": pane_info(5101, (5101, 5102), 3001, "ttys051")},
                       **more)


# ---- 1. one window + one extra one-shot chat ------------------------------------------------------------------------
class OneWindowAndAOneShotRun(unittest.TestCase):
    def setUp(self):
        self.now = time.time()

    def check_window_is_home(self, v):
        self.assertEqual(v.window, HS.ATTACHED, v.window_why)
        self.assertEqual(v.home.id, "s-k-window", "home is the window's own session, never the one-shot run's")
        self.assertEqual(v.window_session.id, "s-k-window")
        held = {h.session.id: h.why for h in v.held}
        self.assertEqual(held.get("s-k-oneshot"), "another terminal chat is open on it")
        self.assertNotIn("s-k-oneshot", {s.session.id for s in v.strays})
        self.assertNotEqual(HS.cell_words(v)[1], "window ?")
        self.assertIn("1 more terminal chat of Kylie is open", v.window_why)
        self.assertIn('"Kylie UI test run"', v.window_why)
        self.assertIn("not the window", v.window_why)

    def test_a_one_shot_run_in_another_terminal_does_not_make_the_window_unknown(self):
        hw = window_and_oneshot(self.now)
        v = hw.picture()
        self.check_window_is_home(v)
        self.assertIn("Kylie's window (wK:p1)", v.window_why)
        self.assertIn("it is the program the pane runs", v.window_why)
        self.assertEqual(v.status, HS.RED, "Telegram is still on another session: red, for the right reason")
        self.assertEqual(HS.cell_words(v), ("TG separate · 2 strays", "TG separate"))   # the printer, the 2nd window's
        self.assertEqual(hw.asked, ["wK:p1"], "herdr is asked once, only about Kylie's own window")

    def test_a_one_shot_run_started_inside_the_window_shares_its_terminal_and_the_program_still_wins(self):
        hw = window_and_oneshot(self.now, oneshot_tty="ttys051")      # same tty, a child of the window's shell
        self.check_window_is_home(hw.picture())

    def test_a_headless_one_shot_run_is_never_the_window(self):
        hw = window_and_oneshot(self.now, oneshot_tty="??")
        self.check_window_is_home(hw.picture())

    def test_the_panes_terminal_alone_is_enough_when_the_program_is_not_listed(self):
        hw = kylie_world(self.now, chats=[(5101, "s-k-window", "ttys051"), (5190, "s-k-oneshot", "??")],
                         panes=[WINDOW_PANE], info={"wK:p1": pane_info(7777, (7777,), 3001, "ttys051")})
        v = hw.picture()
        self.check_window_is_home(v)
        self.assertIn("it is on the pane's terminal", v.window_why)

    def test_herdrs_own_session_report_for_the_pane_is_not_believed(self):
        v = window_and_oneshot(self.now).picture()
        self.assertEqual(WINDOW_PANE["agent_session"]["value"], "s-k-oneshot")
        self.assertNotEqual(v.home.id, "s-k-oneshot")

    def test_when_herdr_cannot_say_what_runs_in_the_window_the_headless_run_is_still_left_out(self):
        hw = kylie_world(self.now, chats=[(5101, "s-k-window", "ttys051"), (5190, "s-k-oneshot", "??")],
                         panes=[WINDOW_PANE], info={})                      # herdr fails for wK:p1
        self.check_window_is_home(hw.picture())

    def test_when_herdr_cannot_say_and_both_have_a_terminal_it_does_not_guess(self):
        hw = kylie_world(self.now, chats=[(5101, "s-k-window", "ttys051"), (5190, "s-k-oneshot", "ttys052")],
                         panes=[WINDOW_PANE], info={})
        v = hw.picture()
        self.assertEqual((v.window, v.home), (HS.UNKNOWN, None))
        self.assertIn("2 terminal chats of Kylie are open and the desk could not see which one runs in the window",
                      v.window_why)

    def test_the_command_line_report_says_the_same(self):
        hw = window_and_oneshot(self.now)
        text = HS.report({KYLIE: hw.picture()}, self.now)
        self.assertIn('in use: "Kylie UI test run" (s-k-oneshot): another terminal chat is open on it', text)
        self.assertIn("window: attached", text)


# ---- 2. two real windows --------------------------------------------------------------------------------------------
class TwoRealWindows(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.hw = kylie_world(self.now, chats=[(5101, "s-k-window", "ttys051"), (5201, "s-k-window2", "ttys061")],
                              panes=[WINDOW_PANE, SECOND_PANE],
                              info={"wK:p1": pane_info(5101, (5101,), 3001, "ttys051"),
                                    "wK:p2": pane_info(5201, (5201,), 3002, "ttys061")})
        self.v = self.hw.picture()

    def test_two_windows_each_on_its_own_session_are_said_and_not_guessed(self):
        v = self.v
        self.assertEqual((v.window, v.home, v.status), (HS.UNKNOWN, None, HS.YELLOW))
        self.assertIn('2 windows of Kylie are open, each on its own session (wK:p1 on "Plan the week"; '
                      'wK:p2 on "Second window")', v.window_why)
        self.assertIn("cannot tell which one voice lands in", v.window_why)
        self.assertEqual(HS.cell_words(v)[1], "window ?")

    def test_a_the_telegram_part_says_one_thing(self):
        v = self.v
        self.assertEqual(v.telegram, HS.NOT_COMPARED)
        self.assertEqual(v.line(), "home session: none yet | window: unknown | Telegram: not compared | strays: 1")
        said = " ".join(HS.detail(v))
        self.assertNotIn("no Telegram private chat", said, "it has one: the next sentence names it")
        self.assertNotIn("Telegram: unknown", said)
        self.assertIn('Kylie\'s Telegram private chat is on "Trip questions"', said)
        self.assertIn("the Telegram private chat is not taken for home while a window is open", v.home_why)

    def test_the_wiring_view_names_both_windows(self):
        _st, words = WR.voice_path("Kylie", self.v, None, "window", False)
        self.assertIn("2 windows of Kylie are open", words)


# ---- 3. no window ---------------------------------------------------------------------------------------------------
class NoWindow(unittest.TestCase):
    def setUp(self):
        self.now = time.time()

    def test_a_one_shot_run_with_no_window_is_not_a_window_and_telegram_is_home(self):
        hw = kylie_world(self.now, chats=[(5190, "s-k-oneshot", "ttys052")], panes=[OTHER_PANE], info={})
        v = hw.picture()
        self.assertEqual((v.window, v.telegram, v.home.id), (HS.NOT_OPEN, HS.ATTACHED, "s-k-dm"))
        self.assertIn("Kylie has no terminal window open", v.window_why)
        self.assertIn("1 more terminal chat of Kylie is open", v.window_why)
        self.assertIn("not a window", v.window_why)
        self.assertEqual({h.session.id: h.why for h in v.held}.get("s-k-oneshot"), "another terminal chat is open on it")
        self.assertEqual(HS.cell_words(v)[1], "TG only")
        self.assertEqual(hw.asked, [], "no window pane: herdr is not asked what runs in one")

    def test_no_window_and_no_private_chat_says_exactly_that(self):
        hw = kylie_world(self.now, chats=[], panes=[], info={}, dm=False)
        v = hw.picture()
        self.assertEqual((v.window, v.telegram, v.home), (HS.NOT_OPEN, HS.NO_DM, None))
        self.assertEqual(v.home_why, "Kylie has no home session yet: no window is open and Kylie has no Telegram "
                                     "private chat")

    def test_a_window_pane_with_no_live_chat_in_it_is_unknown_not_the_one_shot(self):
        hw = kylie_world(self.now, chats=[(5190, "s-k-oneshot", "ttys052")], panes=[WINDOW_PANE],
                         info={"wK:p1": pane_info(6001, (6001,), 3001, "ttys051")})
        v = hw.picture()
        self.assertEqual((v.window, v.home), (HS.UNKNOWN, None))
        self.assertIn("none of the 1 live terminal chat of Kylie runs in it", v.window_why)


# ---- herdr's real command: read-only, in its own shape ---------------------------------------------------------------
class HerdrsOwnAnswer(unittest.TestCase):
    def fake_herdr(self, answer: dict, code: int = 0) -> tuple[str, Path]:
        d = Path(tempfile.mkdtemp(prefix="acd-herdr-"))
        log = d / "argv.txt"
        exe = d / "herdr"
        exe.write_text("#!/bin/sh\n"
                       f"printf '%s\\n' \"$*\" >> '{log}'\n"
                       f"cat <<'EOF'\n{json.dumps(answer)}\nEOF\n"
                       f"exit {code}\n", encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
        return str(exe), log

    def test_it_asks_only_pane_process_info_and_reads_the_answer(self):
        info = {"foreground_process_group_id": 5101, "pane_id": "wK:p1", "shell_pid": os.getpid(),
                "foreground_processes": [{"pid": 5101, "name": "python3.14"}, {"pid": 5102, "name": "python3.14"}]}
        exe, log = self.fake_herdr({"id": "cli:pane:process_info", "result": {"process_info": info}})
        got = HS.herdr_proc_reader(exe)("wK:p1")
        self.assertEqual(log.read_text(encoding="utf-8").split(), ["pane", "process-info", "--pane", "wK:p1"])
        proc = HS.pane_proc("wK:p1", got, HS.real_procs)
        self.assertEqual((proc.group, proc.pids), (5101, frozenset({5101, 5102})))

    def test_a_pane_herdr_does_not_know_is_a_plain_error(self):
        exe, _log = self.fake_herdr({"error": {"code": "pane_not_found"}}, code=1)
        with self.assertRaises(RuntimeError) as e:
            HS.herdr_proc_reader(exe)("wK:p9")
        self.assertIn("could not say what runs in wK:p9", str(e.exception))
        with self.assertRaises(RuntimeError):
            HS.herdr_proc_reader(None)("wK:p1")


# ---- (b) every voice difference is written out; (c) which watcher ------------------------------------------------------
TWO = ("Kylie (assistant) voice.silence_duration (line 113): is 4.5, agents.toml says 3.0",
       "Kylie (assistant) voice.silence_threshold (line 114): is 150, agents.toml says 200")


def drift_world(lines: tuple = TWO):
    w = F.with_grid(F.edit_world())
    Light = SimpleNamespace

    def lights(_grid):
        return [Light(ok=True, label="voice engine OK", detail=""),
                Light(ok=None, label="watcher not running", detail="its check job is not loaded")]
    w.paths = dataclasses.replace(w.paths, lights=lights,
                                  voice_check=lambda: D.VoiceCheck(False, 40, 9, ("Kylie",), tuple(lines)))
    return w


class TheTopStrip(unittest.TestCase):
    def drift_line(self, snap) -> str:
        return next(x.text for x in snap.warnings if "agents.toml" in x.text)

    def test_b_every_difference_is_written_out(self):
        text = self.drift_line(F.edit_collect(drift_world()))
        self.assertTrue(text.startswith("2 voice settings differ from agents.toml (Kylie): "), text)
        for line in TWO:
            self.assertIn(line, text)
        self.assertNotIn("…", text)

    def test_b_a_very_long_list_says_how_many_more(self):
        many = tuple(f"Kylie (assistant) voice.knob{i} (line {i}): is {i}, agents.toml says 0" for i in range(11))
        text = self.drift_line(F.edit_collect(drift_world(many)))
        for line in many[:D.DRIFT_SHOWN]:
            self.assertIn(line, text)
        self.assertIn(f"; and {11 - D.DRIFT_SHOWN} more.", text)

    def test_c_the_watcher_says_which_one_and_what_it_means(self):
        said = acd.systems_text(F.edit_collect(drift_world())).plain
        self.assertIn("● voice watcher not running: nothing repairs voice settings", said)
        self.assertNotIn("Voice Desk watcher not running", said)
        self.assertEqual(acd.voice_watcher_words("WATCHER PAUSED (p on the desk resumes)"),
                         "voice watcher paused: nothing repairs voice settings")
        self.assertEqual(acd.voice_watcher_words("watcher OK (checked 3 min ago)"), "voice watcher OK (checked 3 min ago)")


# ---- the real desk, driven headless -----------------------------------------------------------------------------------
class TheDeskOnScreen(unittest.IsolatedAsyncioTestCase):
    async def test_the_desk_shows_kylies_window_as_home_with_her_test_run_open_and_the_top_strip_in_full(self):
        from tests.test_acd_round3 import keep, screen_lines, strip
        from tests.test_acd_table import make_app, show, text_of
        w = drift_world()
        hw = window_and_oneshot(w.now)

        def homes(profiles, names, now):
            return HS.views(hw.root, [p for p in profiles if p == KYLIE], names, panes=lambda: [WINDOW_PANE],
                            procs=hw.ps, now=now, pane_procs=hw.process_info)
        w.paths = dataclasses.replace(w.paths, homes=homes)
        before, hbefore = F.tree_hashes(w.root), F.tree_hashes(hw.root)
        app = make_app(w)
        async with app.run_test(size=(200, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            top = " ".join(text_of(app, "#warnings").split())
            for line in TWO:                                       # every difference, nothing cut
                self.assertIn(line, top)
            systems = " ".join(text_of(app, "#systems").split())
            self.assertIn("voice watcher not running: nothing repairs voice settings", systems)
            screen = app.screen
            self.assertTrue(screen.go("home", "Kylie"))
            screen.show_strip()
            await pilot.pause()
            row, col, cell = screen.at()
            self.assertEqual((row.key, col.name), ("home", "Kylie"))
            self.assertNotIn("window ?", cell.words)
            said = strip(app)
            self.assertIn('Kylie, Home session: "Plan the week" | window: attached', said)
            drawn = "\n".join(screen_lines(app))
            self.assertNotIn("window ?", drawn)
            keep("desk_clarity_kylie_200x60", app)
            await pilot.press("w")                                 # the session wiring view: what uses each session
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.WiringPopup)
            wiring = " ".join("\n".join(screen_lines(app)).split())
            self.assertIn('"Plan the week" · the window holds it; voice goes here', wiring)
            self.assertIn('"Kylie UI test run" · another terminal chat is open on it', wiring)
            await pilot.press("escape")
            await pilot.pause()
        # and in a narrow desk the top strip wraps the two differences instead of cutting the second
        app = make_app(w)
        async with app.run_test(size=(100, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            top = " ".join(text_of(app, "#warnings").split())
            for line in TWO:
                self.assertIn(line, top)
            drawn = " ".join("\n".join(screen_lines(app)).split())
            self.assertIn("agents.toml says 3.0; Kylie (assistant) voice.silence_threshold", drawn)
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing")
        self.assertEqual(F.tree_hashes(hw.root), hbefore, "Hermes' (fake) files are untouched")


if __name__ == "__main__":
    unittest.main()
