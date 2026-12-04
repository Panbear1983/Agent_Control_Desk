"""Offline tests: the persistent voice check, the session wiring view and "voice reaches" (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-25-acd-voice-watch-and-session-wiring.md).

    1. the voice check   per agent: window found and readable, voice bar, last "hello <agent>" and how long it took
                         (from the listener's own log lines); listener alive; microphone. Red for an unreadable window,
                         3 failed attempts in a row since the listener's last start, or no listener; ONE notification
                         per failure streak; the file the desk reads; the real switchboard read code driven by a FAKE
                         herdr (no key is ever sent)
    2. the wiring view   per agent: sessions still open (title, short id, full id on i), what the window holds, what
                         Telegram uses, "voice -> window pane -> session", "read at hh:mm"; drawn by a headless desk
    3. voice reaches     window (default) / background: the route table; a background turn through a FAKE hermes:
                         words on stdin, no --reasoning, the reply in the agent's own voice, SESSION_NOT_OWNED said as
                         "<name>'s session is open in a window I cannot read"

Made-up names, panes, session ids and log lines only. Nothing reads Peter's files, nothing presses a key in a window,
nothing sends a notification (a fake records it).

    .venv/bin/python -m unittest tests.test_acd_voicewatch -v
"""
import dataclasses
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402
from tests.test_acd_home_session import desk_world, hermes_world, picture  # noqa: E402

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_voicewatch as VW  # noqa: E402
import acd_wiring as WI  # noqa: E402
import voice_reach as VR  # noqa: E402

NAMES = {"assistant": "Kylie", "orchestrator": "Jarvis", "wanna-buffet": "Wanna Buffet", "tax_angel_esther": "Esther"}
IDLE = "──────────\n ❯ \n─────────\n 🎤 Voice mode | TTS on — Ctrl+B to record\n claude · 10K/1M\n"


def stamp(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def log_of(now: float, lines: list) -> str:
    """listener.log lines: (seconds before now, message)."""
    return "".join(f"{stamp(now - ago)} {msg}\n" for ago, msg in lines)


LOG = [  # an older listener: Kylie failed four times, Jarvis worked; then a restart; then Wanna Buffet waited and worked
    (9000, "Voice Desk listener starting (pid 11)"),
    (8000, "switchboard: Kylie (wH:pT) would not start voice (gone); read sources: recent: empty, detection: empty"),
    (7000, "heard (no-window): 'Hello, Kylie.'"),
    (6900, "switchboard: Kylie (wH:pT) would not start voice (gone); read sources: recent: empty"),
    (6000, "switchboard: Jarvis (wH:pR) start: recording 2.4 s after Ctrl+B (● REC at 0.9 s)"),
    (5999, "switchboard: Jarvis (wH:pR) is listening"),
    (5000, "switchboard: Kylie (wH:pT) start: no ● REC 30.1 s after Ctrl+B (pressed once)"),
    (4999, "switchboard: Kylie (wH:pT) would not start voice (no-rec)"),
    (4000, "switchboard: no open window for assistant"),
    (3000, "listener off"),
    (2900, "Voice Desk listener starting (pid 22)"),
    (2800, "ignored (2.0s): 'something said in the room'"),
    (2000, "switchboard: Wanna Buffet (wH:pP) is busy; mic opens when she is done"),
    (1990, "switchboard: Wanna Buffet (wH:pP) start: recording 1.2 s after Ctrl+B (● REC at 0.5 s)"),
    (1989, "switchboard: wH:pP is listening"),
    (1000, "switchboard: Esther (wH:pV) start: ● REC at 1.0 s, microphone not open 13.0 s after Ctrl+B"),
    (999, "switchboard: Esther (wH:pV) would not start voice (mic-stuck)"),
]


def probe(now: float, *, panes=None, states=None, log=None, status=None, herdr_ok=True, names=NAMES):
    """A fake Probe: panes = profile -> [(pane, how)], states = pane -> voice state."""
    panes = {"assistant": [("wH:pT", "title")], "orchestrator": [("wH:pR", "title")],
             "wanna-buffet": [("wH:pP", "label")], "tax_angel_esther": [("wH:pV", "title")]} if panes is None else panes
    states = {} if states is None else states

    def plist():
        if not herdr_ok:
            raise RuntimeError("herdr could not be asked (FileNotFoundError)")
        return []
    return VW.Probe(panes_list=plist, find_all=lambda p: panes.get(p, []),
                    look=lambda pane: (states.get(pane, "voice-idle"), IDLE),
                    read_report=lambda pane: "recent: used" if states.get(pane, "voice-idle") != "gone"
                    else "recent: empty, detection: empty, recent-unwrapped: empty, visible: empty",
                    log_tail=lambda: log_of(now, LOG if log is None else log),
                    status=lambda: ({"pid": 22, "state": "asleep", "updated": now - 1, "mic": "Desk Mic"}
                                    if status is None else status),
                    names=dict(names), now=lambda: now)


# ---- 1. the voice check -------------------------------------------------------------------------------------------
class TheListenersLog(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.tries, self.started = VW.attempts(log_of(self.now, LOG), NAMES)

    def test_each_hello_and_how_long_it_took(self):
        k = self.tries["assistant"]
        self.assertEqual([(a.ok, a.result) for a in k], [(False, "gone"), (False, "gone"), (False, "no-rec"),
                                                         (False, "no window")])
        self.assertEqual(k[2].took, "no ● REC 30.1 s after Ctrl+B (pressed once)", "the start: line goes with it")
        j = self.tries["orchestrator"]
        self.assertEqual([(a.ok, a.took) for a in j], [(True, "recording 2.4 s after Ctrl+B (● REC at 0.9 s)")])
        self.assertEqual(int(self.started), int(self.now - 2900), "the listener's last start")

    def test_a_busy_window_is_finished_by_the_pane_only_line(self):
        w = self.tries["wanna-buffet"]
        self.assertEqual([(a.ok, a.result) for a in w], [(None, "busy, waiting"), (True, "listening")])
        self.assertEqual(w[-1].took, "recording 1.2 s after Ctrl+B (● REC at 0.5 s)")

    def test_streaks_count_since_the_last_start_and_say_the_older_one(self):
        self.assertEqual(VW.streaks(self.tries["assistant"], self.started), (0, 4), "all four were before the restart")
        self.assertEqual(VW.streaks(self.tries["assistant"], 0.0), (4, 0))
        self.assertEqual(VW.streaks(self.tries["tax_angel_esther"], self.started), (1, 0))
        ok_then_fail = [VW.Attempt(1, False, "gone"), VW.Attempt(2, True, "listening"), VW.Attempt(3, False, "no-rec"),
                        VW.Attempt(4, None, "busy, waiting")]
        self.assertEqual(VW.streaks(ok_then_fail, 0.0), (1, 0), "a success ends a streak; a busy wait counts neither way")

    def test_unknown_names_and_heard_words_are_ignored(self):
        tries, _ = VW.attempts(log_of(self.now, [(5, "switchboard: Somebody (wX:p1) is listening"),
                                                 (4, "heard (no-window): 'Hello, Kylie.'"),
                                                 (3, "switchboard: Kylie: question with the name not passed on ('x')")]),
                               NAMES)
        self.assertEqual(sum(len(v) for v in tries.values()), 0)


class TheCheck(unittest.TestCase):
    def setUp(self):
        self.now = time.time()

    def test_all_well_is_green_and_says_the_microphone(self):
        w = VW.check(probe(self.now, log=[]))
        self.assertTrue(w.listener.running)
        self.assertEqual(w.listener.mic, "Desk Mic")
        self.assertEqual({a.status for a in w.agents}, {VW.GREEN})
        self.assertEqual((w.red, w.yellow), ((), ()))
        self.assertEqual(w.agent("assistant").voice_words, "voice on, waiting")

    def test_an_unreadable_window_is_red_with_what_each_read_gave(self):
        w = VW.check(probe(self.now, log=[], states={"wH:pT": "gone"}))
        k = w.agent("assistant")
        self.assertEqual((k.window, k.status), (VW.UNREADABLE, VW.RED))
        self.assertIn("Kylie's window (wH:pT) is open but cannot be read (recent: empty", k.why)
        self.assertEqual(len(w.red), 1)
        self.assertTrue(w.red[0].startswith("Voice check: Kylie's window (wH:pT) is open but cannot be read"))

    def test_three_failed_hellos_since_the_restart_are_red(self):
        log = LOG + [(900, "switchboard: Kylie (wH:pT) would not start voice (no-rec)"),
                     (800, "switchboard: no open window for assistant"),
                     (700, "switchboard: Kylie (wH:pT) start: ● REC at 2.0 s, microphone not open 14.0 s after Ctrl+B"),
                     (699, "switchboard: Kylie (wH:pT) would not start voice (mic-stuck)")]
        k = VW.check(probe(self.now, log=log)).agent("assistant")
        self.assertEqual((k.streak, k.status), (3, VW.RED))
        self.assertIn('"hello Kylie" failed 3 times in a row', k.why)
        self.assertIn("its microphone never opened (● REC at 2.0 s, microphone not open 14.0 s after Ctrl+B)", k.why)

    def test_failures_before_a_restart_are_yellow_not_red(self):
        w = VW.check(probe(self.now))
        k = w.agent("assistant")
        self.assertEqual((k.streak, k.older_streak, k.status), (0, 4, VW.YELLOW))
        self.assertIn("before the listener restarted", k.why)
        self.assertEqual(w.agent("tax_angel_esther").status, VW.GREEN, "one failure is not a streak")
        self.assertIn("showed REC but its microphone never opened", w.agent("tax_angel_esther").why)
        self.assertEqual(w.red, ())

    def test_a_closed_window_is_grey_and_herdr_that_cannot_be_asked_is_yellow(self):
        w = VW.check(probe(self.now, log=[], panes={}))
        self.assertEqual({a.window for a in w.agents}, {VW.NOT_OPEN})
        self.assertEqual({a.status for a in w.agents}, {VW.GREY})
        w2 = VW.check(probe(self.now, log=[], herdr_ok=False))
        self.assertEqual({a.window for a in w2.agents}, {VW.UNKNOWN})
        self.assertIn("herdr could not be asked", w2.herdr)
        self.assertTrue(any("could not be looked at" in y for y in w2.yellow))

    def test_no_listener_is_red(self):
        w = VW.check(probe(self.now, log=[], status={"pid": 22, "state": "asleep", "updated": self.now - 600}))
        self.assertFalse(w.listener.running)
        self.assertEqual(len(w.red), 1)
        self.assertIn("the listener is not running", w.red[0])
        w2 = VW.check(probe(self.now, log=[], status={}))
        self.assertIn("it has no status file", w2.red[0])

    def test_one_odd_window_never_stops_the_check(self):
        p = probe(self.now, log=[])
        p.look = lambda pane: (_ for _ in ()).throw(ValueError("odd")) if pane == "wH:pT" else ("voice-idle", IDLE)
        w = VW.check(p)
        self.assertEqual(w.agent("assistant").status, VW.YELLOW)
        self.assertEqual(w.agent("orchestrator").status, VW.GREEN)


class OneNotificationPerStreak(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.path = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "voicewatch.json"
        self.sent = []

    def notify(self, title, text):
        self.sent.append((title, text))

    def test_red_is_notified_once_then_again_only_after_it_cleared(self):
        bad = {"wH:pT": "gone"}
        VW.step(probe(self.now, log=[], states=bad), self.path, self.notify)
        self.assertEqual(self.sent, [("Voice check", "Kylie's window cannot be read")])
        for i in range(1, 4):                                   # still red: nothing more
            VW.step(probe(self.now + 60 * i, log=[], states=bad), self.path, self.notify)
        self.assertEqual(len(self.sent), 1)
        VW.step(probe(self.now + 300, log=[]), self.path, self.notify)          # cleared
        self.assertEqual(VW.read(self.path).alerted, {})
        VW.step(probe(self.now + 360, log=[], states=bad), self.path, self.notify)   # a new streak
        self.assertEqual(len(self.sent), 2)

    def test_two_new_red_things_are_one_notification_and_a_third_later_is_another(self):
        VW.step(probe(self.now, log=[], states={"wH:pT": "gone", "wH:pR": "gone"}), self.path, self.notify)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("Kylie's window cannot be read; Jarvis's window cannot be read", self.sent[0][1])
        VW.step(probe(self.now + 60, log=[], states={"wH:pT": "gone", "wH:pR": "gone"}, status={}), self.path,
                self.notify)
        self.assertEqual(self.sent[-1][1], "the voice listener is not running")
        self.assertEqual(len(self.sent), 2)

    def test_no_notify_still_remembers_the_streak(self):
        VW.step(probe(self.now, log=[], states={"wH:pT": "gone"}), self.path, None)
        self.assertIn("unreadable:assistant", VW.read(self.path).alerted)
        VW.step(probe(self.now + 60, log=[], states={"wH:pT": "gone"}), self.path, self.notify)
        self.assertEqual(self.sent, [], "already known: not sent later either")

    def test_a_failing_notification_never_stops_the_check(self):
        def broken(title, text):
            raise OSError("no osascript")
        w = VW.step(probe(self.now, log=[], states={"wH:pT": "gone"}), self.path, broken)
        self.assertEqual(VW.read(self.path).red, w.red)

    def test_the_file_reads_back_the_same(self):
        w = VW.step(probe(self.now), self.path, None)
        back = VW.read(self.path)
        self.assertEqual(back, w)
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((data["version"], data["every_sec"]), (VW.VERSION, 60))
        self.assertNotIn("something said in the room", self.path.read_text(encoding="utf-8"),
                         "words heard in the room never go into the file")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path], "no temporary file left behind")

    def test_the_desk_view_says_stale_and_missing(self):
        missing = VW.view(self.path, self.now)
        self.assertTrue(missing.stale)
        self.assertEqual(VW.strip_lines(missing), ([], [missing.why]))
        self.assertIn("has never run", missing.why)
        VW.step(probe(self.now, log=[], states={"wH:pT": "gone"}), self.path, None)
        fresh = VW.view(self.path, self.now + 30)
        self.assertFalse(fresh.stale)
        self.assertEqual(len(VW.strip_lines(fresh)[0]), 1)
        old = VW.view(self.path, self.now + VW.STALE_SEC + 1)
        self.assertTrue(old.stale)
        self.assertEqual(VW.strip_lines(old)[0], [], "an old red is not shown as now")
        self.assertIn("has not run since", old.why)
        self.path.write_text("{not json", encoding="utf-8")
        self.assertIn("cannot read", VW.view(self.path, self.now).why)


class TheRealReadsWithAFakeHerdr(unittest.TestCase):
    """real_probe() drives the switchboard's own read code (panes.find_all, panes._look, panes.read_report); herdr is
    a fake that records every command. Nothing but list / read / get is ever asked: no key, no typing."""

    def test_only_reads_are_sent_to_herdr(self):
        import acd_mount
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
            else:
                out = IDLE
            return subprocess.CompletedProcess(["herdr", *args], 0, out, "")
        now = time.time()
        with mock.patch.object(panes, "_herdr", fake_herdr), \
                mock.patch.object(acd_mount, "herdr_panes", lambda h: listing["result"]["panes"]):
            p = VW.real_probe()
            p.names = {"assistant": "Kylie", "orchestrator": "Jarvis"}
            p.log_tail = lambda: ""
            p.status = lambda: {"pid": 1, "state": "asleep", "updated": now}
            w = VW.check(p)
        self.assertEqual(w.agent("assistant").window, VW.OPEN)
        self.assertEqual(w.agent("assistant").voice, "voice-idle")
        self.assertIn("used", w.agent("assistant").reads)
        self.assertEqual(w.agent("orchestrator").window, VW.NOT_OPEN)
        verbs = {a[1] for a in sent}
        self.assertTrue(verbs <= {"list", "read", "get"}, f"only reads: {verbs}")
        self.assertFalse([a for a in sent if "send-keys" in a or "send-text" in a])

    def test_the_log_tail_starts_on_a_whole_line(self):
        f = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "listener.log"
        f.write_text("x" * 50 + "\n2026-11-25 10:00:00 switchboard: Kylie (wH:pT) is listening\n", encoding="utf-8")
        self.assertEqual(VW.tail_of(f, 40), "")
        self.assertTrue(VW.tail_of(f, 70).startswith("2026-11-25 10:00:00"))
        self.assertTrue(VW.tail_of(f).startswith("xxx"), "the whole file when it is small")
        self.assertEqual(VW.tail_of(f.with_name("nope.log")), "")


# ---- the top strip ---------------------------------------------------------------------------------------------------
class TheTopStrip(unittest.TestCase):
    def test_a_red_voice_check_is_on_the_desks_top_strip(self):
        w, _hw = desk_world()
        path = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "voicewatch.json"
        VW.step(probe(w.now, log=[], states={"wH:pT": "gone"}), path, None)
        w.paths = dataclasses.replace(w.paths, voicewatch=lambda now: VW.view(path, now))
        snap = F.edit_collect(w)
        reds = [x.text for x in snap.warnings if x.status == D.RED]
        self.assertIn("Voice check: Kylie's window (wH:pT) is open but cannot be read", reds[0])
        self.assertIn("Voice check", acd.warnings_text(snap).plain)

    def test_a_check_that_is_not_running_is_one_yellow_line(self):
        w, _hw = desk_world()
        path = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "voicewatch.json"
        w.paths = dataclasses.replace(w.paths, voicewatch=lambda now: VW.view(path, now))
        snap = F.edit_collect(w)
        said = [x for x in snap.warnings if "voice check" in x.text]
        self.assertEqual([x.status for x in said], [D.YELLOW])
        self.assertIn("install_voicewatch.sh", said[0].text)

    def test_a_failing_read_never_takes_the_desk_down(self):
        w, _hw = desk_world()

        def broken(now):
            raise OSError("disk gone")
        w.paths = dataclasses.replace(w.paths, voicewatch=broken)
        snap = F.edit_collect(w)
        self.assertIn("the voice check's file could not be read (OSError)", snap.problems)


# ---- 2. the wiring view ---------------------------------------------------------------------------------------------
def wiring_world(states=None, modes=None, homes=None):
    w, hw = desk_world()
    path = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "voicewatch.json"
    VW.step(probe(w.now, log=LOG, states=states or {}), path, None)
    w.paths = dataclasses.replace(w.paths, voicewatch=lambda now: VW.view(path, now),
                                  reach=lambda: dict(modes or {}), reach_homes=lambda: dict(homes or {}))
    return w, hw


class TheWiringView(unittest.TestCase):
    def test_kylies_sessions_and_where_voice_goes(self):
        w, _hw = wiring_world()
        snap = F.edit_collect(w)
        got = WI.lines(snap)
        text = "\n".join(t for _, t in got)
        self.assertEqual(got[0], ("title", f"Session wiring, read at {time.strftime('%H:%M', time.localtime(w.now))}"))
        self.assertIn("Kylie (assistant)  ·  voice reaches: window", text)
        self.assertIn('voice -> window wH:pT (voice on, waiting) -> session s-k-window "Plan the week"', text)
        k = text.split("Kylie (assistant)")[1].split("Jarvis (")[0] if "Jarvis (" in text.split("Kylie (assistant)")[1] \
            else text.split("Kylie (assistant)")[1]
        self.assertIn('s-k-window       "Plan the week"  ·  the window holds it; voice goes here', k)
        self.assertIn('s-k-dm           "Trip questions"  ·  Telegram private chat uses it', k)
        self.assertIn('"Team chatter"  ·  a Telegram group chat uses it', k)
        self.assertIn('"Draft a reply"  ·  still open, last used 2 h ago', k)
        self.assertIn("and 4 finished ones not listed", k)
        self.assertNotIn("Fix the printer", k, "a finished stray is counted, not listed")
        self.assertIn("voice check: ", k)
        self.assertIn('voice -> no "hello Simba": voice does not wake Simba by name', text,
                      "an agent the voice check does not cover (not a wake name) says so")

    def test_ids_are_short_until_i(self):
        h = SimpleNamespace(id="local-4ed44aa0b1c2d3e4f5a6b7c8d9e0f1a2b3c4")
        self.assertEqual(WI.sid(h.id, False), "local-4ed44aa0…")
        self.assertEqual(WI.sid(h.id, True), h.id)
        self.assertEqual(WI.sid("s-k-dm", False), "s-k-dm")

    def test_an_unreadable_window_is_red_here_too_and_background_mode_is_shown(self):
        w, _hw = wiring_world(states={"wH:pT": "gone"}, modes={"assistant": "background"},
                              homes={"assistant": "s-k-window"})
        got = WI.lines(F.edit_collect(w))
        text = "\n".join(t for _, t in got)
        self.assertIn("Kylie (assistant)  ·  voice reaches: background when the window is closed", text)
        self.assertIn("voice -> home session s-k-window in the background (the window is unreadable; the session the "
                      "window last held)", text)
        self.assertTrue([t for st, t in got if st == VW.RED and t.startswith(
            "  voice check: Kylie's window (wH:pT) is open but cannot be read (recent: empty, detection: empty")])
        self.assertIn('"Team chatter"  ·  a Telegram group chat uses it\n', text + "\n", "said once, not twice")

    def test_background_with_no_recorded_home_says_nowhere_not_the_telegram_session(self):
        """Card B: the home a background turn resumes is the session the WINDOW last held (the voice check's record),
        never the Telegram private chat's session the picture falls back to when no window is open."""
        w, _hw = wiring_world(states={"wH:pT": "gone"}, modes={"assistant": "background"})
        text = "\n".join(t for _, t in WI.lines(F.edit_collect(w)))
        self.assertIn("voice -> nowhere: Kylie's window is unreadable and there is no home session to resume", text)
        self.assertNotIn("home session s-k-dm in the background", text)

    def test_an_agent_with_no_window_says_where_voice_goes(self):
        w, _hw = wiring_world()
        text = "\n".join(t for _, t in WI.lines(F.edit_collect(w)))
        e = text.split("Esther (tax_angel_esther)")[1].split("Wanna Buffet (")[0]
        self.assertIn("voice -> window wH:pV (voice on, waiting) -> session not known (Hermes has no record of a live "
                      "terminal chat for this window)", e, "the voice check saw a window titled for her (fake herdr)")
        self.assertIn('s-e-dm           "Tax questions"  ·  home (no window session known); Telegram private chat '
                      'uses it', e)

    def test_a_desk_with_no_check_still_shows_the_sessions(self):
        w, _hw = desk_world()
        text = "\n".join(t for _, t in WI.lines(F.edit_collect(w)))
        self.assertIn("the voice check is not known to this desk", text)
        self.assertIn('"Plan the week"', text)


class TheWiringOnScreen(unittest.IsolatedAsyncioTestCase):
    async def test_w_opens_it_i_shows_full_ids_esc_closes_and_nothing_is_written(self):
        from tests.test_acd_round3 import PROOF, screen_lines
        from tests.test_acd_table import make_app, show
        w, hw = wiring_world(states={"wH:pT": "gone"})
        before, hbefore = F.tree_hashes(w.root), F.tree_hashes(hw.root)
        app = make_app(w)
        async with app.run_test(size=(200, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            drawn = "\n".join(screen_lines(app))
            self.assertIn("Voice check: Kylie's window (wH:pT) is open but cannot be read", drawn, "red top strip")
            self.assertIn("w session wiring", drawn)
            await pilot.press("w")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.WiringPopup)
            drawn = "\n".join(screen_lines(app))
            self.assertIn("Session wiring, read at", drawn)
            self.assertIn("voice reaches: window", drawn)
            self.assertIn("Plan the week", drawn)
            if PROOF is not None:
                PROOF.mkdir(parents=True, exist_ok=True)
                (PROOF / "wiring_200x60.txt").write_text(drawn + "\n", encoding="utf-8")
            short = str(app.screen.query_one("#box-text").render())
            await pilot.press("i")
            await pilot.pause()
            self.assertTrue(app.screen.full)
            await pilot.press("down")
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.TableScreen)
            self.assertIn("s-k-window", short)
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing")
        self.assertEqual(F.tree_hashes(hw.root), hbefore, "Hermes' (fake) files are untouched")


# ---- 3. voice reaches -----------------------------------------------------------------------------------------------
class FakeHermes:
    """Records each `hermes chat` call; answers with what it was given."""

    def __init__(self, stdout="", stderr="", code=0, raise_=None):
        self.calls, self.stdout, self.stderr, self.code, self.raise_ = [], stdout, stderr, code, raise_

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if self.raise_:
            raise self.raise_
        return subprocess.CompletedProcess(cmd, self.code, self.stdout, self.stderr)


class VoiceReaches(unittest.TestCase):
    def test_the_setting_defaults_to_window(self):
        d = Path(tempfile.mkdtemp(prefix="acd-vr-"))
        self.assertEqual(VR.read_modes(d / "none.json"), {})
        f = d / "voice_reach.json"
        f.write_text(json.dumps({"assistant": "Background", "orchestrator": "telegram", "simba": 3}), encoding="utf-8")
        modes = VR.read_modes(f)
        self.assertEqual(modes, {"assistant": "background"}, "only the two words count")
        self.assertEqual((VR.mode_for("assistant", modes), VR.mode_for("orchestrator", modes)), ("background", "window"))
        f.write_text("[1, 2]", encoding="utf-8")
        self.assertEqual(VR.read_modes(f), {})

    def test_the_route_table(self):
        R = VR.route
        self.assertEqual(R("Kylie", "window", "open").to, VR.TO_WINDOW)
        self.assertEqual(R("Kylie", "window", "unreadable", "s1").to, VR.TO_WINDOW, "window mode: today's behaviour")
        self.assertEqual(R("Kylie", "window", "not open", "s1").to, VR.TO_NOWHERE)
        self.assertEqual(R("Kylie", "background", "open", "s1").to, VR.TO_WINDOW, "a readable window comes first")
        self.assertEqual(R("Kylie", "background", "unknown", "s1").to, VR.TO_WINDOW)
        self.assertEqual(R("Kylie", "background", "not open", "s1"), VR.Route(VR.TO_BACKGROUND, mock.ANY, "s1"))
        self.assertEqual(R("Kylie", "background", "unreadable", "s1").to, VR.TO_BACKGROUND)
        self.assertEqual(R("Kylie", "background", "not open", "").to, VR.TO_NOWHERE, "no home session, no guess")

    def test_a_background_turn_sends_the_words_on_stdin_and_keeps_the_reply(self):
        fake = FakeHermes(stdout="Warning: Unknown toolsets: mcp\nThe printer is fixed.\n",
                          stderr="\nsession_id: s-home\n")
        r = VR.background_turn("assistant", "Kylie", "s-home", "--yolo is the printer fixed?", run=fake,
                               hermes="/fake/hermes", note="(voice)")
        self.assertEqual(r, VR.Reply(True, "The printer is fixed."))
        cmd, kw = fake.calls[0]
        self.assertEqual(cmd, ["/fake/hermes", "-p", "assistant", "chat", "-r", "s-home", "-Q", "--query-file", "-"])
        self.assertNotIn("--reasoning", cmd, "Hermes refuses --reasoning on a resume (seen live)")
        self.assertEqual(kw["input"], "--yolo is the printer fixed?\n\n(voice)", "the words never become options")
        self.assertEqual(kw["env"]["VOICE_DESK_LOOP"], "1", "the speak hooks stay silent: voice speaks it once")

    def test_session_not_owned_is_said_plainly_and_nothing_else_is_tried(self):
        fake = FakeHermes(stdout="", stderr="hermes-refusal-reason: SESSION_NOT_OWNED. This chat is open in another "
                                            "Hermes window/terminal.\n", code=1)
        r = VR.background_turn("assistant", "Kylie", "s-home", "hello", run=fake, hermes="/fake/hermes", note="")
        self.assertEqual((r.ok, r.refused, r.say), (False, True, "Kylie's session is open in a window I cannot read."))
        self.assertEqual(len(fake.calls), 1, "no retry, no other session")

    def test_other_failures_say_so_without_reading_out_the_error(self):
        r = VR.background_turn("assistant", "Kylie", "s", "hi", run=FakeHermes(stderr="Error: boom", code=2),
                               hermes="h", note="")
        self.assertEqual((r.ok, r.say), (False, "I did not get an answer back from Kylie."))
        self.assertIn("boom", r.detail)
        r = VR.background_turn("assistant", "Kylie", "s", "hi", run=FakeHermes(stderr="Session not found: s", code=1),
                               hermes="h", note="")
        self.assertEqual(r.say, "Kylie's home session is gone.")
        r = VR.background_turn("assistant", "Kylie", "s", "hi", run=FakeHermes(raise_=subprocess.TimeoutExpired("h", 1)),
                               hermes="h", note="")
        self.assertEqual(r.say, "Kylie took too long to answer.")

    def test_reach_speaks_in_the_agents_own_voice_only_in_background(self):
        said, turns = [], []

        def turn(profile, name, session, text):
            turns.append((profile, session, text))
            return VR.Reply(True, "Done.")
        route, reply = VR.reach("assistant", "Kylie", "is it done?", "background", "not open", "s-home", turn=turn,
                                speak=lambda t, target: said.append((t, target)))
        self.assertEqual((route.to, reply.say), (VR.TO_BACKGROUND, "Done."))
        self.assertEqual(turns, [("assistant", "s-home", "is it done?")])
        self.assertEqual(said, [("Done.", "hermes:assistant")], "spoken with Kylie's own voice target")
        route, reply = VR.reach("assistant", "Kylie", "x", "window", "not open", "s-home", turn=turn,
                                speak=lambda t, target: said.append((t, target)))
        self.assertEqual((route.to, reply, len(turns)), (VR.TO_NOWHERE, None, 1), "the default never runs a turn")


class TheListenerReadsItNow(unittest.TestCase):
    def test_the_listener_reads_the_setting_and_the_switchboard_code_does_not(self):
        """Card B made the setting real: listener.py asks voice_reach (tests/test_acd_voice_reach.py drives it).
        The window code (panes.py) and the background brain (brain.py) are untouched by it."""
        root = Path(__file__).resolve().parents[1]
        self.assertIn("voice_reach", (root / "listener.py").read_text(encoding="utf-8"))
        for name in ("panes.py", "brain.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("voice_reach", text, name)
            self.assertNotIn("voicewatch", text)


if __name__ == "__main__":
    unittest.main()
