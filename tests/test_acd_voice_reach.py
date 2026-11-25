"""Card B of the 2026-11-25 red boxes brief: voice reaches a closed window (a setting, OFF by default).

    .venv/bin/python -m unittest tests.test_acd_voice_reach -v

Brief: ~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-25-acd-red-boxes-loop.md, "CARD B".

    1. the listener     with a FAKE `hermes` (a small script that writes down every call) and a FAKE herdr:
                          window gone      + background -> ONE headless turn on the home session, answer spoken
                          window readable  + background -> Ctrl+B in the window, hermes never called
                          refused (SESSION_NOT_OWNED)   -> "<name>'s session is open in a window I cannot read"
                          setting off (the default)     -> exactly as today: "<name>'s window is not open"
                        plus: no home recorded, an unreadable window, the window opening between two turns, every use
                        in the log, the agent's own voice
    2. the home record  the voice check writes the session each open window holds; a closed window's record stays
    3. the desk switch  acd_reach.set_mode / undo_mode: armed gate, backup, read back, history, undo; and the real desk
                        driven headless (w, then v): unarmed = dry run, nothing written; armed = written, u undoes it
    4. the live proof   OPT-IN (ACD_LIVE_REACH_PROOF=1): the real `hermes`, profile builder, a named throw-away
                        session made by the test, two background turns (the second remembers the first), and the
                        session archived with --yes afterwards by the test. Costs two short model turns.

Made-up names, panes and session ids only. No test presses a key in a real window or reaches Peter's files: herdr is a
fake (tests/__init__.py also points the real one at a no-windows stand-in), the state folder is a throw-away one.
"""
from __future__ import annotations

import dataclasses
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401  (the fake no-window herdr and throw-away state folder)
from tests import acdfix as F  # noqa: E402

import acd  # noqa: E402
import acd_edit as E  # noqa: E402
import acd_reach as AR  # noqa: E402
import acd_voicewatch as VW  # noqa: E402
import listener as L  # noqa: E402
import panes as P  # noqa: E402
import service  # noqa: E402
import settings as S  # noqa: E402
import voice_reach as VR  # noqa: E402
import voices  # noqa: E402
from tests.test_handback import FakeBrain, FakeClock, FakeForeign, FakePlayer, FakeWhisper  # noqa: E402
from tests.test_panes import NARROW_IDLE, REC_CONFIRMED  # noqa: E402
from tests.test_window_read import FakeHerdr, pane, sources  # noqa: E402

HOME_SID = "s-k-home-0001"
ANSWER = "The printer is fixed and the scanner is next."
REFUSAL = ("hermes-refusal-reason: SESSION_NOT_OWNED. This chat is open in another Hermes window/terminal "
           "(pid 4101). Close it there first.")


# ---- the fakes -----------------------------------------------------------------------------------------------------
class FakeHermesBin:
    """A real executable standing in for `hermes`: it writes down argv, stdin and VOICE_DESK_LOOP of every call, and
    answers like Hermes v0.23 does (a warning line and the answer on stdout; the resume line and the session id on
    stderr), or refuses with SESSION_NOT_OWNED."""

    def __init__(self, mode: str = "answer", answer: str = ANSWER) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="acd-fake-hermes-"))
        self.path = self.dir / "hermes"
        self.calls_file = self.dir / "calls.jsonl"
        self.set(mode, answer)
        self.path.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
cfg = json.load(open(os.path.join(here, "mode.json")))
words = sys.stdin.read()
with open(os.path.join(here, "calls.jsonl"), "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "stdin": words, "loop": os.environ.get("VOICE_DESK_LOOP")}) + "\\n")
sid = sys.argv[sys.argv.index("-r") + 1] if "-r" in sys.argv else "?"
if cfg["mode"] == "refuse":
    sys.stderr.write(cfg["refusal"] + "\\n")
    sys.exit(1)
sys.stdout.write("Warning: Unknown toolsets: mcp\\n" + cfg["answer"] + "\\n")
sys.stderr.write("\\u21bb Resumed session %s \\"Plan the week\\" (3 user messages, 6 total messages)\\n\\nsession_id: %s\\n"
                 % (sid, sid))
""", encoding="utf-8")
        self.path.chmod(self.path.stat().st_mode | stat.S_IXUSR)

    def set(self, mode: str, answer: str = ANSWER) -> None:
        (self.dir / "mode.json").write_text(json.dumps({"mode": mode, "answer": answer, "refusal": REFUSAL}))

    def calls(self) -> list:
        if not self.calls_file.exists():
            return []
        return [json.loads(ln) for ln in self.calls_file.read_text(encoding="utf-8").splitlines() if ln.strip()]


class ReadableWindow:
    """herdr with Kylie's window open and readable (title "Hermes — assistant"), on a virtual clock: a Ctrl+B starts
    a confirmed recording at once. Records every key. Patches panes' own herdr, screen read and clock only."""

    def __init__(self) -> None:
        self.t, self.keys, self.recording = 0.0, [], False

    def frame(self, pane_id, lines=6, ansi=False) -> str:
        return REC_CONFIRMED if self.recording else NARROW_IDLE

    def herdr(self, *args, **kw):
        out = ""
        if args[:2] == ("pane", "list"):
            out = json.dumps({"result": {"panes": [pane("wH:pT", "Hermes — assistant", "Kylie (Assistant)")]}})
        if args[:2] == ("pane", "send-keys"):
            self.keys.append(args[3])
            if args[3] == "ctrl+b":
                self.recording = True
        return types.SimpleNamespace(returncode=0, stdout=out)

    def __enter__(self):
        self._real = (P.screen_tail, P._herdr, P.time)
        P.screen_tail, P._herdr = self.frame, self.herdr
        P.time = types.SimpleNamespace(monotonic=lambda: self.t, sleep=lambda s: setattr(self, "t", self.t + s))
        return self

    def __exit__(self, *exc):
        P.screen_tail, P._herdr, P.time = self._real


def no_windows() -> FakeHerdr:
    return FakeHerdr(panes=[])


def unreadable_window() -> FakeHerdr:
    """Kylie's window is there, but every herdr read source comes back empty: the switchboard's \"gone\"."""
    return FakeHerdr(reads={"wH:pT": sources()}, panes=[pane("wH:pT", "Hermes — assistant", "Kylie (Assistant)")])


class Spoken:
    """The synthesizer: writes the words to a throw-away file (FakePlayer reads it back) and notes the voice used."""

    def __init__(self) -> None:
        self.voices: list = []

    def __call__(self, text: str, voice=None) -> Path:
        self.voices.append(voice)
        p = Path(tempfile.mkdtemp(prefix="vd-say-")) / "say.wav"
        p.write_text(text)
        return p


def files(mode: str = VR.BACKGROUND, home: str = HOME_SID, profile: str = "assistant") -> tuple[Path, Path]:
    d = Path(tempfile.mkdtemp(prefix="acd-reach-"))
    setting, homes = d / VR.FILE_NAME, d / VR.HOMES_FILE
    if mode:
        setting.write_text(json.dumps({profile: mode}), encoding="utf-8")
    if home:
        VR.remember_homes(homes, {profile: home}, now=1000.0)
    return setting, homes


# ---- 1. the listener -------------------------------------------------------------------------------------------------
class ListenerReachTest(unittest.TestCase):
    def setUp(self) -> None:
        self._saved = (S.PANE_MODE, S.ECHO_TAIL_SEC, S.PANE_GONE_RETRY_SEC, L.log, L.tts.tick)
        S.PANE_MODE, S.ECHO_TAIL_SEC, S.PANE_GONE_RETRY_SEC = True, 0.0, 0.01
        L.tts.tick = lambda: None                        # the "got it" chime would really play (afplay)
        service.set_muted(False)
        self.logged: list = []
        L.log = self.logged.append
        self.hermes = FakeHermesBin()

    def tearDown(self) -> None:
        S.PANE_MODE, S.ECHO_TAIL_SEC, S.PANE_GONE_RETRY_SEC, L.log, L.tts.tick = self._saved

    def listener(self, mode: str = VR.BACKGROUND, home: str = HOME_SID) -> L.Listener:
        setting, homes = files(mode, home)
        self.player, self.spoken, self.clock = FakePlayer(), Spoken(), FakeClock()
        return L.Listener(mic=None, whisper=FakeWhisper(), brain=FakeBrain(), player=self.player, synth=self.spoken,
                          foreign=FakeForeign(), clock=self.clock, chime=lambda s: None, pane_api=P,
                          reach=VR.Reach(setting=setting, homes=homes, hermes=str(self.hermes.path)))

    def reach_lines(self) -> list:
        return [m for m in self.logged if m.startswith("voice reaches:")]

    def test_window_gone_and_background_one_turn_on_the_home_session_spoken_in_her_own_voice(self):
        lst = self.listener()
        with no_windows() as h:
            what = lst.handle("Hello Kylie, is the printer fixed?")
        self.assertEqual(what, "background")
        calls = self.hermes.calls()
        self.assertEqual(len(calls), 1, "one turn, never retried")
        self.assertEqual(calls[0]["argv"], ["-p", "assistant", "chat", "-r", HOME_SID, "-Q", "--query-file", "-"])
        self.assertTrue(calls[0]["stdin"].startswith("is the printer fixed?"), calls[0]["stdin"])
        self.assertEqual(calls[0]["loop"], "1", "the speak hooks stay silent: voice speaks the answer once")
        self.assertEqual(self.player.played[-1], ANSWER, "the answer only: no warning, no session lines")
        self.assertEqual(self.spoken.voices[-1], voices.voice_for("hermes:assistant"), "Kylie's own voice")
        self.assertEqual(lst.brain.asked, [], "the background brain (a separate one-shot thread) is never used")
        self.assertFalse([a for a in h.calls if a[:2] == ("pane", "send-keys")], "no key pressed anywhere")
        self.assertTrue(lst.awake(), "the line stays open for the next sentence")
        self.assertIn("switchboard: no open window for assistant; voice reaches background", self.logged)
        self.assertNotIn("switchboard: no open window for assistant", self.logged,
                         "the plain line is the voice check's failed-hello mark; a background turn is not a failure")
        lines = self.reach_lines()
        self.assertTrue(any("background turns on home session s-k-home-0001" in m for m in lines), lines)
        self.assertTrue(any(m.startswith("voice reaches: Kylie answered in the background on s-k-home-0001") for m in
                            lines), lines)
        # the follow-up needs no name and goes to the same session
        with no_windows():
            self.assertEqual(lst.handle("and the scanner?"), "turn")
        calls = self.hermes.calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["argv"][4], HOME_SID)
        self.assertTrue(calls[1]["stdin"].startswith("and the scanner?"))

    def test_hello_alone_opens_the_line_and_the_next_sentence_goes_to_the_home_session(self):
        lst = self.listener()
        with no_windows():
            self.assertEqual(lst.handle("Hello Kylie"), "background")
            self.assertEqual(self.player.played[-1], "Kylie's window is closed. Go ahead, I will pass it on.")
            self.assertEqual(self.hermes.calls(), [], "nothing is sent before Peter says something")
            self.assertTrue(lst.awake())
            self.assertEqual(lst.handle("what is on my list today?"), "turn")
        self.assertEqual([c["argv"][4] for c in self.hermes.calls()], [HOME_SID])
        self.assertEqual(self.player.played[-1], ANSWER)

    def test_window_readable_the_window_wins_and_hermes_is_never_called(self):
        lst = self.listener()
        with ReadableWindow() as win:
            what = lst.handle("Hello Kylie")
        self.assertEqual(what, "handed")
        self.assertEqual(win.keys, ["ctrl+b"], "Ctrl+B in her window, as today")
        self.assertEqual(lst.handed, "wH:pT")
        self.assertEqual(self.hermes.calls(), [], "a readable window always comes first")
        self.assertEqual(self.reach_lines(), [])

    def test_refused_says_the_one_line_and_tries_nothing_else(self):
        self.hermes.set("refuse")
        lst = self.listener()
        with unreadable_window() as h:
            what = lst.handle("Hello Kylie, is the printer fixed?")
        self.assertEqual(what, "background")
        self.assertEqual(len(self.hermes.calls()), 1, "never retried, never another session")
        self.assertEqual(self.player.played[-1], "Kylie's session is open in a window I cannot read.")
        self.assertNotIn("Kylie is listening, say that again after the beep.", self.player.played,
                         "an unreadable window is not told to listen")
        self.assertFalse(lst.awake(), "the line is closed after the refusal")
        self.assertIsNone(lst._bg)
        self.assertFalse([a for a in h.calls if a[:2] == ("pane", "send-keys")], "no key pressed")
        self.assertTrue(any("is held by another program; refused" in m and "SESSION_NOT_OWNED" in m
                            for m in self.reach_lines()), self.logged)

    def test_setting_off_is_exactly_as_today(self):
        for mode in ("", VR.WINDOW):                     # no file at all, and the file saying "window"
            self.logged.clear()
            lst = self.listener(mode=mode)
            with no_windows():
                what = lst.handle("Hello Kylie, is the printer fixed?")
            self.assertEqual(what, "no-window", mode)
            self.assertEqual(self.player.played, ["Kylie's window is not open."], mode)
            self.assertEqual(self.hermes.calls(), [], mode)
            self.assertIn("switchboard: no open window for assistant", self.logged, "the voice check still counts it")
            self.assertEqual(self.reach_lines(), [])
            self.assertFalse(lst.awake())
        lst = self.listener(mode=VR.WINDOW)
        with unreadable_window():
            self.assertEqual(lst.handle("Hello Kylie"), "no-window")
        self.assertEqual(self.player.played[-1], "I could not read Kylie's window, so I could not start Kylie's "
                                                 "microphone.", "an unreadable window, setting off: as today")
        self.assertEqual(self.hermes.calls(), [])

    def test_background_with_no_recorded_home_runs_nothing_and_says_so(self):
        lst = self.listener(home="")
        with no_windows():
            self.assertEqual(lst.handle("Hello Kylie, is the printer fixed?"), "no-window")
        self.assertEqual(self.hermes.calls(), [])
        self.assertEqual(self.player.played[-1], "Kylie's window is not open, and I do not know Kylie's home session "
                                                 "yet.")
        self.assertTrue(any("nothing was run" in m for m in self.reach_lines()), self.logged)

    def test_the_window_opening_between_two_turns_wins(self):
        lst = self.listener()
        with no_windows():
            self.assertEqual(lst.handle("Hello Kylie"), "background")
        with ReadableWindow() as win:
            lst.handle("is the printer fixed?")
        self.assertEqual(win.keys, ["ctrl+b"], "the question goes to her window now")
        self.assertEqual(lst.handed, "wH:pT")
        self.assertEqual(self.hermes.calls(), [], "never both")
        self.assertTrue(any("window is open again" in m and "the window wins" in m for m in self.reach_lines()))

    def test_another_name_ends_the_background_line(self):
        lst = self.listener()
        with no_windows():
            lst.handle("Hello Kylie")
            lst.handle("Hello Claude, what time is it?")      # Claude: not a Hermes window, the brain answers
        self.assertEqual(self.hermes.calls(), [])
        self.assertIsNone(lst._bg)
        self.assertEqual(lst.brain.asked, ["what time is it?"])

    def test_a_failure_is_said_once_without_the_error_and_the_line_closes(self):
        self.hermes.set("answer", answer="")             # Hermes ended with nothing to say
        lst = self.listener()
        with no_windows():
            lst.handle("Hello Kylie, is the printer fixed?")
        self.assertEqual(self.player.played[-1], "I did not get an answer back from Kylie.")
        self.assertFalse(lst.awake())
        self.assertTrue(any("background turn on s-k-home-0001 failed" in m for m in self.reach_lines()), self.logged)


# ---- 2. the home record ------------------------------------------------------------------------------------------------
class HomeRecordTest(unittest.TestCase):
    def test_the_voice_check_records_each_open_windows_session_and_keeps_a_closed_ones(self):
        from tests.test_acd_voicewatch import LOG, probe
        now = time.time()
        path = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "voicewatch.json"
        homes_file = path.with_name(VR.HOMES_FILE)
        first = dataclasses.replace(probe(now, log=LOG), homes=lambda: {"assistant": "s-k-window",
                                                                        "orchestrator": "s-j-home"})
        VW.step(first, path, None)
        self.assertEqual(VR.read_homes(homes_file), {"assistant": "s-k-window", "orchestrator": "s-j-home"})
        # Kylie's window closed: her session is not known any more, the record keeps the one it last held
        later = dataclasses.replace(probe(now + 60, log=LOG), homes=lambda: {"orchestrator": "s-j-new"})
        VW.step(later, path, None)
        self.assertEqual(VR.read_homes(homes_file), {"assistant": "s-k-window", "orchestrator": "s-j-new"})
        recs = VR.read_home_records(homes_file)
        self.assertGreater(recs["orchestrator"]["seen_at"], recs["assistant"]["seen_at"])
        self.assertNotIn("Plan the week", homes_file.read_text(), "ids only, never a title")

    def test_a_failing_look_never_stops_the_check(self):
        from tests.test_acd_voicewatch import LOG, probe

        def broken():
            raise OSError("herdr gone")
        path = Path(tempfile.mkdtemp(prefix="acd-vw-")) / "voicewatch.json"
        VW.step(dataclasses.replace(probe(time.time(), log=LOG), homes=broken), path, None)
        self.assertTrue(path.exists())
        self.assertFalse(path.with_name(VR.HOMES_FILE).exists())

    def test_only_a_window_whose_session_is_sure_is_recorded(self):
        """The desk's own picture (acd_sessions, fake Hermes files): Kylie's and Jarvis's windows are attached; Simba
        has two terminal chats (not sure), Esther's window is closed (her Telegram home is NOT a window session)."""
        from tests.test_acd_home_session import hermes_world, picture
        hw = hermes_world(time.time())
        got = VW.window_homes(picture(hw))
        self.assertEqual(got, {"assistant": "s-k-window", "orchestrator": "s-j-home"})

    def test_odd_records_are_left_out(self):
        d = Path(tempfile.mkdtemp(prefix="acd-homes-"))
        f = d / VR.HOMES_FILE
        f.write_text(json.dumps({"version": 1, "homes": {"assistant": {"session": "--yolo; rm"}, "x": 3,
                                                          "orchestrator": {"session": "s-j-home", "seen_at": 5}}}))
        self.assertEqual(VR.read_homes(f), {"orchestrator": "s-j-home"})
        self.assertFalse(VR.remember_homes(f, {"assistant": "-r evil"}), "never written with an id that is not one")


# ---- 3. the desk switch --------------------------------------------------------------------------------------------------
def desk_world(armed: bool, mode: str = ""):
    """The desk's fake world (tests/acdfix.py) with the fake Hermes session picture (test_acd_home_session), and the
    voice reaches files in a throw-away folder."""
    from tests.test_acd_home_session import hermes_world
    w = F.edit_world(armed=armed)
    hw = hermes_world(w.now)
    d = w.root / "voice-desk"
    d.mkdir()
    setting = d / VR.FILE_NAME
    if mode:
        setting.write_text(json.dumps({"assistant": mode, "other-thing": "kept"}, indent=1) + "\n", encoding="utf-8")
    VR.remember_homes(d / VR.HOMES_FILE, {"assistant": HOME_SID}, now=w.now)
    w.edit = dataclasses.replace(w.edit, reach=setting)
    w.paths = dataclasses.replace(w.paths, homes=hw.reader, reach=lambda: VR.read_modes(setting),
                                  reach_homes=lambda: VR.read_homes(d / VR.HOMES_FILE))
    return w, setting


class TheSwitch(unittest.TestCase):
    def test_unarmed_is_a_dry_run_that_writes_nothing(self):
        w, setting = desk_world(armed=False)
        before = F.tree_hashes(w.root)
        r = AR.set_mode(w.edit, "assistant", VR.BACKGROUND, name="Kylie")
        self.assertTrue(r.ok and r.dry, r.message)
        self.assertIn("DRY RUN, nothing written", r.message)
        self.assertEqual(r.lines, ["- voice reaches Kylie: window only (as before)",
                                   "+ voice reaches Kylie: background when the window is closed"])
        self.assertEqual(F.tree_hashes(w.root), before, "no setting, no history, no backup")

    def test_armed_writes_reads_back_keeps_history_and_u_puts_it_back_exactly(self):
        w, setting = desk_world(armed=True, mode=VR.WINDOW)
        old = setting.read_bytes()
        r = AR.set_mode(w.edit, "assistant", VR.BACKGROUND, name="Kylie")
        self.assertTrue(r.ok and not r.dry, r.message)
        self.assertEqual(VR.read_modes(setting), {"assistant": "background"})
        self.assertEqual(json.loads(setting.read_text())["other-thing"], "kept", "what the desk does not know stays")
        last = E.last_undoable(w.edit)
        self.assertEqual((last["kind"], last["profile"], last["before"], last["after"]),
                         ("voice_reach", "assistant", "window", "background"))
        self.assertEqual(Path(last["backup"]).read_bytes(), old, "a backup of the old file first")
        u = E.undo(w.edit)
        self.assertTrue(u.ok, u.message)
        self.assertTrue(u.message.startswith("Undone: "))
        self.assertEqual(setting.read_bytes(), old, "the same bytes as before")
        self.assertIsNone(E.last_undoable(w.edit), "nothing more to undo")

    def test_no_file_before_means_no_file_after_undo(self):
        w, setting = desk_world(armed=True)
        AR.set_mode(w.edit, "assistant", VR.BACKGROUND, name="Kylie")
        self.assertTrue(setting.exists())
        AR.set_mode(w.edit, "assistant", VR.WINDOW, name="Kylie")
        self.assertEqual(json.loads(setting.read_text()), {}, "window takes her line out: the default again")
        E.undo(w.edit)
        self.assertEqual(VR.read_modes(setting), {"assistant": "background"})
        E.undo(w.edit)
        self.assertFalse(setting.exists(), "back to no file at all")

    def test_refusals_change_nothing(self):
        w, setting = desk_world(armed=True)
        for profile, mode in (("assistant", "telegram"), ("../x", VR.BACKGROUND)):
            r = AR.set_mode(w.edit, profile, mode)
            self.assertFalse(r.ok, r.message)
            self.assertFalse(setting.exists())
        setting.write_text("[1, 2]")
        r = AR.set_mode(w.edit, "assistant", VR.BACKGROUND)
        self.assertFalse(r.ok)
        self.assertIn("not in the shape the desk knows", r.message)
        self.assertEqual(setting.read_text(), "[1, 2]")
        r = AR.set_mode(dataclasses.replace(w.edit, reach=None), "assistant", VR.BACKGROUND)
        self.assertFalse(r.ok)
        self.assertIn("does not know where", r.message)

    def test_undo_never_writes_over_a_change_made_since(self):
        w, setting = desk_world(armed=True)
        AR.set_mode(w.edit, "assistant", VR.BACKGROUND, name="Kylie")
        setting.write_text(json.dumps({"assistant": "window", "orchestrator": "background"}))
        u = E.undo(w.edit)
        self.assertFalse(u.ok)
        self.assertIn("changed since", u.message)
        self.assertEqual(VR.read_modes(setting), {"assistant": "window", "orchestrator": "background"})

    def test_same_choice_is_nothing_to_change(self):
        w, setting = desk_world(armed=True, mode=VR.BACKGROUND)
        r = AR.set_mode(w.edit, "assistant", VR.BACKGROUND, name="Kylie")
        self.assertTrue(r.ok)
        self.assertIn("nothing to change", r.message)
        self.assertIsNone(E.last_undoable(w.edit))


class TheDeskOnScreen(unittest.IsolatedAsyncioTestCase):
    async def pick_kylie_background(self, app, pilot) -> list:
        from tests.test_acd_round3 import screen_lines
        from tests.test_acd_table import show
        await pilot.pause()
        await show(app, pilot)
        await pilot.press("w")
        await pilot.pause()
        self.assertIsInstance(app.screen, acd.WiringPopup)
        self.assertIn("v voice reaches", "\n".join(screen_lines(app)))
        await pilot.press("v")
        await pilot.pause()
        self.assertIsInstance(app.screen, acd.PickPopup)
        rows = [tok for tok, _ in app.screen.rows]
        for _ in range(rows.index("assistant")):
            await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        self.assertIsInstance(app.screen, acd.CellMenu)
        drawn = ["\n".join(screen_lines(app))]
        await pilot.press("down")                         # from "window only (now)" to "background ..."
        await pilot.press("enter")                        # the confirm line
        await pilot.pause()
        drawn.append("\n".join(screen_lines(app)))
        await pilot.press("enter")                        # yes
        await app.workers.wait_for_complete()
        await pilot.pause()
        drawn.append("\n".join(screen_lines(app)))
        return drawn

    async def test_unarmed_v_shows_the_dry_run_and_writes_nothing(self):
        from tests.test_acd_table import make_app
        w, setting = desk_world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w)
        async with app.run_test(size=(200, 60)) as pilot:
            menu, confirm, result = await self.pick_kylie_background(app, pilot)
            self.assertIn("where voice reaches when the window is closed", menu)
            self.assertIn("window only (as before)", menu)
            self.assertIn("DRY RUN", confirm)
            self.assertIn("Voice reaches Kylie: background when the window is", confirm)
            self.assertIn("Home session: session s-k-home-0001", confirm)
            self.assertIn("Dry run: nothing was written", result)
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing")
        self.assertFalse(setting.exists())

    async def test_armed_v_writes_it_the_wiring_view_shows_it_and_u_undoes_it(self):
        from tests.test_acd_round3 import screen_lines
        from tests.test_acd_table import make_app
        w, setting = desk_world(armed=True)
        app = make_app(w)
        async with app.run_test(size=(200, 60)) as pilot:
            _menu, confirm, result = await self.pick_kylie_background(app, pilot)
            self.assertIn("WRITTEN", confirm)
            self.assertIn("Saved", result)
            self.assertEqual(VR.read_modes(setting), {"assistant": "background"})
            await pilot.press("escape")                   # the result box
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.WiringPopup)
            drawn = "\n".join(screen_lines(app))
            self.assertIn("voice reaches: background when the window is closed", drawn)
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("u")
            await pilot.pause()
            await pilot.press("y")
            await app.workers.wait_for_complete()
            await pilot.pause()
        self.assertFalse(setting.exists(), "u put it back: no file, as before")


# ---- 4. the live proof (opt-in) ----------------------------------------------------------------------------------------
LIVE = os.environ.get("ACD_LIVE_REACH_PROOF") == "1"
HERMES = os.environ.get("VOICE_DESK_HERMES_BIN") or str(Path.home() / ".local/bin/hermes")


@unittest.skipUnless(LIVE, "the live proof runs only with ACD_LIVE_REACH_PROOF=1 (real hermes, two short model turns)")
class LiveThrowawayProof(unittest.TestCase):
    """Profile builder, a named throw-away session made here, two background turns through the listener's own path
    (fake herdr: no window), then the session archived with --yes by this test."""

    def env(self) -> dict:
        return {k: v for k, v in os.environ.items() if not k.startswith("HERMES_KANBAN")}

    def hermes(self, *args, stdin: str = "") -> subprocess.CompletedProcess:
        return subprocess.run([HERMES, "-p", "builder", *args], input=stdin, capture_output=True, text=True,
                              timeout=300, env=self.env())

    def test_a_closed_window_is_reached_in_the_background_on_a_throwaway_session(self):
        title = f"acd-reach-proof-{uuid.uuid4().hex[:10]}"
        word = f"PELICAN{uuid.uuid4().hex[:4].upper()}"
        made = self.hermes("chat", "-c", title, "--create-if-missing", "-Q", "--query-file", "-",
                           stdin=f"Remember the word {word}. Reply with OK only.")
        sid = next((ln.split(":", 1)[1].strip() for ln in (made.stdout + made.stderr).splitlines()
                    if ln.startswith("session_id:")), "")
        try:
            self.assertEqual(made.returncode, 0, made.stderr[-400:])
            self.assertTrue(sid, made.stderr[-400:])
            setting, homes = files(VR.BACKGROUND, sid, profile="builder")
            saved = (S.PANE_MODE, S.ECHO_TAIL_SEC, L.log, L.tts.tick)
            S.PANE_MODE, S.ECHO_TAIL_SEC = True, 0.0
            L.tts.tick = lambda: None
            logged: list = []
            L.log = logged.append
            old_env = dict(os.environ)
            for k in [k for k in os.environ if k.startswith("HERMES_KANBAN")]:
                os.environ.pop(k)                         # the background turn must not join this card's own run
            try:
                player, spoken = FakePlayer(), Spoken()
                lst = L.Listener(mic=None, whisper=FakeWhisper(), brain=FakeBrain(), player=player, synth=spoken,
                                 foreign=FakeForeign(), clock=FakeClock(), chime=lambda s: None, pane_api=P,
                                 reach=VR.Reach(setting=setting, homes=homes, hermes=HERMES))
                with no_windows():
                    what = lst.hand_off("hermes:builder", "What word did I ask you to remember? Say the word only.")
                    first = player.played[-1] if player.played else ""
                    again = lst.handle("Say that word once more, the word only.")
                    second = player.played[-1] if player.played else ""
            finally:
                S.PANE_MODE, S.ECHO_TAIL_SEC, L.log, L.tts.tick = saved
                os.environ.clear()
                os.environ.update(old_env)
            proof = os.environ.get("ACD_PROOF_OUT")
            if proof:
                Path(proof).mkdir(parents=True, exist_ok=True)
                (Path(proof) / "live_reach_proof.txt").write_text(
                    f"title: {title}\nsession: {sid}\nhand_off: {what}\nfirst answer spoken: {first!r}\n"
                    f"follow-up: {again}\nsecond answer spoken: {second!r}\nlog:\n" + "\n".join(logged) + "\n")
            self.assertEqual(what, "background", logged)
            self.assertIn(word, first.upper(), (first, logged))
            self.assertEqual(again, "turn")
            self.assertIn(word, second.upper(), (second, logged))
            self.assertTrue(any(m.startswith("voice reaches: Builder answered in the background") or
                                "answered in the background" in m for m in logged), logged)
        finally:
            gone = self.hermes("sessions", "archive", "--title", title, "--include-open", "--yes")
            self.assertEqual(gone.returncode, 0, gone.stderr[-400:])
            self.assertIn("Archived 1 session", gone.stdout + gone.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
