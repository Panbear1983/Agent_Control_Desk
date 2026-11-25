"""Offline: "hello Kylie" when her window is slow to start recording (card t_5b29ef40, 2026-11-25).

  .venv/bin/python -m unittest tests.test_slow_window

Peter's real try, 2026-11-25 09:49: the listener pressed Ctrl+B in Kylie's window, waited 3 s, pressed a
second time, waited 3 s more and said "could not start". Her own log shows Hermes did start: it began
opening the microphone ~25 s after the first press ("No speech within 15s" fired 15 s after that) and the
microphone was really open 8.6 s later ("Voice recording started", 09:49:48). The Mac's sound system
logged overloads at five to ten times the usual rate in those minutes.

Now: ONE Ctrl+B, then a patient wait (S.PANE_START_SEC, 30 s) for ● REC and S.PANE_REC_CONFIRM_SEC (12 s)
after ● REC for the microphone; "Kylie's window is slow, one moment." once the wait passes
S.PANE_SLOW_SAY_SEC (6 s) with no ● REC; the log says how long the start took.

SlowWindow stands in for herdr AND for the slow Hermes window, on a virtual clock (no real waiting).
Like Hermes (cli_tui_mixin: the record key), each Ctrl+B is acted on `react` seconds after it was pressed:
on a window that is not recording it starts (● REC, then the "● Recording..." line `open_sec` later); on a
window that is recording it STOPS. Nothing real is pressed, read or played.
"""
from __future__ import annotations

import sys
import threading
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401  (the fake no-window herdr and throw-away state folder)

import settings as S  # noqa: E402
import service  # noqa: E402
import panes as P  # noqa: E402
import listener as L  # noqa: E402
from tests.test_panes import NARROW_IDLE, REC_CONFIRMED, REC_STUCK  # noqa: E402
from tests.test_handback import FakeBrain, FakeForeign, FakePlayer, FakeWhisper, fake_synth  # noqa: E402

NEVER = float("inf")


class SlowWindow:
    """One Hermes window on a virtual clock. react: seconds from a Ctrl+B to Hermes acting on it (inf = never);
    open_sec: seconds from ● REC to the microphone really open (inf = stuck)."""

    def __init__(self, react: float, open_sec: float = 0.5) -> None:
        self.react, self.open_sec = react, open_sec
        self.t = 0.0
        self.keys: list = []
        self.presses: list = []           # virtual times of the Ctrl+B presses
        self.waits: list = []             # (seconds since the press, ● REC seen) handed to on_wait

    # the virtual clock panes.py runs on
    def monotonic(self) -> float:
        return self.t

    def sleep(self, secs: float) -> None:
        self.t += secs

    def _rec_since(self, now: float):
        """When the current recording started (● REC), or None if it is not recording at `now`."""
        rec = None
        for p in self.presses:
            acted = p + self.react
            if acted > now:
                continue
            rec = acted if rec is None else None     # a press on a recording window stops it
        return rec

    def frame(self, pane, lines=6, ansi=False) -> str:
        rec = self._rec_since(self.t)
        if rec is None:
            return NARROW_IDLE
        return REC_CONFIRMED if self.t >= rec + self.open_sec else REC_STUCK

    def herdr(self, *args, **kw):
        if args[:2] == ("pane", "send-keys"):
            self.keys.append(args[3])
            if args[3] == "ctrl+b":
                self.presses.append(self.t)
        return type("R", (), {"returncode": 0, "stdout": ""})()

    def __enter__(self):
        self._real = (P.screen_tail, P._herdr, P.time)
        P.screen_tail, P._herdr = self.frame, self.herdr
        P.time = types.SimpleNamespace(monotonic=self.monotonic, sleep=self.sleep)   # panes' own clock only
        return self

    def __exit__(self, *exc):
        P.screen_tail, P._herdr, P.time = self._real

    def start(self) -> str:
        return P.start("wH:pT", on_wait=lambda waited, rec: self.waits.append((waited, rec)))


class PatientStartTest(unittest.TestCase):
    """panes.start() against a window that confirms recording after 5 s, after 20 s, and never."""

    def setUp(self) -> None:
        self._saved = (S.PANE_START_SEC, S.PANE_REC_CONFIRM_SEC)
        S.PANE_START_SEC, S.PANE_REC_CONFIRM_SEC = 30.0, 12.0

    def tearDown(self) -> None:
        S.PANE_START_SEC, S.PANE_REC_CONFIRM_SEC = self._saved

    def test_recording_after_5_s_one_press(self):
        with SlowWindow(react=4.0, open_sec=1.0) as w:
            self.assertEqual(w.start(), "started")
            self.assertEqual(w.keys, ["ctrl+b"])
            self.assertTrue(4.9 <= w.t <= 5.5, w.t)
        self.assertRegex(P.start_report("wH:pT"), r"^recording 5\.[0-3] s after Ctrl\+B \(● REC at 4\.[0-3] s\)$")
        self.assertFalse(any(waited >= S.PANE_SLOW_SAY_SEC for waited, _ in w.waits), "no 'one moment' at 5 s")

    def test_recording_after_20_s_one_press_and_still_recording(self):
        with SlowWindow(react=18.0, open_sec=2.0) as w:
            self.assertEqual(w.start(), "started")
            self.assertEqual(w.keys, ["ctrl+b"], "never a second press while the window catches up")
            w.sleep(10)                                   # long after: the late recording was not switched off
            self.assertEqual(w.frame("wH:pT"), REC_CONFIRMED)
        self.assertRegex(P.start_report("wH:pT"), r"^recording 20\.[0-3] s after Ctrl\+B \(● REC at 18\.[0-3] s\)$")
        self.assertTrue(any(waited >= S.PANE_SLOW_SAY_SEC and not rec for waited, rec in w.waits),
                        "the listener is told the wait passed 6 s with no ● REC")

    def test_peters_real_try_on_2026_11_25(self):
        """~25 s to ● REC, 8.6 s more to the microphone: ● REC alone for longer than the old 3 s rule."""
        with SlowWindow(react=25.0, open_sec=8.6) as w:
            self.assertEqual(w.start(), "started")
            self.assertEqual(w.keys, ["ctrl+b"])
        self.assertRegex(P.start_report("wH:pT"), r"^recording 33\.[6-9] s after Ctrl\+B \(● REC at 25\.[0-3] s\)$")

    def test_never_records_one_press_then_no_rec(self):
        with SlowWindow(react=NEVER) as w:
            self.assertEqual(w.start(), "no-rec")
            self.assertEqual(w.keys, ["ctrl+b"])
            self.assertTrue(30.0 <= w.t <= 31.0, w.t)
        self.assertRegex(P.start_report("wH:pT"), r"^no ● REC 30\.[0-3] s after Ctrl\+B \(pressed once\)$")

    def test_rec_that_never_opens_the_microphone_is_still_mic_stuck(self):
        with SlowWindow(react=2.0, open_sec=NEVER) as w:
            self.assertEqual(w.start(), "mic-stuck")
            self.assertEqual(w.keys, ["ctrl+b"])
            self.assertTrue(14.0 <= w.t <= 14.6, f"12 s after ● REC showed, not 30: {w.t}")
        self.assertRegex(P.start_report("wH:pT"), r"^● REC at 2\.[0-3] s, microphone not open 14\.[0-6] s after Ctrl\+B$")

    def test_the_old_second_press_would_have_stopped_the_late_recording(self):
        """Why one press: in this window a second Ctrl+B 3 s later is acted on just after the first."""
        with SlowWindow(react=25.0, open_sec=8.6) as w:
            w.herdr("pane", "send-keys", "wH:pT", "ctrl+b")
            w.sleep(3.2)
            w.herdr("pane", "send-keys", "wH:pT", "ctrl+b")
            w.sleep(40)
            self.assertEqual(w.frame("wH:pT"), NARROW_IDLE, "the second press switched it straight off")


class SlowPanes:
    """listener-side stand-in for panes: start() reports the waits given, then the result."""
    ACTIVE = P.ACTIVE

    def __init__(self, waits, result="started", report="recording 20.0 s after Ctrl+B (● REC at 18.0 s)"):
        self.waits, self.result, self.report = list(waits), result, report
        self.pressed: list = []
        self.wait_for_line = None                     # callable: True once the "one moment" line has played

    def find(self, profile):
        return {"assistant": "wH:pT"}.get(profile)

    def find_note(self, profile):
        return ""

    def start(self, pane, wait_sec=None, confirm_sec=None, on_wait=None):
        self.pressed.append(pane)
        for waited, rec in self.waits:
            on_wait(waited, rec)
        if self.wait_for_line is not None:            # the real wait goes on while the line plays
            deadline = time.monotonic() + 3
            while not self.wait_for_line() and time.monotonic() < deadline:
                time.sleep(0.02)
        else:
            time.sleep(0.2)                           # time enough for a wrongly started line to show up
        return self.result

    def start_report(self, pane):
        return self.report

    def look(self, pane):
        return "recording", None

    def state(self, pane):
        return "recording"

    def rearm(self, pane):
        return False


class SlowLineTest(unittest.TestCase):
    """The listener: "one moment" after 6 s with no ● REC, never once her mic is opening; the start time is logged."""

    def setUp(self) -> None:
        self._saved = (S.PANE_MODE, S.ECHO_TAIL_SEC)
        S.PANE_MODE, S.ECHO_TAIL_SEC = True, 0.0
        service.set_muted(False)
        self.player = FakePlayer()
        self.lst = L.Listener(mic=None, whisper=FakeWhisper(), brain=FakeBrain(), player=self.player,
                              synth=fake_synth, foreign=FakeForeign(), clock=time.monotonic, chime=lambda s: None)
        self.logged: list = []
        self._real_log = L.log
        L.log = lambda m: (self.logged.append(m), self._real_log(m))

    def tearDown(self) -> None:
        L.log = self._real_log
        S.PANE_MODE, S.ECHO_TAIL_SEC = self._saved
        self._join_slow_line()

    @staticmethod
    def _join_slow_line() -> None:
        for t in threading.enumerate():
            if t.name == "slow-window":
                t.join(3)

    def hello_kylie(self, panes, expect_line: bool = False) -> str:
        self.lst.panes = panes
        if expect_line:
            panes.wait_for_line = lambda: any("slow" in p for p in self.player.played)
        what = self.lst.handle("Hello Kylie")
        self._join_slow_line()
        return what

    def test_slow_window_says_one_moment_once_then_hands_over(self):
        sp = SlowPanes([(1.0, False), (5.9, False), (6.1, False), (8.0, False), (12.0, False)])
        self.assertEqual(self.hello_kylie(sp, expect_line=True), "handed")
        said = [p for p in self.player.played if "slow" in p]
        self.assertEqual(said, ["Kylie's window is slow, one moment."])
        self.assertEqual(sp.pressed, ["wH:pT"])
        self.assertEqual(self.lst.handed, "wH:pT")
        self.assertTrue(any("start: recording 20.0 s after Ctrl+B" in m for m in self.logged), self.logged)
        self.assertTrue(any("not reacted 6 s after Ctrl+B; waiting, no second press" in m for m in self.logged))

    def test_quick_window_says_nothing_extra(self):
        sp = SlowPanes([(0.2, False), (1.5, True)], report="recording 2.0 s after Ctrl+B (● REC at 1.5 s)")
        self.assertEqual(self.hello_kylie(sp), "handed")
        self.assertFalse([p for p in self.player.played if "slow" in p], self.player.played)
        self.assertTrue(any("start: recording 2.0 s after Ctrl+B" in m for m in self.logged), self.logged)

    def test_no_one_moment_once_her_rec_shows(self):
        """● REC up at 4 s, microphone still opening at 7 s: anything we say now could land in her recording."""
        sp = SlowPanes([(4.0, True), (7.0, True), (9.0, True)])
        self.assertEqual(self.hello_kylie(sp), "handed")
        self.assertFalse([p for p in self.player.played if "slow" in p], self.player.played)

    def test_never_started_says_one_moment_then_could_not_start(self):
        sp = SlowPanes([(3.0, False), (6.5, False), (20.0, False)], result="no-rec",
                       report="no ● REC 30.1 s after Ctrl+B (pressed once)")
        self.assertEqual(self.hello_kylie(sp, expect_line=True), "no-window")
        lines = [p for p in self.player.played if "Kylie" in p]
        self.assertEqual(lines[-1], "I could not start Kylie's microphone.")
        self.assertTrue(any("slow, one moment" in p for p in lines), lines)
        self.assertTrue(any("start: no ● REC 30.1 s after Ctrl+B (pressed once)" in m for m in self.logged))
        self.assertIsNone(self.lst.handed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
