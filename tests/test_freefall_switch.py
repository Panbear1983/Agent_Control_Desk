"""Freefall's Live mode by voice (Peter 2026-12-17): "Freefall on" / "Freefall off" switch Freefall's Live mode
through its control socket, and the words never reach an agent.

Offline: no microphone, no speakers, no Freefall. The control socket is a stand-in server in a temp folder.

    .venv/bin/python -m unittest tests.test_freefall_switch
"""
from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("VOICE_DESK_STATE", tempfile.mkdtemp(prefix="vd-ff-test-"))
os.environ.setdefault("VOICE_DESK_PANES", "0")

import brain as B  # noqa: E402
import freefall_switch as F  # noqa: E402
import listener as L  # noqa: E402
import service  # noqa: E402
import settings as S  # noqa: E402
from tests.test_room_voice import Clock, FakeMic, FakeRoom, NoLine, Player  # noqa: E402


class Phrases(unittest.TestCase):
    def test_on_and_off_as_whisper_writes_them(self):
        for heard in ("Freefall on.", "Free fall on", "Freefall, on!", "free-fall on", "Freefall live on.",
                      "Turn Freefall on", "freefall live mode on please", "FREE FALL ON"):
            self.assertIs(F.phrase(heard), True, heard)
        for heard in ("Freefall off.", "Free fall off", "Freefall live off", "turn free fall off"):
            self.assertIs(F.phrase(heard), False, heard)

    def test_off_is_tolerant_of_how_whisper_hears_it(self):
        # Peter 2026-12-17 22:55-22:56, Live on: these three were his "Freefall off" and none matched.
        for heard in ("We fall off.", "Free for off.", "Freefall of", "Freefall, off.", "free-fall off",
                      "Free full off", "three fall off", "Free for live off please"):
            self.assertIs(F.phrase(heard), False, heard)

    def test_on_stays_strict(self):
        for heard in ("We fall on.", "Free for on", "free full on", "Get off.", "fall off", "Freefall offer"):
            self.assertNotEqual(F.phrase(heard), True, heard)
        self.assertIsNone(F.phrase("Get off."))

    def test_only_the_whole_sentence_counts(self):
        for heard in ("Freefall", "Freefall said it was on", "Hello Kylie, turn freefall on", "is freefall on?",
                      "freefall on and open safari", "Hello Kylie", "", None):
            self.assertIsNone(F.phrase(heard), heard)


class Serve:
    """A stand-in Freefall control socket: answers each request with `answer(request)`."""

    def __init__(self, answer):
        self.dir = tempfile.mkdtemp(prefix="ff-", dir="/tmp")
        self.path = os.path.join(self.dir, "control-8767.sock")
        self.got, self.answer = [], answer
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(self.path)
        self.srv.listen(4)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            with c:
                req = json.loads(c.makefile().readline())
                self.got.append(req)
                c.sendall(json.dumps(self.answer(req)).encode() + b"\n")

    def close(self):
        self.srv.close()


class Switch(unittest.TestCase):
    def setUp(self):
        self._saved = (S.FREEFALL_DIR, S.FREEFALL_CONTROL_SOCK)

    def tearDown(self):
        S.FREEFALL_DIR, S.FREEFALL_CONTROL_SOCK = self._saved

    def test_on_and_off_over_the_socket(self):
        srv = Serve(lambda r: {"value": {"live": r["state"] == "on", "changed": True}})
        S.FREEFALL_DIR, S.FREEFALL_CONTROL_SOCK = srv.dir, ""
        try:
            self.assertEqual(F.switch(True), (True, "Freefall live on."))
            self.assertEqual(F.switch(False), (True, "Freefall live off."))
            self.assertEqual(srv.got, [{"op": "live", "state": "on"}, {"op": "live", "state": "off"}])
        finally:
            srv.close()

    def test_failures_are_one_short_line(self):
        self.assertEqual(F.switch(True, request=lambda op: {"offline": True}), (False, "Freefall isn't connected yet."))
        self.assertEqual(F.switch(True, request=lambda op: {"error": "x"}), (False, "Freefall didn't switch."))
        self.assertEqual(F.switch(True, request=lambda op: {"value": {"live": False, "error": "refused"}}),
                         (False, "Freefall didn't switch. Check its menu."))

        def gone(op):
            raise FileNotFoundError("no socket")
        self.assertEqual(F.switch(False, request=gone), (False, "Freefall isn't running."))

    def test_no_freefall_folder(self):
        S.FREEFALL_DIR, S.FREEFALL_CONTROL_SOCK = tempfile.mkdtemp() + "/missing", ""
        self.assertEqual(F.switch(True), (False, "Freefall isn't running."))


class Listening(unittest.TestCase):
    def setUp(self):
        service.set_muted(False)
        S.BRAIN_FILE.write_text("claude")
        self._saved = (S.ECHO_TAIL_SEC, S.PANE_MODE)
        S.ECHO_TAIL_SEC, S.PANE_MODE = 0.0, False
        self.switched, self.spoken, self.turns = [], [], []

    def tearDown(self):
        S.ECHO_TAIL_SEC, S.PANE_MODE = self._saved

    def make(self, worked=True):
        def synth(text, voice=None):
            self.spoken.append(text)
            p = Path(tempfile.mkdtemp(prefix="vd-ff-say-")) / "say.wav"
            p.write_text(text)
            return p

        def freefall(on):
            self.switched.append(on)
            return worked, f"Freefall live {'on' if on else 'off'}." if worked else "Freefall didn't switch."

        lst = L.Listener(mic=FakeMic(), whisper=object(), brain=B.Brain(), player=Player(), synth=synth,
                         clock=Clock(), chime=lambda _s: None, room=FakeRoom(), freefall=freefall)
        lst._station_obj = NoLine()
        lst.turn = lambda *a, **k: self.turns.append(a)       # any agent turn would land here
        return lst

    def test_asleep_freefall_on_and_off_switch_and_reach_no_agent(self):
        lst = self.make()
        self.assertEqual(lst.handle("Freefall on."), "freefall-on")
        self.assertEqual(lst.handle("Free fall off"), "freefall-off")
        self.assertEqual(self.switched, [True, False])
        self.assertEqual(self.spoken, ["Freefall live on.", "Freefall live off."])
        self.assertEqual(self.turns, [])
        self.assertFalse(lst.awake())

    def test_awake_on_a_line_it_is_still_not_a_turn(self):
        lst = self.make()
        lst.follow_until = lst.clock() + 60                    # on an open line with an agent
        self.assertEqual(lst.handle("Freefall live on"), "freefall-on")
        self.assertEqual(self.turns, [])

    def test_a_pause_splits_freefall_off_in_two(self):
        lst = self.make()
        self.assertNotEqual(lst.handle("Freefall."), "freefall-off")
        lst.clock.t += 3
        self.assertEqual(lst.handle("Off."), "freefall-off")
        self.assertEqual(self.switched, [False])
        self.assertEqual(self.turns, [])

    def test_a_late_or_lone_off_is_not_freefall(self):
        lst = self.make()
        lst.handle("Freefall.")
        lst.clock.t += 20
        self.assertNotEqual(lst.handle("Off."), "freefall-off")
        self.assertNotEqual(lst.handle("Off."), "freefall-off")
        lst.handle("Free fall.")
        lst.clock.t += 1
        self.assertNotEqual(lst.handle("On."), "freefall-on")   # never on from a split
        self.assertEqual(self.switched, [])

    def test_a_failed_switch_says_so(self):
        lst = self.make(worked=False)
        self.assertEqual(lst.handle("Freefall on"), "freefall-failed")
        self.assertEqual(self.spoken, ["Freefall didn't switch."])

    def test_muted_mic_ignores_it(self):
        lst = self.make()
        service.set_muted(True)
        try:
            self.assertEqual(lst.handle("Freefall on"), "still-muted")
            self.assertEqual(self.switched, [])
        finally:
            service.set_muted(False)

    def test_hello_kylie_still_goes_to_kylie(self):
        lst = self.make()
        self.assertEqual(lst.handle("Hello Kylie, what time is it?"), "turn")
        self.assertEqual(self.switched, [])
        self.assertEqual(self.turns[0][1], "hermes:assistant")


if __name__ == "__main__":
    unittest.main()
