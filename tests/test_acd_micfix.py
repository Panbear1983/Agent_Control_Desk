"""Offline tests: the repair key for a window whose microphone is stuck (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-25-acd-stuck-mic-repair.md).

    1. when it is offered   "mic-stuck" twice in a row, or the window's own Hermes log says "mic unavailable" / "did
                            not open within", counted only since that window started and since its last good recording;
                            the voice check marks it red and remembers it in its file
    2. what is typed        the input line's unsent text told from Hermes' grey italic hint; the resume line Hermes
                            prints; a shell prompt
    3. the repair           a FAKE herdr window with a fake Hermes program in it: idle -> /quit, wait, the printed
                            resume line, back on the same session; busy, unsent typing, a turn lease, never exits,
                            a different session, no voice bar, two windows: each stops and says so, and the dry run
                            presses nothing
    4. the desk             a headless desk shows the red cell, the m key, the plain-English box and the dry run; an
                            armed desk with fake hands runs it; nothing is written in the desk's files

Made-up names, panes, session ids and log lines only. No test reaches a real window: every hand is a fake that
records what it was asked to do.

    .venv/bin/python -m unittest tests.test_acd_micfix -v
"""
import dataclasses
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402
from tests.test_acd_home_session import desk_world  # noqa: E402
from tests.test_acd_voicewatch import log_of, probe  # noqa: E402

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_micfix as MF  # noqa: E402
import acd_voicewatch as VW  # noqa: E402

RULE = "─" * 40
PH = "\x1b[0m\x1b[38;5;116m🎤 \x1b[0m\x1b[3m\x1b[38;5;26mtype or Ctrl+B to record\x1b[0m"     # as herdr read it live


def screen(input_row: str = PH, bar: str = " 🎤 Ctrl+B", rule: str = RULE, above: str = "") -> str:
    """The bottom of a modern Hermes window (seen live 2026-11-25 in Kylie's window): the input box's rule, the input
    line, the narrow voice bar and the stats row."""
    return (above + "Voice mode enabled (TTS enabled)\n  Ctrl+B to start/stop recording\n"
            + rule + "\n" + input_row + "\n" + (bar + "\n" if bar else "") + " ☤ agy-opus · 2h 33m\n")


IDLE = screen()
TYPED = screen("\x1b[0m\x1b[38;5;116m🎤 \x1b[0mplease also check the printer")
BUSY = screen("\x1b[3mtype to redirect this turn\x1b[0m", rule="── ⠹ Working… · 3s " + "─" * 20)
NO_BAR = screen("\x1b[0m❯ \x1b[0m", bar="")
PROMPT = "peter@Mac Hermes_Telegram_Bridge % \n"
SHELL = ("\nResume this session with:\n  hermes --resume {sid} -p assistant\n  hermes -c \"{title}\" -p assistant\n\n"
         "Session:        {sid}\nTitle:          {title}\nDuration:       2h 33m\n\n" + PROMPT)
STARTING = "peter@Mac Hermes_Telegram_Bridge % hermes -c \"Plan the week\" -p assistant\n  Loading Hermes…\n"


def plain(text: str) -> str:
    return MF._ANSI.sub("", text)


class FakeWindow:
    """ONE herdr pane with a fake Hermes program in it, on a fake clock. It records every line typed into it; it can
    take a turn, hold unsent typing, refuse to close, or come back on another session."""

    def __init__(self, *, now_screen=IDLE, exits=True, quit_after=20.0, back_after=15.0, back_on=None, voice_back=True,
                 title="Plan the week", printed=True, panes=None, turning=False, chats=None, prompt_after_exit=True):
        self.t = 0.0
        self.typed = []
        self.now_screen, self.exits, self.quit_after, self.back_after = now_screen, exits, quit_after, back_after
        self.back_on, self.voice_back, self.session_name, self.printed = back_on, voice_back, title, printed
        self.panes = [("wH:pT", "title")] if panes is None else panes
        self.turning_now, self.extra_chats, self.prompt_after_exit = turning, chats, prompt_after_exit
        self.quit_at = self.start_at = None

    # the fake world's phase at the fake time
    def phase(self) -> str:
        if self.start_at is not None:
            return "back" if self.t >= self.start_at + self.back_after else "starting"
        if self.quit_at is not None and self.exits and self.t >= self.quit_at + self.quit_after:
            return "shell"
        return "hermes"

    def hands(self) -> MF.Hands:
        return MF.Hands(find_all=lambda p: list(self.panes) if p == "assistant" else [],
                        screen=lambda pane: plain(self.read()), screen_ansi=lambda pane: self.read(),
                        title=self.title, type_line=self.type_line, chats=self.chats, alive=self.alive,
                        session_title=lambda p, sid: {"s-home": self.session_name}.get(sid),
                        turning=lambda p, sid: self.turning_now, sleep=self.sleep, clock=lambda: self.t)

    def sleep(self, s: float) -> None:
        self.t += s

    def read(self) -> str:
        ph = self.phase()
        if ph == "hermes":
            return self.now_screen
        if ph == "shell":
            text = SHELL.format(sid="s-home", title=self.session_name) if self.printed else "\n" + PROMPT
            return text if self.prompt_after_exit else text.replace(PROMPT, "")
        if ph == "starting":
            return STARTING
        return IDLE if self.voice_back else NO_BAR

    def title(self, pane: str) -> str:
        return {"hermes": "Hermes — assistant", "shell": "zsh", "starting": "hermes", "back": "Hermes — assistant"}[
            self.phase()]

    def chats(self, profile: str) -> list:
        ph = self.phase()
        if self.extra_chats is not None:
            return list(self.extra_chats)
        if ph == "hermes":
            return [MF.Chat(4101, "s-home", 100.0)]
        if ph == "back":
            return [MF.Chat(5202, self.back_on or "s-home", self.start_at + 2)]
        return []

    def alive(self, pid: int) -> bool:
        return pid == 4101 and self.phase() == "hermes"

    def type_line(self, pane: str, text: str) -> None:
        self.typed.append((pane, text))
        if text == "/quit" and self.phase() == "hermes":
            self.quit_at = self.t
        elif text.startswith("hermes ") and self.phase() == "shell":
            self.start_at = self.t


# ---- 1. when the repair is offered ----------------------------------------------------------------------------------
def tries(*spec):
    """(seconds, ok, result) -> Attempts."""
    return [VW.Attempt(at, ok, result, took="● REC at 0.2 s, microphone not open 12.4 s after Ctrl+B" if
                       result == "mic-stuck" else "") for at, ok, result in spec]


def hlog(*lines):
    """Hermes log lines: (epoch seconds, message)."""
    return "".join(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at)) + f",040 WARNING {msg}\n" for at, msg in lines)


class WhenItIsOffered(unittest.TestCase):
    T = 1_800_000_000.0

    def test_two_mic_stuck_in_a_row_offer_it_one_does_not(self):
        two = tries((self.T + 10, False, "mic-stuck"), (self.T + 20, False, "mic-stuck"))
        said = MF.offer(two, "", 0.0, "Kylie")
        self.assertIn('"hello Kylie" ended mic-stuck 2 times in a row', said)
        self.assertIn("microphone not open 12.4 s after Ctrl+B", said)
        self.assertEqual(MF.offer(two[:1], "", 0.0, "Kylie"), "")
        mixed = tries((self.T + 10, False, "mic-stuck"), (self.T + 15, False, "no-rec"), (self.T + 20, False, "mic-stuck"))
        self.assertEqual(MF.offer(mixed, "", 0.0, "Kylie"), "", "in a row")
        waiting = two + tries((self.T + 30, None, "busy, waiting"))
        self.assertTrue(MF.offer(waiting, "", 0.0, "Kylie"), "a busy wait counts neither way")

    def test_a_good_recording_or_a_restarted_window_clears_it(self):
        two = tries((self.T + 10, False, "mic-stuck"), (self.T + 20, False, "mic-stuck"))
        self.assertEqual(MF.offer(two + tries((self.T + 30, True, "listening")), "", 0.0, "Kylie"), "")
        self.assertEqual(MF.offer(two, "", self.T + 25, "Kylie"), "", "the window started after both: a new program")

    def test_the_windows_own_log_since_it_started(self):
        log = hlog((self.T + 50, "tools.voice_mode: Audio input stream did not open within 5.0s"),
                   (self.T + 50, "cli: voice: mic unavailable: the microphone did not open within 5s (the audio "
                                 "driver is still busy with the previous stream); try again"),
                   (self.T + 99, "cli: voice: mic unavailable: an earlier attempt to open the microphone is still "
                                 "stuck in the audio driver"),
                   (self.T + 60, "gateway.run: inbound message: msg='still stuck?'"))
        said = MF.offer([], log, self.T, "Kylie")
        self.assertIn("Kylie's window logged at", said)
        self.assertIn('"an earlier attempt to open the microphone is still stuck in the audio driver"', said)
        self.assertIn("(2 times since the window started)", said, "one failure logged twice in one second is one")
        self.assertEqual(MF.offer([], log, self.T + 100, "Kylie"), "", "lines from before the window started")
        self.assertEqual(MF.offer([], log, 0.0, "Kylie"), "", "window start not known: an old line is not trusted")
        self.assertEqual(MF.offer(tries((self.T + 120, True, "listening")), log, self.T, "Kylie"), "",
                         "it recorded fine since")

    def test_the_voice_check_marks_it_red_and_remembers_it(self):
        now = time.time()
        log = [(9000, "Voice Desk listener starting (pid 11)"),
               (700, "switchboard: Kylie (wH:pT) start: ● REC at 0.2 s, microphone not open 12.4 s after Ctrl+B"),
               (699, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)"),
               (300, "switchboard: Kylie (wH:pT) start: ● REC at 0.3 s, microphone not open 12.1 s after Ctrl+B"),
               (299, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)")]
        p = probe(now, log=log)
        w = VW.check(p)
        k = w.agent("assistant")
        self.assertEqual((k.status, k.streak), (VW.RED, 2), "red at two, before the usual three")
        self.assertIn("Kylie's microphone is stuck inside its window (wH:pT)", k.why)
        self.assertIn("m on Kylie's column restarts that window on its home session", k.why)
        self.assertIn("mic-stuck 2 times in a row", k.repair)
        self.assertIn("micstuck:assistant", VW.red_keys(w))
        self.assertEqual(w.agent("orchestrator").repair, "")
        path = Path(tempfile.mkdtemp(prefix="acd-mf-")) / "voicewatch.json"
        sent = []
        VW.step(p, path, lambda t, x: sent.append(x))
        self.assertEqual(VW.read(path).agent("assistant").repair, k.repair, "kept in the file")
        self.assertIn("Kylie's microphone is stuck in its window; the desk can restart the window (m)", sent[0])
        self.assertEqual(VW.repair_offer(VW.view(path, now + 10), "assistant"), k.repair)
        self.assertEqual(VW.repair_offer(VW.view(path, now + VW.STALE_SEC + 1), "assistant"), "",
                         "a stale check's offer is not shown as now")
        old = json.loads(path.read_text(encoding="utf-8"))
        for a in old["agents"]:
            a.pop("repair")
        path.write_text(json.dumps(old), encoding="utf-8")
        self.assertEqual(VW.read(path).agent("assistant").repair, "", "a file from before this card still reads")

    def test_a_closed_or_unreadable_window_is_not_offered_and_a_window_start_clears_it(self):
        now = time.time()
        log = [(9000, "Voice Desk listener starting (pid 11)"),
               (699, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)"),
               (299, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)")]
        self.assertEqual(VW.check(probe(now, log=log, states={"wH:pT": "gone"})).agent("assistant").repair, "")
        self.assertEqual(VW.check(probe(now, log=log, panes={})).agent("assistant").repair, "")
        p = probe(now, log=log)
        p.window_since = lambda profile: now - 100              # restarted after both attempts
        self.assertEqual(VW.check(p).agent("assistant").repair, "")
        p = probe(now, log=[])
        p.window_since = lambda profile: now - 3600
        p.hermes_log = lambda profile: hlog((now - 60, "cli: voice: mic unavailable: stuck")) if profile == \
            "assistant" else ""
        self.assertIn("Kylie's window logged at", VW.check(p).agent("assistant").repair)


# ---- 2. what the window shows ---------------------------------------------------------------------------------------
class WhatTheWindowShows(unittest.TestCase):
    def test_unsent_typing_is_told_from_the_hint(self):
        self.assertEqual(MF.unsent(IDLE), "", "the grey italic hint is not typing")
        self.assertEqual(MF.unsent(TYPED), "please also check the printer")
        self.assertEqual(MF.unsent(screen("\x1b[0m❯ \x1b[0m")), "", "an empty classic prompt")
        self.assertEqual(MF.unsent(plain(IDLE)), "", "no colours: Hermes' own hint words")
        self.assertEqual(MF.unsent(plain(TYPED)), "please also check the printer", "no colours, typed text")
        self.assertEqual(MF.unsent(plain(screen("🎤 Ctrl+S to restore: draft one"))), "", "the stash hint")
        self.assertIsNone(MF.unsent("just some scrollback\nwith no input box\n"), "cannot tell")
        self.assertIsNone(MF.unsent(None))

    def test_the_resume_line_hermes_printed(self):
        text = SHELL.format(sid="s-home", title="Plan the week")
        self.assertEqual(MF.printed_resume(text), ("s-home", "Plan the week", "assistant"))
        self.assertEqual(MF.printed_resume("  hermes --resume s-x -p assistant\n"), ("s-x", "", "assistant"))
        older = SHELL.format(sid="s-old", title="Old") + "hermes\n" + "  hermes --resume s-new -p assistant\n"
        self.assertEqual(MF.printed_resume(older)[:2], ("s-new", ""), "the newest exit line wins")
        self.assertEqual(MF.printed_resume(""), ("", "", ""))

    def test_a_shell_prompt_and_not_a_hermes_window(self):
        self.assertTrue(MF.at_shell(SHELL.format(sid="s", title="t")))
        self.assertTrue(MF.at_shell("Mac:~ peter$ \n"))
        self.assertFalse(MF.at_shell(plain(IDLE)))
        self.assertFalse(MF.at_shell(plain(BUSY)))
        self.assertFalse(MF.at_shell(""))


# ---- 3. the repair --------------------------------------------------------------------------------------------------
class TheRepair(unittest.TestCase):
    def run_it(self, win: FakeWindow, dry: bool = False):
        log = Path(tempfile.mkdtemp(prefix="acd-mf-")) / "micfix.log"
        seen = []
        out = MF.Repair(win.hands(), log_path=log, on_step=seen.append).run("assistant", "Kylie", dry=dry)
        return out, log, seen

    def test_an_idle_window_is_restarted_on_the_same_session(self):
        win = FakeWindow()
        out, log, seen = self.run_it(win)
        self.assertTrue(out.ok, out.steps)
        self.assertEqual(win.typed, [("wH:pT", "/quit"), ("wH:pT", 'hermes -c "Plan the week" -p assistant')],
                         "exactly the hand steps, nothing else")
        self.assertIn("same session (s-home \"Plan the week\")", out.said)
        written = log.read_text(encoding="utf-8")
        for words in ("assistant: Checked: window wH:pT holds Kylie's Hermes program (4101)", "Typed /quit and Enter.",
                      "Hermes closed after 2", "Typed hermes -c \"Plan the week\" -p assistant (from the resume line "
                      "Hermes printed)", "Back after", "Same session s-home"):
            self.assertIn(words, written)
        self.assertEqual(seen, out.steps, "each step is said on screen as it is logged")

    def test_a_running_turn_is_refused_and_nothing_is_pressed(self):
        for win, words in ((FakeWindow(now_screen=BUSY), "Kylie's window is not idle: a turn is running in it"),
                           (FakeWindow(turning=True), "a turn is running in Kylie's session right now"),
                           (FakeWindow(now_screen=screen(bar=" ● REC")), "it is recording right now")):
            out, log, _ = self.run_it(win)
            self.assertFalse(out.ok)
            self.assertIn(words, out.said)
            self.assertEqual(win.typed, [], words)
            self.assertIn("Nothing was pressed or typed", log.read_text(encoding="utf-8"))

    def test_unsent_typing_is_refused_and_said(self):
        win = FakeWindow(now_screen=TYPED)
        out, _, _ = self.run_it(win)
        self.assertEqual(win.typed, [])
        self.assertIn("something is typed in Kylie's window and not sent (\"please also check the printer\")", out.said)
        self.assertIn("a restart would lose it", out.said)

    def test_a_program_that_never_exits_is_left_alone_after_a_minute(self):
        win = FakeWindow(exits=False)
        out, log, _ = self.run_it(win)
        self.assertFalse(out.ok)
        self.assertTrue(out.went)
        self.assertEqual(win.typed, [("wH:pT", "/quit")], "nothing after /quit: no kill, no Ctrl+C, no second try")
        self.assertIn(f"Hermes is still running {MF.QUIT_WAIT_SEC} s after /quit", out.said)
        self.assertGreaterEqual(win.t, MF.QUIT_WAIT_SEC)
        self.assertIn("Nothing was killed", log.read_text(encoding="utf-8"))
        win2 = FakeWindow(prompt_after_exit=False, printed=False)
        out2, _, _ = self.run_it(win2)
        self.assertIn("Hermes ended but no shell prompt showed", out2.said)
        self.assertEqual(win2.typed, [("wH:pT", "/quit")])

    def test_a_different_session_is_said_and_nothing_else_is_done(self):
        win = FakeWindow(back_on="s-other")
        out, _, _ = self.run_it(win)
        self.assertFalse(out.ok)
        self.assertIn("on a different session (s-other, not s-home)", out.said)
        self.assertIn("Nothing was archived or changed", out.said)
        self.assertEqual(len(win.typed), 2)

    def test_back_without_the_voice_bar_is_not_called_done(self):
        win = FakeWindow(voice_back=False)
        out, _, _ = self.run_it(win)
        self.assertFalse(out.ok)
        self.assertIn("did not come back", out.said)
        self.assertIn("no the voice bar", out.said)
        self.assertEqual(len(win.typed), 2)

    def test_which_window_two_or_only_a_label_is_refused(self):
        for panes, words in (([("wH:pT", "title"), ("wV:p9", "title+")], "2 windows are titled for Kylie"),
                             ([("wH:pP", "label")], "a pane only labelled for Kylie is not enough"),
                             ([], 'no window titled "Hermes — assistant" is open')):
            win = FakeWindow(panes=panes)
            out, _, _ = self.run_it(win)
            self.assertIn(words, out.said)
            self.assertEqual(win.typed, [])
        win = FakeWindow(chats=[MF.Chat(1, "a"), MF.Chat(2, "b")])
        out, _, _ = self.run_it(win)
        self.assertIn("2 terminal chats of Kylie are open", out.said)
        self.assertEqual(win.typed, [])

    def test_the_command_falls_back_to_the_session_record_and_is_quoted_when_it_must_be(self):
        win = FakeWindow(printed=False)
        out, _, _ = self.run_it(win)
        self.assertTrue(out.ok, out.steps)
        self.assertEqual(win.typed[1][1], 'hermes -c "Plan the week" -p assistant')
        self.assertIn("(from the session record)", out.steps[3])
        win = FakeWindow(title='Say "hi" $HOME', printed=False)
        out, _, _ = self.run_it(win)
        self.assertEqual(win.typed[1][1], "hermes -c 'Say \"hi\" $HOME' -p assistant", "never a shell expansion")
        win = FakeWindow(title="", printed=False)
        out, _, _ = self.run_it(win)
        self.assertEqual(win.typed[1][1], "hermes --resume s-home -p assistant")

    def test_the_dry_run_reads_and_presses_nothing(self):
        win = FakeWindow()
        out, log, seen = self.run_it(win, dry=True)
        self.assertTrue(out.dry)
        self.assertEqual(win.typed, [])
        self.assertFalse(log.exists(), "a dry run writes no log")
        self.assertEqual(seen, [], "and says no step as if done")
        self.assertEqual(len(out.steps), 6)
        self.assertIn("Right now it would go ahead: window wH:pT, Hermes program 4101, session s-home", out.steps[-1])
        win = FakeWindow(now_screen=TYPED)
        out, _, _ = self.run_it(win, dry=True)
        self.assertIn("Right now it would stop at step 1: something is typed", out.said)
        self.assertEqual(win.typed, [])

    def test_a_profile_name_that_is_not_safe_to_type_is_refused(self):
        win = FakeWindow()
        out = MF.Repair(win.hands()).run("assistant; rm -rf x", "Kylie")
        self.assertIn("not a profile name the desk can type safely", out.said)
        self.assertEqual(win.typed, [])


class TheRealHandsWithAFakeHerdr(unittest.TestCase):
    """real_hands() drives panes' own herdr calls; herdr is a fake that records every command."""

    def test_a_dry_run_only_reads_and_typing_is_send_text_then_enter(self):
        import panes
        sent = []
        listing = {"result": {"panes": [{"pane_id": "wH:pT", "terminal_title_stripped": "Hermes — assistant",
                                         "workspace_id": "wH"}]}}

        def fake_herdr(*args, timeout=5.0):
            sent.append(args)
            if args[:2] == ("pane", "list"):
                out = json.dumps(listing)
            elif args[:2] == ("pane", "get"):
                out = json.dumps({"result": {"pane": {"scroll": {"offset_from_bottom": 0}}}})
            elif args[:2] == ("pane", "read"):
                out = IDLE if "ansi" in args else plain(IDLE)
            else:
                out = ""
            return subprocess.CompletedProcess(["herdr", *args], 0, out, "")
        root = Path(tempfile.mkdtemp(prefix="acd-mf-"))
        with mock.patch.object(panes, "_herdr", fake_herdr), mock.patch.object(panes.time, "sleep", lambda s: None):
            hands = MF.real_hands(root)
            out = MF.Repair(hands).run("assistant", "Kylie", dry=True)
            self.assertIn("Right now it would stop at step 1: Hermes has no record of a live terminal chat", out.said)
            self.assertEqual({a[1] for a in sent} - {"list", "read", "get"}, set(), "a dry run only reads")
            sent.clear()
            hands.type_line("wH:pT", "/quit")
        self.assertEqual(sent, [("pane", "send-text", "wH:pT", "/quit"), ("pane", "send-keys", "wH:pT", "enter")],
                         "the one way the repair types: the text, then Enter. Never ctrl+c.")

    def test_nothing_but_the_desks_m_key_starts_a_repair(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("listener.py", "panes.py", "acd_voicewatch.py", "acd_data.py", "watcher.py", "acd_watch.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("Repair(", text, f"{name}: no automatic restart in this card")
            self.assertNotIn("real_hands", text, name)
        self.assertNotIn("ctrl+c", (root / "acd_micfix.py").read_text(encoding="utf-8").replace("Ctrl+C", ""))

    def test_the_real_window_start_and_log_readers_on_fake_files(self):
        root = Path(tempfile.mkdtemp(prefix="acd-mf-"))
        home = root / "profiles" / "assistant"
        (home / "runtime").mkdir(parents=True)
        (home / "logs").mkdir(parents=True)
        (home / "runtime" / "active_sessions.json").write_text(json.dumps({"entries": [
            {"pid": 4101, "session_id": "s-home", "process_start_time": 1000.0, "started_at": 1001.0,
             "surface": "cli"}]}), encoding="utf-8")
        self.assertEqual(MF.window_since(root, "assistant", procs=lambda pids: {4101: ("ttys041", 1000.0)}), 1000.0)
        self.assertEqual(MF.window_since(root, "assistant", procs=lambda pids: {}), 0.0, "the program is gone")
        self.assertEqual(MF.window_since(root, "nobody"), 0.0)
        (home / "logs" / "errors.log").write_text("2026-11-25 11:33:19,040 WARNING cli: voice: mic unavailable: x\n",
                                                  encoding="utf-8")
        self.assertIn("mic unavailable", MF.hermes_log(root, "assistant"))
        self.assertEqual(MF.hermes_log(root, "nobody"), "")


# ---- 4. the desk ----------------------------------------------------------------------------------------------------
STUCK_LOG = [(9000, "Voice Desk listener starting (pid 11)"),
             (700, "switchboard: Kylie (wH:pT) start: ● REC at 0.2 s, microphone not open 12.4 s after Ctrl+B"),
             (699, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)"),
             (300, "switchboard: Kylie (wH:pT) start: ● REC at 0.3 s, microphone not open 12.1 s after Ctrl+B"),
             (299, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)")]


def stuck_world(armed: bool = False):
    w, hw = desk_world()
    if armed:
        import acd_edit as E
        E.set_armed(w.edit, True)
    path = Path(tempfile.mkdtemp(prefix="acd-mf-")) / "voicewatch.json"
    VW.step(probe(w.now, log=STUCK_LOG), path, None)
    w.paths = dataclasses.replace(w.paths, voicewatch=lambda now: VW.view(path, now))
    return w, hw


class TheDeskCell(unittest.TestCase):
    def test_kylies_home_cell_is_red_with_the_key(self):
        w, _hw = stuck_world()
        snap = F.edit_collect(w)
        kylie, jarvis = F.agent(snap, "assistant"), F.agent(snap, "orchestrator")
        self.assertIn("mic-stuck 2 times in a row", kylie.mic_repair)
        self.assertEqual(jarvis.mic_repair, "")
        cell = acd.cell_at("home", kylie)
        self.assertEqual((cell.status, cell.words), (D.RED, "mic stuck · m restarts"))
        said = acd.strip_text(acd.Row("home", acd.HOME_ROW), kylie, cell, 400).plain.replace("\n", " ")
        self.assertIn("Red: Kylie's microphone is stuck inside its window", said)
        self.assertIn("m restarts the window on its home session, after asking", said)
        self.assertNotEqual(acd.cell_at("home", jarvis).words, cell.words)
        self.assertIn(acd.MIC_KEY, acd.keys_text(200, mic=True).plain.replace("\n", " "))
        self.assertNotIn(acd.MIC_KEY, acd.keys_text(200).plain.replace("\n", " "))


class TheDeskOnScreen(unittest.IsolatedAsyncioTestCase):
    async def walk(self, app, pilot, who="Kylie"):
        from tests.test_acd_table import show
        await pilot.pause()
        await show(app, pilot)
        screen = app.screen
        self.assertTrue(screen.go("home", who))
        screen.show_strip()
        await pilot.pause()
        await pilot.press("m")
        await pilot.pause()
        return screen

    async def test_unarmed_m_shows_the_box_and_a_dry_run_that_presses_nothing(self):
        from tests.test_acd_round3 import PROOF, keep, screen_lines, strip
        from tests.test_acd_table import make_app, show
        w, hw = stuck_world()
        before, hbefore = F.tree_hashes(w.root), F.tree_hashes(hw.root)
        win = FakeWindow()
        app = make_app(w, mic_hands=win.hands())
        async with app.run_test(size=(200, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            drawn = "\n".join(screen_lines(app))
            self.assertIn("mic stuck · m restarts", drawn)
            self.assertIn(acd.MIC_KEY, drawn, "the key is on the keys line while it is offered")
            self.assertIn("Voice check: Kylie's microphone is stuck inside its window (wH:pT)", drawn)
            app.screen.go("home", "Kylie")
            app.screen.show_strip()
            await pilot.pause()
            self.assertIn("Red: Kylie's microphone is stuck inside its window", strip(app))
            keep("micfix_cell_kylie_200x60", app)
            await pilot.press("m")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.NoticePopup)
            box = flat(app)
            for words in ("Restart Kylie's window on its home session? (dry run)",
                          "Kylie's window closes and reopens on the same conversation. Nothing in the conversation is "
                          "lost", "and not sent WOULD be lost", "nor while a turn is running",
                          "(never Ctrl+C)", "DRY RUN", "Y = yes, show the dry run (nothing is pressed)"):
                self.assertIn(words, box)
            if PROOF is not None:
                PROOF.mkdir(parents=True, exist_ok=True)
                (PROOF / "micfix_confirm_box_200x60.txt").write_text("\n".join(screen_lines(app)) + "\n",
                                                                     encoding="utf-8")
            await pilot.press("y")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.RepairPopup)
            dry = flat(app)
            self.assertIn("Dry run: the desk only reads; nothing is pressed or typed.", dry)
            self.assertIn("Right now it would go ahead: window wH:pT", dry)
            if PROOF is not None:
                (PROOF / "micfix_dry_run_200x60.txt").write_text("\n".join(screen_lines(app)) + "\n", encoding="utf-8")
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.TableScreen)
        self.assertEqual(win.typed, [], "the dry run typed nothing into the (fake) window")
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing")
        self.assertEqual(F.tree_hashes(hw.root), hbefore)

    async def test_armed_y_runs_it_on_the_fake_window_and_esc_says_no(self):
        from tests.test_acd_table import make_app
        w, _hw = stuck_world(armed=True)
        win = FakeWindow()
        app = make_app(w, mic_hands=win.hands(), launcher_armed=True)
        logdir = Path(tempfile.mkdtemp(prefix="acd-mf-"))
        with mock.patch.object(MF, "log_path", lambda: logdir / "micfix.log"):
            async with app.run_test(size=(200, 60)) as pilot:
                await self.walk(app, pilot)
                self.assertIsInstance(app.screen, acd.NoticePopup)
                self.assertIn("Y = yes, restart Kylie's window now", flat(app))
                await pilot.press("escape")
                await pilot.pause()
                self.assertEqual(win.typed, [], "Esc: nothing")
                await pilot.press("m")
                await pilot.pause()
                await pilot.press("y")
                await pilot.pause()
                await app.workers.wait_for_complete()
                await pilot.pause()
                shown = flat(app)
                self.assertIn("Restarting Kylie's window", shown)
                self.assertIn("Kylie's window was restarted on the same session", shown)
                self.assertEqual(app.mic_running, "")
        self.assertEqual([t for _, t in win.typed], ["/quit", 'hermes -c "Plan the week" -p assistant'])
        self.assertIn("Same session s-home", (logdir / "micfix.log").read_text(encoding="utf-8"))

    async def test_m_where_nothing_is_stuck_offers_nothing(self):
        from tests.test_acd_table import make_app
        w, _hw = stuck_world(armed=True)
        win = FakeWindow()
        app = make_app(w, mic_hands=win.hands(), launcher_armed=True)
        async with app.run_test(size=(200, 60)) as pilot:
            await self.walk(app, pilot, "Jarvis")
            self.assertIn("does not say Jarvis's microphone is stuck, so the desk offers no restart", flat(app))
            await pilot.press("enter")
            await pilot.pause()
        self.assertEqual(win.typed, [])

    async def test_a_test_desk_without_hands_never_reaches_a_window(self):
        from tests.test_acd_table import make_app
        w, _hw = stuck_world(armed=True)
        app = make_app(w, launcher_armed=True)
        self.assertIsNone(app.hands(), "a desk built with its own collector gets no real hands")
        async with app.run_test(size=(200, 60)) as pilot:
            await self.walk(app, pilot)
            await pilot.press("y")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertIn("This desk was not given a way to reach the windows", flat(app))


def flat(app) -> str:
    """The open box's own words (title, body, keys) as one line: wrapping and borders left out."""
    parts = [str(app.screen.query_one(f"#{x}").render()) for x in ("box-title", "box-text", "box-keys")]
    return " ".join(" ".join(parts).split())


if __name__ == "__main__":
    unittest.main()
