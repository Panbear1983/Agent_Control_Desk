"""The Team room by voice (Peter 2026-11-29, card t_afc3bc04): "hello team room, <prompt>" posts the prompt into the
one live Team room as Peter's line, and each agent's reply is read aloud in that agent's own voice, one at a time in
the room's order. One shot. "team room continue" / "team room stop" = /continue and /stop.

Offline: no microphone, no speakers, no room. The Team Room's own command is a stand-in script (it prints what the
real `team-room peter ... --json` prints) or a fake door object.

    .venv/bin/python -m unittest tests.test_room_voice
"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("VOICE_DESK_STATE", tempfile.mkdtemp(prefix="vd-room-test-"))
os.environ.setdefault("VOICE_DESK_PANES", "0")

import acd_room  # noqa: E402
import agents  # noqa: E402
import brain as B  # noqa: E402
import listener as L  # noqa: E402
import service  # noqa: E402
import settings as S  # noqa: E402
import voices  # noqa: E402


# ----------------------------------------------------------------------------- what counts as a room call
class WhatIsForTheRoom(unittest.TestCase):
    def test_hello_team_room_and_one_prompt(self):
        self.assertEqual(B.room_call("Hello team room, what do you all think of the plan?"),
                         ("say", "what do you all think of the plan?"))
        self.assertEqual(B.room_call("Hello, Team Room. What's for dinner"), ("say", "What's for dinner"))
        self.assertEqual(B.room_call("hello team room"), ("wake", ""))
        self.assertEqual(B.room_call("Hello team room."), ("wake", ""))

    def test_how_whisper_may_write_it(self):
        for heard in ("Hello Tim room, how was the week?", "hello teen room how was the week?",
                      "Hello, teamroom, how was the week?", "Hallo team room, how was the week?",
                      "hello tea room how was the week?"):
            self.assertEqual(B.room_call(heard)[0], "say", heard)

    def test_hello_team_is_not_the_room(self):
        self.assertIsNone(B.room_call("Hello team, what do you think?"))
        self.assertIsNone(B.room_call("hello team"))

    def test_a_prompt_needs_hello_in_front(self):
        self.assertIsNone(B.room_call("team room, what do you think?"))
        self.assertIsNone(B.room_call("hey team room, what do you think?"))        # only "hello", as Peter asked
        self.assertIsNone(B.room_call("I told the team room to stop"))
        self.assertIsNone(B.room_call("the team room stopped working yesterday"))

    def test_the_two_spoken_controls(self):
        for heard in ("team room continue", "Team room, continue.", "hello team room continue please",
                      "Team room. Please continue."):
            self.assertEqual(B.room_call(heard), ("continue", ""), heard)
        for heard in ("team room stop", "Team room, stop!", "Hello team room, stop."):
            self.assertEqual(B.room_call(heard), ("stop", ""), heard)
        self.assertEqual(B.room_call("hello team room, stop the music and tell me why"),
                         ("say", "stop the music and tell me why"))               # a sentence is a prompt

    def test_the_room_is_not_an_agent_and_never_a_line_you_stay_on(self):
        self.assertIsNone(B.addressed("hello team room, what do you think", hailed=True))
        self.assertNotIn(B.ROOM_TARGET, B.Brain().targets())                      # never sticky, never a phone lane
        self.assertFalse(any("team" in alias or "room" in alias for alias, _t in B.name_aliases()))
        self.assertIsNone(B.Brain().resolve("team room"))
        self.assertNotIn("team_room", {a.key for a in agents.agents(S.AGENTS)})  # not an [agents.*] block

    def test_the_wake_names_that_worked_before_still_work(self):
        self.assertEqual(B.addressed("Hello Jarvis, what time is it?", hailed=True),
                         ("hermes:orchestrator", "what time is it?"))
        self.assertEqual(B.addressed("hello Kylie", hailed=True)[0], "hermes:assistant")
        self.assertIsNone(B.room_call("Hello Jarvis, what time is it?"))

    def test_agents_toml_carries_the_room_block_and_the_hint_word(self):
        room = agents.team_room(S.AGENTS)
        self.assertIn("team room", room["names"])
        self.assertEqual(room["greetings"][0], "hello")
        self.assertIn("Team room.", S.WHISPER_PROMPT)
        self.assertEqual(agents.team_room({}), {k: v for k, v in agents.TEAM_ROOM_DEFAULTS.items()})


# ----------------------------------------------------------------------------- the one program the desk starts
STAND_IN = """#!/bin/sh
printf '%s\\n' "$@" > "{args}"
echo '{{"type": "posted", "seq": 7, "thread": "desk-voice-1-a", "text": "@everyone hi"}}'
sleep 0.2
echo 'not json, ignored'
echo '{{"type": "reply", "seq": 8, "profile": "assistant", "name": "Kylie", "text": "Kylie here."}}'
sleep 1.5
echo '{{"type": "end", "outcome": "settled", "replies": 1}}'
"""


class TheOneCommand(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vd-room-cmd-"))
        self.args = self.dir / "args.txt"
        self.cmd = self.dir / "team-room"
        self.cmd.write_text(STAND_IN.format(args=self.args))
        self.cmd.chmod(0o755)

    def test_only_one_new_action_and_only_its_three_forms(self):
        self.assertEqual(acd_room.ALLOWED, ("add", "kick", "peter"))
        for ok in (["peter", "say", "x"], ["peter", "continue"], ["peter", "stop"], ["add", "x"], ["kick", "x"]):
            self.assertTrue(acd_room.allowed(ok), ok)
        for no in (["peter"], ["peter", "post", "x"], ["peter", "setup"], ["post", "x"], ["setup"], [],
                   ["continue", "--topic", "x"]):
            self.assertFalse(acd_room.allowed(no), no)
        self.assertEqual(acd_room.default_runner(Path("/bin/echo"))(["post", "x"])[0], 2)

    def test_the_words_it_passes(self):
        self.assertEqual(acd_room.peter_words("say", "  -rf   what now ", 120),
                         ["peter", "say", "--json", "--wait", "120", "--", "-rf what now"])
        self.assertEqual(acd_room.peter_words("continue", wait=900), ["peter", "continue", "--json", "--wait", "900"])
        self.assertEqual(acd_room.peter_words("stop"), ["peter", "stop", "--json"])

    def test_lines_arrive_as_they_are_printed_in_order(self):
        t0, seen = time.monotonic(), []
        for line in acd_room.peter_lines(self.cmd, "say", "hello there", 30):
            seen.append((round(time.monotonic() - t0, 1), line["type"]))
        self.assertEqual([k for _t, k in seen], ["posted", "reply", "end"])
        self.assertLess(seen[1][0], 1.2, "the reply is handed over before the program ends")
        self.assertEqual(self.args.read_text().split("\n")[:7],
                         ["peter", "say", "--json", "--wait", "30", "--", "hello there"])

    def test_failures_are_one_error_line(self):
        self.assertEqual([x["type"] for x in acd_room.peter_lines(self.dir / "missing", "say", "hi")], ["error"])
        self.assertEqual([x["type"] for x in acd_room.peter_lines(self.cmd, "post", "hi")], ["error"])
        self.assertEqual([x["type"] for x in acd_room.peter_lines(self.cmd, "say", "   ")], ["error"])
        quiet = self.dir / "quiet"
        quiet.write_text("#!/bin/sh\necho 'team-room: cannot reach the Hermes gateway' >&2\nexit 4\n")
        quiet.chmod(0o755)
        (line,) = list(acd_room.peter_lines(quiet, "stop"))
        self.assertEqual(line["type"], "error")
        self.assertIn("cannot reach the Hermes gateway", line["why"])

    def test_the_room_door_can_end_a_turn_being_followed(self):
        door = B.RoomBrain(command=self.cmd)
        got = []
        for line in door.say("hi", wait=30):
            got.append(line["type"])
            if line["type"] == "reply":
                door.cancel()                       # "team room stop" while the replies are still coming
        self.assertEqual(got[:2], ["posted", "reply"])
        self.assertNotIn("end", got)


# ----------------------------------------------------------------------------- the listener
class FakeMic:
    level = 0

    def drain(self):
        pass


class Player:
    """Records what is played, and how many plays overlap (must never be more than one)."""

    def __init__(self, secs=0.0):
        self.secs, self.played, self.now, self.most = secs, [], 0, 0
        self._lock = threading.Lock()

    def play(self, path):
        with self._lock:
            self.now += 1
            self.most = max(self.most, self.now)
        self.played.append(Path(path).read_text())

    def wait(self):
        time.sleep(self.secs)
        with self._lock:
            self.now -= 1

    def stop(self):
        pass


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeRoom:
    """The Team Room's door, scripted: say()/press_continue() yield the given lines; stop() records."""

    def __init__(self, lines=(), cont=(), gate=None):
        self.lines, self.cont, self.gate = list(lines), list(cont), gate
        self.said, self.continued, self.stopped, self.cancelled = [], 0, 0, 0

    def _gen(self, lines):
        for line in lines:
            if line == "WAIT":
                self.gate.wait(5)
                continue
            yield line

    def say(self, text, wait=None):
        self.said.append(text)
        return self._gen(self.lines)

    def press_continue(self, wait=None):
        self.continued += 1
        return self._gen(self.cont)

    def stop(self):
        self.stopped += 1
        if self.gate:
            self.gate.set()
        return [{"type": "end", "outcome": "stopped", "replies": 0}]

    def cancel(self):
        self.cancelled += 1


def reply(seq, profile, name, text):
    return {"type": "reply", "seq": seq, "profile": profile, "name": name, "text": text}


THREE = [{"type": "posted", "seq": 10, "thread": "desk-voice-1-a", "text": "@everyone what now"},
         reply(11, "orchestrator", "Jarvis", "Jarvis says **one**."),
         reply(12, "assistant", "Kylie", "Kylie says two."),
         reply(13, "builder", "Builder", "Builder writes three."),
         reply(14, "simba", "Simba", "Simba says four."),
         {"type": "end", "outcome": "settled", "replies": 4}]


class NoLine:
    """The shared speech line (speechq), stood in: a test writes no gate or ticket files."""

    @contextlib.contextmanager
    def turn(self, *_a, **_k):
        yield

    def set_gate(self, *_a):
        pass


class Listening(unittest.TestCase):
    def setUp(self):
        service.set_muted(False)
        S.BRAIN_FILE.write_text("claude")
        self._saved = (S.ECHO_TAIL_SEC, S.PANE_MODE)
        S.ECHO_TAIL_SEC, S.PANE_MODE = 0.0, False
        self.chimes, self.voices = [], []

        def synth(text, voice=None):
            self.voices.append((text, voice.en if voice else None, voice.source if voice else None))
            if voice is not None and not voice.en and not voice.zh:
                return None                          # no voice set (Builder): a silent line, as tts.py does
            p = Path(tempfile.mkdtemp(prefix="vd-room-say-")) / "say.wav"
            p.write_text(text)
            return p
        self.synth = synth

    def tearDown(self):
        S.ECHO_TAIL_SEC, S.PANE_MODE = self._saved

    def make(self, room, player=None, clock=None):
        lst = L.Listener(mic=FakeMic(), whisper=object(), brain=B.Brain(), player=player or Player(),
                         synth=self.synth, clock=clock or Clock(), chime=self.chimes.append, room=room)
        lst._station_obj = NoLine()
        return lst

    def finish(self, lst):
        job = lst._room_job
        if job is not None and job.thread is not None:
            job.thread.join(10)

    def test_one_prompt_goes_to_the_room_and_each_reply_is_read_in_its_own_voice_in_order(self):
        room = FakeRoom(THREE)
        lst = self.make(room)
        self.assertEqual(lst.handle("Hello team room, what now?"), "room")
        self.finish(lst)
        self.assertEqual(room.said, ["what now?"])                   # the words, no read-back, no summary
        self.assertEqual(lst.player.played, ["Jarvis says one.", "Kylie says two.", "Simba says four."])
        spoken = [(t, en) for t, en, _src in self.voices]
        self.assertEqual(spoken[0], ("Jarvis says one.", voices.voice_for("hermes:orchestrator").en))
        self.assertEqual(spoken[1], ("Kylie says two.", "en-US-AvaNeural"))
        self.assertEqual(spoken[2][1], "")                            # Builder has no voice: shown, not spoken
        self.assertEqual(spoken[3], ("Simba says four.", voices.voice_for("hermes:simba").en))
        self.assertEqual(lst.player.most, 1)                          # never two at once

    def test_it_is_one_shot(self):
        lst = self.make(FakeRoom(THREE))
        lst.handle("Hello team room, what now?")
        self.finish(lst)
        self.assertFalse(lst.awake())
        self.assertFalse(lst._room_armed())
        self.assertEqual(lst.status.state, "asleep")
        self.assertEqual(self.chimes[-1], S.SOUND_ASLEEP)             # the falling pair: over
        self.assertNotIn(S.SOUND_YOUR_TURN, self.chimes)               # no "your turn" open line
        self.assertEqual(lst.handle("and what about tomorrow?"), "ignored")
        self.assertEqual(lst.brain.target(), "claude")                 # the line Peter was on is unchanged
        self.assertEqual(lst.room.said, ["what now?"])

    def test_a_bare_hello_team_room_takes_exactly_the_next_sentence(self):
        clock = Clock()
        room = FakeRoom(THREE)
        lst = self.make(room, clock=clock)
        self.assertEqual(lst.handle("Hello team room."), "room-awake")
        self.assertEqual(self.chimes[-1], S.SOUND_YOUR_TURN)
        self.assertEqual(lst.status.state, "listening")
        clock.t += 4
        self.assertEqual(lst.handle("what should we cook tonight"), "room")
        self.finish(lst)
        self.assertEqual(room.said, ["what should we cook tonight"])
        self.assertEqual(lst.handle("and dessert?"), "ignored")         # one prompt only

    def test_the_wait_for_the_one_prompt_runs_out(self):
        clock = Clock()
        room = FakeRoom(THREE)
        lst = self.make(room, clock=clock)
        lst.handle("hello team room")
        clock.t += S.ROOM_PROMPT_SEC + 1
        self.assertEqual(lst.handle("what should we cook tonight"), "ignored")
        self.assertEqual(room.said, [])

    def test_hello_jarvis_after_a_bare_wake_goes_the_usual_way(self):
        room = FakeRoom(THREE)
        lst = self.make(room)
        lst.handle("hello team room")
        lst.brain.ask = lambda text, on_status=None, to=None: "It is nine."
        self.assertEqual(lst.handle("Hello Jarvis, what time is it?"), "turn")
        self.assertEqual(room.said, [])

    def test_muted_means_muted(self):
        room = FakeRoom(THREE)
        lst = self.make(room)
        service.set_muted(True)
        try:
            self.assertEqual(lst.handle("Hello team room, what now?"), "still-muted")
            self.assertEqual(lst.handle("team room stop"), "still-muted")
        finally:
            service.set_muted(False)
        self.assertEqual((room.said, room.stopped), ([], 0))

    def test_stop_drops_what_was_still_to_be_read_and_sends_slash_stop(self):
        gate = threading.Event()
        room = FakeRoom([THREE[0], THREE[1], "WAIT", THREE[2], THREE[5]], gate=gate)
        lst = self.make(room)
        lst.handle("Hello team room, what now?")
        deadline = time.time() + 5
        while len(lst.player.played) < 1 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(lst.handle("team room stop"), "room-stopped")
        self.finish(lst)
        self.assertEqual(room.stopped, 1)
        self.assertEqual(lst.player.played, ["Jarvis says one.", "Stopped."])   # Kylie's line was never read
        self.assertIsNone(lst._room_job)

    def test_continue_does_slash_continue_and_reads_the_new_replies(self):
        room = FakeRoom(cont=[{"type": "continued", "seq": 30, "thread": "desk-voice-1-a", "voiced": True},
                              reply(31, "assistant", "Kylie", "Picking it up."),
                              {"type": "end", "outcome": "paused", "replies": 1, "messages": 10}])
        lst = self.make(room)
        self.assertEqual(lst.handle("Team room, continue."), "room-continue")
        self.finish(lst)
        self.assertEqual(room.continued, 1)
        self.assertEqual(lst.player.played,
                         ["Picking it up.", "The room paused after 10 messages. Say team room continue to go on."])

    def test_continue_on_a_typed_turn_reads_nothing_of_it(self):
        room = FakeRoom(cont=[{"type": "continued", "seq": 30, "thread": "tg-5", "voiced": False},
                              {"type": "end", "outcome": "continued", "replies": 0}])
        lst = self.make(room)
        lst.handle("team room continue")
        self.finish(lst)
        self.assertEqual(lst.player.played, ["Continued."])

    def test_a_pause_says_how_to_go_on(self):
        lines = [THREE[0], THREE[1], {"type": "end", "outcome": "paused", "replies": 10, "messages": 10}]
        lst = self.make(FakeRoom(lines))
        lst.handle("Hello team room, big question")
        self.finish(lst)
        self.assertEqual(lst.player.played[-1], "The room paused after 10 messages. Say team room continue to go on.")

    def test_a_room_that_cannot_be_reached_is_said_once(self):
        lst = self.make(FakeRoom([{"type": "error", "why": "there are 2 live rooms named Team; nothing was posted"}]))
        lst.handle("Hello team room, hi")
        self.finish(lst)
        self.assertEqual(lst.player.played, ["That did not reach the team room."])
        self.assertIn("2 live rooms", lst.status.data.get("note", ""))

    def test_while_the_room_talks_other_names_wait_and_nothing_overlaps(self):
        gate = threading.Event()
        room = FakeRoom([THREE[0], THREE[1], "WAIT", THREE[2], THREE[5]], gate=gate)
        player = Player(secs=0.05)
        lst = self.make(room, player=player)
        lst.handle("Hello team room, what now?")
        time.sleep(0.2)
        self.assertEqual(lst.status.state, "thinking")
        self.assertEqual(lst.handle("Hello Jarvis, what time is it?"), "room-busy")
        self.assertEqual(lst.handle("Hello team room, another one"), "room-busy")
        self.assertEqual(room.said, ["what now?"])                    # the second prompt was not posted
        gate.set()
        self.finish(lst)
        self.assertEqual(player.most, 1)
        self.assertEqual(player.played[-1], "Kylie says two.")

    def test_a_reply_is_spoken_once(self):
        lst = self.make(FakeRoom(THREE))
        lst.handle("Hello team room, what now?")
        self.finish(lst)
        self.assertEqual(len(lst.player.played), len(set(lst.player.played)))

    def test_the_writers_own_name_tag_is_not_read_aloud(self):
        # the shapes the live room gave on 2026-11-29 (seq 627, 631, 637)
        lines = [THREE[0], reply(1, "orchestrator", "Jarvis", "[Jarvis] Hello from Jarvis."),
                 reply(2, "wanna-buffet", "Wanna Buffet", "[Wanna Buffet] Hello Peter."),
                 reply(3, "tax_angel_esther", "Esther", "**[Esther]** Hello Peter, it's Esther."),
                 reply(4, "assistant", "Kylie", "See [the note] later."),
                 reply(5, "simba", "Simba", "over to you @wanna-buffet and @kylie."),
                 reply(6, "builder", "Builder", "mail me at peter@example.com"), THREE[5]]
        lst = self.make(FakeRoom(lines))
        lst.handle("Hello team room, hi")
        self.finish(lst)
        self.assertEqual(lst.player.played, ["Hello from Jarvis.", "Hello Peter.", "Hello Peter, it's Esther.",
                                             "See [the note] later.", "over to you wanna buffet and kylie."])
        self.assertEqual(L.room_speech("mail me at peter@example.com"), "mail me at peter@example.com")


if __name__ == "__main__":
    unittest.main()
