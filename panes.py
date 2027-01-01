"""The switchboard: hand a spoken conversation to a Hermes session that is already open in herdr.

Peter 2026-10-21: "use voice activation to select the right pane ... self-trigger the Ctrl+B to
start the voice of the selected pane ... when I'm done ... 'that's all the questions I have' ...
to deactivate it, before I talk to another profile." So for a Hermes name the listener does not
run its own turn: it finds that profile's window, presses Ctrl+B there (exactly what Peter's
finger would do), and keeps out of the way until that window's voice chat is over. The real
session answers, with its own memory, model and voice, at terminal speed.

Everything goes through the herdr CLI: `pane list` (find the window by its title,
"Hermes — <profile>", with or without a status prefix, else by its herdr label "Kylie (Assistant)"),
`pane read` (the Hermes status bar says what voice mode is doing; several read sources, see SOURCES),
`pane send-keys ctrl+b`, and `pane send-text "/voice on"` only when voice mode is off AND the
input line is empty (never mixed into a half-typed draft).
NEVER send ctrl+c: on an idle Hermes prompt it quits the session.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from typing import Optional

import settings as S

# The Hermes status bar, the last line of the window (hermes_cli/cli_status_bar_mixin.py
# _get_voice_status_fragments):
#   " ● REC  Ctrl+B to stop "  / " ● REC "            recording (wide / narrow window)
#   " ◉ Transcribing... " / " ◉ STT "                  turning speech into text
#   " 🎤 Voice mode | TTS on | Continuous — Ctrl+B …"  a voice chat is on (thinking or speaking too)
#   " 🎤 Voice mode | TTS on — Ctrl+B to record"       voice mode on, nobody talking
#   " 🎤 Ctrl+B "                                      the same in a narrow window (< 64 columns):
#                                                      no "Voice mode", never "Continuous"
#   (no voice segment)                                 voice mode off (an end phrase turns it off)
# While a turn runs, the input box's top rule carries the spinner ("── ⠹ Working… · 3s ───") and the
# empty input line says "type to redirect this turn" (classic layout: "msg=interrupt · ..."). That
# is "busy", never "off": her voice mode is still on (seen live 2026-11-17 in Jarvis's window).
ACTIVE = ("recording", "transcribing", "conversation")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_SPINNER_RULE = re.compile(r"^──\s*[\u2800-\u28ff]")          # cli_modern_layout._SPIN frames
_TITLED_RULE = re.compile(r"^─ .+ ─$")                         # "─ Esther online status reply ─"
_BUSY_HINTS = ("type to redirect this turn", "type to steer this turn", "type to queue a message",
               "msg=interrupt")
# Hermes sets "recording" (the ● REC bar) BEFORE it opens the microphone, and prints this line only
# once the audio stream really started (cli_voice_mixin._voice_start_recording). A recorder that
# hangs while opening leaves ● REC on screen with no recording behind it (Kylie 2026-11-17: Voice
# Desk said "Kylie is listening" twice, Hermes never logged "Voice recording started").
_REC_CONFIRMED = "● Recording"
_REC_ENDED = ("Silence detected", "Transcribing", "Recording cancelled", "Voice recording failed",
              "Voice mode disabled", "Voice mode enabled", "Stop phrase", "No speech detected")
STATE_LINES = 24                 # enough for a narrow window's footer plus the rows just above it


def _herdr(*args: str, timeout: float = 5.0) -> subprocess.CompletedProcess:
    return subprocess.run([S.HERDR_BIN, *args], capture_output=True, text=True, timeout=timeout)


# A Hermes window's title is "Hermes — <profile>"; a status prefix ("✳ Hermes — assistant") or suffix may sit
# around it. The profile is the whole word after the dash ("assistant" never matches "assistant2").
_TITLE = re.compile(r"(?<![\w-])hermes\s+[—–-]+\s+([\w-]+)(?![\w-])", re.I)
_find_notes: dict = {}           # profile -> what the last find() wants said (two windows matched), else ""


def _titled(p: dict) -> list:
    """The Hermes profiles a pane's title names (usually none or one)."""
    titles = {str(p.get(k) or "").strip() for k in ("terminal_title_stripped", "terminal_title")}
    return [m.lower() for t in titles for m in _TITLE.findall(t)]


def _labelled(p: dict, profile: str) -> bool:
    """Does the pane's own label name this agent? herdr labels look like "Kylie (Assistant)" or "Simba": the
    agent's spoken name, optionally the profile in brackets."""
    label = str(p.get("label") or "").strip().lower()
    if not label:
        return False
    name, _, rest = label.partition("(")
    display = str(S.HERMES_DISPLAY_NAMES.get(profile) or "").strip().lower()
    return bool((display and name.strip() == display) or rest.rstrip(") ").strip() == profile.lower())


def _other_agent(p: dict) -> bool:
    """Does herdr say another agent (Claude, Codex, Antigravity) runs in this pane? The session report (Hermes'
    herdr plugin says "hermes") is trusted; the bare agent field only for Claude and Codex, because it has called
    a Hermes window "agy" before (AGENTS.md: the Orchestrator reported as agy)."""
    sess = p.get("agent_session")
    if isinstance(sess, dict) and sess.get("agent"):
        return str(sess["agent"]).lower() != "hermes"
    return str(p.get("agent") or "").lower() in ("claude", "codex")


def find_all(profile: str) -> list:
    """Every open pane that looks like this profile's Hermes window, best first: [(pane id, how)].

    how: "title" (exactly "Hermes — <profile>"), "title+" (the same with a status prefix or suffix), "label"
    (the herdr pane label names the agent, e.g. "Kylie (Assistant)": a re-titled window still matches). A pane
    whose title names ANOTHER Hermes profile, or that runs another agent (Claude, Codex ...), never matches by
    label. The Hermes Agents workspace goes first within a kind."""
    try:
        r = _herdr("pane", "list")
        panes = json.loads(r.stdout)["result"]["panes"]
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return []
    want, exact = profile.lower(), f"hermes — {profile}".lower()
    hits = []
    for p in panes:
        if not isinstance(p, dict) or not p.get("pane_id"):
            continue
        titled = _titled(p)
        title = str(p.get("terminal_title_stripped") or p.get("terminal_title") or "").strip().lower()
        if title == exact:
            hits.append((0, p, "title"))
        elif want in titled:
            hits.append((1, p, "title+"))
        elif not titled and not _other_agent(p) and _labelled(p, profile):
            hits.append((2, p, "label"))
    hits.sort(key=lambda h: (h[0], h[1].get("workspace_id") != S.PANE_WORKSPACE))
    return [(p["pane_id"], how) for _, p, how in hits]


def find(profile: str) -> Optional[str]:
    """The pane id of the open Hermes window for this profile, or None. When two panes match, the best is
    used and find_note(profile) says which two (never two windows for one agent without saying so)."""
    hits = find_all(profile)
    _find_notes[profile] = ("" if len(hits) < 2 else
                            f"{len(hits)} windows look like {profile}'s: "
                            + ", ".join(f"{pane} ({how})" for pane, how in hits) + f"; using {hits[0][0]}")
    return hits[0][0] if hits else None


def find_note(profile: str) -> str:
    """What the last find(profile) wants said: "" or which windows matched twice."""
    return _find_notes.get(profile, "")


# Which herdr read sources to try, in order (2026-11-25: "hello Kylie" failed for every agent because "recent" came
# back EMPTY for all five Hermes windows). Checked live and in a private herdr test session (herdr 0.8.2):
#   recent / recent-unwrapped: the bottom of the terminal, even when Peter has scrolled up. `--lines N` counts the
#                     terminal's blank bottom rows but prints none of them: the Hermes windows were 69 rows tall
#                     with their input box and voice bar ~31 rows above the bottom, so 24 rows were all blank
#                     (0 bytes) and 32 rows gave the stats row alone. EMPTY too while a program runs on the
#                     terminal's alternate screen (a full-screen app);
#   detection:        the bottom of the screen with the blank rows left out, also when scrolled up 45 rows, and it
#                     shows the alternate screen (only the screen: no scrollback above it);
#   visible:          what is on show: when scrolled up it is old text with no voice bar (that read as "voice off"
#                     on 2026-11-17), so it is used only when herdr says the pane is not scrolled.
# Every read asks for READ_PAD rows more than wanted and keeps the last wanted rows that are not blank, so a blank
# bottom never hides the rows above the input box (heard_verdict needs the stop-phrase line ~12 rows up).
SOURCES = ("recent", "detection", "recent-unwrapped", "visible")
READ_PAD = 120                   # more than any blank bottom (a pane is at most this many rows taller than its text)
_reads: dict = {}                # pane -> [(source, outcome)] of its last screen_tail()


def _last_rows(out: str, lines: int) -> str:
    """The last `lines` rows of a read, blank rows at the very bottom left out."""
    rows = out.splitlines()
    while rows and not _ANSI.sub("", rows[-1]).strip():
        rows.pop()
    return "\n".join(rows[-lines:]) + "\n" if rows else ""


def _scrolled(pane: str) -> Optional[int]:
    """Rows the pane is scrolled up from the bottom (0 = at the bottom); None if herdr cannot tell."""
    try:
        r = _herdr("pane", "get", pane)
        scroll = json.loads(r.stdout)["result"]["pane"].get("scroll")
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(scroll, dict) or not isinstance(scroll.get("offset_from_bottom"), int):
        return None
    return scroll["offset_from_bottom"]


def _shows_bottom(out: str) -> bool:
    """Does a read show the window's bottom: a drawn input box or a voice bar (not just scrollback)?"""
    return state_of(_ANSI.sub("", out)) not in ("unclear", "gone")


def screen_tail(pane: str, lines: int = 6, ansi: bool = False) -> Optional[str]:
    """The bottom of the window: "" if every source read empty, None if herdr cannot read it at all (pane closed).

    Tries SOURCES in order and returns the first read that shows the input box or voice bar; if none does, the
    first read with any text (a shell, a half-drawn frame). Never depends on one herdr source: a newer herdr or
    Herdr.app may fill them differently. read_report(pane) says afterwards what each source gave."""
    fmt = ["--format", "ansi"] if ansi else []
    tried, first = [], None
    for src in SOURCES:
        if src == "visible":
            up = _scrolled(pane)
            if up:                                  # scrolled up: visible is old text, not the bottom
                tried.append((src, f"skipped (scrolled {up} rows up)"))
                continue
        try:
            r = _herdr("pane", "read", pane, "--source", src, "--lines", str(lines + READ_PAD), *fmt)
        except (OSError, subprocess.TimeoutExpired) as exc:
            tried.append((src, f"failed ({type(exc).__name__})"))
            continue
        if r.returncode != 0:
            tried.append((src, f"failed (exit {r.returncode})"))
            continue
        out = _last_rows(r.stdout or "", lines)
        if not out.strip():
            tried.append((src, "empty"))
            continue
        if _shows_bottom(out):
            tried.append((src, "used"))
            _reads[pane] = tried
            return out
        tried.append((src, "text, no input box"))
        if first is None:
            first = out
    _reads[pane] = tried
    if first is not None:
        return first
    return "" if any(o == "empty" for _, o in tried) else None


def read_report(pane: str) -> str:
    """Plain words for the log: what each read source gave on the last screen_tail() of this pane."""
    tried = _reads.get(pane)
    return ", ".join(f"{src}: {how}" for src, how in tried) if tried else "not read yet"


def _is_rule(row: str) -> bool:
    s = row.strip()
    return s.startswith("──") or bool(_TITLED_RULE.match(s))


def _split(tail: str) -> tuple[list, list, Optional[str]]:
    """(rows above the input box, rows below its top rule, the top rule itself or None).

    Hermes also prints a fixed 40-cell rule into the scrollback around every message and answer;
    in a narrow window it wraps into a full row plus a short one ("─────────"). That pair is not the
    input box, whose top rule is followed by the input line, never by another rule. While Hermes
    redraws, a read can end on such a pair with no input box under it (caught live 2026-11-17 in
    Jarvis's window, 3 reads in 1,100 during a busy turn); that must not read as "voice off"."""
    rows = [r for r in tail.splitlines() if r.strip()]

    def dash_len(k: int) -> int:
        s = rows[k].strip() if 0 <= k < len(rows) else ""
        return len(s) if s and set(s) == {"─"} else 0

    def wrapped(i: int) -> bool:               # head (a shorter dash row follows) or tail (a longer one precedes)
        n = dash_len(i)
        return bool(n) and (0 < dash_len(i + 1) < n or dash_len(i - 1) > n)

    rules = [i for i, r in enumerate(rows) if _is_rule(r) and not wrapped(i)]
    if not rules:
        return rows[:-3], rows[-3:], None
    i = rules[-1]
    return rows[:i], rows[i + 1:], rows[i].strip()


def state_of(tail: Optional[str]) -> str:
    """recording | transcribing | conversation | busy | voice-idle | off | unclear | gone

    Hermes now renders a second footer row below the voice status bar (model/context/usage
    stats, e.g. " claude-fable-5-1 · 147K/1M · ..."), so the voice bar is not always the very
    last line. Scan the last few non-blank rows for the voice marker instead of trusting only
    rows[-1] (seen live 2026-11-06: an already-on pane was misread as "off" because the stats
    row had become the true last line).

    Only rows BELOW the input box's top rule count (the input line, the voice bar, the stats
    row). Above it is scrollback, and "Voice mode disabled." there must not read as voice on,
    or rearm() never turns voice back on after an end phrase (seen live 2026-11-09).

    busy: a turn is running (spinner in the top rule, or the busy hint on the input line). Never
    "off", whatever the bar shows (Kylie 2026-11-17: a busy turn was taken for an end phrase).
    unclear: no input box to judge by (no rule and no voice bar, or nothing under the rule, as in
    a half-drawn frame). Never "off" either: "off" needs a drawn input box with no voice bar."""
    if tail is None:
        return "gone"
    if not [r for r in tail.splitlines() if r.strip()]:
        return "gone"                          # an empty read is a herdr hiccup, not "voice off"
    _, footer, rule = _split(tail)
    footer = [r for r in footer if not r.strip().startswith("Voice mode")]   # Hermes' own messages
    for bar in reversed(footer):
        if "● REC" in bar:
            return "recording"
        if "◉ Transcribing" in bar or "◉ STT" in bar:
            return "transcribing"
    if (rule and _SPINNER_RULE.match(rule)) or any(h in r for r in footer for h in _BUSY_HINTS):
        return "busy"
    for bar in reversed(footer):
        if "Voice mode" in bar and "Continuous" in bar:
            return "conversation"
        if "Voice mode" in bar or bar.strip().startswith("🎤"):
            return "voice-idle"                # the narrow bar " 🎤 Ctrl+B" lands here too
    if rule is None or not footer:
        return "unclear"
    return "off"


def recording_confirmed(tail: Optional[str]) -> bool:
    """Is the window really recording? ● REC on the bar AND Hermes' own "● Recording..." line just
    above the input box, with no later sign that recording ended (silence, transcribing, failure)."""
    if state_of(tail) != "recording":
        return False
    above, _, _ = _split(tail or "")
    for row in reversed(above[-8:]):           # nothing is printed while it records: the line stays near
        s = row.strip()
        if s.startswith(_REC_CONFIRMED):
            return True
        if any(s.startswith(m) or m in s for m in _REC_ENDED):
            return False
    return False


def _look(pane: str, confirm_off: bool = True, lines: int = STATE_LINES) -> tuple[str, Optional[str]]:
    """(state, tail). A half-drawn frame is read again (up to three reads); "off" is believed only
    if a second read 0.3 s later says so too (a redraw lasts milliseconds, an end phrase stays)."""
    now, tail = "unclear", None
    for attempt in range(4):
        tail = screen_tail(pane, lines=lines)
        now = state_of(tail)
        if now == "unclear" and attempt < 2:
            time.sleep(0.15)
            continue
        if now == "off" and confirm_off:
            confirm_off = False
            time.sleep(0.3)
            continue
        break
    return now, tail


def state(pane: str, confirm_off: bool = True) -> str:
    return _look(pane, confirm_off)[0]


def quick_state(pane: str) -> str:
    """One read of the voice bar, no retries and no "off" double-check: cheap enough to ask of every Hermes
    window once a second (the listener's pause gate only needs recording / transcribing from it)."""
    return state_of(screen_tail(pane, lines=STATE_LINES))


VERDICT_LINES = 32               # the stop-phrase line sits ~12 rows above the input box in a narrow window


def look(pane: str) -> tuple[str, Optional[str]]:
    """(state, tail) in one read, with rows enough for heard_verdict() (the switchboard's watch)."""
    return _look(pane, lines=VERDICT_LINES)


_STT_STARTED = ("Transcribing", "Preparing local STT")
_NOTHING_HEARD = ("No speech detected", "Transcription failed", "Voice processing error", "Recording cancelled",
                  "Voice recording failed")


def heard_verdict(tail: Optional[str]) -> str:
    """What did the window make of its latest recording?  end | nothing | pending

    end: Hermes transcribed it and it was a stop phrase: the newest event above the input box is
         "Stop phrase detected", printed right after "Transcribing..." (or the local model's
         "Preparing local STT ..."). Nothing newer, no later "● Recording...".
    nothing: no words came of it (no speech, a failed transcription, a cancelled recording).
    pending: no verdict on the screen (still transcribing, a normal turn, a new recording, unreadable).
    Agent text that merely quotes the line is not "end": the transcribing line must sit just above it."""
    if not tail:
        return "pending"
    above, _, _ = _split(tail)
    rows = [r.strip() for r in above]
    for i in range(len(rows) - 1, -1, -1):
        s = rows[i]
        if s.startswith("Stop phrase detected"):
            return "end" if any(r.startswith(_STT_STARTED) for r in rows[max(0, i - 6):i]) else "pending"
        if s.startswith(_REC_CONFIRMED):
            return "pending"                   # the newest event is a recording: its verdict is not out yet
        if s.startswith(_NOTHING_HEARD):
            return "nothing"
    return "pending"


def stopped_by_phrase(tail: Optional[str]) -> bool:
    """Did the window's voice mode just end because Peter said an end phrase (not /voice off)?
    Hermes prints "Stop phrase detected — ending voice chat." then "Voice mode disabled."; a typed
    /voice off prints only the second. Only the LAST "disabled" counts, so a later /voice off wins."""
    if not tail:
        return False
    rows = [r.strip() for r in tail.splitlines() if r.strip()]
    for i in range(len(rows) - 1, -1, -1):
        if rows[i].startswith("Voice mode disabled"):
            return i > 0 and rows[i - 1].startswith(("Stop phrase detected", "Stop phrase typed"))
        if rows[i].startswith("Voice mode enabled"):
            return False
    return False


def _type_line(pane: str, text: str) -> None:
    """Type a command and press Enter. An Enter sent in the same instant as the text is dropped by
    the Hermes prompt (seen live 2026-10-21), so give the text a moment to land first."""
    _herdr("pane", "send-text", pane, text)
    time.sleep(0.3)
    _herdr("pane", "send-keys", pane, "enter")


def stash_draft(pane: str) -> bool:
    """Peter 2026-10-21: "make all of the profiles exactly the same as Jarvis and Kylie" - a
    half-typed message must not stop voice coming back. Ctrl+S is Hermes' own draft stash: it keeps
    the text (Ctrl+S on an empty line brings it back) and clears the line. Never deletes anything."""
    if not has_draft(screen_tail(pane, ansi=True)):
        return True
    _herdr("pane", "send-keys", pane, "ctrl+s")
    time.sleep(0.5)
    return not has_draft(screen_tail(pane, ansi=True))


def rearm(pane: str) -> bool:
    """Peter 2026-10-21: an end phrase should put the window back to 'voice on, waiting for Ctrl+B',
    not switch voice off. Hermes turns it off, so turn it straight back on (a draft is stashed first).
    Checked every 1.5 s for four windows, so the first look is a single read; the second, before
    typing anything, is confirmed (a half-drawn frame mid-turn must not get "/voice on" typed in)."""
    if state(pane, confirm_off=False) != "off" or not stopped_by_phrase(screen_tail(pane, lines=30)):
        return False
    if state(pane) != "off":
        return False
    if not stash_draft(pane):
        return False
    _type_line(pane, "/voice on")
    return True


def has_draft(ansi_tail: Optional[str]) -> bool:
    """Is there half-typed text on the input line? The input row is the one with the ❯ prompt;
    an empty line shows nothing after it, or the placeholder, which Hermes draws in italics
    (ESC[3m). Plain text after the prompt is Peter's own draft. Unreadable counts as a draft."""
    if ansi_tail is None:
        return True
    rows = [r for r in ansi_tail.splitlines() if "❯" in r]
    if not rows:
        return False
    after = rows[-1].split("❯", 1)[1]
    after = re.sub(r"^\s*(\x1b\[0m)?\s*", "", after)      # the prompt's own reset
    if not _ANSI.sub("", after).strip():
        return False
    return not after.startswith("\x1b[3m")               # italic = the placeholder, not typed text


_timings: dict = {}              # pane -> how its last start() went, in words (start_report)


def _await_rec(pane: str, wait_sec: float, confirm_sec: float, on_wait=None) -> tuple[str, Optional[float]]:
    """After THE Ctrl+B: (started | mic-stuck | busy | no-rec, seconds from the press to ● REC or None).

    Polls until the window really records. Never presses anything: a window that is catching up may act on the
    press late (2026-11-25: ~26 s), and a second Ctrl+B on it would stop the recording it is about to start.
      no ● REC within wait_sec        -> no-rec
      ● REC, but no "● Recording" line within confirm_sec of ● REC showing up -> mic-stuck (Hermes shows ● REC
                                         BEFORE it opens the microphone; opening took 8.6 s on 2026-11-25)
      a turn starts (busy, transcribing) before any ● REC -> busy (the caller retries once she is free)
    on_wait(seconds since the press, ● REC seen yet) is called on every poll (the listener's "one moment")."""
    pressed = time.monotonic()
    rec_at: Optional[float] = None
    while True:
        now, tail = _look(pane)
        t = time.monotonic()
        if now == "recording" and rec_at is None:
            rec_at = t - pressed
        if recording_confirmed(tail):
            return "started", rec_at
        if now in ("busy", "transcribing"):
            if rec_at is not None:                # it recorded (the "● Recording" line came and went between reads)
                return "started", rec_at
            return "busy", None                   # a turn is running: Hermes ignores Ctrl+B mid-turn
        if rec_at is not None:
            if t - pressed > rec_at + confirm_sec:
                return "mic-stuck", rec_at
        elif t - pressed > wait_sec:
            return "no-rec", None
        if on_wait is not None:
            try:
                on_wait(t - pressed, rec_at is not None)
            except Exception:                     # the listener's callback never breaks the wait
                pass
        time.sleep(0.2)


def start_report(pane: str) -> str:
    """Plain words for the log: how long the last start() in this pane took (press -> ● REC -> microphone open)."""
    return _timings.get(pane, "not started yet")


def start(pane: str, wait_sec: Optional[float] = None, confirm_sec: Optional[float] = None, on_wait=None) -> str:
    """Press Ctrl+B in the window ONCE (turning voice mode on first if it is off) and wait until it really records.
    Returns started | busy | draft | no-voice | no-rec | mic-stuck | gone.

    "started" only when the window really records: ● REC on the bar and Hermes' own "● Recording..."
    line (Kylie 2026-11-17: Voice Desk twice said "Kylie is listening" while her mic never opened).
    Never a second press (2026-11-25: Kylie's window opened its microphone ~32 s after the first Ctrl+B; a second
    press while it catches up would switch that late recording straight off). Waits up to wait_sec
    (S.PANE_START_SEC, 30 s) for ● REC, then "no-rec"; ● REC that never confirms -> "mic-stuck".
    start_report(pane) says afterwards how long it took."""
    wait_sec = S.PANE_START_SEC if wait_sec is None else wait_sec
    confirm_sec = S.PANE_REC_CONFIRM_SEC if confirm_sec is None else confirm_sec
    now, tail = _look(pane)
    if now == "gone":
        _timings[pane] = "not pressed (window unreadable)"
        return "gone"
    if now == "recording":
        _timings[pane] = "not pressed (it was already recording)"
        return "started" if recording_confirmed(tail) else "mic-stuck"   # already recording there (or stuck)
    if now in ("transcribing", "busy", "unclear"):
        _timings[pane] = "not pressed (busy)"
        return "busy"                          # mid-turn: the caller tries again when she is free
    if now == "off":
        if not stash_draft(pane):
            _timings[pane] = "not pressed (unsent typing)"
            return "draft"                     # the stash did not take: never type into Peter's message
        _type_line(pane, "/voice on")
        deadline = time.monotonic() + wait_sec
        while _look(pane)[0] not in ("voice-idle", "conversation"):   # /voice on runs as a busy command
            if time.monotonic() > deadline:
                _timings[pane] = f"not pressed (/voice on did not take within {wait_sec:.0f} s)"
                return "no-voice"
            time.sleep(0.2)
    _herdr("pane", "send-keys", pane, "ctrl+b")
    pressed = time.monotonic()
    got, rec_at = _await_rec(pane, wait_sec, confirm_sec, on_wait)
    took = time.monotonic() - pressed
    rec = f"● REC at {rec_at:.1f} s" if rec_at is not None else "no ● REC"
    _timings[pane] = {
        "started": f"recording {took:.1f} s after Ctrl+B ({rec})",
        "mic-stuck": f"{rec}, microphone not open {took:.1f} s after Ctrl+B",
        "no-rec": f"no ● REC {took:.1f} s after Ctrl+B (pressed once)",
        "busy": f"a turn started {took:.1f} s after Ctrl+B",
    }[got]
    return got
