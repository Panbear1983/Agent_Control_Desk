"""On air (2027-01-01): one voice at a time, and every mic deaf while any voice plays. Offline: no speakers, no mic,
no real herdr window.

  .venv/bin/python -m pytest tests/test_onair.py -q      (or run this file directly)

What went wrong: Peter talked to Kylie in her own Hermes window after the listener had handed back; the pause gate
only looked at the handed window, so it was open while her mic recorded, and another session's spoken report was
typed in as his turn. Now:
1 speechq writes speech/onair.json around the real player (not for record beeps) and mic_deaf() is the one rule:
  deaf while a voice plays (its player alive) and ECHO_TAIL_SEC after; a dead player's marker is not playing
2 two stand-in plays launched at the same moment play one after the other, and the marker covers each of them
3 the listener's own mic is deaf on the marker, its own lines set it, and the pause gate closes while ANY Hermes
  window records or transcribes (handed or not); a failed or stale window read never keeps it closed
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import tests  # noqa: E402,F401  (the fake no-window herdr and a throw-away state folder)

import settings as S  # noqa: E402
import speechq as Q  # noqa: E402

DEAD_PID = 999_999_9


def _dead_pid() -> int:
    """A pid that is surely not running (a child that has already exited)."""
    p = subprocess.Popen(["/usr/bin/true"])
    p.wait()
    return p.pid


# 1 the marker and the rule ------------------------------------------------------------------------------------------
def test_marker_written_while_playing_and_cleared_after() -> None:
    root = Path(tempfile.mkdtemp(prefix="vd-onair-"))
    st = Q.Station(root=root)
    assert Q.read_onair(root) is None and Q.mic_deaf(root=root) is False      # no marker = not deaf
    t0 = time.time()
    with st.airing("claude", os.getpid()):
        m = Q.read_onair(root)
        assert m["playing"] is True and m["owner"] == "claude" and m["pid"] == os.getpid()
        assert m["since"] >= t0 and m["end"] is None
        assert Q.mic_deaf(root=root) is True
    m = Q.read_onair(root)
    assert m["playing"] is False and m["owner"] == "claude" and m["end"] >= m["since"]
    assert Q.mic_deaf(root=root) is True                                         # the echo tail
    assert Q.mic_deaf(now=m["end"] + Q.ECHO_TAIL_SEC + 0.01, root=root) is False


def test_marker_cleared_when_the_body_fails() -> None:
    root = Path(tempfile.mkdtemp(prefix="vd-onair-"))
    try:
        with Q.Station(root=root).airing("assistant", os.getpid()):
            raise RuntimeError("player blew up")
    except RuntimeError:
        pass
    assert Q.read_onair(root)["playing"] is False


def test_mic_deaf_rules() -> None:
    now = 5000.0
    alive = {"playing": True, "owner": "claude", "pid": os.getpid(), "since": now - 3, "end": None}
    assert Q.mic_deaf(now, marker=alive) is True
    stale = dict(alive, pid=_dead_pid())
    assert Q.mic_deaf(now, marker=stale) is False, "a killed player's marker is not playing"
    assert Q.mic_deaf(now, marker=dict(stale, pid=DEAD_PID)) is False
    ended = {"playing": False, "owner": "claude", "pid": DEAD_PID, "since": now - 3, "end": now - 0.4}
    assert Q.mic_deaf(now, marker=ended) is True, "inside the 1 s tail"
    assert Q.mic_deaf(now, tail=0.3, marker=ended) is False
    assert Q.mic_deaf(now + 0.61, marker=ended) is False, "tail over"
    assert Q.mic_deaf(now, marker={"playing": "yes", "pid": "x"}) is False       # junk never makes a mic deaf
    root = Path(tempfile.mkdtemp(prefix="vd-onair-"))
    (root / Q.ONAIR).write_text("{half-writ")
    assert Q.mic_deaf(root=root) is False


# 2 the stand-in, for real: two players, one state folder --------------------------------------------------------------
def _player(state: Path) -> Path:
    """A fake afplay: logs 'start|end <file> <time> <its pid>' and, at its start, what onair.json said."""
    log = state / "played.log"
    p = state / "fakeplay.sh"
    p.write_text("#!/bin/sh\n"
                 f"echo \"start $1 $(python3 -c 'import time;print(time.time())') $$\" >> {log}\n"
                 f"cat {state}/speech/onair.json >> {state}/onair-at-start.log 2>/dev/null; echo >> {state}/onair-at-start.log\n"
                 "sleep 0.7\n"
                 f"echo \"end $1 $(python3 -c 'import time;print(time.time())') $$\" >> {log}\n")
    p.chmod(0o755)
    return p


def _env(state: Path, player: Path) -> dict:
    return dict(os.environ, VOICE_DESK_STATE=str(state), VOICE_DESK_REAL_AFPLAY=str(player),
                VOICE_DESK_SPEECHQ_NAMES_ONLY_CACHED="1")


def _wav(path: Path, secs: float, rate: int) -> Path:
    import wave
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(rate * secs))
    return path


def test_two_plays_at_once_take_turns_and_the_marker_covers_both() -> None:
    state = Path(tempfile.mkdtemp(prefix="vd-onair-proc-"))
    player = _player(state)
    env = _env(state, player)
    d = Path(tempfile.mkdtemp(prefix="vd-onair-wav-"))
    a, b = _wav(d / "claude.wav", 1.0, 24000), _wav(d / "gemini.wav", 1.0, 24000)   # two short spoken WAVs
    Q.Station(root=state / "speech").set_gate(True, "", None)
    samples: list = []
    stop = threading.Event()

    def sample() -> None:                       # what a Hermes window's recorder would see, every 20 ms
        while not stop.is_set():
            samples.append((time.time(), Q.mic_deaf(root=state / "speech")))
            time.sleep(0.02)

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    procs = [subprocess.Popen([sys.executable, str(ROOT / "speechq.py"), "afplay", str(f)],
                              env=dict(env, VOICE_DESK_SPEAKER=who)) for who, f in (("claude", a), ("gemini", b))]
    rcs = [p.wait(timeout=30) for p in procs]
    time.sleep(0.2)
    stop.set()
    sampler.join(2)
    assert rcs == [0, 0]
    rows = [r.split() for r in (state / "played.log").read_text().splitlines()]
    assert [k for k, *_ in rows] == ["start", "end", "start", "end"], rows
    (_, f1, s1, pid1), (_, _, e1, _), (_, f2, s2, pid2), (_, _, e2, _) = rows
    s1, e1, s2, e2 = float(s1), float(e1), float(s2), float(e2)
    assert e1 <= s2, f"the second started before the first ended: {rows}"
    assert {Path(f1).name, Path(f2).name} == {"claude.wav", "gemini.wav"}
    # at each player's start the marker named THAT player as playing
    seen = [json.loads(x) for x in (state / "onair-at-start.log").read_text().splitlines() if x.strip()]
    assert [(m["playing"], m["pid"]) for m in seen] == [(True, int(pid1)), (True, int(pid2))], seen
    assert {m["owner"] for m in seen} == {"claude", "gemini"}
    # the sampler saw deaf all through both plays (10 ms of slack at each edge for the file write)
    for start, end in ((s1, e1), (s2, e2)):
        inside = [deaf for t, deaf in samples if start + 0.05 < t < end - 0.05]
        assert inside and all(inside), f"a mic was not deaf during a play ({start:.2f}-{end:.2f})"
    last = Q.read_onair(state / "speech")
    assert last["playing"] is False and last["end"] >= e2 - 0.05


def test_a_record_beep_never_sets_the_marker() -> None:
    state = Path(tempfile.mkdtemp(prefix="vd-onair-beep-"))
    player = _player(state)
    beep = _wav(state / "tmpbeep.wav", 0.12, 16000)                 # Hermes' record beep
    r = subprocess.run([sys.executable, str(ROOT / "speechq.py"), "afplay", str(beep)],
                       env=dict(_env(state, player), HERMES_HOME="/p/profiles/assistant"), timeout=20)
    assert r.returncode == 0 and "start" in (state / "played.log").read_text()
    assert Q.read_onair(state / "speech") is None, "the beep made the mics deaf"


# 3 the listener --------------------------------------------------------------------------------------------------------
class _Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class _Player:
    def __init__(self) -> None:
        self.seen: list = []

    def play(self, path) -> None:
        pass

    def wait(self) -> None:
        self.seen.append(Q.read_onair())

    def stop(self) -> None:
        pass

    def is_playing(self) -> bool:
        return False


class _Foreign:
    def playing(self) -> bool:
        return False

    def start(self):
        return self

    def stop(self) -> None:
        pass


class _Panes:
    """herdr stand-in: Kylie's and Jarvis's windows, a voice bar we set, reads that can fail."""
    ACTIVE = ("recording", "transcribing", "conversation")

    def __init__(self) -> None:
        self.windows = {"assistant": "wH:pR", "orchestrator": "wH:pN"}
        self.bar = {"wH:pR": "voice-idle", "wH:pN": "voice-idle"}
        self.broken = False

    def find(self, profile):
        return self.windows.get(profile)

    def state(self, pane):
        if self.broken:
            raise OSError("herdr hung")
        return self.bar.get(pane, "gone")

    def rearm(self, pane):
        return False


def _listener(clock=None):
    import listener as L
    from brain import Brain
    lst = L.Listener(mic=object(), whisper=object(), brain=Brain(), player=_Player(), synth=_synth,
                     foreign=_Foreign(), clock=clock or _Clock(), chime=lambda s: None)
    lst.panes = _Panes()
    return lst


def _synth(text, voice=None):
    p = Path(tempfile.mkdtemp(prefix="vd-onair-say-")) / "say.wav"
    p.write_text(text)
    return p


def _names(monkeypatch) -> None:
    monkeypatch.setattr(S, "HERMES_DISPLAY_NAMES", {"assistant": "Kylie", "orchestrator": "Jarvis"})
    monkeypatch.setattr(S, "ECHO_TAIL_SEC", 1.0)


def test_listener_is_deaf_while_any_voice_is_on_air(monkeypatch) -> None:
    _names(monkeypatch)
    lst = _listener()
    st = Q.Station()
    st.off_air("claude", DEAD_PID)
    st._write(Q.ONAIR, dict(Q.read_onair(), end=time.time() - 5))         # quiet for a while
    assert lst.deaf() is False
    st.on_air("claude", os.getpid())                                        # Claude's spoken report starts
    assert lst.deaf() is True
    st.off_air("claude", os.getpid())
    assert lst.deaf() is True                                               # its echo tail
    st._write(Q.ONAIR, dict(Q.read_onair(), end=time.time() - S.ECHO_TAIL_SEC - 0.1))
    assert lst.deaf() is False
    st.on_air("claude", _dead_pid())                                        # a player that was killed mid-word
    assert lst.deaf() is False


def test_listener_own_line_sets_the_marker(monkeypatch) -> None:
    _names(monkeypatch)
    lst = _listener()
    lst.mic = type("M", (), {"drain": lambda self: None})()
    monkeypatch.setattr(S, "ECHO_TAIL_SEC", 0.0)
    lst.speak("Kylie is listening.")
    assert lst.player.seen and lst.player.seen[0]["playing"] is True and lst.player.seen[0]["owner"] == Q.LISTENER
    assert Q.read_onair()["playing"] is False


def test_listener_own_marker_is_left_to_its_own_echo_tail(monkeypatch) -> None:
    """Our own line's tail runs on the listener's clock (quiet_until); the marker's wall-clock tail is for the
    other mics. (Without this a simulated-clock listener stayed deaf for a real second after it spoke.)"""
    _names(monkeypatch)
    clock = _Clock()
    lst = _listener(clock)
    Q.Station().off_air(Q.LISTENER, os.getpid())                            # we just finished a line
    assert lst.deaf() is False
    Q.Station().off_air("claude", os.getpid())                              # someone else just finished one
    assert lst.deaf() is True


def test_gate_closed_while_a_window_that_was_not_handed_records(monkeypatch) -> None:
    _names(monkeypatch)
    clock = _Clock()
    lst = _listener(clock)
    st = Q.Station()
    assert lst.handed is None
    lst._poll_windows()
    lst._publish_gate()
    assert st.gate()["open"] is True
    lst.panes.bar["wH:pR"] = "recording"                                    # Peter talks in Kylie's window himself
    lst._poll_windows()                                                     # publishes at once on a change
    g = st.gate()
    assert g["open"] is False and g["why"] == "Kylie is listening", g
    lst.panes.bar["wH:pR"] = "transcribing"
    lst._poll_windows()
    assert st.gate()["open"] is False
    lst.panes.bar["wH:pR"] = "busy"                                         # she is answering: a pause for others
    lst._poll_windows()
    assert st.gate()["open"] is True
    lst.panes.bar["wH:pN"] = "recording"
    lst.panes.bar["wH:pR"] = "recording"
    assert lst._poll_windows() == ("assistant", "orchestrator")
    assert lst._gate_now()[1] == "Kylie and Jarvis is listening"


def test_gate_never_stuck_closed_by_a_bad_or_old_read(monkeypatch) -> None:
    _names(monkeypatch)
    clock = _Clock()
    lst = _listener(clock)
    lst.panes.bar["wH:pR"] = "recording"
    lst._poll_windows()
    assert lst._gate_now()[0] is False
    lst.panes.broken = True                                                 # every read fails
    lst._poll_windows()
    assert lst._gate_now()[0] is True, "a failed read counts as not recording"
    lst.panes.broken = False
    lst._poll_windows()
    assert lst._gate_now()[0] is False
    clock.t += S.WINDOW_MIC_STALE_SEC + 0.1                                 # the watch stopped looking (hung herdr)
    assert lst._gate_now()[0] is True, "a look older than WINDOW_MIC_STALE_SEC is not believed"


def test_the_watch_thread_looks_about_once_a_second(monkeypatch) -> None:
    _names(monkeypatch)
    monkeypatch.setattr(S, "PANE_MODE", True)
    monkeypatch.setattr(S, "WINDOW_MIC_POLL_SEC", 0.05)
    lst = _listener(time.monotonic)
    lst.panes.bar["wH:pN"] = "recording"
    t = threading.Thread(target=lst._watch_windows, daemon=True)
    t.start()
    deadline = time.time() + 3
    while not lst._windows_listening() and time.time() < deadline:
        time.sleep(0.02)
    lst._quit.set()
    t.join(2)
    assert lst._windows_listening() == ("orchestrator",)
    assert S.WINDOW_MIC_STALE_SEC > 1.0 and Q.GATE_STALE_SEC < S.WINDOW_MIC_STALE_SEC + 60


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
