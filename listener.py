"""Voice Desk, always on: the Mac listens for a name and hands you to that agent.

Run by launchd (install_listener.sh, label com.peter.voice-desk-listener). It sits ASLEEP with
the microphone open and only reacts to a sentence that starts with a name:

    "hey Kylie" / "hey Jarvis"  -> the switchboard (panes.py, Peter 2026-10-21): presses Ctrl+B in
                                   that profile's open herdr window and goes deaf; the real session
                                   answers by its own voice mode. "that's all" / "that's all the
                                   questions I have" / "no further questions" end it there (Hermes
                                   voice.stop_phrases) and the listener waits for the next name.
                                   The window's own stop beep is the only signal (Peter 2026-11-17):
                                   from it the room mic holds what it hears, and acts on it only if
                                   the window then shows "Stop phrase detected" ("hello Jarvis").
    "hey Claude, what time is it" -> one turn here, spoken back (no window to hand to)
    "mute" / "unmute"           -> ignores everything except "unmute" (or M in the dashboard)
    "hello team room, <prompt>" -> the prompt goes into the one live Team room as Peter's line, and each
                                   agent's reply is read aloud in that agent's own voice, one after another
                                   in the room's order (Peter 2026-11-29). One shot: then asleep again.
                                   "team room continue" / "team room stop" = /continue and /stop there.

Voice to a closed window (voice_reach.py, brief 2026-11-25 card B; OFF by default): an agent whose "voice reaches"
setting is "background" and whose window is not open, or cannot be read, gets Peter's words in its HOME session (the
session its window last held), resumed headless; the answer is spoken in that agent's own voice and the line stays
open for the next sentence. A readable window always wins. If Hermes refuses because a window holds the session,
voice says "<name>'s session is open in a window I cannot read" and does nothing else. Every use is logged
("voice reaches: ..." lines).

VOICE_DESK_PANES=0 brings back the old one-shot Hermes turns. Everything is transcribed locally
by whisper-server; only a sentence that starts with a name ever leaves the Mac.

Every agent voice on the Mac goes through one line (speechq.py, Peter 2026-10-22 / 2026-11-07:
one voice at a time). This listener tells that line when there is a pause (gate.json, every
0.5 s and whenever Peter starts or stops talking), and its own lines take their turn in it.

Echo: the mic is DEAF while it speaks and for a second after, and also while any other
program on this Mac is speaking (afplay / say: the Claude Stop hook, Hermes voice mode).
It holds ~/.voice_desk/window.lock like the window does, so the Claude Stop hook stays
silent while it runs, and the window and the listener never both own the mic.

State for the dashboard goes to ~/.voice_desk/listener.json (service.py).
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import settings as S
import freefall_switch
import panes
import service
import speechq
import stt
import tts
import voice_reach
import voices
from brain import ROOM_DISPLAY, ROOM_TARGET, Brain, RoomBrain, addressed, room_call

# VOICE_DESK_LISTENER_DEBUG=1 also logs what it heard and ignored. Off by default: the mic is
# always open, and room talk that was not meant for it should not end up in a file.
DEBUG = os.environ.get("VOICE_DESK_LISTENER_DEBUG") == "1"


def split_long(audio, chunk_sec: float = S.CHUNK_SEC):
    """Cut audio longer than chunk_sec into pieces at the quietest 100 ms near each cut, so a
    long question reaches whisper as several clips it can read instead of one it garbles."""
    import numpy as np
    n, step = len(audio), int(chunk_sec * S.SAMPLE_RATE)
    if n <= step:
        return [audio]
    win = S.SAMPLE_RATE // 10
    pieces, start = [], 0
    while n - start > step:
        lo, hi = start + int(step * 0.6), start + step
        seg = np.asarray(audio[lo:hi], dtype=np.float32)
        frames = seg[: len(seg) // win * win].reshape(-1, win)
        cut = lo + int(np.argmin(np.sqrt((frames ** 2).mean(axis=1)))) * win + win // 2 if len(frames) else hi
        pieces.append(audio[start:cut])
        start = cut
    pieces.append(audio[start:])
    return pieces


def log(msg: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


class ForeignSpeech:
    """Is any other program on this Mac speaking right now? Polled in the background (pgrep
    is a process spawn; the audio callback must stay cheap) and read from the callback."""

    def __init__(self, names=S.FOREIGN_PLAYERS, every: float = 0.25) -> None:
        self.pattern = "|".join(names)
        self.every = every
        self._playing = False
        self._stop = threading.Event()

    def start(self) -> "ForeignSpeech":
        threading.Thread(target=self._poll, daemon=True, name="foreign-speech").start()
        return self

    def _poll(self) -> None:
        while not self._stop.wait(self.every):
            try:
                r = subprocess.run(["/usr/bin/pgrep", "-x", self.pattern], capture_output=True, timeout=5)
                self._playing = r.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                self._playing = False

    def playing(self) -> bool:
        return self._playing

    def stop(self) -> None:
        self._stop.set()


class _Held:
    """Words heard after a handed window stopped recording, waiting for that window's verdict
    (Peter 2026-11-17: the window's first beep is the only signal). verdict: None while waiting,
    "end" = it was an end phrase, act on them; "drop" = a normal turn (or no verdict), never act."""
    __slots__ = ("pane", "until", "verdict")

    def __init__(self, pane: str, until: float) -> None:
        self.pane, self.until = pane, until
        self.verdict: Optional[str] = None


# A Team room reply that starts with its writer's own name tag ("[Kylie] ...", "**[Esther]** ..."): the tag is not
# read aloud, the voice already says who it is. Only that one tag at the very start; the room's text is unchanged.
_NAME_TAG = re.compile(r"^\s*(?:\*\*)?\[[A-Za-z][\w .'-]{0,30}\](?:\*\*)?[\s:,-]*")
_AT_HANDLE = re.compile(r"(?<![\w.])[@＠]([A-Za-z][\w-]*)")   # "@wanna-buffet" is read as "wanna buffet"; mail addresses stay


def room_speech(text: str) -> str:
    """What is read aloud of one Team room reply: its words, without its own leading name tag or the @ signs."""
    text = _NAME_TAG.sub("", str(text or ""), count=1)
    return tts.speakable(_AT_HANDLE.sub(lambda m: m.group(1).replace("-", " ").replace("_", " "), text))


class _RoomJob:
    """One Team room turn whose replies are being read aloud (a prompt, or a spoken Continue)."""
    __slots__ = ("kind", "stopped", "thread", "replies", "outcome")

    def __init__(self, kind: str) -> None:
        self.kind = kind                         # "say" | "continue"
        self.stopped = threading.Event()         # "team room stop": nothing more of it is read aloud
        self.thread: Optional[threading.Thread] = None
        self.replies = 0
        self.outcome = ""


class Listener:
    def __init__(self, mic=None, whisper=None, brain: Optional[Brain] = None, player=None,
                 synth: Callable[..., Optional[Path]] = tts.synthesize,
                 foreign=None, status: Optional[service.Status] = None,
                 clock: Callable[[], float] = time.monotonic,
                 chime: Callable[[str], None] = tts.chime,
                 pane_api=None, room: Optional[RoomBrain] = None,
                 reach: Optional[voice_reach.Reach] = None,
                 freefall: Optional[Callable[[bool], tuple[bool, str]]] = None) -> None:
        self.clock = clock
        # "Freefall on|off" (Peter 2026-12-17): switches Freefall's Live mode; tests pass a recorder.
        self.freefall = freefall or freefall_switch.switch
        self._freefall_name_at = -1e9            # when a bare "Freefall." was last heard (a split "Freefall, off")
        self.chime = chime              # turn-taking tones (tests pass a recorder)
        self.panes = pane_api or panes  # the switchboard: find a herdr window, press Ctrl+B in it
        self.reach = reach or voice_reach.Reach()   # "voice reaches": the setting, the home session, a background turn
        self._bg: Optional[tuple[str, str]] = None  # (target, home session) while the open line goes to the background
        self.handed: Optional[str] = None   # pane id whose own voice chat has the conversation now
        self._hand_pending = False      # handed, but Ctrl+B not yet confirmed (a typed question is running)
        self._hand_quiet = 0            # status-bar reads in a row with no voice chat in that window
        self._hand_hold = 0.0           # pending: do not press Ctrl+B again before this
        self._hand_since = 0.0          # pending since (give up after PANE_GIVE_UP_SEC)
        self._hand_gone = False         # pending: the last Ctrl+B try found the window unreadable (one retry)
        self._hand_active_at = 0.0      # her last recording / transcribing / reply (voice-idle grace from here)
        self._hand_off_seen = False     # voice went off (an end phrase) since she was last active
        self._held: Optional[_Held] = None   # words heard since her recording stopped, waiting for her verdict
        self._held_spent = False        # this recording already had its listening spell (one per recording)
        self._rearm_next = 0.0          # next look at the four windows for an end phrase to undo
        self._pane_cache: dict = {}     # profile -> pane id, refreshed every 30 s
        self._pane_cache_until = 0.0
        self._windows_seen: tuple = (-1e9, ())   # (when, profiles whose window's own mic was open) _poll_windows
        self._in_conversation = False   # a reply was spoken and the open line has not lapsed yet
        self.speaking = False
        self.quiet_until = 0.0          # deaf until then (echo tail after any speech)
        self.follow_until = 0.0         # awake (no name needed) until then
        self.foreign = foreign or ForeignSpeech()
        if mic is None:
            from audio import Microphone
            mic = Microphone(deaf=self.deaf)
        self.mic = mic
        self.whisper = whisper or stt.Whisper()
        self.brain = brain or Brain()
        self.player = player or tts.Player()
        self.synth = synth
        self.status = status or service.Status()
        self._quit = threading.Event()
        self._lock_fh = None
        self._speak_lock = threading.Lock()   # the reply and a "still working" line never overlap
        self._thinking = False                # a "still working" line is only spoken while a turn runs
        self._hand_state = ""                 # the handed window's last status-bar state (for the pause gate)
        self._hearing = False                 # the mic hears Peter right now (the pause gate closes)
        self._station_obj = None              # speechq.Station, made on first use
        # The Team room by voice (Peter 2026-11-29): its own door (the Team Room's `team-room peter`), the one turn
        # whose replies are being read aloud right now (None: none), and how long a bare "hello team room" waits
        # for its one prompt.
        self.room = room or RoomBrain()
        self._room_job: Optional[_RoomJob] = None
        self._room_armed_until = 0.0

    # -- the echo guard -------------------------------------------------------------------------
    def deaf(self) -> bool:
        """True while the mic must not be heard: we are speaking, something else on this Mac
        is speaking, or less than ECHO_TAIL_SEC has passed since either stopped."""
        now = self.clock()
        if self.handed and self._held is None:   # a Hermes window has the conversation; its own voice mode listens
            return True
        if self.speaking:
            return True
        if self.foreign.playing():
            self.quiet_until = max(self.quiet_until, now + S.ECHO_TAIL_SEC)
            return True
        if self._voice_on_air():                 # any voice in the shared line is playing (or just ended)
            return True
        return now < self.quiet_until

    @staticmethod
    def _voice_on_air() -> bool:
        """speechq's on-air marker (the same rule the Hermes windows' own mics follow). Never raises.
        Our own lines are left out: speak() already keeps us deaf for them (self.speaking + quiet_until, on
        our own clock); the marker is for the other mics."""
        try:
            m = speechq.read_onair()
            if not m or m.get("owner") == speechq.LISTENER:
                return False
            return speechq.mic_deaf(tail=S.ECHO_TAIL_SEC, marker=m)
        except Exception:
            return False

    # -- the speech line (speechq.py): the pause signal and our own place in the line ------------
    _LISTENING = ("recording", "transcribing")   # a handed window's own mic is open: no reply on top of it

    def _station(self):
        if self._station_obj is None:
            try:
                self._station_obj = speechq.Station()
            except Exception as exc:
                log(f"speech line unavailable: {exc}")
        return self._station_obj

    def _gate_now(self) -> tuple[bool, str, Optional[str]]:
        """(open, why, current): may a waiting agent reply play now, and who Peter is talking with."""
        target = self.brain.target() if (self.handed or self.awake() or self._thinking) else ""
        current = target.split(":", 1)[-1] if target else None
        if self._hearing:
            return False, "Peter is talking", current
        if self.handed and self._hand_state in self._LISTENING:
            return False, f"{self.brain.name(target)} is listening", current
        busy = self._windows_listening()
        if busy:                                      # a window Peter talks to by himself (not handed) records too
            return False, " and ".join(str(S.HERMES_DISPLAY_NAMES.get(p) or p) for p in busy) + " is listening", current
        if not self.handed and self.awake() and not self._thinking:
            return False, "waiting for Peter", current
        return True, "", current

    def _publish_gate(self) -> None:
        st = self._station()
        if st is None:
            return
        try:
            st.set_gate(*self._gate_now())
        except Exception as exc:                       # a full disk never stops the mic
            log(f"gate not written: {exc}")

    # -- every Hermes window's own mic (2027-01-01): a reply never plays into a window that records -------
    # Peter went on talking in Kylie's window after the listener had handed back; her mic recorded while the
    # gate was open, and another session's spoken report became his turn. So the gate now closes while ANY
    # Hermes window's voice bar shows recording / transcribing, handed or not. One look at every window about
    # once a second (WINDOW_MIC_POLL_SEC, its own thread: herdr reads take milliseconds, a hung one up to 5 s).
    # A failed read counts as not recording, and a look older than WINDOW_MIC_STALE_SEC is not believed, so a
    # herdr hiccup can never keep the gate closed (speechq also stops waiting after PAUSE_WAIT_MAX_SEC).
    def _window_panes(self) -> dict:
        """profile -> pane id of every open Hermes window (looked up again every 30 s)."""
        now = self.clock()
        if now >= self._pane_cache_until:
            self._pane_cache = {p: self.panes.find(p) for p in S.HERMES_DISPLAY_NAMES}
            self._pane_cache_until = now + 30
        return self._pane_cache

    def _window_state(self, pane: str) -> str:
        quick = getattr(self.panes, "quick_state", None)    # one read, no "off" double-check (panes.quick_state)
        return quick(pane) if quick else self.panes.state(pane)

    def _poll_windows(self) -> tuple:
        """One look at every Hermes window: the profiles whose own mic is open (recording or transcribing)."""
        busy = []
        for profile, pane in list(self._window_panes().items()):
            if not pane:
                continue
            try:
                st = self._window_state(pane)
            except Exception:                          # noqa: BLE001  unreadable = not recording
                continue
            if st in self._LISTENING:
                busy.append(profile)
        before = self._windows_seen[1]
        self._windows_seen = (self.clock(), tuple(busy))
        if tuple(busy) != before:
            self._publish_gate()                       # at once, not at the next tick
        return tuple(busy)

    def _windows_listening(self) -> tuple:
        at, busy = self._windows_seen
        return busy if self.clock() - at < S.WINDOW_MIC_STALE_SEC else ()

    def _watch_windows(self) -> None:
        while not self._quit.wait(S.WINDOW_MIC_POLL_SEC):
            if not S.PANE_MODE:
                continue
            try:
                self._poll_windows()
            except Exception as exc:                   # noqa: BLE001  never wedges the gate shut
                self._windows_seen = (self.clock(), ())
                log(f"window mic watch failed: {exc}")

    @contextlib.contextmanager
    def _on_air(self):
        """Take our place in the shared line for one line of our own: it waits for an agent's
        sentence that is playing (and briefly for a reply that is mid-way), and no agent's sentence
        starts on top of it. Any trouble with the line -> just speak."""
        st = self._station()
        with contextlib.ExitStack() as stack:
            if st is not None:
                try:
                    stack.enter_context(st.turn(speechq.LISTENER, gated=False, known=(), abort=self._quit.is_set))
                except speechq.Cut:
                    raise
                except Exception as exc:
                    log(f"speech line skipped: {exc}")
            yield

    @contextlib.contextmanager
    def _airing(self):
        """Our own line is playing: the on-air marker says so, so the Hermes windows' mics are deaf for it too.
        The player's own process when it has one (tts.Player), else ours. Any trouble -> just speak."""
        st = self._station()
        proc = getattr(self.player, "_proc", None)
        pid = getattr(proc, "pid", None) or os.getpid()
        with contextlib.ExitStack() as stack:
            if st is not None:
                try:
                    stack.enter_context(st.airing(speechq.LISTENER, pid))
                except Exception as exc:
                    log(f"on-air marker not written: {exc}")
            yield

    # -- state ------------------------------------------------------------------------------------
    def awake(self) -> bool:
        return self.clock() < self.follow_until

    def _rest_state(self) -> str:
        if self.handed:
            return "handed"
        if service.is_muted():
            return "muted"
        if self._room_job is not None:            # the Team room is answering; the mic still hears "team room stop"
            return "thinking"
        return "listening" if (self.awake() or self._room_armed()) else "asleep"

    def settle(self) -> None:
        self.status.set_state(self._rest_state())

    def _on_the_line(self, target: str) -> None:
        self.status.update(target=target, name=self.brain.name(target))

    # -- speaking ---------------------------------------------------------------------------------
    def speak(self, text: str, after: str = "", only_if: Callable[[], bool] = lambda: True,
              target: Optional[str] = None) -> None:
        """Say text with the mic deaf, then keep it deaf for ECHO_TAIL_SEC. One voice at a time:
        a second caller waits; `only_if` is checked again once it is its turn. `target` speaks as that agent
        (a Team room reply) instead of whoever is on the line."""
        if not text:
            return
        # Speak as whoever is on the line, with that agent's own voice from agents.toml (voices.py) and nothing
        # else: no voice, or a failed voice, is a silent line (Peter 2026-11-11). Test stubs take one argument.
        try:
            voice = voices.voice_for(target or self.brain.target())
            path = self.synth(text, voice)
        except TypeError:
            voice = None
            path = self.synth(text)
        if voice is not None:
            self.status.update(voice=voices.short(voice), voice_source=voice.source, voice_failed=None)
        if not path:
            silent_by_design = voice is not None and not voice.en and not voice.zh
            self.status.update(note="silent: no voice is set for this agent" if silent_by_design else
                               "silent: this agent's voice failed and no other voice is used",
                               voice_failed=None if silent_by_design else time.time())
            return
        try:
            with self._speak_lock, self._on_air():
                if not only_if():
                    return
                self.speaking = True
                self.mic.drain()
                self.status.set_state("speaking")
                try:
                    self.player.play(path)
                    with self._airing():
                        self.player.wait()
                    tail_end = self.clock() + S.ECHO_TAIL_SEC
                    self.quiet_until = max(self.quiet_until, tail_end)
                    while self.clock() < tail_end and not self._quit.is_set():   # the light stays "speaking" while deaf
                        time.sleep(0.05)
                finally:
                    self.speaking = False
                    self.mic.drain()
                    if after:
                        self.status.set_state(after)
        except speechq.Cut:                            # quitting while in line: say nothing
            pass
        finally:
            shutil.rmtree(Path(path).parent, ignore_errors=True)

    def _status_line(self, phrase: str) -> None:
        """'still working on it' while a brain thinks (called from the brain's ticker thread).
        Dropped if the answer arrived in the meantime."""
        if not self._thinking:
            return
        self.status.update(note=phrase)
        self.speak(phrase + ".", after="thinking", only_if=lambda: self._thinking)

    # -- one heard sentence -----------------------------------------------------------------------
    def handle(self, text: str) -> str:
        """Act on one transcribed sentence. Returns what happened (for logs and tests):
        ignored | muted | unmuted | still-muted | awake | stopped | turn"""
        text = (text or "").strip()
        if not text:
            return "ignored"
        norm = stt.normalize(text)
        # Asleep, the listener needs a hail ("hey Jarvis", "ok Kylie", "talk to Esther"); a bare name in
        # passing ("Jarvis said...") stays ignored. Once awake, the name alone still switches the line.
        hit = addressed(text, hailed=not self.awake())
        if hit is None and not self.awake():
            hit_bare = addressed(text)                           # "Jarvis, mute" still counts as "mute" below
        else:
            hit_bare = hit
        bare = stt.normalize(hit_bare[1]) if hit_bare else norm
        mute_words = {stt.normalize(w) for w in S.MUTE_WORDS}
        unmute_words = {stt.normalize(w) for w in S.UNMUTE_WORDS}

        if service.is_muted():
            # whisper sometimes hears "unmute" as "mute"; nobody says "mute" to a muted mic, so both
            # unmute. A long pause-less stretch can glue "unmute" onto other words, so it counts anywhere.
            if bare in unmute_words or bare in mute_words or re.search(r"\bun\s?mute\b", norm):
                service.set_muted(False)
                self.follow_until = 0.0
                self.speak("Listening again. Say a name to start.", after="asleep")
                log("unmuted by voice")
                return "unmuted"
            self.status.update(ignored="(muted)")
            return "still-muted"
        if bare in mute_words:
            service.set_muted(True)
            self.follow_until = 0.0
            self.speak("Muted. Say unmute when you want me back.", after="muted")
            log("muted by voice")
            return "muted"

        # "Freefall on" / "Freefall off" (Peter 2026-12-17): a command for this listener, asleep or awake, never a
        # turn: the words do not go to any agent (freefall_switch.py).
        on = freefall_switch.phrase(text)
        if on is None and freefall_switch.bare_off(text) \
                and self.clock() - self._freefall_name_at <= freefall_switch.SPLIT_SEC:
            on = False                           # "Freefall." then "Off.": one phrase split by a pause
        self._freefall_name_at = self.clock() if freefall_switch.bare_name(text) else -1e9
        if on is not None:
            worked, line = self.freefall(on)
            log(f"freefall live {'on' if on else 'off'}: {line}")
            self.speak(line, after=self._rest_state())
            return f"freefall-{'on' if on else 'off'}" if worked else "freefall-failed"

        room = self._room_heard(text)            # "hello team room ..." / "team room continue|stop"
        if room is not None:
            return room

        if hit:
            target, rest = hit
            if S.PANE_MODE and target.startswith("hermes:"):
                return self.hand_off(target, rest)
            self.brain.set_target(target)
            self._on_the_line(target)
            if not rest:
                self.speak(f"{self.brain.name(target)} here.", after="listening")
                self.follow_until = self.clock() + S.FOLLOW_UP_SEC
                self.settle()
                return "awake"
            text = rest
        elif not self.awake():
            # a bare name + a control word ("Jarvis, stop") is harmless and still obeyed while asleep
            if hit_bare and bare in {stt.normalize(w) for w in S.STOP_WORDS | S.SLEEP_WORDS | S.GOODBYE_WORDS}:
                self.follow_until = 0.0
                self.settle()
                return "stopped"
            self.status.update(ignored=text[:80])
            return "ignored"
        else:
            target = self.brain.target()
            self._on_the_line(target)

        norm = stt.normalize(text)
        ending = self._end_phrase(text)
        if ending is not None:
            # the safe phrase (Peter 2026-10-21): answer whatever came with it, then close the line
            if ending:
                self.turn(ending, target, last=True)
            else:
                self.speak(S.SIGN_OFF, after="asleep")
            self.follow_until = 0.0
            self._in_conversation = False
            log(f"conversation ended by safe phrase ({self.brain.name(target)})")
            self._chime(S.SOUND_ASLEEP)
            self.settle()
            return "ended"
        if norm in {stt.normalize(w) for w in S.STOP_WORDS | S.SLEEP_WORDS | S.GOODBYE_WORDS}:
            self.follow_until = 0.0
            self._in_conversation = False             # ended on purpose: "Okay." says so, no falling tone
            if norm not in {stt.normalize(w) for w in S.STOP_WORDS}:
                self.speak("Okay.", after="asleep")
            self.settle()
            return "stopped"
        for w in S.TRAILING_SEND_WORDS:
            if text.lower().endswith(" " + w):
                text = text[: -len(w) - 1].rstrip()
        self.turn(text, target)
        return "turn"

    # -- the Team room by voice (Peter 2026-11-29, card t_afc3bc04) --------------------------------------
    # "hello team room, <prompt>": the prompt goes into the one live Team room as Peter's line, through the Team
    # Room's own command. Each agent's reply is read aloud in that agent's own voice (agents.toml), one at a time in
    # the order the room logged them, on a worker thread, so the mic keeps listening for "team room stop" between
    # replies. One shot: no open line afterwards, the next room prompt needs "hello team room" again. Nothing is read
    # back before posting, and nothing is summarised: each reply is said as the agent wrote it.
    def _room_armed(self) -> bool:
        return self.clock() < self._room_armed_until

    def _room_heard(self, text: str) -> Optional[str]:
        """The room's part of handle(): what it did, or None when the sentence is not for the room."""
        call = room_call(text)
        if call is None and self._room_armed():
            self._room_armed_until = 0.0              # the ONE prompt after a bare "hello team room"
            if addressed(text, hailed=True) is not None:
                return None                           # "hello Jarvis" instead: he changed his mind, the usual way
            return self.room_say(text)
        if call is None:
            if self._room_job is not None and addressed(text, hailed=True) is not None:
                # another agent's mic would hear the room's voices: the room has the speakers until it is done
                self.speak("The team room is still talking. Say team room stop first.")
                return "room-busy"
            return None
        kind, rest = call
        if kind == "stop":
            return self.room_stop()
        if kind == "continue":
            return self.room_continue()
        if self._room_job is not None:
            self.speak("The team room is still answering. Say team room stop first.")
            return "room-busy"
        if kind == "wake":
            self.follow_until, self._in_conversation = 0.0, False
            self._room_armed_until = self.clock() + S.ROOM_PROMPT_SEC
            self.status.update(target=ROOM_TARGET, name=ROOM_DISPLAY, heard="", reply="", note="")
            log("team room: listening for the one prompt")
            self._chime(S.SOUND_YOUR_TURN)
            self.settle()
            return "room-awake"
        return self.room_say(rest)

    def room_say(self, prompt: str) -> str:
        """Post the prompt as Peter's line (no read-back), then read the replies aloud as they land."""
        prompt = (prompt or "").strip()
        self._room_armed_until = 0.0
        self.follow_until, self._in_conversation = 0.0, False
        if self._room_job is not None:
            self.speak("The team room is still answering. Say team room stop first.")
            return "room-busy"
        if not re.sub(r"[\W_]", "", prompt):
            self.settle()
            return "ignored"
        self.status.update(target=ROOM_TARGET, name=ROOM_DISPLAY, heard=prompt, reply="", note="sent to the Team room",
                           turns=self.status.data.get("turns", 0) + 1)
        log(f"team room <- Peter: {prompt[:80]!r}")
        self._chime(S.SOUND_GOT_IT)                   # "got your words" (the same cue as tts.tick() in every turn)
        self._start_room_job("say", prompt)
        return "room"

    def room_continue(self) -> str:
        """"team room continue" = /continue in the room. A voice-started turn's new replies are read aloud too."""
        self._room_armed_until = 0.0
        self.follow_until, self._in_conversation = 0.0, False
        if self._room_job is not None:
            self.speak("The team room is still answering. Say team room stop first.")
            return "room-busy"
        log("team room: continue (by voice)")
        self.status.update(target=ROOM_TARGET, name=ROOM_DISPLAY, heard="continue", reply="", note="")
        self._start_room_job("continue", "")
        return "room-continue"

    def room_stop(self) -> str:
        """"team room stop" = /stop in the room; whatever of the room was still to be read aloud is dropped."""
        self._room_armed_until = 0.0
        self.follow_until, self._in_conversation = 0.0, False
        job = self._room_job
        if job is not None:
            job.stopped.set()
        self.player.stop()
        log("team room: stop (by voice)")
        lines = self.room.stop()
        err = next((x for x in lines if x.get("type") == "error"), None)
        if err:
            log(f"team room: stop not sent: {str(err.get('why'))[:160]}")
            self.status.update(note=f"team room: {str(err.get('why'))[:120]}")
            self.speak("I could not reach the team room to stop it.")
        else:
            self.speak("Stopped.")
        self.settle()
        return "room-stopped"

    def _start_room_job(self, kind: str, text: str) -> None:
        job = _RoomJob(kind)
        self._room_job = job
        job.thread = threading.Thread(target=self._room_run, args=(job, text), daemon=True, name="team-room")
        job.thread.start()
        self.settle()

    def _room_run(self, job: "_RoomJob", text: str) -> None:
        """The worker: follow the Team Room's lines and read each reply aloud, in order, one at a time."""
        def live() -> bool:
            return not job.stopped.is_set() and not self._quit.is_set()
        try:
            lines = self.room.say(text) if job.kind == "say" else self.room.press_continue()
            for line in lines:
                if not live():
                    break
                kind = line.get("type")
                if kind == "posted":
                    log(f"team room: posted as Peter (seq {line.get('seq')})")
                elif kind == "reply":
                    who, name = f"hermes:{line.get('profile')}", str(line.get("name") or "?")
                    words = room_speech(str(line.get("text") or ""))
                    job.replies += 1
                    log(f"team room: reply {job.replies} from {name} (seq {line.get('seq')})")
                    self.status.update(reply=f"{name}: {str(line.get('text') or '')[:400]}")
                    if words:
                        self.speak(words, target=who, only_if=live)
                        self.settle()                 # back to "thinking" while the room may say more
                elif kind == "failed":
                    log(f"team room: {line.get('name')} hit an error (seq {line.get('seq')}): "
                        f"{str(line.get('why'))[:120]}")
                elif kind == "error":
                    log(f"team room: NOT done: {str(line.get('why'))[:200]}")
                    self.status.update(note=f"team room: {str(line.get('why'))[:120]}")
                    self.speak("That did not reach the team room." if job.kind == "say"
                               else "The team room did not continue.", only_if=live)
                elif kind == "end":
                    job.outcome = str(line.get("outcome") or "")
                    log(f"team room: {job.outcome} after {job.replies} spoken repl{'y' if job.replies == 1 else 'ies'}")
                    said = self._room_end_line(line)
                    if said:
                        self.speak(said, only_if=live)
        except Exception as exc:                      # one bad room turn never stops the listener
            log(f"team room: failed: {exc}")
        finally:
            if self._room_job is job:
                self._room_job = None
            try:
                self._on_the_line(self.brain.target())
            except Exception:
                pass
            if not job.stopped.is_set() and not self._quit.is_set():
                self._chime(S.SOUND_ASLEEP)           # over: the next room prompt needs "hello team room" again
            self.settle()

    @staticmethod
    def _room_end_line(line: dict) -> str:
        """What Peter hears when a room turn ends without its replies saying so themselves."""
        outcome = line.get("outcome")
        if outcome == "paused":
            n = line.get("messages")
            return (f"The room paused after {n} messages. " if n else "The room paused. ") + \
                "Say team room continue to go on."
        if outcome == "nothing_paused":
            return "Nothing is paused in the team room."
        if outcome == "continued":
            return "Continued."
        if outcome == "timeout":
            return "The room is still talking. The rest is in the room."
        return ""

    _FILLER = re.compile(r"\b(i have|ive got|i've got|i got|i have got|thanks|thank you|okay|ok|so|well|alright|"
                         r"all right|thats it|that's it|thats all|that's all|for now|and|then|good|great|perfect|cool)\b")

    def _end_phrase(self, text: str) -> Optional[str]:
        """None = no safe phrase. "" = only the phrase (plus thanks/names): just sign off.
        Otherwise the question that came with it, phrase removed, to be answered last."""
        norm = stt.normalize(text)
        for phrase in S.END_PHRASES:
            p = stt.normalize(phrase)
            if not p or p not in norm:
                continue
            left = self._FILLER.sub(" ", norm.replace(p, " "))
            names = {stt.normalize(a) for _, (_, aliases) in S.NAMES.items() for a in aliases}
            words = [w for w in left.split() if w not in names and w not in {"hey", "hi"}]
            if len(words) <= 3:
                return ""
            return re.sub(re.escape(phrase), " ", text, flags=re.I).strip(" ,.;:!?-") or ""
        return None

    def turn(self, text: str, target: str, last: bool = False, checked: bool = False) -> None:
        """One turn, spoken back. While the line goes to an agent's home session in the background (voice reaches,
        card B), the turn runs there instead of the brain, unless the agent's window can be read again (checked=True:
        hand_off has just looked)."""
        bg = self._bg if self._bg is not None and self._bg[0] == target else None
        if self._bg is not None and bg is None:       # the line moved to someone else: background is over
            self._bg = None
        if bg is not None and not checked:
            pane = self._window_now(target)
            if pane is not None:                      # a readable window is open again: the window wins, never both
                self._bg = None
                log(f"voice reaches: {self.brain.name(target)}'s window is open again ({pane}); the window wins")
                self.hand_off(target, text)
                return
        self.status.update(heard=text, reply="", note="", turns=self.status.data.get("turns", 0) + 1)
        self.status.set_state("thinking")
        log(f"turn -> {self.brain.name(target)}: {text[:80]!r}" + (" (background)" if bg else ""))
        t0 = time.monotonic()
        try:
            tts.tick()
        except Exception:
            pass
        self._thinking = True
        ok = True
        try:
            if bg is not None:
                reply, ok = self._background_turn(text, target, bg[1])
            else:
                reply = self.brain.ask(text, on_status=self._status_line, to=target)
        except Exception as exc:                      # keep listening whatever one turn does
            reply = f"I hit an error: {exc}"
        finally:
            self._thinking = False
        self.status.update(reply=reply, note="", took=round(time.monotonic() - t0, 1))
        log(f"reply from {self.brain.name(target)} in {time.monotonic()-t0:.1f}s: {reply[:80]!r}")
        self.speak(tts.speakable(reply) or "I did not get an answer back.")
        if not ok:                                    # refused or failed in the background: say it once, line closed
            self._bg = None
            self.follow_until = 0.0
            self._in_conversation = False
            self.settle()
            return
        if last:                                      # the safe phrase came with this question: no open line
            self._bg = None
            return
        # Peter 2026-10-21: keep the conversation open after every reply, so the back-and-forth needs
        # no name; the pop says "your turn", silence for CONVERSATION_SEC ends it (falling tone).
        self.follow_until = self.clock() + S.CONVERSATION_SEC
        self._in_conversation = True
        self._chime(S.SOUND_YOUR_TURN)
        self.settle()

    # -- the switchboard: hand the conversation to an open Hermes window ---------------------------
    def hand_off(self, target: str, rest: str) -> str:
        """'hey Kylie [, question]': press Ctrl+B in Kylie's herdr window and get out of the way.
        Her own voice mode does the conversation; ours stays deaf until it ends."""
        name = self.brain.name(target)
        profile = target.split(":", 1)[1]
        self._bg = None                          # every hail decides afresh: a readable window always wins
        self._on_the_line(target)
        self.brain.set_target(target)
        pane = self.panes.find(profile)
        note = getattr(self.panes, "find_note", lambda _p: "")(profile)
        if note:
            log(f"switchboard: {name}: {note}")      # never two windows for one agent without saying so
        mode = self._reach_mode(profile)
        if pane is None:
            if mode == voice_reach.BACKGROUND:
                # not the plain "no open window" line: the voice check counts that one as a failed "hello"
                log(f"switchboard: no open window for {profile}; voice reaches background")
                return self._go_background(target, rest, "not open")
            log(f"switchboard: no open window for {profile}")
            self.speak(f"{name}'s window is not open.", after="asleep")
            self.follow_until = 0.0
            self.settle()
            return "no-window"
        self.follow_until = 0.0
        self._in_conversation = False
        self._hand_quiet = 0
        self.status.update(heard=rest or "", reply="", note=f"talking in {name}'s window", pane=pane)
        if rest:
            # Peter's spec: the name picks the window, then her own mic takes the question. A question
            # glued to the name was heard only by us, so say so instead of silently losing it. With voice
            # reaching the background, a window that cannot be read is not told to listen: the question then
            # goes to the home session instead (card B).
            log(f"switchboard: {name}: question with the name not passed on ({rest[:60]!r})")
            if mode != voice_reach.BACKGROUND or self._hand_look(pane)[0] != "gone":
                self.speak(f"{name} is listening, say that again after the beep.")
        result = self._start_window(pane, name)
        if result == "gone":
            # 2026-11-25: one unreadable read is not a closed window. Look again once, a second later (the
            # window may also have a new pane id), before Peter hears that it could not be started.
            log(f"switchboard: {name} ({pane}) could not be read ({self._read_report(pane)}); trying once more")
            time.sleep(S.PANE_GONE_RETRY_SEC)
            pane = self.panes.find(profile) or pane
            result = self._start_window(pane, name)
        self._hand_state = ""
        self._hand_active_at, self._hand_off_seen = self.clock(), False
        self._held, self._held_spent = None, False
        if result == "started":
            self.handed, self._hand_pending = pane, False
            log(f"switchboard: {name} ({pane}) is listening")
            self.settle()
            return "handed"
        if result == "busy":                       # she is mid-answer to something typed: open it when she is done
            self.handed, self._hand_pending = pane, True
            self._hand_gone = False
            self._hand_hold = self.clock() + S.PANE_RETRY_SEC
            self._hand_since = self.clock()
            log(f"switchboard: {name} ({pane}) is busy; mic opens when she is done")
            self.settle()
            return "handed"
        log(f"switchboard: {name} ({pane}) would not start voice ({result})"
            + (f"; read sources: {self._read_report(pane)}" if result == "gone" else ""))
        if result == "gone" and mode == voice_reach.BACKGROUND:
            return self._go_background(target, rest, "unreadable")
        self.speak(self._no_start_line(name, result), after="asleep")
        self.settle()
        return "no-window"

    # -- voice to a closed window (voice_reach.py, card B): the home session, resumed in the background --------------
    def _reach_mode(self, profile: str) -> str:
        """The agent's "voice reaches" setting; anything that cannot be read is "window" (today's behaviour)."""
        try:
            return self.reach.mode(profile)
        except Exception as exc:                      # noqa: BLE001  a bad file never changes what voice does
            log(f"voice reaches: the setting could not be read ({type(exc).__name__}); window only")
            return voice_reach.WINDOW

    def _window_now(self, target: str) -> Optional[str]:
        """Is the agent's window open again and readable (between two background turns)? A failed look, or a window
        that cannot be read, is no window: background goes on (Hermes refuses if that window holds the session)."""
        try:
            pane = self.panes.find(target.split(":", 1)[1])
            if pane is None or self._hand_look(pane)[0] == "gone":
                return None
            return pane
        except Exception:                             # noqa: BLE001
            return None

    def _go_background(self, target: str, rest: str, window: str) -> str:
        """'hello <name>' found no window (or one that cannot be read) and voice reaches the background: the line
        now goes to the agent's home session. With a question, it is asked at once; without, the line opens for
        it. No home session recorded: say so, and nothing runs."""
        name = self.brain.name(target)
        profile = target.split(":", 1)[1]
        try:
            home = self.reach.home(profile)
        except Exception as exc:                      # noqa: BLE001
            log(f"voice reaches: {name}'s home session could not be read ({type(exc).__name__})")
            home = ""
        r = voice_reach.route(name, voice_reach.BACKGROUND, window, home)
        self.follow_until = 0.0
        self._in_conversation = False
        if r.to != voice_reach.TO_BACKGROUND:
            log(f"voice reaches: {name}: {r.why}; nothing was run")
            where = "is not open" if window == "not open" else "cannot be read"
            self.speak(f"{name}'s window {where}, and I do not know {name}'s home session yet.", after="asleep")
            self.settle()
            return "no-window"
        self._bg = (target, r.session)
        log(f"voice reaches: {name}'s window is {window}; background turns on home session "
            f"{voice_reach.short(r.session)} ({profile})")
        self.status.update(heard=rest or "", reply="", note=f"talking to {name}'s session in the background", pane="")
        if rest:
            self.turn(rest, target, checked=True)
            return "background"
        closed = "closed" if window == "not open" else "not readable"
        self.speak(f"{name}'s window is {closed}. Go ahead, I will pass it on.", after="listening")
        self.follow_until = self.clock() + S.FOLLOW_UP_SEC
        self.settle()
        return "background"

    def _background_turn(self, text: str, target: str, session: str) -> tuple[str, bool]:
        """ONE headless turn on the home session (voice_reach.background_turn): (what to say, went well). Never
        retried, never moved to another session; every use is logged."""
        name = self.brain.name(target)
        profile = target.split(":", 1)[1]
        t0 = time.monotonic()
        try:
            reply = self.reach.turn(profile, name, session, text)
        except Exception as exc:                      # noqa: BLE001
            reply = voice_reach.Reply(False, f"I could not reach {name}'s session.", detail=f"{type(exc).__name__}")
        took = time.monotonic() - t0
        if reply.ok:
            log(f"voice reaches: {name} answered in the background on {voice_reach.short(session)} in {took:.1f}s")
        elif reply.refused:
            log(f"voice reaches: {name}'s session {voice_reach.short(session)} is held by another program; refused "
                f"({reply.detail[:120]}); nothing else tried")
        else:
            log(f"voice reaches: {name}'s background turn on {voice_reach.short(session)} failed after {took:.1f}s "
                f"({reply.detail[:120]})")
        return reply.say, reply.ok

    def _start_window(self, pane: str, name: str) -> str:
        """panes.start(): ONE Ctrl+B, then a patient wait for the window to really record (2026-11-25: Kylie's
        window opened its microphone ~32 s after the press). If ● REC has not shown after PANE_SLOW_SAY_SEC,
        Peter hears "<name>'s window is slow, one moment." once. How long the start took goes in the log."""
        done, rec_up, said = threading.Event(), threading.Event(), []

        def on_wait(waited: float, rec_seen: bool) -> None:
            if rec_seen:
                rec_up.set()                           # her mic is opening: anything we say now could be recorded
                if said and self.speaking:
                    self.player.stop()                 # cut our "one moment" short rather than talk into her mic
            if said or rec_seen or waited < S.PANE_SLOW_SAY_SEC:
                return
            said.append(waited)
            log(f"switchboard: {name}'s window has not reacted {waited:.0f} s after Ctrl+B; waiting, no second press")
            threading.Thread(target=self._say_slow, args=(name, done, rec_up), daemon=True,
                             name="slow-window").start()

        try:
            result = self.panes.start(pane, on_wait=on_wait)
        finally:
            done.set()
        report = getattr(self.panes, "start_report", None)
        took = report(pane) if report else ""
        if took and not took.startswith("not pressed"):   # a busy window is retried every 2 s: no log line each time
            log(f"switchboard: {name} ({pane}) start: {took}")
        return result

    def _say_slow(self, name: str, done: threading.Event, rec_up: threading.Event) -> None:
        """The "one moment" line, dropped if her window started recording (or the start ended) before our turn."""
        self.speak(f"{name}'s window is slow, one moment.", only_if=lambda: not done.is_set() and not rec_up.is_set())
        self.settle()

    def _read_report(self, pane: str) -> str:
        """What each herdr read source gave for this window (panes.read_report); a stand-in may have none."""
        report = getattr(self.panes, "read_report", None)
        return report(pane) if report else "no read report"

    @staticmethod
    def _no_start_line(name: str, result: str) -> str:
        """What Peter hears when a window would not record: never "is listening" (Kylie 2026-11-17)."""
        if result == "draft":
            return f"{name}'s window has unsent typing, so I left it alone."
        if result == "mic-stuck":
            return f"{name}'s microphone is stuck. That window needs voice switched off and on again."
        if result == "gone":
            return f"I could not read {name}'s window, so I could not start {name}'s microphone."
        return f"I could not start {name}'s microphone."

    def _watch_hand(self) -> None:
        """Called by the ticker while a window has the conversation: open its mic when it is free
        (pending), and take the line back when its voice chat is over."""
        pane = self.handed
        if not pane:
            return
        if self._hand_pending:
            if self.foreign.playing():             # she is still speaking her answer: Ctrl+B now would cut her off
                self._hand_hold = self.clock() + S.ECHO_TAIL_SEC + 0.5
                return
            if self.clock() < self._hand_hold:
                return
            if self.clock() - self._hand_since > S.PANE_GIVE_UP_SEC:
                return self._take_back("window stayed busy")
            self._hand_hold = self.clock() + S.PANE_RETRY_SEC
            # one press and the same patient wait as hand_off (a slow window holds this tick up to PANE_START_SEC)
            result = self._start_window(pane, self.brain.name(self.brain.target()))
            if result == "gone" and not self._hand_gone:
                # one unreadable read is a hiccup: read again at the next retry (PANE_RETRY_SEC, >= 1 s) first
                self._hand_gone = True
                log(f"switchboard: {pane} could not be read ({self._read_report(pane)}); trying once more")
                return
            self._hand_gone = False
            if result == "started":
                self._hand_pending, self._hand_quiet = False, 0
                self._hand_active_at, self._hand_off_seen = self.clock(), False
                log(f"switchboard: {pane} is listening")
            elif result in ("gone", "no-voice", "draft", "no-rec", "mic-stuck"):
                if result in ("no-rec", "mic-stuck", "gone"):     # say it, never a silent "listening" that is not
                    log(f"switchboard: {pane} would not start voice ({result})"
                        + (f"; read sources: {self._read_report(pane)}" if result == "gone" else ""))
                    self.speak(self._no_start_line(self.brain.name(self.brain.target()), result))
                self._take_back(f"window {result}")
            return                                 # busy: try again in PANE_RETRY_SEC
        st, tail = self._hand_look(pane)
        self._hand_state = st
        now = self.clock()
        # Peter 2026-11-17: her first beep (recording stopped) is the only signal. An end phrase on her screen
        # hands back at once, silently; words heard since her recording stopped then count ("hello Jarvis").
        verdict = panes.heard_verdict(tail) if st not in ("recording", "busy", "gone") else "pending"
        if verdict == "end" or (st == "off" and self._held is not None):
            return self._take_back("voice mode off (end phrase)", end_phrase=True)
        if st == "recording":
            self._held_spent = False               # a new recording: it gets its own listening spell
        if self._held is not None:
            if st in ("recording", "busy", "gone") or verdict == "nothing" or now >= self._held.until:
                self._drop_held("a new recording" if st == "recording" else "a normal turn" if st == "busy"
                                else "window gone" if st == "gone" else "nothing said" if verdict == "nothing"
                                else "no verdict in time")
        elif st == "transcribing" and not self._held_spent:
            self._held, self._held_spent = _Held(pane, now + S.PANE_BUFFER_SEC), True
            log(f"switchboard: {pane} stopped recording; listening in case it was an end phrase")
        if st in self.panes.ACTIVE:
            self._hand_quiet, self._hand_active_at, self._hand_off_seen = 0, now, False
            return
        if st == "off":                            # an end phrase switched her voice off (rearm may switch it back on)
            self._hand_off_seen = True
        if st in ("voice-idle", "busy", "unclear") and not self._hand_off_seen:
            # Between recordings: keep the chat for PANE_IDLE_GRACE_SEC after her last recording or
            # reply. A narrow window's bar shows voice-idle even mid-chat, so her spoken reply counts.
            # A busy turn or a half-drawn frame is never "voice off" (Kylie 2026-11-17).
            if self.foreign.playing():
                self._hand_active_at = now
            if now - self._hand_active_at < S.PANE_IDLE_GRACE_SEC:
                self._hand_quiet = 0
                return
        self._hand_quiet += 1                      # "gone" too: one empty herdr read must not end it
        if self._hand_quiet >= S.PANE_END_POLLS:
            why = ("window gone" if st == "gone" else "voice mode off (end phrase)" if self._hand_off_seen or st == "off"
                   else "voice chat over")
            self._take_back(why, end_phrase=why.endswith("(end phrase)"))

    def _hand_look(self, pane: str) -> tuple[str, Optional[str]]:
        """(status-bar state, screen text) of the handed window. A stand-in with only state() gives no text."""
        look = getattr(self.panes, "look", None)
        return look(pane) if look else (self.panes.state(pane), None)

    def _drop_held(self, why: str) -> None:
        """Her recording was a normal turn (or no verdict came): what the room mic heard meanwhile is
        thrown away unheard, and the mic is hers again."""
        held, self._held = self._held, None
        if held is not None:
            held.verdict = "drop"
            self._hearing = False
            log(f"switchboard: not an end phrase ({why}); the room mic stays out of it")

    def _rearm_windows(self) -> None:
        """Every PANE_REARM_SEC: any of the four windows whose voice an end phrase just switched off
        gets voice mode back on, idle, waiting for the next Ctrl+B (Peter: "just press another
        control B and wait for me to call upon you")."""
        now = self.clock()
        if now < self._rearm_next:
            return
        self._rearm_next = now + S.PANE_REARM_SEC
        if now >= self._pane_cache_until:
            self._pane_cache = {p: self.panes.find(p) for p in S.HERMES_DISPLAY_NAMES}
            self._pane_cache_until = now + 30
        for profile, pane in self._pane_cache.items():
            if pane and self.panes.rearm(pane):
                log(f"switchboard: {S.HERMES_DISPLAY_NAMES[profile]}'s end phrase -> voice back on, waiting ({pane})")
                if pane == self.handed:            # her voice is back on (idle) at once: the grace must not keep the chat
                    self._take_back("voice mode off (end phrase)", end_phrase=True)

    def _take_back(self, why: str, end_phrase: bool = False) -> None:
        """The room mic is ours again. After an end phrase there is no falling pair (her own stop beep said
        it; S.HAND_BACK_CHIME brings it back), and words heard since her recording stopped now count."""
        log(f"switchboard: back to listening for a name ({why})")
        held = self._held
        if held is None or not end_phrase:         # mid-sentence after her stop beep: keep the mic and his words
            self.quiet_until = max(self.quiet_until, self.clock() + S.ECHO_TAIL_SEC)
        # `handed` before `_held`: in between, deaf() must not see "handed, nothing held" (that cuts his words)
        self.handed, self._hand_pending, self._hand_quiet, self._hand_state = None, False, 0, ""
        self._held = None
        self.status.update(note="", pane="")
        if held is None or not end_phrase:
            self.mic.drain()
        if held is not None:                       # set after `handed` is cleared: the main loop reads both
            held.verdict = "end" if end_phrase else "drop"
        if not end_phrase or S.HAND_BACK_CHIME:
            self._chime(S.SOUND_ASLEEP)
        self.settle()

    def _chime(self, sound: str) -> None:
        try:
            self.chime(sound)
        except Exception:
            pass

    def _maybe_end_conversation(self) -> None:
        """The open line ran out with no reply from Peter: say so with a falling tone."""
        if self._in_conversation and not self.awake() and not self._thinking and not self.speaking:
            self._in_conversation = False
            log("conversation over (silence)")
            if not service.is_muted():
                self._chime(S.SOUND_ASLEEP)

    # -- the dashboard's orders and the heartbeat ---------------------------------------------------
    def _ticker(self) -> None:
        while not self._quit.wait(0.5):
            for order in service.take_orders():
                log(f"order from the dashboard: {order}")
                if order == "hush":
                    self.player.stop()
                elif order == "new_thread":
                    self.brain.new_thread()
                    self.status.update(note=f"new conversation with {self.brain.name()}")
                elif order == "sleep":
                    self.follow_until = 0.0
                elif order == "release" and self.handed:
                    self._take_back("released from the dashboard")
            if self.handed:
                try:
                    self._watch_hand()
                except Exception as exc:               # a herdr hiccup never wedges the mic deaf
                    log(f"switchboard watch failed: {exc}")
            if S.PANE_MODE:
                try:
                    self._rearm_windows()
                except Exception as exc:
                    log(f"switchboard rearm failed: {exc}")
            if not self.handed and self.status.state in ("asleep", "listening", "muted"):
                self._maybe_end_conversation()
                self.settle()                     # the follow-up window ran out, or M was pressed
            reason = ("speaking" if self.speaking else "other speech" if self.foreign.playing() or self._voice_on_air()
                      else "echo tail" if self.clock() < self.quiet_until else "")
            self.status.update(level=int(getattr(self.mic, "level", 0)), muted=service.is_muted(), deaf=reason)
            self._publish_gate()                  # every 0.5 s: older than speechq.GATE_STALE_SEC = no listener

    # -- headsets: follow the Mac's default microphone ----------------------------------------------
    def _follow_mic(self) -> Optional[str]:
        """Between sentences only (the main loop calls this after listen() returned): if the Mac's
        default mic changed, or ours stopped delivering audio, move to it. Not while anything speaks,
        not during a turn. Returns the mic now open when it moved, else None."""
        due = getattr(self.mic, "switch_due", None)
        if due is None or self.speaking or self._thinking or self.foreign.playing() or not due():
            return None
        name = self.mic.switch()
        self.status.update(mic=name or "", note="" if name else "no microphone would open")
        return name

    # -- lifecycle ------------------------------------------------------------------------------------
    def _take_window_lock(self) -> bool:
        fh = open(S.STATE_DIR / "window.lock", "w")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._lock_fh = fh
        return True

    def quit(self, *_a) -> None:
        self._quit.set()
        self.player.stop()
        try:
            self.brain.cancel()
        except Exception:
            pass
        try:
            self.room.cancel()                  # stop following the room (the room itself carries on)
        except Exception:
            pass

    def run(self) -> None:
        threading.Thread(target=self._ticker, daemon=True, name="ticker").start()
        threading.Thread(target=self._watch_windows, daemon=True, name="window-mics").start()
        while not self._take_window_lock():           # the Voice Desk window has the mic; wait for it
            self.status.update(note="the Voice Desk window is open; waiting for it to close")
            self.status.set_state("standby")
            if self._quit.wait(5):
                return self._off()
        self.status.update(note="")
        try:
            self.status.set_state("starting")
            self.foreign.start()
            self.whisper.start()
            self.mic.start()
        except Exception as exc:
            self.status.update(note=f"could not start: {exc}")
            self.status.set_state("error")
            log(f"could not start: {exc}")
            time.sleep(10)                             # launchd restarts us; do not spin
            return self._off()
        self._on_the_line(self.brain.target())
        self.status.update(mic=getattr(self.mic, "device_name", None) or "")
        log(f"listening for a name (on the line: {self.status.data['name']}; "
            f"microphone: {getattr(self.mic, 'device_name', None) or 'default'})")
        self.settle()
        while not self._quit.is_set():
            try:
                self.settle()
                self._follow_mic()
                limit = S.MAX_UTTERANCE_SEC if self.awake() else S.ASLEEP_MAX_UTTERANCE_SEC
                audio = self.mic.listen(timeout_sec=2, should_abort=self._quit.is_set, max_sec=limit,
                                        on_state=self._on_mic_state)
                self._hearing = False
                if audio is None:
                    continue
                self._heard(audio)
            except Exception as exc:                   # one bad turn never stops the listener
                log(f"turn failed: {exc}")
                self.status.update(note=f"turn failed: {exc}")
                self.speaking = False
                time.sleep(1)
        self._off()

    def _may_act(self) -> bool:
        """May the listener act on what it just heard? Never while a window has the conversation. Words
        heard after that window stopped recording wait for its verdict: only an end phrase lets them count."""
        held = self._held
        if held is None:
            return not self.handed
        stop = time.monotonic() + S.PANE_BUFFER_SEC + 2   # the watch decides well before; this only stops a hang
        while held.verdict is None and time.monotonic() < stop and not self._quit.is_set():
            time.sleep(0.05)
        if held.verdict is None and self._held is held:
            self._drop_held("no verdict in time")
        return held.verdict == "end" and not self.handed

    def _heard(self, audio) -> str:
        """One utterance from the mic: transcribe it and act on it (or, held for a window's verdict, drop it)."""
        text = self.transcribe(audio)
        secs = len(audio) / S.SAMPLE_RATE
        if not self._may_act():
            log(f"switchboard: {secs:.1f}s heard while a window had the conversation, no end phrase: dropped unheard")
            return "dropped"
        if self.awake() and secs >= 3 and len(re.sub(r"[^\w]", "", text or "")) < 3:
            # Peter spoke for a while on an open line but whisper made nothing of it: say so and
            # keep the line open, instead of hanging up on him (2026-10-25, a 31 s question -> ">>")
            log(f"unclear ({secs:.1f}s): {text[:40]!r}")
            self.speak("Sorry, I did not catch that. Please say it again.", after="listening")
            self.follow_until = self.clock() + S.CONVERSATION_SEC
            self.settle()
            return "unclear"
        what = self.handle(text)
        if what == "ignored":
            # a sentence that starts with a hail ("hey ...") was meant for us: log what whisper made
            # of it, so a misheard name can be fixed (Peter 2026-10-21: "hey Kylie ... did not start")
            if DEBUG or re.match(r"^\W*(hey|hay|heya|hi|high|hai|hiya|hello|hallo|hullo|helo|ok|okay|yo|i)\b", text or "", re.I):
                log(f"ignored ({len(audio) / S.SAMPLE_RATE:.1f}s): {text[:120]!r}")
            self.settle()
        else:
            log(f"heard ({what}): {text[:80]!r}")
        return what

    def _on_mic_state(self, s: str) -> None:
        self._hearing = s == "hearing"
        try:
            self._mic_state(s)
        finally:
            self._publish_gate()                  # a waiting agent reply holds while Peter talks

    def _mic_state(self, s: str) -> None:
        if s == "hearing":
            # Speech that STARTS on an open line belongs to the conversation even if it ends after the
            # line would have closed (2026-10-25: a long question was cut off and the line hung up).
            if self.awake():
                self.follow_until = max(self.follow_until, self.clock() + S.MAX_UTTERANCE_SEC + 5)
            if self._room_armed():                 # the one room prompt has started: it may run to its end
                self._room_armed_until = max(self._room_armed_until, self.clock() + S.MAX_UTTERANCE_SEC + 5)
            self.status.set_state("hearing")
        else:
            self.settle()

    def transcribe(self, audio) -> str:
        from audio import write_wav
        tmp = Path(tempfile.mkdtemp(prefix="vd-listen-"))
        try:
            parts = []
            for i, piece in enumerate(split_long(audio)):
                parts.append(self.whisper.transcribe(write_wav(piece, tmp / f"in{i}.wav")))
            return " ".join(p.strip() for p in parts if p and p.strip())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _off(self) -> None:
        for f in (self.mic.stop, self.whisper.stop, self.foreign.stop):
            try:
                f()
            except Exception:
                pass
        self.status.set_state("off")
        log("listener off")


def main() -> None:
    listener = Listener()
    signal.signal(signal.SIGTERM, listener.quit)
    signal.signal(signal.SIGINT, listener.quit)
    log(f"Voice Desk listener starting (pid {listener.status.data['pid']})")
    listener.run()
    sys.exit(0)


if __name__ == "__main__":
    main()
