"""The voice check: is "hello <agent>" going to work right now? A persistent, READ-ONLY look (brief 2026-11-25).

Peter 2026-11-25: "setup a persistent check and let me know". Every minute, with no agent in the loop, this looks at
each Hermes agent that voice can wake (settings.HERMES_DISPLAY_NAMES) and writes what it saw to
~/.voice_desk/voicewatch.json (never into the repo). The desk reads that file; it does not run the check itself.

Per agent:
    window        is its Hermes window open in herdr, and can it be read? (panes.find_all, then the same read the
                  switchboard uses, panes._look; panes.read_report says what each herdr read source gave)
    voice bar     what the window's voice bar says now (voice on and idle, recording, off, busy ...)
    last attempt  the newest "hello <agent>" in the listener's own log, listener.log: did the window start
                  recording, how long that took (the listener's "start:" line), or why it did not
For the voice line itself: is the listener running (its status file is fresh), and which microphone it hears.

RED (the desk's top strip, and ONE macOS notification per failure streak, never repeated while it lasts):
    * a window is open but cannot be read
    * the last 3 attempts for an agent failed, counted since the listener last started (failures from before a
      restart are shown yellow: they were made by the old code)
    * an agent's microphone is stuck INSIDE its open window (acd_micfix.offer: "mic-stuck" twice in a row, or the
      window's own Hermes log says "mic unavailable" / "did not open within" since that window started). The desk
      then offers m on that agent's column: restart the window on its home session (asked first; never by itself)
    * the listener is not running

It only READS: `herdr pane list`, `herdr pane read` / `pane get` (the switchboard's own reads), the listener's log and
status file, and per agent Hermes' record of its live terminal chat (+ one `ps`) and the end of its logs/errors.log.
It never presses a key, never types, never changes a session, never sends anything anywhere except the
one local notification. Besides voicewatch.json it writes one more file of its own, ~/.voice_desk/voice_homes.json:
the session each open window holds (the desk's session picture, acd_sessions.py, read-only), kept after the window
closes, so "voice reaches: background" (voice_reach.py) knows which session to resume. Install as a launchd job with
./install_voicewatch.sh (one check a minute, nothing kept running in between).

    .venv/bin/python acd_voicewatch.py --once [--no-notify]    one check: write voicewatch.json and print it
    .venv/bin/python acd_voicewatch.py --show                  print the last check, look at nothing
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

GREEN, YELLOW, RED, GREY = "green", "yellow", "red", "grey"        # the same words as acd_data's lights
EVERY_SEC = 60                   # the launchd job's StartInterval
STALE_SEC = 3 * EVERY_SEC + 30   # an older file means the check is not running
FAIL_STREAK = 3                  # this many failed attempts in a row is red
LOG_TAIL_BYTES = 600_000         # how much of the end of listener.log is read (it grows ~40 KB a day)
FILE_NAME = "voicewatch.json"
VERSION = 1

OPEN, NOT_OPEN, UNREADABLE, UNKNOWN = "open", "not open", "unreadable", "unknown"

# what the switchboard's results mean, in Peter's words (listener._no_start_line says the same aloud)
RESULT_WORDS = {
    "listening": "the window started recording",
    "busy, waiting": "the window was busy; the microphone opens when the turn is done",
    "no-rec": "the window never started recording",
    "mic-stuck": "the window showed REC but its microphone never opened",
    "gone": "the window could not be read",
    "no-voice": "voice mode would not switch on in the window",
    "draft": "the window had unsent typing, so it was left alone",
    "busy": "the window stayed busy",
    "no window": "no window was open",
}
VOICE_WORDS = {
    "voice-idle": "voice on, waiting", "conversation": "in a voice chat", "recording": "recording",
    "transcribing": "turning speech into text", "busy": "busy with a turn", "off": "voice off",
    "unclear": "no input box seen", "gone": "could not be read",
}


# ---- what one check holds -----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Attempt:
    """One "hello <agent>" as the listener logged it."""
    at: float
    ok: Optional[bool]               # True recording started, False it did not, None still waiting (busy window)
    result: str                      # a RESULT_WORDS key
    took: str = ""                   # panes.start_report words: "recording 3.2 s after Ctrl+B (● REC at 1.1 s)"
    pane: str = ""

    def words(self) -> str:
        return RESULT_WORDS.get(self.result, self.result)


@dataclass(frozen=True)
class AgentCheck:
    profile: str
    name: str
    window: str = UNKNOWN            # open / not open / unreadable / unknown (herdr could not be asked)
    pane: str = ""
    how: str = ""                    # how the window was matched: title / title+ / label
    voice: str = ""                  # panes.state_of: voice-idle, recording, off, busy, unclear, gone ...
    reads: str = ""                  # panes.read_report: what each herdr read source gave
    last: Optional[Attempt] = None
    streak: int = 0                  # failed attempts in a row since the listener last started
    older_streak: int = 0            # failed in a row before that start (shown, never red)
    status: str = GREY
    why: str = ""
    repair: str = ""                 # why the desk offers to restart the window (its microphone is stuck); "" = not

    @property
    def voice_words(self) -> str:
        return VOICE_WORDS.get(self.voice, self.voice or "not read")


@dataclass(frozen=True)
class Listener:
    running: bool = False
    pid: int = 0
    state: str = ""
    mic: str = ""
    started: float = 0.0             # when the listener's log says it last started (0 = not in the log tail)
    why: str = ""


@dataclass(frozen=True)
class Watch:
    read_at: float
    listener: Listener
    agents: tuple = ()               # AgentCheck
    herdr: str = ""                  # "" or why herdr could not be asked
    red: tuple = ()                  # the top strip's red lines
    yellow: tuple = ()               # its yellow lines
    alerted: dict = field(default_factory=dict)   # red key -> when its streak was first notified

    def agent(self, profile: str) -> Optional[AgentCheck]:
        return next((a for a in self.agents if a.profile == profile), None)


# ---- the listener's log ------------------------------------------------------------------------------------------
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$")
_STARTING = re.compile(r"^Voice Desk listener starting \(pid \d+\)")
_NO_WINDOW = re.compile(r"^switchboard: no open window for (\S+)$")
_NAMED = re.compile(r"^switchboard: (.+?) \((\S+)\) (is listening|is busy; mic opens when she is done|"
                    r"would not start voice \(([\w-]+)\)|start: (.+))")
_PANE_ONLY = re.compile(r"^switchboard: (\S+) (is listening|would not start voice \(([\w-]+)\))")


def _stamp(text: str) -> float:
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return 0.0


def attempts(log_text: str, names: dict) -> tuple[dict, float]:
    """(profile -> [Attempt] oldest first, when the listener last started or 0) from the listener's log lines.

    names: profile -> display name (the log says "Kylie (wH:pT) is listening"; a closed window is logged by profile).
    A busy window's attempt is finished by a later pane-only line ("wH:pT is listening" / "would not start voice")."""
    by_name = {n: p for p, n in names.items()}
    out: dict = {p: [] for p in names}
    took: dict = {}                  # profile -> the newest "start:" words not yet given to an attempt
    waiting: dict = {}               # pane -> profile whose busy attempt is still open
    started = 0.0
    for raw in log_text.splitlines():
        m = _LINE.match(raw)
        if not m:
            continue
        at, msg = _stamp(m.group(1)), m.group(2)
        if _STARTING.match(msg):
            started = at
            waiting.clear()
            continue
        m2 = _NO_WINDOW.match(msg)
        if m2 and m2.group(1) in out:
            out[m2.group(1)].append(Attempt(at, False, "no window"))
            continue
        m2 = _NAMED.match(msg)
        if m2 and m2.group(1) in by_name:
            profile, pane, what = by_name[m2.group(1)], m2.group(2), m2.group(3)
            if what.startswith("start: "):
                took[profile] = m2.group(5).strip()
                continue
            words = took.pop(profile, "")
            if what == "is listening":
                out[profile].append(Attempt(at, True, "listening", words, pane))
                waiting.pop(pane, None)
            elif what.startswith("is busy"):
                out[profile].append(Attempt(at, None, "busy, waiting", words, pane))
                waiting[pane] = profile
            else:
                out[profile].append(Attempt(at, False, m2.group(4), words, pane))
                waiting.pop(pane, None)
            continue
        m2 = _PANE_ONLY.match(msg)
        if m2 and m2.group(1) in waiting:
            profile = waiting.pop(m2.group(1))
            words = took.pop(profile, "")
            ok = m2.group(2) == "is listening"
            out[profile].append(Attempt(at, ok, "listening" if ok else (m2.group(3) or "busy"), words, m2.group(1)))
    return out, started


def streaks(tries: list, started: float) -> tuple[int, int]:
    """(failed in a row since the listener's last start, failed in a row before it when nothing was tried since).
    An attempt still waiting on a busy window counts neither way."""
    def tail(xs: list) -> int:
        n = 0
        for a in reversed([a for a in xs if a.ok is not None]):
            if a.ok:
                break
            n += 1
        return n
    since = [a for a in tries if a.at >= started]
    before = [a for a in tries if a.at < started]
    return tail(since), (tail(before) if not [a for a in since if a.ok is not None] else 0)


# ---- one check ----------------------------------------------------------------------------------------------------
@dataclass
class Probe:
    """Everything the check looks at, each one replaceable (the tests use fakes; nothing real is pressed)."""
    panes_list: Callable[[], list]                   # raises when herdr cannot be asked
    find_all: Callable[[str], list]                  # profile -> [(pane, how)] best first (panes.find_all)
    look: Callable[[str], tuple]                     # pane -> (state, tail) (panes._look)
    read_report: Callable[[str], str]                # pane -> what each read source gave (panes.read_report)
    log_tail: Callable[[], str]                      # the end of listener.log
    status: Callable[[], dict]                       # the listener's status file
    names: dict                                      # profile -> display name
    now: Callable[[], float] = time.time
    window_since: Callable[[str], float] = lambda profile: 0.0   # profile -> when its window's Hermes started (0 = ?)
    hermes_log: Callable[[str], str] = lambda profile: ""        # profile -> the end of its own warnings log
    homes: Callable[[], dict] = lambda: {}                       # profile -> the session its open window holds (known)


def _clock(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M") if ts else "?"


def _when(ts: float, now: float) -> str:
    d = dt.datetime.fromtimestamp(ts)
    return d.strftime("%H:%M") if d.date() == dt.datetime.fromtimestamp(now).date() else d.strftime("%-d %b %H:%M")


def listener_of(status: dict, started: float, now: float) -> Listener:
    """The voice line from its own status file: running while the file is fresh (service.STALE_SEC)."""
    import service
    fresh = service.is_fresh(status, now)
    try:
        pid = int(status.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if fresh:
        why = f"the listener is running ({status.get('state') or 'starting'})"
    elif status:
        last = _when(float(status.get('updated') or 0), now)
        why = f"the listener is not running: its status file was last written {last}"
    else:
        why = "the listener is not running: it has no status file"
    return Listener(fresh, pid, str(status.get("state") or ""), str(status.get("mic") or ""), started, why)


def check_agent(profile: str, name: str, probe: Probe, herdr_ok: bool, tries: list, started: float,
                now: float) -> AgentCheck:
    since, older = streaks(tries, started)
    last = tries[-1] if tries else None
    window = pane = how = voice = reads = ""
    if not herdr_ok:
        window = UNKNOWN
    else:
        hits = probe.find_all(profile)
        if not hits:
            window = NOT_OPEN
        else:
            pane, how = str(hits[0][0]), str(hits[0][1])
            voice = str(probe.look(pane)[0])
            reads = probe.read_report(pane)
            window = UNREADABLE if voice == "gone" else OPEN
    said = ""
    if last is not None:
        said = f"last \"hello {name}\" {_when(last.at, now)}: {last.words()}" + (f" ({last.took})" if last.took else "")
    repair = ""
    if window == OPEN:                               # a stuck microphone inside the running window: offer a restart
        try:
            import acd_micfix
            repair = acd_micfix.offer(tries, probe.hermes_log(profile), probe.window_since(profile), name)
        except Exception:                            # noqa: BLE001  the offer never stops the check
            repair = ""
    if window == UNREADABLE:
        status, why = RED, f"{name}'s window ({pane}) is open but cannot be read ({reads})"
    elif repair:
        status, why = RED, (f"{name}'s microphone is stuck inside its window ({pane}): {repair}. On the desk, m on "
                            f"{name}'s column restarts that window on its home session")
    elif since >= FAIL_STREAK:
        status, why = RED, f"\"hello {name}\" failed {since} times in a row; {said}"
    elif window == UNKNOWN:
        status, why = YELLOW, f"{name}'s window could not be looked at (herdr could not be asked)"
    elif older >= FAIL_STREAK:
        status, why = YELLOW, (f"\"hello {name}\" failed {older} times in a row before the listener restarted at "
                               f"{_when(started, now)}; not tried since")
    elif window == NOT_OPEN:
        status, why = GREY, f"{name} has no window open: \"hello {name}\" would say the window is not open"
    elif voice == "unclear":
        status, why = YELLOW, f"{name}'s window ({pane}) was read, but no input box or voice bar was seen"
    else:
        status, why = GREEN, f"{name}'s window ({pane}) reads fine: {VOICE_WORDS.get(voice, voice)}"
    if said and said not in why and not repair:      # the repair's own words already say the last attempts
        why += "; " + said
    return AgentCheck(profile, name, window, pane, how, voice, reads, last, since, older, status, why, repair)


def check(probe: Probe) -> Watch:
    """One look at every voice-woken agent and the listener. Never raises for one agent's odd window."""
    now = probe.now()
    try:
        probe.panes_list()
        herdr = ""
    except Exception as e:                           # noqa: BLE001  the check still reports the rest
        herdr = str(e)[:120] or type(e).__name__
    try:
        log_text = probe.log_tail()
    except Exception:                                # noqa: BLE001
        log_text = ""
    tries, started = attempts(log_text, probe.names)
    try:
        status = probe.status() or {}
    except Exception:                                # noqa: BLE001
        status = {}
    listener = listener_of(status, started, now)
    agents = []
    for profile, name in probe.names.items():
        try:
            agents.append(check_agent(profile, name, probe, not herdr, tries.get(profile, []), started, now))
        except Exception as e:                       # noqa: BLE001  one agent's odd window never stops the check
            agents.append(AgentCheck(profile, name, UNKNOWN, status=YELLOW,
                                     why=f"{name}'s window could not be checked ({type(e).__name__})"))
    red, yellow = [], []
    if not listener.running:
        red.append("Voice check: " + listener.why + "; no \"hello <agent>\" is heard")
    for a in agents:
        if a.status == RED:
            red.append("Voice check: " + a.why)
        elif a.status == YELLOW:
            yellow.append("Voice check: " + a.why)
    if herdr:
        yellow.append(f"Voice check: the windows could not be looked at ({herdr})")
    return Watch(now, listener, tuple(agents), herdr, tuple(red), tuple(yellow))


def red_keys(w: Watch) -> dict:
    """key -> its red line: what one notification is about. A key stays while its streak lasts."""
    out = {}
    if not w.listener.running:
        out["listener"] = "the voice listener is not running"
    for a in w.agents:
        if a.status != RED:
            continue
        if a.window == UNREADABLE:
            out[f"unreadable:{a.profile}"] = f"{a.name}'s window cannot be read"
        if a.repair:
            out[f"micstuck:{a.profile}"] = (f"{a.name}'s microphone is stuck in its window; the desk can restart the "
                                             "window (m)")
        if a.streak >= FAIL_STREAK:
            out[f"failed:{a.profile}"] = f"\"hello {a.name}\" failed {a.streak} times in a row"
    return out


# ---- the file -----------------------------------------------------------------------------------------------------
def to_json(w: Watch) -> dict:
    return dataclasses.asdict(w) | {"version": VERSION, "every_sec": EVERY_SEC}


def from_json(data: dict) -> Watch:
    """The file back into a Watch. Raises ValueError when it is not one."""
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError("not a voice check file this desk knows")

    def attempt(x: Any) -> Optional[Attempt]:
        if not isinstance(x, dict):
            return None
        return Attempt(**{k: x[k] for k in ("at", "ok", "result", "took", "pane") if k in x})
    keys = {f.name for f in dataclasses.fields(AgentCheck)} - {"last"}
    agents = []
    for a in data.get("agents") or ():
        if isinstance(a, dict):
            got: dict = {k: v for k, v in a.items() if k in keys}
            agents.append(AgentCheck(**got, last=attempt(a.get("last"))))
    lk = {f.name for f in dataclasses.fields(Listener)}
    listener = Listener(**{k: v for k, v in (data.get("listener") or {}).items() if k in lk})
    return Watch(float(data["read_at"]), listener, tuple(agents), str(data.get("herdr") or ""),
                 tuple(data.get("red") or ()), tuple(data.get("yellow") or ()), dict(data.get("alerted") or {}))


def read(path: Path) -> Optional[Watch]:
    """The last check, or None when there is none (or it cannot be read)."""
    try:
        return from_json(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError):
        return None


def write(path: Path, w: Watch) -> None:
    """Atomic: the desk never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(to_json(w), ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def notify_mac(title: str, text: str) -> None:
    """One local macOS notification (Notification Center on this Mac only; nothing leaves it)."""
    def q(s: str) -> str:
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    subprocess.run(["osascript", "-e", f"display notification {q(text[:240])} with title {q(title)}"],
                   capture_output=True, timeout=10)


def step(probe: Probe, path: Path, notify: Optional[Callable[[str, str], None]] = notify_mac) -> Watch:
    """One check, written to the file. A red condition that is NEW (not red on the previous check) gets ONE
    notification; while it stays red nothing more is sent; once it clears, the next time it turns red is a new
    streak. notify=None sends nothing (the notified streaks are still remembered).

    Also, next to the file: the session each open window holds (voice_reach.remember_homes, voice_homes.json), so
    "voice reaches: background" knows the session a closed window last held (card B). A window whose session is not
    known leaves the old record as it is."""
    w = check(probe)
    before = read(path)
    alerted = dict(before.alerted) if before is not None else {}
    keys = red_keys(w)
    fresh = [k for k in keys if k not in alerted]
    alerted = {k: alerted.get(k, w.read_at) for k in keys}
    if fresh and notify is not None:
        try:
            notify("Voice check", "; ".join(keys[k] for k in fresh))
        except Exception:                            # noqa: BLE001  a notification never stops the check
            pass
    w = dataclasses.replace(w, alerted=alerted)
    write(path, w)
    try:
        import voice_reach
        voice_reach.remember_homes(path.with_name(voice_reach.HOMES_FILE), probe.homes() or {}, w.read_at)
    except Exception:                                # noqa: BLE001  the home record never stops the check
        pass
    return w


# ---- the desk's reading of the file -------------------------------------------------------------------------------
@dataclass(frozen=True)
class WatchView:
    """What the desk shows: the last check, and whether the check is still running."""
    watch: Optional[Watch]
    stale: bool                      # the file is older than STALE_SEC (or missing): the check is not running
    why: str = ""

    def agent(self, profile: str) -> Optional[AgentCheck]:
        return self.watch.agent(profile) if self.watch is not None else None


def view(path: Path, now: Optional[float] = None) -> WatchView:
    now = time.time() if now is None else now
    w = read(path)
    if w is None:
        how = "has never run" if not path.exists() else "wrote a file the desk cannot read"
        return WatchView(None, True, f"the voice check {how} (./install_voicewatch.sh starts it, once a minute)")
    if now - w.read_at > STALE_SEC:
        return WatchView(w, True, f"the voice check has not run since {_when(w.read_at, now)} "
                                  "(./install_voicewatch.sh starts it, once a minute)")
    return WatchView(w, False)


def strip_lines(v: Optional[WatchView]) -> tuple[list, list]:
    """(red lines, yellow lines) for the desk's top strip. A stale check's red lines are not shown as now."""
    if v is None:
        return [], []
    if v.watch is None or v.stale:
        return [], [v.why]
    return list(v.watch.red), list(v.watch.yellow)


def repair_offer(v: Optional[WatchView], profile: str) -> str:
    """Why the desk offers to restart this agent's window (its microphone is stuck), or "": only from a check that is
    still running (a stale file's offer is not shown as now)."""
    if v is None or v.watch is None or v.stale:
        return ""
    a = v.watch.agent(profile)
    return a.repair if a is not None else ""


# ---- the real look ------------------------------------------------------------------------------------------------
def tail_of(path: Path, size: int = LOG_TAIL_BYTES) -> str:
    try:
        with path.open("rb") as f:
            f.seek(0, os.SEEK_END)
            end = f.tell()
            f.seek(max(0, end - size))
            data = f.read()
    except OSError:
        return ""
    text = data.decode("utf-8", errors="replace")
    return text if size >= end else text.split("\n", 1)[-1]


def window_homes(views: dict) -> dict:
    """profile -> the session its open window holds, only where the desk's session picture is sure (acd_sessions:
    herdr was read, a window pane was seen, and the live terminal chat running in it is known)."""
    import acd_sessions as HS
    return {p: v.window_session.id for p, v in views.items()
            if v.window == HS.ATTACHED and v.window_session is not None and v.window_panes}


def real_probe() -> Probe:
    import acd_micfix
    import acd_mount
    import acd_sessions as HS
    import panes
    import service
    import settings as S
    root = acd_micfix.hermes_root()
    names = dict(S.HERMES_DISPLAY_NAMES)

    def homes() -> dict:                             # the desk's own read-only session picture
        return window_homes(HS.views(root, list(names), names, panes=HS.herdr_reader(S.HERDR_BIN),
                                     pane_procs=HS.herdr_proc_reader(S.HERDR_BIN)))
    return Probe(
        panes_list=lambda: acd_mount.herdr_panes(S.HERDR_BIN),
        find_all=panes.find_all,
        look=lambda pane: panes._look(pane),
        read_report=panes.read_report,
        log_tail=lambda: tail_of(S.STATE_DIR / "listener.log"),
        status=service.read_status,
        names=names,
        window_since=lambda profile: acd_micfix.window_since(root, profile),
        hermes_log=lambda profile: acd_micfix.hermes_log(root, profile),
        homes=homes)


def default_path() -> Path:
    import settings as S
    return S.STATE_DIR / FILE_NAME


def report(w: Watch) -> str:
    out = [f"Voice check {dt.datetime.fromtimestamp(w.read_at):%a %-d %b %H:%M:%S}",
           f"  listener: {w.listener.why}" + (f"; microphone: {w.listener.mic}" if w.listener.mic else "")]
    for a in w.agents:
        out.append(f"  [{a.status}] {a.name}: window {a.window}" + (f" ({a.pane}, {a.voice_words})" if a.pane else "")
                   + f" - {a.why}")
    for line in w.red:
        out.append("RED    " + line)
    for line in w.yellow:
        out.append("YELLOW " + line)
    return "\n".join(out)


def main(argv: list) -> int:
    path = Path(os.environ.get("ACD_VOICEWATCH_FILE") or default_path())
    if "--show" in argv:
        w = read(path)
        print(report(w) if w is not None else f"no voice check yet ({path})")
        return 0
    if "--once" not in argv:
        print(__doc__)
        return 2
    w = step(real_probe(), path, notify=None if "--no-notify" in argv else notify_mac)
    print(report(w))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
