"""Offline: the window read that "hello Kylie" depends on (2026-11-25, card t_6a1e1e17).

  .venv/bin/python -m unittest tests.test_window_read      (or .venv/bin/python tests/test_window_read.py)

What broke: every "hello <agent>" ended in "I could not start ..." because `herdr pane read --source recent` came
back EMPTY for all five Hermes windows, and an empty read counts as "window gone". Found live: the windows are 69
rows tall with the input box and voice bar ~31 rows above the bottom, and `recent --lines N` counts those blank
bottom rows but prints none of them (24 rows: nothing; 32 rows: the stats row alone). Checked in a private herdr
test session (herdr 0.8.2): recent and recent-unwrapped are also empty while a program runs on the terminal's
alternate screen; detection shows the bottom of the screen without the blank rows, also when it is scrolled up;
visible shows old text when scrolled up. So every read now asks for extra rows and keeps the last ones with text,
and tries recent -> detection -> recent-unwrapped -> visible (visible only when herdr says the pane is not
scrolled), taking the first read that shows the input box or the voice bar.

Also here: a "gone" verdict is read once more about a second later before Peter hears "I could not ...", the
spoken line names the agent and the log says what each read source gave, and find() still finds a window whose
title gained a status prefix or was replaced (by its herdr label, "Kylie (Assistant)").

Nothing real is touched: herdr is FakeHerdr below (screen text per read source), the listener runs on fakes.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401  (the fake no-window herdr and throw-away state folder)

import settings as S  # noqa: E402
import service  # noqa: E402
import panes as P  # noqa: E402
import listener as L  # noqa: E402
from tests.test_handback import (FakeBrain, FakeClock, FakeForeign, FakePlayer, FakeWhisper,  # noqa: E402
                                 fake_synth)

FIX = Path(__file__).resolve().parent / "fixtures" / "panes"
NARROW_IDLE = (FIX / "narrow_idle_kylie.txt").read_text()      # real: Kylie's window, voice on, nobody talking
RULE = "───────────────────────────────"
STATS = " ☤ agy-opus · 1s"
# Built: what a scrolled-up window shows on screen - old answer text, no input box, no voice bar.
OLD_TEXT = "Here is the long answer you scrolled up to read.\nIt goes on for a while.\n\nAnd on.\n"
# Built: old text that happens to hold a drawn box with no voice bar (an old screen with voice off). Taken
# as the window's state this reads "off", which is exactly what a scrolled view must never cause.
OLD_OFF = "\n".join(NARROW_IDLE.splitlines()[:-4]) + f"\nVoice mode disabled.\n{RULE}\n☤ Ask me anything\n{STATS}\n"


class R:
    def __init__(self, stdout: str = "", returncode: int = 0) -> None:
        self.stdout, self.returncode = stdout, returncode


class FakeHerdr:
    """herdr for a few panes: `reads[pane][source]` is what that source returns ("" = empty, None = the read
    fails), `scroll[pane]` the rows scrolled up, `panes` what `pane list` reports. Records every call."""

    def __init__(self, reads=None, scroll=None, panes=None) -> None:
        self.reads, self.scroll, self.panes, self.calls = reads or {}, scroll or {}, panes or [], []

    def __call__(self, *args, **kw) -> R:
        self.calls.append(args)
        if args[:2] == ("pane", "list"):
            return R(json.dumps({"result": {"panes": self.panes}}))
        if args[:2] == ("pane", "get"):
            pane = args[2]
            if pane not in self.reads:
                return R("", 1)
            info = {"pane_id": pane}
            if self.scroll.get(pane) is not None:
                info["scroll"] = {"offset_from_bottom": self.scroll[pane], "max_offset_from_bottom": 900,
                                  "viewport_rows": 69}
            return R(json.dumps({"result": {"pane": info}}))
        if args[:2] == ("pane", "read"):
            src = args[args.index("--source") + 1]
            out = self.reads.get(args[2], {}).get(src)
            return R("", 1) if out is None else R(out)
        return R("")

    def sources_read(self) -> list:
        return [a[a.index("--source") + 1] for a in self.calls if a[:2] == ("pane", "read")]

    def __enter__(self):
        self._real = (P._herdr, P.time.sleep)
        P._herdr = self
        P.time.sleep = lambda s: None
        return self

    def __exit__(self, *exc):
        P._herdr, P.time.sleep = self._real


def sources(recent="", detection="", unwrapped="", visible="") -> dict:
    return {"recent": recent, "detection": detection, "recent-unwrapped": unwrapped, "visible": visible}


# -- 1 the read falls back from an empty source ---------------------------------------------------------------
class ScreenTailTest(unittest.TestCase):
    def test_recent_empty_detection_full_reads_the_window(self):
        """Today's break: recent empty (0 bytes, exit 0), detection shows the window -> voice on, not gone."""
        with FakeHerdr({"wH:pT": sources(detection=NARROW_IDLE, visible=NARROW_IDLE)}, {"wH:pT": 0}) as h:
            self.assertEqual(P.state("wH:pT"), "voice-idle")
        self.assertEqual(h.sources_read(), ["recent", "detection"])        # stops at the first good read
        self.assertIn("recent: empty", P.read_report("wH:pT"))
        self.assertIn("detection: used", P.read_report("wH:pT"))

    def test_recent_still_first_when_it_works(self):
        with FakeHerdr({"wH:pT": sources(recent=NARROW_IDLE, detection=OLD_TEXT)}) as h:
            self.assertEqual(P.state("wH:pT"), "voice-idle")
        self.assertEqual(h.sources_read(), ["recent"])

    def test_a_blank_bottom_does_not_hide_the_window(self):
        """What the live windows really showed (2026-11-25): 69 rows tall, the voice bar 31 rows above the bottom.
        `recent --lines N` counts those blank rows but prints none: 24 rows gave nothing, 32 the stats row alone.
        The read asks for more rows and keeps the last ones with text, so recent sees the bar and the stop-phrase
        line above it (the hand-back after an end phrase needs that line)."""
        after_end = (FIX / "narrow_idle_after_end_phrase_jarvis.txt").read_text()
        screen = [f"older answer row {i}" for i in range(20)] + after_end.rstrip("\n").splitlines() + [""] * 31

        class Tall(FakeHerdr):
            def __call__(self, *args, **kw):
                if args[:2] == ("pane", "read") and args[args.index("--source") + 1] == "recent":
                    self.calls.append(args)
                    n = int(args[args.index("--lines") + 1])
                    rows = screen[-n:]
                    while rows and not rows[-1].strip():
                        rows.pop()
                    return R("\n".join(rows) + ("\n" if rows else ""))
                return super().__call__(*args, **kw)

        with Tall({"wH:pR": sources()}) as h:
            st, tail = P.look("wH:pR")
        tail = tail or ""
        self.assertEqual(st, "voice-idle")
        self.assertEqual(P.heard_verdict(tail), "end")
        self.assertEqual(h.sources_read(), ["recent"])
        self.assertEqual(len(tail.splitlines()), P.VERDICT_LINES)          # the rows asked for, no more
        self.assertEqual(tail.rstrip("\n").splitlines()[-1], after_end.rstrip("\n").splitlines()[-1])

    def test_every_source_empty_is_gone(self):
        with FakeHerdr({"wH:pT": sources()}, {"wH:pT": 0}):
            self.assertEqual(P.screen_tail("wH:pT"), "")
            self.assertEqual(P.state("wH:pT"), "gone")
        report = P.read_report("wH:pT")
        for src in P.SOURCES:
            self.assertIn(f"{src}: empty", report)

    def test_every_source_failing_is_gone(self):
        with FakeHerdr({"wH:pT": {s: None for s in P.SOURCES}}):
            self.assertIsNone(P.screen_tail("wH:pT"))
            self.assertEqual(P.state("wH:pT"), "gone")
        self.assertIn("recent: failed (exit 1)", P.read_report("wH:pT"))

    def test_visible_is_used_when_the_pane_is_at_the_bottom(self):
        with FakeHerdr({"wH:pT": sources(visible=NARROW_IDLE)}, {"wH:pT": 0}) as h:
            self.assertEqual(P.state("wH:pT"), "voice-idle")
        self.assertEqual(h.sources_read(), ["recent", "detection", "recent-unwrapped", "visible"])
        self.assertIn("visible: used", P.read_report("wH:pT"))

    def test_scrolled_pane_never_reads_as_off(self):
        """Scrolled up 45 rows: visible is old text (here even an old voice-off box). It is never read."""
        for old in (OLD_TEXT, OLD_OFF):
            with FakeHerdr({"wH:pT": sources(visible=old)}, {"wH:pT": 45}) as h:
                got = P.state("wH:pT")
            self.assertNotEqual(got, "off", old)
            self.assertEqual(got, "gone")
            self.assertNotIn("visible", h.sources_read())
            self.assertIn("visible: skipped (scrolled 45 rows up)", P.read_report("wH:pT"))

    def test_scrolled_pane_reads_its_bottom_through_detection(self):
        with FakeHerdr({"wH:pT": sources(detection=NARROW_IDLE, visible=OLD_OFF)}, {"wH:pT": 45}) as h:
            self.assertEqual(P.state("wH:pT"), "voice-idle")
        self.assertNotIn("visible", h.sources_read())

    def test_the_source_that_shows_the_bottom_wins(self):
        """A source that answers with scrollback only (no input box, no voice bar) gives way to one that shows
        the input box and the bar; with none showing it, the first text read is kept (unclear, never off)."""
        with FakeHerdr({"wH:pT": sources(recent=OLD_TEXT, detection=NARROW_IDLE)}):
            self.assertEqual(P.state("wH:pT"), "voice-idle")
        self.assertIn("recent: text, no input box", P.read_report("wH:pT"))
        with FakeHerdr({"wH:pT": sources(recent=OLD_TEXT, detection=OLD_TEXT)}, {"wH:pT": 0}):
            self.assertEqual(P.screen_tail("wH:pT"), OLD_TEXT)
            self.assertEqual(P.state("wH:pT"), "unclear")

    def test_ansi_reads_fall_back_too(self):
        """The draft check reads with colours: the same fallback applies (an empty read is not 'no draft')."""
        typed = f"{RULE}\n \x1b[1m❯\x1b[0m hello there\n 🎤 Ctrl+B\n{STATS}\n"         # built: Peter's half-typed line
        with FakeHerdr({"wH:pT": sources(detection=typed)}) as h:
            self.assertTrue(P.has_draft(P.screen_tail("wH:pT", ansi=True)))
        self.assertTrue(all("--format" in a for a in h.calls if a[:2] == ("pane", "read")))

    def test_start_presses_ctrl_b_in_a_window_only_detection_can_read(self):
        """The whole hello: recent empty, detection shows the bar; Ctrl+B is pressed and the window records."""
        rec = "● Recording... (auto-stops on s\n" + (FIX / "rec_narrow_jarvis.txt").read_text()
        win = {"wH:pT": sources(detection=NARROW_IDLE)}

        class Win(FakeHerdr):
            def __call__(self, *args, **kw):
                if args[:2] == ("pane", "send-keys") and args[3] == "ctrl+b":
                    self.reads["wH:pT"]["detection"] = rec
                return super().__call__(*args, **kw)

        with Win(win, {"wH:pT": 0}) as h:
            self.assertEqual(P.start("wH:pT", wait_sec=0.05), "started")
        self.assertEqual([a[3] for a in h.calls if a[:2] == ("pane", "send-keys")], ["ctrl+b"])


# -- 4 finding the window -----------------------------------------------------------------------------------------
def pane(pid, title=None, label=None, ws="wH", agent=None, session_agent=None) -> dict:
    p = {"pane_id": pid, "workspace_id": ws}
    if title is not None:
        p["terminal_title"] = p["terminal_title_stripped"] = title
    if label is not None:
        p["label"] = label
    if agent:
        p["agent"] = agent
    if session_agent:
        p["agent_session"] = {"agent": session_agent, "kind": "id", "source": f"herdr:{session_agent}", "value": "x"}
    return p


class FindTest(unittest.TestCase):
    def setUp(self) -> None:
        self._names = dict(S.HERMES_DISPLAY_NAMES)
        S.HERMES_DISPLAY_NAMES.update({"assistant": "Kylie", "orchestrator": "Jarvis", "wanna-buffet": "Wanna Buffet"})

    def tearDown(self) -> None:
        S.HERMES_DISPLAY_NAMES.clear()
        S.HERMES_DISPLAY_NAMES.update(self._names)

    def find(self, panes, profile="assistant"):
        with FakeHerdr(panes=panes):
            return P.find(profile), P.find_note(profile)

    def test_exact_title(self):
        self.assertEqual(self.find([pane("wH:p1", "Hermes — orchestrator"), pane("wH:p2", "Hermes — assistant")]),
                         ("wH:p2", ""))

    def test_title_with_a_status_prefix(self):
        for title in ("✳ Hermes — assistant", "⠹ Hermes — assistant", "(2) hermes — assistant", "Hermes - assistant"):
            self.assertEqual(self.find([pane("wH:p2", title)])[0], "wH:p2", title)

    def test_the_profile_must_be_the_whole_word(self):
        self.assertEqual(self.find([pane("wH:p2", "Hermes — assistant2"), pane("wH:p3", "Hermes — my-assistant")]),
                         (None, ""))
        self.assertEqual(self.find([pane("wH:p2", "Hermes — wanna-buffet")], "wanna-buffet")[0], "wH:p2")

    def test_a_retitled_window_is_found_by_its_label(self):
        for label in ("Kylie (Assistant)", "kylie", "Helper (assistant)"):
            got = self.find([pane("wH:pT", "Design quota-aware model routing", label, session_agent="hermes")])
            self.assertEqual(got[0], "wH:pT", label)
        self.assertEqual(self.find([pane("wH:pP", None, "Wanna Buffet (Finance)")], "wanna-buffet")[0], "wH:pP")

    def test_a_label_never_beats_a_title_that_names_another_agent(self):
        # labelled Kylie but titled Jarvis's: that window is Jarvis's
        self.assertEqual(self.find([pane("wH:p1", "Hermes — orchestrator", "Kylie (Assistant)")]), (None, ""))

    def test_a_label_never_picks_another_agents_window(self):
        self.assertEqual(self.find([pane("wV:p1", "✳ notes", "Kylie", ws="wV", agent="claude",
                                         session_agent="claude")]), (None, ""))
        self.assertEqual(self.find([pane("wV:p4", "fix | peter", "Kylie (Assistant)", ws="wV", agent="codex")]),
                         (None, ""))
        # herdr's bare agent field once called a Hermes window "agy": that alone does not rule it out
        self.assertEqual(self.find([pane("wH:pR", "Busy title", "Kylie (Assistant)", agent="agy")])[0], "wH:pR")

    def test_two_windows_for_one_agent_are_said(self):
        got, note = self.find([pane("wX:p9", "Hermes — assistant", ws="wX"), pane("wH:pT", "Hermes — assistant")])
        self.assertEqual(got, "wH:pT")                                    # the Hermes Agents workspace first
        self.assertIn("2 windows", note)
        self.assertIn("wX:p9", note)
        self.assertIn("using wH:pT", note)
        got, note = self.find([pane("wH:pA", "Some title", "Kylie (Assistant)"), pane("wH:pT", "Hermes — assistant")])
        self.assertEqual(got, "wH:pT")                                    # the title beats the label
        self.assertIn("wH:pA (label)", note)

    def test_one_window_says_nothing_and_none_is_none(self):
        self.assertEqual(self.find([pane("wH:pT", "Hermes — assistant", "Kylie (Assistant)")]), ("wH:pT", ""))
        self.assertEqual(self.find([]), (None, ""))


# -- 2 and 3 the listener: one retry, then the agent's name and the read sources -------------------------------
class StubWindows:
    """panes stand-in for the listener: start() answers from a list; read_report() says what was read."""
    ACTIVE = P.ACTIVE

    def __init__(self, results) -> None:
        self.results, self.pressed, self.found = list(results), [], 0

    def find(self, profile):
        self.found += 1
        return {"assistant": "wH:pT", "orchestrator": "wH:pR"}.get(profile)

    def find_note(self, profile):
        return ""

    def start(self, pane, wait_sec=0, **kw):
        self.pressed.append(pane)
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]

    def look(self, pane):
        return "recording", "● Recording...\n" + RULE + "\n ● REC\n"

    def state(self, pane):
        return "recording"

    def rearm(self, pane):
        return False

    def read_report(self, pane):
        return "recent: empty, detection: empty, recent-unwrapped: empty, visible: empty"


class ListenerGoneTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (S.PANE_MODE, S.ECHO_TAIL_SEC, S.PANE_GONE_RETRY_SEC, L.log)
        S.PANE_MODE, S.ECHO_TAIL_SEC, S.PANE_GONE_RETRY_SEC = True, 0.0, 0.01
        service.set_muted(False)
        self.logged: list = []
        L.log = self.logged.append
        self.clock = FakeClock()
        self.player = FakePlayer()
        self.lst = L.Listener(mic=None, whisper=FakeWhisper(), brain=FakeBrain(), player=self.player,
                              synth=fake_synth, foreign=FakeForeign(), clock=self.clock, chime=lambda s: None)

    def tearDown(self) -> None:
        S.PANE_MODE, S.ECHO_TAIL_SEC, S.PANE_GONE_RETRY_SEC, L.log = self._saved

    def test_one_gone_read_is_tried_again_and_then_listens(self):
        self.lst.panes = win = StubWindows(["gone", "started"])
        self.assertEqual(self.lst.handle("Hello Kylie"), "handed")
        self.assertEqual(win.pressed, ["wH:pT", "wH:pT"])
        self.assertEqual(win.found, 2)                                   # looked for the window again too
        self.assertEqual(self.lst.handed, "wH:pT")
        self.assertFalse(any("could not" in p for p in self.player.played), self.player.played)
        self.assertTrue(any("trying once more" in m and "recent: empty" in m for m in self.logged), self.logged)

    def test_gone_twice_names_the_agent_and_logs_the_sources(self):
        self.lst.panes = win = StubWindows(["gone"])
        self.assertEqual(self.lst.handle("Hello Kylie"), "no-window")
        self.assertEqual(len(win.pressed), 2)                            # exactly one retry
        self.assertIsNone(self.lst.handed)
        said = " ".join(self.player.played)
        self.assertIn("could not read Kylie's window", said)
        self.assertTrue(any("would not start voice (gone); read sources: recent: empty, detection: empty" in m
                            for m in self.logged), self.logged)

    def test_busy_then_gone_once_is_tried_again(self):
        self.lst.panes = win = StubWindows(["busy", "gone", "started"])
        self.assertEqual(self.lst.handle("Hello Kylie"), "handed")
        for _ in range(2):
            self.clock.advance(S.PANE_RETRY_SEC + 0.1)
            self.lst._watch_hand()
        self.assertEqual(win.pressed, ["wH:pT"] * 3)
        self.assertEqual(self.lst.handed, "wH:pT")
        self.assertFalse(self.lst._hand_pending)
        self.assertFalse(any("could not" in p for p in self.player.played), self.player.played)

    def test_busy_then_gone_twice_says_so(self):
        self.lst.panes = StubWindows(["busy", "gone"])
        self.lst.handle("Hello Kylie")
        for _ in range(2):
            self.clock.advance(S.PANE_RETRY_SEC + 0.1)
            self.lst._watch_hand()
        self.assertIsNone(self.lst.handed)
        self.assertIn("could not read Kylie's window", " ".join(self.player.played))
        self.assertTrue(any("read sources:" in m for m in self.logged), self.logged)


if __name__ == "__main__":
    unittest.main(verbosity=2)
