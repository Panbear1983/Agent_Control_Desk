"""Agent Control Desk: the screen. ONE table (Peter, 2026-11-17).

    ./acd.sh              every change is a dry run: shown in full, nothing written
    ./acd.sh --armed      changes are written, but only if the desk's own armed switch is also on (acd_edit.py)

Rows are settings, columns are agents: Jarvis, Kylie, Builder, Esther, Wanna Buffet, Simba, then Claude, Gemini
and Codex (those three are there for their voices and the names that wake them; other rows are blank for them).
Their "Mounted session" row picks the ONE open terminal session each of them talks to by voice (acd_mount.py):
green its window is open, yellow mounted but not open (voice then says so and starts nothing else), grey none.
The "Home session" row (acd_sessions.py, READ ONLY) shows, per Hermes agent, the session its terminal window is in
(voice types into that window), whether its Telegram private chat is on that same session, and how many other saved
sessions ("strays") it has: red where Telegram or the window sits on a different session. No key changes a session.
w opens the session wiring view (acd_wiring.py): every agent's open sessions and voice -> window pane -> session. In it,
v sets where voice reaches an agent when its window is closed (acd_reach.py: window only, the default, or its home
session in the background; asks first, dry run unless armed, u undoes it). The
top strip carries the voice check's red lines (acd_voicewatch.py, a launchd job; the desk only reads its file).
Every cell starts with a light: green live everywhere, yellow saved but waiting on a restart or a fresh chat,
blue a temporary override, red failed or changed behind the desk's back, grey off or not applicable.

  arrows   move cell to cell (they step over the section headings and stop at the edges)
  Enter    on a cell that can be changed: a small menu opens under the cell with the choices, today's marked
           "now". Enter on a choice shows one line that says exactly what will change and whether a restart is
           needed; Enter again saves, Esc goes back.
           on a row's name (the first column): the same menu, applied to every agent the row can be changed
           for, after one confirmation that lists each agent's before and after.
           on a fact (who answered last ...): nothing opens; the strip under the table says why.
  s        the standard fallback ladder for every agent: shows each agent's before and after first, then asks
  u  undo the newest change      r  restart review    c  read again now    q  close
  p  pause / resume the watcher
  m  restart an agent's window whose microphone is stuck (acd_micfix.py): offered only while the voice check says so
     (the agent's Home session cell is red "mic stuck"); asks first; an unarmed desk only shows the dry run
  j  the window joins the Telegram chat's conversation (acd_tgjoin.py): on an agent whose Home session cell is red
     "TG separate", types /resume <the Telegram private chat's session> into its window (the window stays open, nothing
     is sent to Telegram); green only when the picture then shows ONE session. j again puts the window back. Asks
     first; an unarmed desk only shows the dry run. NOT PROVEN LIVE yet
  o  mark a service out or back (modelcfg, models.toml): the "Fallback type" row shows each agent's type, Linear
     (a fixed order) or Split (Kylie: Brain and Hands on their own models), and the top strip what is marked out.
     o (or Enter on that row) shows the dry run first: what moves and the exact line changes. Only an armed desk
     offers Y, which records the mark and writes the profiles (backup, read-back, put back). A state with no live
     main model, helpers or picture reading, or no backup, is shown red and never written.
  t  silent voice test (one agent or everyone; made to files and checked, never played)
  l  the listener: what the voice line is doing, mute / hush / new conversation / restart / stop
  n  add an agent to the Voice Desk list      d  remove one (shows exactly what goes, asks first)
  g  add a Telegram group row (its name and ID; the desk then asks Telegram, with each agent's own bot, who is in
     it: acd_groups.py). Enter on a group row's name: check again, mark it as the Team Room's group, or take it off.
  (plain lower-case letters, no Shift; the hint line on screen shows them the same way)

The strip under the table tells the whole story of the chosen cell: allowance numbers and reset times, why a
reply fell to a backup, what a change would need. It replaces the old tree.

THE FALLBACK LADDER has one fixed order for every agent: rung 1 the main model (the Claude subscription), rung 2
Antigravity (Claude there first, Gemini second), rung 3 ChatGPT (Codex), rung 4 NVIDIA Nemotron. A cell's menu
picks the model for that rung, or off; the order is never a choice. A list that is not in that order is shown
as it is, with a yellow light, and is never reordered just by reading it. A small arrow marks the rung that
answered each agent's last reply; a rung whose allowance is used up is red with the day it comes back.

In a narrow window the row names stay pinned on the left and the agent columns scroll sideways; a line under
the table names the columns (and sections) that are off screen.

It is an overseer, never a lifeline: it reads gently (ONE background read every 45 seconds for all agents),
every change goes through acd_edit.py (backup, atomic write, read back, auto-restore, history, undo), it never
restarts anything itself (r only leaves a request for the existing restart helper), and it never sends anything
to Telegram. The one thing it ASKS Telegram is getChatMember, for the hand-added group rows only (at the start, on
c, and on Enter in a group row), each agent asked with its own bot; the token is never kept or shown.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import os
import re
import sys
import textwrap
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from rich.cells import cell_len
from rich.text import Text
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Region
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.widgets import DataTable, Input, OptionList, Static
from textual.widgets.option_list import Option

import agents as A
import gridedit
import acd_data as D
import acd_edit as E
import acd_groups as TG
import acd_health as H
import acd_mount as M
import acd_parity as P
import acd_sessions as HS
import acd_setup as S
import acd_watch as W

REFRESH_SEC = 45
LISTENER_SEC = 2                 # the voice line's small status file, for the status line
DRY_LABEL = "dry run: changes are shown in full, nothing is written"
ARMED_LABEL = "ARMED: changes are written (backup, read-back, undo)"
READ_ONLY_LABEL = DRY_LABEL                 # the old name, kept for callers
COLOUR = {D.GREEN: "#3fb950", D.YELLOW: "#d29922", D.BLUE: "#58a6ff", D.RED: "#f85149", D.GREY: "#8b949e"}
DIM = "#8b949e"
MARK = "■"                               # the small square that carries a colour
# Red has two meanings and the legend says both: something failed or ran out, or it was changed behind the desk's back.
LEGEND = ((D.GREEN, "live everywhere"), (D.YELLOW, "waiting on a restart or a fresh chat"),
          (D.BLUE, "temporary override"), (D.RED, "failed, used up, or changed behind the desk's back"),
          (D.GREY, "off or not applicable"))


def mark(status: str) -> Text:
    t = Text()
    t.append(MARK + " ", style=COLOUR.get(status, DIM))
    return t


def line(status: Optional[str], text: str, dim: bool = False, tint: bool = False) -> Text:
    """A coloured square, then the words. tint=True colours the words too (the warning strip)."""
    t = mark(status) if status else Text("  ")
    t.append(text, style=DIM if dim else (COLOUR.get(status, "") if tint and status else ""))
    return t


def effort_words(effort: str) -> str:
    return "extra thinking off" if effort == "none" else f"{effort} effort"


def backup_words(b: D.Backup, short: bool = True) -> str:
    """"Claude Sonnet 5.5 via Antigravity"; the service is left out when the model's name already says it."""
    model = D.model_name(b.model)
    service = D.service_name(b.service, short=short)
    if model.lower().startswith(service.lower().rstrip(".")):
        return model
    return f"{model} via {service}" if short else f"{model} through {service}"


def join(lines: list[Text]) -> Text:
    return Text("\n").join(lines)


def when(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%-d %b %H:%M")


def where(platform: str) -> str:
    return D.PLATFORM_NAMES.get(platform, platform)


def legend_text(width: int = 10_000) -> Text:
    """What each light means, broken between two items (never inside one) when the window is narrow."""
    items = []
    for status, words in LEGEND:
        t = Text()
        t.append(MARK + " ", style=COLOUR[status])
        t.append(words, style=DIM)
        items.append(t)
    return flow(items, width)


def warnings_text(snap: D.Snapshot) -> Text:
    return join([line(w.status, w.text, tint=True) for w in snap.warnings])


def state_word(p: D.Presence) -> str:
    return {D.ON: "on", D.OFF: "off", D.UNKNOWN: "unknown"}[p.state]


# ---- the table: rows are settings, columns are agents ----------------------------------------------------
FACT = "a fact read from the logs and the settings, not a setting of its own"
ANSWERED = "▶"                           # on the ladder: the rung that answered the agent's last reply
SHORT_UNKNOWN = {"iphone_voice": "no shortcut"}        # a grey square and the reason, never a bare "?"
SHORT_ANSWER = {"yes, like everyone": "yes", "yes, like every member": "yes", "yes, the only one who does": "yes",
                "yes, by job card only": "by card", "only as job cards": "job cards only",
                "when named in the line": "when named"}
PLACE_ROW = {"terminal": "Has a terminal chat window", "tg_private": "Telegram private chat",
             "tg_group": "Telegram team group", "team_room": "Team Room", "mac_voice": "Mac voice line",
             "iphone_voice": "iPhone voice (Siri)"}
VPLACE_ROW = (("terminal", "Speaks in terminal window"), ("tg_dm", "Speaks in Telegram private"),
              ("tg_group", "Speaks in Telegram group"), ("mic", "Speaks on the mic line"),
              ("iphone", "Speaks on iPhone (Siri)"))
VOICE_ROW = dict(VPLACE_ROW)
# Kylie and Peter 2026-11-18: the WHERE IT SHOWS UP row of the terminal sat beside the real voice switch and was
# taken for it. Its status line says first that it is not the voice switch, and names the row that is.
NOT_SWITCH_HEAD = "This row is not the voice switch"
NOT_THE_VOICE_SWITCH = {"terminal": f"{NOT_SWITCH_HEAD}: it only says whether {{name}} has a terminal chat window. "
                                    f"Whether {{name}} speaks there is the row \"{VOICE_ROW['terminal']}\" "
                                    f"(in VOICE, above)"}
TALK_ROW = (("speaks", "Speaks in the Team Room"), ("hands_out", "Hands out work"),
            ("takes_from", "Takes work from"), ("answers", "Answers"))
SECTIONS = ("LANGUAGE MODEL", "FALLBACK LADDER (one order)", "VOICE", "WHERE IT SHOWS UP",
            "WHO IT MAY TALK TO")


@dataclass(frozen=True)
class Row:
    key: str                        # "model", "rung:codex", "vplace:tg_dm", "presence:team_room", "talk:answers" ...
    label: str
    section: bool = False
    group: Any = field(default=None, compare=False)     # a Telegram group row: its D.GroupView (acd_groups.py)


@dataclass
class Cell:
    status: Optional[str] = None    # the light. None = this row does not apply to this column: the cell is blank
    words: str = ""                 # the few words in the cell
    detail: list = field(default_factory=list)      # the full story, for the strip under the table
    setting: str = ""               # what Enter changes here ("" = nothing)
    fixed: str = ""                 # for a cell with no menu: why
    marker: bool = False            # the ladder rung that answered the last reply
    short: str = ""                 # fewer words for a column too narrow for `words` (instead of an ellipsis)

    @property
    def blank(self) -> bool:
        return self.status is None and not self.words


def is_agent(col: Any) -> bool:
    return isinstance(col, D.AgentView)


def col_id(col: Any) -> str:
    return col.profile if is_agent(col) else "other:" + col.key


def columns_of(snap: Optional[D.Snapshot]) -> list:
    """The table's columns after the row names: every agent, then Claude, Gemini and Codex."""
    return list(snap.agents) + list(snap.others) if snap else []


# ---- other languages: the old dashboard's L (extra languages) and O (language choice) ----------------------------
LANG_ROW = "Other languages"
LANG_MENU = "::languages"               # the Chinese voice menu's last line: on to the other languages


def lang_facts(col: Any) -> tuple[dict, str, bool]:
    """(extra languages, the language choice, English only) of a column, as the Voice Desk list says."""
    if is_agent(col):
        v = col.voice
        return (dict(v.extra), v.override, v.english_only) if v else ({}, P.AUTO, False)
    return dict(getattr(col, "extra", ())), getattr(col, "override", P.AUTO), getattr(col, "english_only", False)


def has_languages(col: Any) -> bool:
    extra, choice, _ = lang_facts(col)
    return bool(extra) or choice != P.AUTO


def languages_cell(name: str, col: Any) -> Cell:
    """Other languages: stored and shown only, so the light stays grey (nothing speaks them yet)."""
    extra, choice, english_only = lang_facts(col)
    codes = ", ".join(P.lang_name(c) for c in extra)
    detail = [f"Extra languages: {P.extra_words(extra)}.", f"Language choice: {P.choice_words(choice)}.",
              P.NEEDS_LANG]
    if english_only:
        return Cell(D.GREY, "English only" + ("" if choice == P.AUTO else f"; {P.choice_words(choice)}"),
                    [f"{name} speaks English only: no other language, and a Chinese line stays silent."]
                    + detail[1:], setting="languages")
    words = (P.choice_words(choice) + (f"; {codes}" if codes else "")) if choice != P.AUTO else (codes or "none")
    return Cell(D.GREY, words, detail, setting="languages")


def rows_of(snap: Optional[D.Snapshot]) -> list[Row]:
    """Every row of the table, top to bottom. Three rows appear only when some agent has something to show there:
    the extra backups that are not on the ladder, a voice effect, and other languages (the old dashboard's L and O:
    stored and shown only; the Chinese voice menu reaches them for everyone)."""
    agents = snap.agents if snap else ()
    ladders = [D.ladder(v) for v in agents if not v.error]
    rows = [Row("section:model", SECTIONS[0], True),
            Row("model", "Model"), Row("effort", "Thinking effort"), Row("signin", "Service and sign-in"),
            Row("last", "Who answered last"), Row("drops", "Drops to a backup today"),
            Row("section:ladder", SECTIONS[1], True)]
    if snap is not None and snap.fallback is not None:  # Linear / Split, from models.toml (modelcfg); o marks out
        rows.append(Row("fallback", FALLBACK_ROW))
    rows.append(Row("rung:main", D.RUNG_LABEL[D.MAIN_RUNG]))
    rows += [Row(f"rung:{key}", label) for key, label, _ in D.LADDER]
    if any(lad.extras or lad.extras_off for lad in ladders):
        rows.append(Row("extras", D.RUNG_LABEL[D.EXTRA_RUNG]))
    rows += [Row("section:voice", SECTIONS[2], True), Row("voice", "English voice"), Row("voice_zh", "Chinese voice"),
             Row("speed", "Speed")]
    if any(v.effect for v in agents):
        rows.append(Row("effect", "Voice effect"))
    if any(has_languages(c) for c in columns_of(snap)):
        rows.append(Row("languages", LANG_ROW))
    groups = tuple(snap.groups) if snap else ()
    team_row = any(g.team for g in groups)
    # the Team Room's group, once it has a row of its own, carries the old "Speaks in Telegram group" switch
    rows += [Row(f"vplace:{key}", label) for key, label in VPLACE_ROW if not (team_row and key == "tg_group")]
    rows.append(Row("names", "Answers to (call names)"))
    if any(getattr(o, "mount", None) is not None for o in (snap.others if snap else ())):
        rows.append(Row("mount", "Mounted session"))
    rows.append(Row("section:presence", SECTIONS[3], True))
    if any(getattr(v, "home", None) is not None or getattr(v, "mic_repair", "") for v in agents):
        rows.append(Row("home", HOME_ROW))       # one home session per agent: a read-only picture (acd_sessions.py)
    for key, name in D.PLACES:
        rows.append(Row(f"presence:{key}", PLACE_ROW.get(key, name)))
        if key == "tg_group":                   # the hand-added Telegram groups, one row each, right below it
            rows += [Row(group_key(g.id), group_label(g), group=g) for g in groups]
    rows.append(Row("section:talk", SECTIONS[4], True))
    rows += [Row(f"talk:{key}", label) for key, label in TALK_ROW]
    return rows


def _health_lines(h: Optional[D.ServiceView]) -> list[str]:
    """A service's sign-in in one sentence, then its allowance in ONE sentence (the word is said once)."""
    if h is None:
        return []
    out = [h.words]
    if h.allowance:
        out.append("Allowance: " + "; ".join(str(ln).rstrip(".") for ln in h.allowance))
    elif h.allowance_note:
        out.append("Allowance: unknown (" + h.allowance_note + ")")
    return out


def _drift(v: D.AgentView, key: str) -> Optional[int]:
    return next((i for i, d in enumerate(v.drifts) if d.key == key), None)


def _drift_lines(v: D.AgentView, i: int) -> list[str]:
    d = v.drifts[i]
    return [d.sentence + (f" ({d.note})" if d.note else ""), "Enter: put it back, or accept it."]


def _short_trouble(trouble: str) -> str:
    return trouble.removeprefix("allowance ")


def _back_day(trouble: str) -> str:
    """"allowance used up until Fri 20 Nov" -> "20 Nov": the day a used-up rung comes back, when the log gave one."""
    m = re.search(r"until (?:[A-Za-z]{3} )?(\d{1,2} [A-Za-z]{3})", trouble or "")
    return m.group(1) if m else ""


def rung_words(model: Optional[str], trouble: str = "") -> str:
    """A ladder cell's few words. In trouble the cell is red and says the day it comes back ("Opus, back 20 Nov");
    the full name and the reason are in the strip."""
    if not trouble:
        return D.short_model(model)
    day = _back_day(trouble)
    if day:
        return f"{D.model_family(model)}, back {day}"
    return f"{D.model_family(model)}, {_short_trouble(trouble)}"


def tiny_backup(b: D.Backup) -> str:
    """"Sonnet 5.5 (Claude)": a backup that is not on the ladder, short enough for a cell."""
    return f"{D.short_model(b.model)} ({D.SERVICE_TINY.get(b.service, D.service_name(b.service, short=True))})"


def last_when(ts: float, now: Optional[float] = None) -> str:
    """The time of the last reply, short: the clock time today, the day before that. The strip has both."""
    then = dt.datetime.fromtimestamp(ts)
    today = dt.datetime.fromtimestamp(now).date() if now is not None else dt.date.today()
    return then.strftime("%H:%M") if then.date() == today else then.strftime("%-d %b")


# ---- the set-up check of a new Hermes agent (acd_setup.py; only blocks that say kind = "hermes") --------------------
PRESENCE_PIECE = {"terminal": "window", "tg_private": "telegram", "team_room": "team_room", "iphone_voice": "iphone"}


def setup_piece(v: D.AgentView, key: str, missing_only: bool = True) -> Optional[S.Piece]:
    """The set-up check's word on one piece of this column (None = no check here, or, with missing_only, the piece
    is there: the usual cell stands)."""
    if v.setup is None or not key:
        return None
    got = v.setup.piece(key)
    if got is None or (missing_only and got.found):
        return None
    return got


def piece_sentence(p: S.Piece) -> str:
    return f"{p.label}: {p.words}: {p.why}."


def piece_cell(name: str, p: S.Piece, *, setting: str = "", fixed: str = "", more: Optional[list] = None,
               first: Optional[list] = None) -> Cell:
    """A cell filled from the set-up check: its light, its few words, and the reason in plain words."""
    detail = list(first or []) + [piece_sentence(p)] + list(more or [])
    if not p.found:
        detail.insert(len(first or []) + 1, f"Found by reading {name}'s own files; nothing in them was changed.")
    return Cell(p.status, p.words, detail, setting=setting, fixed="" if setting else (fixed or FACT))


# ---- the fallback type (models.toml through modelcfg; o marks a service out or back) ------------------------------
FALLBACK_ROW = "Fallback type"
MARK_KEY = "o mark a service out / back"
MARK_TITLE = "Mark a service out or back"
NOT_RESTARTED = ("Nothing is restarted. New chats and job cards use the new models at once, Telegram on its next "
                 "message; an open terminal chat keeps the old model until a fresh chat is started.")
SAFE_WRITE = ("Each settings file is backed up first (~/.hermes/profile-backups/<date>-modelcfg/), written in one "
              "step, read back with Hermes' own parser and put back at once if anything did not land.")


def fallback_cell(v: D.AgentView) -> Cell:
    """Linear or Split, and for a split agent what it runs on under today's marks (blue = moved by a mark, red = it
    would have no live model or no backup). Enter here is the same as o."""
    f = getattr(v, "fallback", None)
    name = v.name
    if f is None:
        if v.model_locked:
            return Cell(D.GREY, "locked", [f"{name}'s model is locked: it is not in models.toml and modelcfg never "
                                           "writes it."], fixed=f"{name}'s model is locked")
        return Cell(D.GREY, "not in models.toml", [f"{name} is not in models.toml, so no fallback type is kept for "
                                                   "it there."], fixed="add it to models.toml to give it a type")
    runs = [f"Main model now: {f.main}.", f"Backups now: {f.backups}."]
    if f.helpers:
        runs.append(f"Helpers now: {f.helpers}.")
    if f.vision:
        runs.append(f"Picture reading now: {f.vision}.")
    if f.mode == "linear":
        detail = [f"{name}: {f.kind}, the standard ladder in a fixed order. A service marked out changes nothing for "
                  f"{name}; Hermes itself steps past a rung that fails."] + runs
        status, words = D.GREEN, f.short
    else:
        detail = [f"{name}: {f.kind}. The main model (the Brain) talks; helpers and picture reading (the Hands) run on "
                  "their own models. A service marked out moves them away from it; the model is never picked per "
                  "message."]
        if f.dangers:
            detail.insert(0, f"Red: {'; '.join(f.dangers)}. modelcfg refuses to write this.")
            status, words = D.RED, f"{f.short} · unsafe"
        elif f.hits:
            detail.insert(0, f"Blue: moved by a mark ({', '.join(f.hits)} marked out).")
            status, words = D.BLUE, f"{f.short} · rerouted"
        else:
            status, words = D.GREEN, f.short
        detail += runs + list(f.notes)
    if f.locked:
        return Cell(D.GREY, f"{f.short} · locked", detail + [f"{name}'s model is locked: modelcfg never writes it."],
                    fixed=f"{name}'s model is locked")
    return Cell(status, words, detail, setting="fallback")


def marks_item(view: Any) -> Text:
    """The top strip's word on the marks: what is marked out right now (modelcfg's throttled.json)."""
    t = Text()
    if view.error:
        t.append("● ", style=COLOUR[D.RED])
        t.append(f"fallback: {view.error}", style=COLOUR[D.RED])
        if not view.agents:
            return t
        t.append("   ")
    if not view.throttled:
        t.append("● ", style=COLOUR[D.GREEN])
        t.append("marked out: nothing (o marks a service out)", style=DIM)
        return t
    import modelcfg as MC
    t.append("● ", style=COLOUR[D.BLUE])
    t.append("marked out: " + ", ".join(MC.word_words(w) + (f" since {s.replace('T', ' ')[:16]}" if s else "")
                                        for w, s in sorted(view.throttled.items())), style=COLOUR[D.BLUE])
    return t


# ---- one home session per agent (acd_sessions.py; brief 2026-11-25, card 2): a picture only ------------------------
HOME_ROW = "Home session"
HOME_FIXED = "a read-only picture; choosing a home and archiving strays is a later card"
MIC_FIXED = "Enter opens nothing on this row; m restarts the window on its home session, after asking"
JOIN_FIXED = ("a read-only picture; j puts the window on the Telegram chat's conversation (asks first, dry run unless "
              "armed, not proven live yet)")


def joinable(v: Any) -> bool:
    """Is j offered for this agent: its window is on one session and its Telegram private chat on another."""
    h = getattr(v, "home", None)
    return h is not None and not h.error and h.window == HS.ATTACHED and h.telegram == HS.SEPARATE


def mic_detail(v: D.AgentView) -> list:
    """The strip's first sentences when the voice check says the agent's microphone is stuck inside its window."""
    return [f"Red: {v.name}'s microphone is stuck inside its window: {v.mic_repair}",
            "A restart closes the window and reopens it on the same conversation; the desk refuses while a turn "
            "runs or something is typed and unsent"]


def home_cell(v: D.AgentView) -> Cell:
    """The agent's home session: green its window and its Telegram private chat are on ONE session, red where the
    Telegram chat (or the window) sits on a different one, yellow the window's session is not known, grey none.
    A microphone stuck inside the window (the voice check) is red here first, with the key that repairs it."""
    h = v.home
    if h is None:
        if v.mic_repair:
            return Cell(D.RED, "mic stuck · m restarts", mic_detail(v), fixed=MIC_FIXED, short="mic stuck · m")
        return Cell()
    words, short = HS.cell_words(h)
    if v.mic_repair:
        return Cell(D.RED, "mic stuck · m restarts", mic_detail(v) + HS.detail(h), fixed=MIC_FIXED,
                    short="mic stuck · m")
    return Cell(h.status, words, HS.detail(h), fixed=JOIN_FIXED if joinable(v) else HOME_FIXED, short=short)


def silent_cell(name: str, key: str) -> Cell:
    """An agent in the Voice Desk list with no voice (empty voice = silent): its voice rows say so and stay open to
    the same pick-lists as everyone else's."""
    if key == "voice":
        return Cell(D.GREY, "silent", [f"{name} has no English voice: its English lines stay silent (never another "
                                       "voice). Enter picks one.", E.NEEDS["voice"]], setting="voice")
    if key == "voice_zh":
        return Cell(D.GREY, "silent", [f"{name} has no Chinese voice: a Chinese line stays silent. Enter picks one.",
                                       E.NEEDS["voice"]], setting="voice_zh")
    if key == "speed":
        return Cell(D.GREY, "not set", [f"{name}'s speaking speed: not set (it has no voice yet).", E.NEEDS["voice"]],
                    setting="speed")
    return Cell()


def names_cell(name: str, call_names: tuple, wiring: tuple, key: str) -> Cell:
    """What the voice line answers to, with the Voice Desk list's own marks (here / not here, the phrase)."""
    more = len(call_names) - 1
    words = (call_names[0] + (f" +{more} more" if more > 0 else "")) if call_names else "none"
    detail = [f"The voice line wakes {name} when it hears: " + ", ".join(call_names) + "."]
    if wiring and key:
        kept = [f"{P.wire_place_name(w.place)}: {w.phrase}" for w in wiring if w.here and w.phrase_stored]
        away = [P.wire_place_name(w.place) for w in wiring if not w.here and w.here_stored]
        if kept:
            detail.append("Stored activation phrases: " + "; ".join(kept) + ".")
        if away:
            detail.append("Marked not here at: " + ", ".join(away) + ".")
        detail.append("The call names themselves are not changed from the desk. Enter marks a place here or "
                      "not here, or stores an activation phrase.")
        return Cell(D.GREEN, words, detail, setting=f"wire:{WIRE_ALL}")
    return Cell(D.GREEN, words, detail,
                fixed="the call names are kept in the Voice Desk list; the desk shows them and does not change them")


def agent_cell(row: Row, v: D.AgentView, speed_why: Optional[dict] = None, now: Optional[float] = None) -> Cell:
    """One agent's cell on one row: the light, the few words, the full story and what Enter does there."""
    key = row.key
    if key == "home":                           # read from Hermes' own session files, not from the settings file
        return home_cell(v)
    if key == "fallback":                       # read from models.toml and the marks, not from the settings file
        return fallback_cell(v)
    if v.error:
        if key == "model":
            return Cell(D.RED, "cannot be read", [v.error, "Nothing else can be shown for this agent until the "
                                                  "settings file reads again."], fixed="the settings file cannot be read")
        return Cell(D.GREY, "unknown", [v.error], fixed="the settings file cannot be read")
    name = v.name
    main = next((h for h in v.health if h.main), None)

    if key == "model":
        if not v.model:
            got = setup_piece(v, "model")
            if got is not None:
                return piece_cell(name, got, fixed=got.why)
            return Cell(D.GREY, "unknown", ["The model could not be read."], fixed="the model could not be read")
        ms = v.model
        detail = [f"{name}'s model is set to {D.model_name(ms.model)}, on {D.service_name(ms.service)}, "
                  f"{effort_words(ms.effort)}."]
        if v.model_note:
            detail.append(f"Note: {v.model_note}.")
        status = v.model_status
        drift = _drift(v, "model")
        if drift is not None:
            return Cell(D.RED, D.model_name(ms.model), detail + _drift_lines(v, drift), setting=f"drift:{drift}")
        if v.model_behind:
            detail.append(v.model_behind)
        if v.model_pending:
            detail.append("Not live everywhere yet: " + v.model_pending)
        if v.old_chats:
            detail.append(f"{v.old_chats} open chat{'s are' if v.old_chats != 1 else ' is'} still on an older "
                          "setting; a fresh chat would use the current one.")
            status = D.YELLOW if status == D.GREEN else status
        if v.override:
            o = v.override
            detail.append(f"Temporary choice: {D.model_name(o.model)} through {D.service_name(o.service)} "
                          f"({where(o.where)}, {when(o.when)}). The desk leaves it alone.")
            status = D.BLUE if status == D.GREEN else status
        detail += _health_lines(main)
        if v.model_locked:
            return Cell(status, D.model_name(ms.model) + "  locked", detail,
                        fixed=f"{name}'s model is locked: it is shown, never changed from the desk")
        return Cell(status, D.model_name(ms.model), detail + [E.NEEDS["model"]], setting="model")

    if key == "effort":
        if not v.model:
            return Cell(D.GREY, "unknown", fixed="the model could not be read")
        effort = v.model.effort
        words = "extra thinking off" if effort == "none" else effort
        detail = [f"{name} thinks with {effort_words(effort)}."]
        drift = _drift(v, "effort")
        if drift is not None:
            return Cell(D.RED, words, detail + _drift_lines(v, drift), setting=f"drift:{drift}")
        if v.model_locked:
            return Cell(D.GREY if effort == "none" else D.GREEN, words, detail,
                        fixed=f"{name}'s thinking effort is locked with its model")
        got = setup_piece(v, "effort")
        if got is not None and effort == "unknown":
            return piece_cell(name, got, setting="effort", more=[E.NEEDS["effort"]])
        return Cell(D.GREEN, words, detail + [E.NEEDS["effort"]], setting="effort")

    if key == "signin":
        got = setup_piece(v, "signin", missing_only=False)
        if got is not None and not v.signin_failed and (main is None or main.state == H.UNKNOWN):
            more = ["The log holds no reply or failure for it yet, so this is what the profile's own files say."]
            return piece_cell(name, got, fixed=FACT, more=more + _health_lines(main)[1:])
        if main is None:
            if v.signin_failed and v.model:
                return Cell(D.RED, "could not sign in",
                            [f"{D.service_name(v.model.service)} could not sign in during the last day "
                             f"({D.plain_reason(v.signin_failed)})."], fixed=FACT)
            return Cell(D.GREY, "not checked", [f"{D.service_name(v.model.service) if v.model else 'The service'}: "
                                                "the sign-in has not been checked yet."], fixed=FACT)
        # a green light beside the service's name IS "signed in"; anything else names the trouble instead
        words = {H.SIGNIN_DEAD: "sign-in dead", H.ALLOWANCE_OUT: "used up"}.get(
            main.kind, D.service_name(v.model.service, short=True) if main.state == H.GOOD and v.model
            else "signed in" if main.state == H.GOOD else "sign-in unknown")
        status = main.status if main.state != H.UNKNOWN else D.GREY
        detail = _health_lines(main)
        if main.needs_peter:
            detail.append("Only Peter signing in again fixes this.")
        return Cell(status, words, detail, fixed=FACT)

    if key == "last":
        if not v.last:
            return Cell(D.GREY, "no reply in the log", ["No reply is in the current log."], fixed=FACT)
        r = v.last
        return Cell(r.status, f"{D.short_model(r.answered_model)}, {last_when(r.when, now)}",
                    [f"{r.note} ({where(r.where)}, {when(r.when)}).",
                     f"It was answered by {D.model_name(r.answered_model)} on {D.service_name(r.answered_service)}."],
                    fixed=FACT)

    if key == "drops":
        n = v.drops_today
        status = D.GREEN if n == 0 else D.YELLOW if n < 10 else D.RED
        return Cell(status, str(n), [f"Today {name} fell to a backup {n} time{'s' if n != 1 else ''}: the main model "
                                     "failed and a lower rung answered." if n else
                                     f"Today {name} has not fallen to a backup."], fixed=FACT)

    if key == "rung:main":
        if not v.model:
            return Cell(D.GREY, "unknown", fixed="the model could not be read")
        lad = D.ladder(v)
        failing = main is not None and main.state == H.FAILING
        status = D.RED if failing else v.model_status
        words = D.short_model(v.model.model) + (", " + {H.SIGNIN_DEAD: "sign-in dead",
                                                        H.ALLOWANCE_OUT: "used up"}.get(main.kind, "failing")
                                                if failing else "")
        detail = [f"Rung 1 is {name}'s main model: {D.model_name(v.model.model)} on "
                  f"{D.service_name(v.model.service)}. Every reply starts here."]
        if lad.answered == D.MAIN_RUNG:
            detail.append("The last reply was answered from this rung.")
        elif lad.below:
            detail.append(f"The last reply was answered from {lad.below}.")
        detail += _health_lines(main)
        if v.model_locked:
            return Cell(status, words, detail, fixed=f"{name}'s model is locked", marker=lad.answered == D.MAIN_RUNG)
        return Cell(status, words, detail + ["Enter changes the main model (the same choice as the Model row)."],
                    setting="model", marker=lad.answered == D.MAIN_RUNG)

    if key.startswith("rung:"):
        rung = key.split(":", 1)[1]
        if v.backups_locked:
            return Cell(D.GREY, "none", [f"{name} has no backups by design, and the desk does not change that."],
                        fixed=f"{name} has no backups by design")
        lad = D.ladder(v)
        r = lad.rung(rung)
        empty = setup_piece(v, "ladder")
        if empty is not None and not any(b.on for b in v.backups):
            return piece_cell(name, empty, setting=key, more=[f"Enter puts a backup on {E.RUNG_NAME[rung]}.",
                                                              E.NEEDS["ladder"]])
        if r is None or r.backup is None:
            return Cell(D.GREY, "off", [f"{name} has nothing on {E.RUNG_NAME[rung]}: when the rungs above it fail, "
                                        "this one is skipped.", E.NEEDS["ladder"]],
                        setting=key, marker=bool(r and r.answered))
        b = r.backup
        if not b.on:
            return Cell(D.GREY, f"off ({D.short_model(b.model)})",
                        [f"{backup_words(b, short=False)} is switched off for {name}"
                         + (f" ({b.note})" if b.note else "") + ". The desk remembers it and can switch it on again.",
                         E.NEEDS["ladder"]], setting=key, marker=r.answered)
        drift = _drift(v, f"backup|{b.service}|{b.model}")
        words = rung_words(b.model, r.trouble)
        detail = [f"{name}'s {E.RUNG_NAME[rung]}: {backup_words(b, short=False)}. It answers only when every rung "
                  "above it has failed."]
        if r.trouble:
            detail.append(f"It is on, but {r.trouble}: it cannot answer"
                          + (" until then." if "until" in r.trouble else "."))
        if r.answered:
            detail.append("The last reply was answered from this rung.")
        if lad.order_note:
            detail.append(lad.order_note[0].upper() + lad.order_note[1:] + ". A change on any rung writes the list "
                          "in the standard order.")
        detail += _health_lines(next((h for h in v.health if h.service == b.service), None))
        if drift is not None:
            return Cell(D.RED, words, detail + _drift_lines(v, drift), setting=f"drift:{drift}", marker=r.answered)
        return Cell(r.status, words, detail + [E.NEEDS["ladder"]], setting=key, marker=r.answered)

    if key == "extras":
        if v.backups_locked:
            return Cell(D.GREY, "none", [f"{name} has no backups by design."], fixed=f"{name} has no backups by design")
        lad = D.ladder(v)
        if not lad.extras and not lad.extras_off:
            return Cell(D.GREY, "none", [f"Every backup of {name} is on the ladder."],
                        fixed="there is no extra backup here")
        if not lad.extras:
            b = lad.extras_off[0]
            return Cell(D.GREY, f"off ({tiny_backup(b)})",
                        [f"{backup_words(x, short=False)} is switched off for {name}; it is not on the standard "
                         "ladder. The desk remembers it." for x in lad.extras_off], setting="extras")
        first = lad.extras[0]
        trouble = D.backup_trouble(v.health, first)
        words = tiny_backup(first) + (f" +{len(lad.extras) - 1}" if len(lad.extras) > 1 else "")
        detail = [f"{backup_words(x, short=False)} is on {name}'s list but is not on the standard ladder "
                  "(Claude subscription, Antigravity, ChatGPT, NVIDIA)." for x in lad.extras]
        if lad.answered == D.EXTRA_RUNG:
            detail.append("The last reply was answered by it.")
        if trouble:
            detail.append(f"It is on, but {trouble}.")
        return Cell(D.RED if trouble else D.YELLOW, words, detail + [E.NEEDS["backup"]], setting="extras",
                    marker=lad.answered == D.EXTRA_RUNG)

    if key == "languages":
        return languages_cell(name, v) if v.voice else Cell()

    if key in ("voice", "voice_zh", "speed", "effect"):
        if not v.voice and v.voice_key:             # in the Voice Desk list with no voice: silent, and editable
            return silent_cell(name, key)
        if not v.voice:
            if key == "effect":
                return Cell()
            return Cell(D.GREY, "no voice", [f"{name} has no voice in the Voice Desk list, so there is nothing to "
                                             "change. n adds an agent to that list."],
                        fixed=f"{name} has no voice in the Voice Desk list")
        if key == "voice":
            if v.voice.not_playable:
                return Cell(D.RED, f"{D.voice_label(v.voice.english)}, not playable yet",
                            [f"{name}'s English voice is {D.voice_label(v.voice.english)}, but it is not playable yet: "
                             f"{v.voice.not_playable}. Until then {name}'s English lines from its own script stay "
                             "silent (never another voice).", E.NEEDS["voice"]], setting="voice")
            return Cell(D.GREEN, D.voice_label(v.voice.english),
                        [f"{name} speaks English as {D.voice_label(v.voice.english)}. One voice: if it fails, "
                         f"{name} stays silent, no stand-in voice.", E.NEEDS["voice"]], setting="voice")
        if key == "voice_zh":
            if v.voice.english_only:
                return Cell(D.GREY, "English only", [f"{name} is English only: a Chinese line stays silent.",
                                                     E.NEEDS["voice"]], setting="voice_zh")
            if not v.voice.chinese:
                return Cell(D.GREY, "silent", [f"{name} has no Chinese voice: a Chinese line stays silent.",
                                               E.NEEDS["voice"]], setting="voice_zh")
            return Cell(D.GREEN, D.voice_label(v.voice.chinese),
                        [f"{name} speaks Chinese as {D.voice_label(v.voice.chinese)}.", E.NEEDS["voice"]],
                        setting="voice_zh")
        if key == "speed":
            why = (speed_why or {}).get(v.voice_key, "")
            speed = v.voice.speed
            word = E.speed_word(speed)
            words = "not set" if speed is None else word if word == f"{speed:g}" else f"{word} ({speed:g})"
            if why:
                return Cell(D.GREY, "fixed by this voice" if speed is None else words,
                            [f"{name}'s speaking speed: {words}.", why[0].upper() + why[1:] + "."], fixed=why)
            return Cell(D.GREY if speed is None else D.GREEN, words,
                        [f"{name}'s speaking speed: {words}.", E.NEEDS["voice"]], setting="speed")
        if not v.effect:
            return Cell()
        if not E.effect_applies(None, v.voice.english):
            return Cell(D.GREY, f"{v.effect} (does not apply)",
                        [f"{name}'s voice effect: {v.effect}. It works on Kokoro voices only, and "
                         f"{D.voice_label(v.voice.english)} is a Microsoft voice: it is spoken plain. The effect stays "
                         "stored and comes back with a Kokoro voice.", E.NEEDS["voice"]], setting="effect")
        return Cell(D.GREEN, str(v.effect), [f"{name}'s voice effect: {v.effect}. It works on Kokoro voices only.",
                                             E.NEEDS["voice"]], setting="effect")

    if key.startswith("vplace:"):
        return place_cell(name, key, v.voice_places, has_voice=bool(v.voice))

    if key == "names":
        if v.setup is not None and v.voice_key:
            return names_cell(name, v.call_names, v.wiring, v.voice_key)
        return Cell()

    if key.startswith("presence:"):
        place = key.split(":", 1)[1]
        p = next((x for x in v.presence if x.key == place), None)
        if p is None:
            return Cell(D.GREY, "unknown", fixed=FACT)
        label = PLACE_ROW["terminal"] if place == "terminal" else D.PLACE_NAME.get(place, place)
        detail = [f"{label}: {p.words or state_word(p)}: {p.evidence}."]
        if place in NOT_THE_VOICE_SWITCH:
            detail.insert(0, NOT_THE_VOICE_SWITCH[place].format(name=name))
        got = setup_piece(v, PRESENCE_PIECE.get(place, ""), missing_only=False)
        # the Telegram bot and the window are what the set-up check looks at itself (a token, a connected bot, an
        # open window: the log only says a reply happened); elsewhere it fills in only where the log knows nothing
        own = got is not None and (place == "tg_private" or (place == "terminal" and got.status != D.GREY))
        if got is not None and (own or p.state != D.ON):
            # the set-up check (acd_setup.py) says what the profile's own files show; the log's line stays below it,
            # and Enter still opens the same menu as before (the here / not here mark)
            first = detail[:1] if place in NOT_THE_VOICE_SWITCH else []
            detail = first + [piece_sentence(got)] + detail[len(first):]
            words, status = got.words, got.status
        elif p.words:                           # "no bot": an agent with no Telegram bot is never "on" there
            words, status = p.words, p.status
        elif p.state == D.ON:
            words = "in" + (", leads it" if v.room_lead else "") if place == "team_room" else "on"
            status = p.status
        elif p.state == D.OFF:
            words, status = ("out" if place == "team_room" else "off"), (D.RED if p.status == D.RED else D.GREY)
        else:
            words, status = SHORT_UNKNOWN.get(place, "unknown"), D.GREY
        if p.why_not and not p.can_switch:
            detail.append(p.why_not[0].upper() + p.why_not[1:] + ".")
        if p.can_switch:
            return Cell(status, words, detail + [E.NEEDS["team_room"]], setting="team_room")
        wire = wire_at(v.wiring, D.WIRE_OF.get(place, ""))
        if wire is not None and v.voice_key:
            return wired_cell(name, status, words, detail, wire)
        return Cell(status, words, detail, fixed=p.why_not or "there is no clean switch for this place")

    if key.startswith("talk:"):
        rule = key.split(":", 1)[1]
        r = next((x for x in v.talk_rules if x.key == rule), None)
        if r is None:
            return Cell(D.GREY, "unknown", ["The rules file could not be read."], fixed="the rules file could not be read")
        words = SHORT_ANSWER.get(r.answer, r.answer)
        no = r.token in ("no", "nobody") or r.answer.lower().startswith(("no", "nobody"))
        detail = [f"{r.label}: {r.answer}.", "Where this rule stands: " + r.standing + "."]
        if r.locked:
            detail.append(r.locked[0].upper() + r.locked[1:] + ".")
        return Cell(D.GREY if no else D.GREEN, words, detail + [E.NEEDS["rule"]], setting=key)

    return Cell()


WIRE_ALL = "*"                           # the call-names cell of Claude, Gemini and Codex: every place in one menu
MARK_ONLY = "a mark the desk shows: it switches nothing on or off"


def wire_at(wiring: tuple, place: str) -> Optional[D.Wire]:
    return next((w for w in wiring if w.place == place), None)


def phrase_words(w: D.Wire) -> str:
    """"hello Jarvis (stored)", "hello Jarvis (today's, none stored)", "none"."""
    if not w.phrase:
        return "none"
    return w.phrase + (" (stored)" if w.phrase_stored else " (today's, none stored)")


def wired_cell(name: str, status: Optional[str], words: str, detail: list, w: D.Wire) -> Cell:
    """A WHERE IT SHOWS UP cell that also carries the Voice Desk list's own mark for that place: here or not here,
    and the activation phrase. The fact read from the logs stays; the mark and the phrase are what Enter changes."""
    place = P.wire_place_name(w.place)
    if not w.here and not w.here_stored:        # nothing is wired there and the list holds no mark: the fact stands
        return Cell(status, words, detail, setting=f"wire:{w.place}")
    if not w.here:
        first = detail[:1] if detail and detail[0].startswith(NOT_SWITCH_HEAD) else []
        return Cell(D.RED if status == D.RED else D.GREY, "not here",
                    first + [f"{name} is marked not here at {place} in the Voice Desk list ({MARK_ONLY})."]
                    + detail[len(first):], setting=f"wire:{w.place}")
    more = [f"Activation phrase: {phrase_words(w)}."]
    if not w.wired and w.here_stored:
        more.append(f"Marked here, but nothing makes it speak there yet: {w.hint}.")
    return Cell(status, words, detail + more, setting=f"wire:{w.place}")


# a Hermes agent's terminal voice: set by the desk's own switch (terminal_voice.json), or nothing set (the default)
SET_BY = {"desk": "set by the desk", "default": "default"}
SET_BY_SHORT = {"desk": "by desk", "default": "default"}           # for a narrow column
SET_BY_SAID = {"desk": "set by the desk's terminal voice switch",
               "default": "the default, since the desk's terminal voice switch is not set"}
QUIET_WORDS = "Quiet hours:"
QUIET_NOTE = "stored and shown only: nothing keeps it quiet then yet; set by hand in the Voice Desk list"


def place_cell(name: str, key: str, places: tuple, has_voice: bool = True) -> Cell:
    """Spoken replies at one place: the setting, then what the logs say really happened."""
    place = key.split(":", 1)[1]
    p = next((x for x in places if x.key == place), None)
    if p is None:
        if not has_voice:
            return Cell(D.GREY, "no voice", [f"{name} has no voice, so nothing is spoken here."],
                        fixed=f"{name} has no voice in the Voice Desk list")
        return Cell()
    unknown = p.value.strip() in ("?", "—", "-", "")
    # the setting in a word; what the logs say really happened is in the strip. Where the desk cannot read the
    # setting itself, the first thing known about it stands in ("Voice-back"), never a bare "?".
    words = ((p.evidence or "").split(",")[0].strip() or "not known") if unknown else p.value
    short = ""
    said = "not known" if unknown else p.value
    if not unknown and p.set_by in SET_BY:      # Kylie 2026-11-18: "Always" read the same set or not set
        words, short = f"{p.value} ({SET_BY[p.set_by]})", f"{p.value} ({SET_BY_SHORT[p.set_by]})"
        said = f"{p.value}, {SET_BY_SAID[p.set_by]}"
    detail = [f"Spoken replies, {D.place_words(place)}: " + said
              + (f" ({p.evidence})" if p.evidence else "") + "."]
    if p.problem:
        detail.append(p.problem)
    if p.quiet:                                 # the old dashboard's quiet-hours line, per place
        detail.append(f"{QUIET_WORDS} {p.quiet} ({QUIET_NOTE}).")
        short = short or words                  # a narrow column keeps the setting; the strip has the hours
        words = f"{words}, quiet {p.quiet}"
    status = D.RED if p.problem else p.status
    if p.can_switch:
        return Cell(status, words, detail + [E.NEEDS["voice_place"]], setting=key, short=short)
    why = D.plain_why(p.why_not) if p.why_not else "there is no switch for this place"
    return Cell(status, words, detail + [why[0].upper() + why[1:] + "."], fixed=why, short=short)


def other_cell(row: Row, o: D.OtherAssistant) -> Cell:
    """Claude, Gemini and Codex: called by name through the Voice Desk. Voice and call names only; every other
    row is blank for them."""
    key = row.key
    lands = f" Where a change lands: {o.takes_effect}." if o.takes_effect else ""
    if key == "voice":
        if o.english and o.not_playable:
            return Cell(D.RED, f"{D.voice_label(o.english)}, not playable yet",
                        [f"{o.name}'s English voice is {D.voice_label(o.english)}, but it is not playable yet: "
                         f"{o.not_playable}. Until then its own spoken replies stay silent (never another voice)."
                         + lands, E.NEEDS["voice"]], setting="voice")
        return Cell(D.GREEN if o.english else D.GREY, D.voice_label(o.english) if o.english else "silent",
                    [f"{o.name} speaks English as {D.voice_label(o.english)}." + lands, E.NEEDS["voice"]],
                    setting="voice")
    if key == "voice_zh":
        return Cell(D.GREEN if o.chinese else D.GREY, D.voice_label(o.chinese) if o.chinese else "silent",
                    [f"{o.name} speaks Chinese as {D.voice_label(o.chinese)}." + lands, E.NEEDS["voice"]],
                    setting="voice_zh")
    if key == "languages":
        return languages_cell(o.name, o) if o.key else Cell()
    if key.startswith("vplace:"):
        return place_cell(o.name, key, o.voice_places)
    if key == "names":
        return names_cell(o.name, o.call_names, o.wiring, o.key)
    if key == "mount":
        return mount_cell(o)
    return Cell()


def mount_cell(o: D.OtherAssistant) -> Cell:
    """The one terminal session voice goes to: green its window is open, yellow mounted but its window is not
    open (voice then starts nothing else), grey nothing mounted (as before: the only open window, else a
    separate background session)."""
    m = o.mount
    if m is None:
        return Cell()
    if m.state == "open":
        w = m.window
        detail = [f"Voice {o.name} goes to the mounted session {m.code} ({M.where_words(w)})."]
        if m.bound:
            detail.append(m.why[:1].upper() + m.why[1:] + ".")
        return Cell(D.GREEN, f"{M.short(m.code)} open",
                    detail + ["Its answer is read aloud as the window shows it; the typed words start with [voice].",
                              "No other window and no background session is used."], setting="mount")
    if m.state == "closed":
        return Cell(D.YELLOW, f"{M.short(m.code)} not open",
                    [f"The mounted {o.name} session is not open: "
                     + (f"{m.error}, so the window of {m.code} cannot be found" if m.error
                        else f"{m.code} has no window in herdr") + "."]
                    + ([f"The {o.name} window with no session code is not used for it: {m.why}."] if m.why else [])
                    + [f"A voice turn to {o.name} says so and starts no other session.",
                       "Enter: mount an open session, or unmount."], setting="mount")
    n = sum(1 for s in m.sessions if s.code)
    blind = [s for s in m.sessions if not s.code]
    detail = [f"Nothing is mounted for {o.name}: voice uses its only open window when exactly one is open "
              f"({n} open now{', ' + m.error if m.error else ''}), otherwise a separate background session."]
    if blind:
        names = ", ".join(f"\"{s.label}\" ({s.pane})" if s.label else s.pane for s in blind)
        detail.append(f"herdr shows no session code for {names}, so voice cannot use "
                      + ("that window" if len(blind) == 1 else "those windows")
                      + (" until its session code is mounted (and only while it is the one "
                         f"{o.name} window open)" if len(m.sessions) == 1 else "")
                      + ("" if n == 1 else f": voice {o.name} goes to its separate background session") + ".")
    detail.append("Enter: mount one open session, so voice always goes to that one.")
    return Cell(D.GREY, "none mounted", detail, setting="mount")


ROOM_HEADING = "The Team Room (all agents)"      # the note after it is about the room, not the chosen agent


# ---- the hand-added Telegram group rows (acd_groups.py) -----------------------------------------------------------
GROUP_ROW = "tggroup:"
MODE_SPLIT = " · "                              # "member · Always": the light is the membership, the word after it the mode


def group_key(gid: str) -> str:
    return GROUP_ROW + gid


def group_label(g: D.GroupView) -> str:
    """The row's name. A dry run's would-be row starts with its mark (Kylie 2026-11-22: the row-name column is
    about 26 characters wide, and a mark at the END of the name was cut off, so it could not be seen); the group's
    name follows and is the part that gets cut, with an ellipsis (label_cell)."""
    if g.preview:
        return f"{PREVIEW}: {g.name}"
    return f"Telegram group: {g.name}" + (" (Team Room)" if g.team else "")


def label_cell(r: "Row", room: int) -> Text:
    """What the row-name column draws for one row, `room` screen cells wide. A dry run's would-be row keeps its mark
    whole and in yellow; only the group's name after it is cut (ending in an ellipsis). Measured in screen cells, not
    characters (Kylie 2026-11-22: a Chinese character takes two, and "家庭與朋友群組" was clipped with no ellipsis)."""
    if r.group is not None and r.group.preview:
        head = PREVIEW + ": "
        t = Text("  ")
        t.append(head, style=COLOUR[D.YELLOW])
        t.append(cut_cells(r.group.name, max(1, room - 2 - cell_len(head))))
        return t
    return Text("  " + r.label)


def strip_name(row: "Row") -> str:
    """The row's name as the strip under the table says it: a would-be row by its group's name, then its mark."""
    if row.group is not None and row.group.preview:
        return f"Telegram group \"{row.group.name}\" ({PREVIEW})"
    return row.label.strip()


# Kylie 2026-11-19: on a desk that is not armed, n and g wrote nothing and SHOWED nothing, so the colours of a new
# row or column could only be seen by writing real settings. A dry run now shows the would-be row or column on the
# table, marked so, and writes nothing; it stays until the desk is closed (or Enter on it takes it off the screen).
PREVIEW = "dry run, not saved"
PREVIEW_ROW = (f"{PREVIEW.capitalize()}: this row is only shown, so its lights can be seen; nothing was written, the "
               "desk's group list does not have it")
PREVIEW_COLUMN = (f"{PREVIEW.capitalize()}: this column shows what the new Voice Desk list entry would give it; "
                  "nothing was written, the list does not have the entry")
PREVIEW_LOCKED = ("Dry run, not saved: this is only a picture of what the change would give, so nothing can be "
                  "changed in it. Arm the desk and do it again to really save it.")
UNDO_DRY = "DRY RUN: nothing will change."               # u on a desk that is not armed says this before Y
# Kylie 2026-11-22: Builder's "no bot" was red in a new group row but grey in the old team-group row. One rule:
NO_BOT_RULE = ("\"No bot\" is red only where an agent with no Telegram bot of its own is marked in a group row (it "
               "cannot be there). In the old row \"Telegram team group\" it stays grey: there its Team Room lines "
               "reach the group through the lead's bot, so nothing is wrong. Marked not in a group, its cell is blank.")
NO_BOT_OUT = "no bot, marked not in this group"


def group_of(snap: Optional[D.Snapshot], gid: str) -> Optional[D.GroupView]:
    return next((g for g in (snap.groups if snap else ()) if g.id == gid), None)


def group_mode(g: D.GroupView, v: D.AgentView) -> tuple[str, str, bool, str]:
    """(the voice mode in a word, one sentence about it, can it be switched here, why not). The Team Room's group:
    the old single row's own switch (the Team Room's voice notes); any other group: the Hermes gateway's own
    per-chat mode of this agent's bot there."""
    if g.team:
        p = next((x for x in v.voice_places if x.key == "tg_group"), None)
        if p is None:
            return "", f"{v.name} has no voice in the Voice Desk list, so the group's voice notes do not apply.", \
                False, f"{v.name} has no voice in the Voice Desk list"
        why = "" if p.can_switch else (D.plain_why(p.why_not) if p.why_not else "there is no switch for it here")
        return p.value, (f"Voice in this group: {p.value} (the Team Room's voice notes, the same switch as the old row "
                         f"\"{VOICE_ROW['tg_group']}\"; {p.note})."), p.can_switch, why
    cell = g.modes.get(v.profile)
    if cell is None:
        return "", "Voice in this group: not known (the gateway's voice-mode file could not be read).", False, \
            "the gateway's voice-mode file could not be read"
    import gridstate as G
    off = TG.hands_off(v.profile)
    return G.LABEL.get(cell.value, cell.value), (f"Voice in this group: {G.LABEL.get(cell.value, cell.value)} "
                                                 f"({D.plain_why(cell.note)})."), not off, off


def group_hint(name: str, g: D.GroupView, chk: Any) -> str:
    if chk.state == TG.NOT_MEMBER:
        bot = f" @{chk.bot}" if chk.bot else ""
        return (f"What to do: in Telegram, add {name}'s bot{bot} (the bot of {name}'s Telegram private chat) to "
                f"\"{g.name}\"; only a person can add a bot. Then press c to check again.")
    if chk.state == TG.NO_TOKEN:
        return (f"What to do: {name} needs a Telegram bot of its own first (the row \"Telegram private chat\"), or "
                "Enter marks it not in this group.")
    return "Press c to check again."


def group_cell(g: D.GroupView, col: Any) -> Cell:
    """One agent in one hand-added Telegram group: green its bot is in the group and connected, red not a member or
    not confirmed (the reason and what to do), blank marked not in this group. The word after the dot is the voice
    mode there; the light is only about membership."""
    if not is_agent(col):                       # Claude, Gemini, Codex: no Telegram bot of their own
        return Cell()
    v, name = col, col.name
    setting = group_key(g.id)
    where = f"the Telegram group \"{g.name}\""
    if not g.marks.get(v.profile):
        chk = g.checks.get(v.profile)
        no_bot = ([f"No bot: {name} has no Telegram bot of its own, so it is marked not in {where}"]
                  if chk is not None and chk.state == TG.NO_TOKEN else [])
        return Cell(None, "", no_bot + ([PREVIEW_ROW] if g.preview else [])
                    + [f"{name} is marked not in {where}: a mark on the desk only (nothing in Telegram "
                       "changes)", "Enter marks it in this group; the desk then asks Telegram whether its "
                       "bot is there"], setting=setting)
    mode, mode_said, _can, _why = group_mode(g, v)
    chk = g.checks.get(v.profile)
    conn = g.connected.get(v.profile)
    detail: list = []
    if chk is None or chk.state == TG.NO_TELEGRAM:
        status, words = D.GREY, "not checked"
        detail.append(f"Not checked yet whether {name}'s bot is in {where}: c asks Telegram"
                      + (f" ({chk.why})" if chk is not None else ""))
    elif chk.state == TG.MEMBER and conn:
        status, words = D.GREEN, "member"
        detail.append(f"{chk.why} ({where}), and the Hermes gateway has {name}'s bot connected: it answers there")
    elif chk.state == TG.MEMBER:
        status, words = D.RED, "member, not connected" if conn is False else "member, not confirmed"
        detail.append(f"{chk.why} ({where}), but " + (
            f"the Hermes gateway has not connected {name}'s bot, so it does not answer there yet (the gateway picks "
            "up a bot when it starts)" if conn is False else
            "the gateway's status file could not be read, so it is not confirmed that it answers there"))
    else:
        status, words = D.RED, chk.words
        detail += [chk.why[:1].upper() + chk.why[1:], group_hint(name, g, chk)]
    if g.preview:
        # after the reason and what to do: the strip under the table drops its last facts first when it runs out of
        # its three lines, and the red "what to do" line must never be the one that goes (Kylie 2026-11-22)
        detail.append(PREVIEW_ROW)
    detail.append(mode_said)
    if chk is not None and chk.at and chk.state != TG.NO_TELEGRAM:
        detail.append(f"Asked Telegram {when(chk.at)}")
    detail.append("The light is only about the bot being in the group; the voice mode is separate")
    return Cell(status, words + (MODE_SPLIT + mode if mode else ""), detail, setting=setting, short=words)


def cell_of(row: Row, col: Any, speed_why: Optional[dict] = None, room_note: str = "",
            now: Optional[float] = None) -> Cell:
    if row.section:
        return Cell()
    if row.key.startswith(GROUP_ROW):
        return group_cell(row.group, col) if row.group is not None else Cell()
    if row.key == "mount" and is_agent(col):        # Hermes agents have their own windows; this row is the three's
        return Cell()
    cell = agent_cell(row, col, speed_why, now) if is_agent(col) else other_cell(row, col)
    if room_note and row.key == "presence:team_room" and not cell.blank:
        cell.detail.append(f"{ROOM_HEADING}: {room_note}")
    if getattr(col, "preview", False) and not cell.blank:
        cell.detail.insert(0, PREVIEW_COLUMN)
    return cell


def cell_at(key: str, col: Any, speed_why: Optional[dict] = None) -> Cell:
    """One cell by its row's key ("model", "rung:codex", "vplace:tg_dm" ...), for checks and tests."""
    return cell_of(Row(key, key), col, speed_why)


def column_story(snap: D.Snapshot, col: Any, speed_why: Optional[dict] = None) -> str:
    """Everything the table and its strip say about one column, as plain text: each row's cell, then the strip's
    whole story for it. (Checks and tests read this; the screen draws the same cells.)"""
    out = [col.name.upper()]
    for row in rows_of(snap):
        if row.section:
            out.append(row.label)
            continue
        cell = cell_of(row, col, speed_why, snap.room_note, snap.read_at)
        if cell.blank and not cell.setting:
            continue
        out.append(f"{row.label}: {cell_text(cell).plain}")
        out.append("    " + strip_text(row, col, cell, 10_000).plain)
    return "\n".join(out)


def cut_words(words: str, room: int) -> str:
    """Cut to `room` characters with an ellipsis, BETWEEN two words whenever there is a space to cut at: a cell
    never ends in half a word."""
    if len(words) <= room:
        return words
    keep = words[:max(1, room - 1)]
    if " " in keep and not words[len(keep):len(keep) + 1].isspace():
        keep = keep[:keep.rindex(" ")]
    return keep.rstrip(" ,;:(") + "…"


def cut_cells(words: str, room: int) -> str:
    """cut_words, measured in screen cells instead of characters: a Chinese character takes two cells, so a Chinese
    name is cut where the column really ends, still between two words when it has spaces, and ends in "…"."""
    if cell_len(words) <= room:
        return words
    keep, used = "", 0
    for ch in words:
        used += cell_len(ch)
        if used > room - 1:
            break
        keep += ch
    if not keep:
        return "…"
    if " " in keep and not words[len(keep):len(keep) + 1].isspace():
        keep = keep[:keep.rindex(" ")]
    return keep.rstrip(" ,;:(") + "…"


def cell_text(cell: Cell, width: int = 0, bright: bool = False) -> Text:
    """What the table draws: the light, then the words (cut with an ellipsis when the column is narrower)."""
    if cell.blank:
        return Text("")
    t = Text()
    t.append(MARK + " ", style=COLOUR.get(cell.status, DIM))
    words = (ANSWERED + " " if cell.marker else "") + cell.words
    if width and len(words) + 2 > width and cell.short:
        words = (ANSWERED + " " if cell.marker else "") + cell.short
    if width and len(words) + 2 > width:
        words = cut_words(words, width - 2)
    colour = COLOUR[D.RED] if cell.status == D.RED else DIM if cell.status == D.GREY and not bright else ""
    t.append(words, style=colour)
    return t


def _sentence(words: str) -> str:
    words = words.strip()
    return words if not words or words[-1] in ".!?:" else words + "."


STRIP_LINES = 3                          # the strip never runs past three lines: the most important facts first


def kept_fact(fact: str) -> bool:
    """A fact the strip's three-line cut never drops, and never cuts in half: the red "what to do" line, and a would-be
    row's dry-run sentence. Kylie 2026-11-22 (round 4): on a row with a long group name, or in a narrow window, the
    cut dropped "Dry run, not saved: this row is only shown ..." (and in a narrow window the "what to do" too). The
    other facts go first; when these alone still need more than three lines, the strip takes the lines they need."""
    return fact.startswith("What to do:") or fact == _sentence(PREVIEW_ROW)


def strip_text(row: Row, col: Any, cell: Cell, width: int = 120, armed: bool = False, nudge: bool = False) -> Text:
    """The strip under the table: the story of the chosen cell, most important first, each fact said ONCE, in at
    most three lines; then what Enter does there. nudge=True (Enter was pressed on a cell with no menu) lights
    that last sentence up; it is not said a second time."""
    t = Text()
    if row.section:
        t.append(row.label, style=f"bold {COLOUR[D.BLUE]}")
        return t
    if col is None:
        t.append(strip_name(row) + (": " if row.key.startswith(GROUP_ROW) else ", every agent: "),
                 style=f"bold {COLOUR[D.BLUE]}")
        if row.key.startswith(GROUP_ROW) and row.group is not None:
            g = row.group
            if g.preview:
                t.append(f"the would-be row of the Telegram group {g.id}. {PREVIEW_ROW}. Enter: check every marked "
                         "agent's bot again, or take this picture off the screen.")
                return t
            t.append(f"the hand-added Telegram group {g.id}" + (", the Team Room's own group" if g.team else "")
                     + ". Enter: check every agent's bot again, mark it as the Team Room's group, or take the row off "
                       "the desk (no bot leaves the group).")
            return t
        t.append("Enter opens the same choices and applies one of them to every agent it applies to, after one "
                 "confirmation that lists each agent's before and after.")
        return t
    head = f"{col.name}, {strip_name(row)}: "
    if cell.blank and not cell.setting:
        t.append(head, style=f"bold {COLOUR[D.BLUE]}")
        t.append("Nothing to change here: this row does not apply to " + col.name + "." if nudge else
                 "this row does not apply here.", style=COLOUR[D.YELLOW] if nudge else DIM)
        return t
    facts: list[str] = []
    for x in cell.detail:
        fact = _sentence(str(x)) if x else ""
        if fact and fact not in facts:
            facts.append(fact)
    tail = "Enter opens the choices." if cell.setting else \
        _sentence("Nothing to change here: " + cell.fixed) if cell.fixed else ""
    width = max(30, width)

    def wrapped(some: list[str]) -> list[str]:
        return textwrap.wrap(head + " ".join(some + ([tail] if tail else [])), width) or [head]

    lines = wrapped(facts)
    while len(lines) > STRIP_LINES:                         # the least important fact is the last one: it goes first
        drop = next((i for i in range(len(facts) - 1, 0, -1) if not kept_fact(facts[i])), None)
        if drop is None:
            break
        facts.pop(drop)
        lines = wrapped(facts)
    if len(lines) > STRIP_LINES and not any(kept_fact(f) for f in facts):
        lines = lines[:STRIP_LINES]                         # one fact alone is too long: it is cut between two words
        lines[-1] = cut_words(lines[-1] + " …", width)      # (a kept fact is never cut: the strip takes more lines)
    at = 0
    tail_from = len(head + " ".join(facts)) + (1 if facts else 0) if tail else None
    for i, ln in enumerate(lines):
        if i:
            t.append("\n")
        for j, ch in enumerate(ln):
            pos = at + j
            style = f"bold {COLOUR[D.BLUE]}" if pos < len(head) else \
                (COLOUR[D.YELLOW] if nudge and not cell.setting else DIM) if tail_from is not None and pos >= tail_from else ""
            t.append(ch, style=style)
        at += len(ln) + 1                                   # the space the wrap swallowed
    return t


def listener_item(view: "P.ListenerView") -> Text:
    """The voice line in a few words, for the status line: what the listener is doing and who is on the line."""
    colour = COLOUR[D.RED] if not view.running or view.state == "error" else \
        COLOUR[D.YELLOW] if view.state == "muted" else COLOUR[D.GREEN]
    t = Text()
    t.append("● ", style=colour)
    t.append("voice line: " + view.words + (f" ({view.on_line} on the line)" if view.on_line and view.running else ""),
             style=colour if not view.running else DIM)
    return t


def voice_watcher_words(label: str) -> str:
    """The Voice Desk's watcher (watcher.py: a check every 5 minutes that puts drifted voice switches, voices and
    Hermes fixes back) in words that say WHICH watcher and what its state means (Kylie 2026-11-25: a grey "Voice Desk
    watcher not running" said neither). Short enough for a 60-column desk."""
    low = label.lower()
    if low.startswith("watcher not running"):
        return "voice watcher not running: nothing repairs voice settings"
    if low.startswith("watcher paused"):
        return "voice watcher paused: nothing repairs voice settings"
    return "voice " + label.replace("(p on the desk resumes)", "").strip()


def systems_text(snap: Optional[D.Snapshot], width: int = 10_000, listener: Optional["P.ListenerView"] = None) -> Text:
    """One line: the voice line, the watcher's mode, then the Voice Desk's own health strip (voice engine,
    gateway, queue ...). A light that is failing is not repeated here: it is already a red line above."""
    if snap is None:
        return Text()
    items: list[Text] = []
    if listener is not None:
        items.append(listener_item(listener))
    if snap.watch_mode:
        t = Text()
        t.append("model watcher: ", style=DIM)          # the desk's own watcher (acd_watch.py): models and backups
        t.append(snap.watch_mode, style=COLOUR[D.YELLOW] if snap.watch_paused else DIM)
        items.append(t)
    if snap.fallback is not None:                       # what is marked out right now (modelcfg's marks file)
        items.append(marks_item(snap.fallback))
    vc = snap.voice_check
    if vc is not None and vc.ok:                        # a difference or a failed check is a line in the strip above
        t = Text()
        t.append("● ", style=COLOUR[D.GREEN])
        t.append(f"voice settings match agents.toml ({vc.checked} in {vc.files} files)", style=DIM)
        items.append(t)
    for ok, label, _detail in snap.lights:
        if ok is False:                                 # already a red line in the warning strip: said once
            continue
        if label.lower().startswith("watcher"):         # the Voice Desk's own watcher (voice switches), not the desk's
            label = voice_watcher_words(label)
        colour = DIM if ok is None else COLOUR[D.GREEN] if ok else COLOUR[D.RED]
        t = Text()
        t.append("● ", style=colour)
        t.append(label, style=colour if ok is False else DIM)
        items.append(t)
    return flow(items, width)


def flow(items: list[Text], width: int, gap: str = "   ") -> Text:
    """Items side by side, broken into lines BETWEEN items only: no item is ever split across two lines
    (unless one item alone is wider than the window)."""
    rows: list[Text] = []
    row = Text()
    for item in items:
        if row.plain and len(row.plain) + len(gap) + len(item.plain) > width:
            rows.append(row)
            row = Text()
        if row.plain:
            row.append(gap)
        row.append_text(item)
    if row.plain:
        rows.append(row)
    return join(rows)


# ---- the pop-ups -------------------------------------------------------------------------------------------
@dataclass
class Opt:
    token: str
    label: str
    now: bool = False               # today's choice
    disabled: bool = False
    note: str = ""
    goes_on: bool = False           # Enter goes straight on to a next step (a line to type); nothing is saved here


@dataclass
class Spec:
    """Everything one cell's menu needs: the choices, what each would change, and the jobs that change it."""
    title: str
    options: list[Opt] = field(default_factory=list)
    describe: Callable[[str], list[str]] = lambda token: []
    jobs: Callable[[str], list] = lambda token: []
    note: str = ""
    locked: str = ""                # why nothing can be chosen here
    needs: str = ""                 # what it takes for a change to be live everywhere
    testable: str = ""              # "en" / "zh": t makes the highlighted voice to a file and checks it
    agent: Any = None               # the Voice Desk agent behind a voice menu (for the test)

    @property
    def current(self) -> Optional[Opt]:
        return next((o for o in self.options if o.now), None)


_POPUP_CSS = """
{name} {{ align: center middle; background: #0d1117 60%; }}
#box {{ width: 104; max-width: 96%; height: auto; max-height: 92%; border: round #58a6ff; background: #161b22;
       padding: 1 2; }}
#box-title {{ text-style: bold; }}
#box-note {{ color: #8b949e; height: auto; }}
#box-list {{ height: auto; max-height: 22; background: #161b22; border: none; padding: 0; }}
#box-list > .option-list--option-disabled {{ color: #8b949e; }}
#box-status {{ height: auto; color: #d29922; }}
#box-confirm {{ height: auto; }}
#box-keys {{ color: #8b949e; height: auto; }}
"""
MENU_WIDTH = 64
END_WORDS = {1: "that is the last choice: nothing is below it", -1: "that is the first choice: nothing is above it"}


class EndsList(OptionList):
    """A list of choices whose arrow keys STOP at the first and the last choice (a plain list jumps round to the
    other end without a word). It says so through an Edge message."""

    class Edge(Message):
        def __init__(self, direction: int) -> None:
            super().__init__()
            self.direction = direction

    def step(self, direction: int) -> None:
        n = self.option_count
        at = self.highlighted if self.highlighted is not None else (-1 if direction > 0 else n)
        new = at + direction
        while 0 <= new < n and self.get_option_at_index(new).disabled:
            new += direction
        if 0 <= new < n:
            self.highlighted = new
        else:
            self.post_message(self.Edge(direction))

    def action_cursor_down(self) -> None:
        self.step(1)

    def action_cursor_up(self) -> None:
        self.step(-1)


class MenuBox(Vertical):
    """The floating menu's box. It says when its size changes, so the menu can place it again: a box that grew
    under its cell (the yes / no line came) is pulled back inside the screen instead of running off its bottom."""

    class Resized(Message):
        pass

    def on_resize(self, event: events.Resize) -> None:
        self.post_message(self.Resized())


class CellMenu(ModalScreen[Optional[str]]):
    """The floating menu under a cell: the choices for that one setting, today's marked "now". Enter on a choice
    shows one line that says exactly what will change and whether a restart is needed; Enter again saves, Esc
    goes back. Returns the chosen token, or None."""
    CSS = """
    CellMenu { align: left top; background: #0d1117 25%; }
    #menu { width: 64; max-width: 100%; height: auto; max-height: 100%; border: round #1f6feb; background: #1c2330;
            padding: 0 1; }
    #menu-title { text-style: bold; height: auto; }
    #menu-note { color: #8b949e; height: auto; }
    #menu-list { height: auto; max-height: 14; background: #1c2330; border: none; padding: 0; }
    #menu-list > .option-list--option-disabled { color: #8b949e; }
    #menu-list > .option-list--option-highlighted { background: #1f6feb; }
    #menu-status { height: auto; color: #d29922; }
    #menu-confirm-box { height: auto; max-height: 20; display: none; scrollbar-size-vertical: 1; }
    #menu-confirm { height: auto; }
    #menu-keys { color: #8b949e; height: auto; }
    """
    BINDINGS = [Binding("escape", "cancel", "cancel"), Binding("enter", "enter", "choose", show=False),
                Binding("t", "test", "test", show=False),
                Binding("down", "scroll_confirm(1)", show=False), Binding("up", "scroll_confirm(-1)", show=False)]

    def __init__(self, spec: Spec, anchor: Optional[tuple[int, int]] = None, dry: bool = True,
                 tester: Optional[Callable[[str, str], tuple[bool, str]]] = None) -> None:
        super().__init__()
        self.spec, self.anchor, self.dry, self.tester = spec, anchor, dry, tester
        self.confirming: Optional[str] = None           # the token waiting for its second Enter
        self.overflow = False                           # the yes / no answer is longer than the box: it scrolls

    def row_text(self, o: Opt) -> Text:
        t = Text()
        t.append("(o) " if o.now else "( ) ", style=COLOUR[D.GREEN] if o.now else DIM)
        t.append(o.label, style=DIM if o.disabled else "")
        if o.now:
            t.append("   now", style=COLOUR[D.BLUE])
        if o.note:
            t.append(f"   ({o.note})", style=DIM)
        return t

    def compose(self) -> ComposeResult:
        with MenuBox(id="menu"):
            yield Static(self.spec.title, id="menu-title")
            yield Static(self.spec.locked or self.spec.note, id="menu-note")
            yield EndsList(*([] if self.spec.locked else
                             [Option(self.row_text(o), disabled=o.disabled) for o in self.spec.options]),
                           id="menu-list")
            yield Static("", id="menu-status")
            with VerticalScroll(id="menu-confirm-box", can_focus=False):
                yield Static("", id="menu-confirm")
            yield Static("", id="menu-keys")

    def on_mount(self) -> None:
        lst = self.query_one("#menu-list", OptionList)
        note = self.query_one("#menu-note", Static)
        note.display = bool(self.spec.locked or self.spec.note)
        lst.display = not self.spec.locked
        if self.spec.locked:
            lst.disabled = True
            self.set_focus(None)
        else:
            lst.focus()
            opts = self.spec.options
            lst.highlighted = next((i for i, o in enumerate(opts) if o.now and not o.disabled),
                                   next((i for i, o in enumerate(opts) if not o.disabled), None))
        self.show_keys()
        self.call_after_refresh(self.place)

    def place(self) -> None:
        """Put the menu right under its cell; when it would run off the screen, pull it back in (or above the cell)."""
        try:
            box = self.query_one("#menu", Vertical)
        except Exception:                               # noqa: BLE001  the menu is closing
            return
        width, height = box.outer_size.width or MENU_WIDTH, box.outer_size.height or 8
        sw, sh = self.app.size.width, self.app.size.height
        if self.anchor is None:
            x, y = max(0, (sw - width) // 2), max(0, (sh - height) // 2)
        else:
            x, y = self.anchor
            x = max(0, min(x, sw - width))
            if y + height > sh:
                y = max(0, y - height - 1) if y - height - 1 >= 0 else max(0, sh - height)
        box.styles.offset = (x, y)

    def on_menu_box_resized(self, event: "MenuBox.Resized") -> None:
        """The box grew or shrank (the yes / no line came or went): place it again, inside the screen."""
        event.stop()
        self.place()

    def show_keys(self) -> None:
        if self.spec.locked:
            words = "Esc close"
        elif self.confirming is not None:
            words = "Enter = yes, do exactly that" + ("   up / down: read the rest" if self.overflow else "") + \
                "\nEsc back to choices; Esc again closes the menu"
        else:
            words = "up / down move   Enter choose   Esc cancel"
            if self.tester and self.spec.testable:
                words += "   t test this voice (made to a file, never played)"
        self.query_one("#menu-keys", Static).update(words)

    def highlighted(self) -> Optional[Opt]:
        i = self.query_one("#menu-list", OptionList).highlighted
        return self.spec.options[i] if i is not None and 0 <= i < len(self.spec.options) else None

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.action_enter()

    def on_ends_list_edge(self, event: EndsList.Edge) -> None:
        event.stop()
        self.query_one("#menu-status", Static).update(END_WORDS[event.direction] + ".")

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if self.confirming is None:
            self.query_one("#menu-status", Static).update("")

    def action_enter(self) -> None:
        if self.spec.locked:
            self.dismiss(None)
            return
        if self.confirming is not None:
            self.dismiss(self.confirming)
            return
        o = self.highlighted()
        if o is None or o.disabled:
            return
        if o.now:
            self.query_one("#menu-status", Static).update("That is what it is now, so there is nothing to change.")
            return
        if o.goes_on:
            self.dismiss(o.token)
            return
        lines = self.spec.describe(o.token)
        if not lines:
            self.query_one("#menu-status", Static).update("Nothing would change.")
            return
        self.confirming = o.token
        head = ("DRY RUN: the desk will show exactly what would change and write nothing."
                if self.dry else "This will be WRITTEN now (backup first, read back, u undoes it).")
        wrap = max(24, (self.query_one("#menu", Vertical).size.width or MENU_WIDTH) - 5)     # one for a scroll bar
        body = [Text(part, style=COLOUR[D.YELLOW] if self.dry else COLOUR[D.RED]) for part in textwrap.wrap(head, wrap)]
        for s in lines:
            parts = textwrap.wrap(s, wrap) or [""]
            body += [Text(("  " if i == 0 else "    ") + part) for i, part in enumerate(parts)]
        if self.spec.needs:
            body += [Text("  " + part, style=DIM) for part in textwrap.wrap(P.ahead(self.spec.needs), wrap)]
        self.query_one("#menu-status", Static).update("")
        self.query_one("#menu-confirm", Static).update(join(body))
        lst = self.query_one("#menu-list", OptionList)
        lst.disabled = True
        # the yes / no line must stay on the screen (Kylie 2026-11-18, a 30-row pane): while it asks, the choices
        # and the note step aside (the lines above say exactly what was chosen), and a long answer scrolls
        # inside the box instead of pushing the keys off the bottom edge
        lst.display = False
        self.query_one("#menu-note", Static).display = False
        self.query_one("#menu-status", Static).display = False
        box = self.query_one("#menu-confirm-box", VerticalScroll)
        title_lines = len(textwrap.wrap(self.spec.title, wrap)) or 1
        room = max(3, self.app.size.height - 2 - title_lines - 2)       # the border, the title, the two key lines
        box.styles.max_height = room
        box.display = True
        box.scroll_home(animate=False)
        self.overflow = len(body) > room
        self.set_focus(None)
        self.show_keys()
        self.call_after_refresh(self.place)

    def action_scroll_confirm(self, by: int) -> None:
        """Up / down while the yes / no line asks: read the rest of a long answer (the choices are put away)."""
        if self.confirming is None:
            return
        box = self.query_one("#menu-confirm-box", VerticalScroll)
        box.scroll_to(y=max(0, min(box.max_scroll_y, box.scroll_y + by)), animate=False, immediate=True)

    def action_cancel(self) -> None:
        if self.confirming is not None:
            self.confirming = None
            self.overflow = False
            self.query_one("#menu-confirm", Static).update("")
            self.query_one("#menu-confirm-box", VerticalScroll).display = False
            self.query_one("#menu-note", Static).display = bool(self.spec.locked or self.spec.note)
            self.query_one("#menu-status", Static).display = True
            lst = self.query_one("#menu-list", OptionList)
            lst.display = True
            lst.disabled = False
            lst.focus()
            self.show_keys()
            self.call_after_refresh(self.place)
        else:
            self.dismiss(None)

    def action_test(self) -> None:
        o = self.highlighted()
        if self.spec.locked or self.confirming is not None or not self.tester or o is None or not self.spec.testable:
            return
        if not o.token:
            self.query_one("#menu-status", Static).update("Silent has nothing to test.")
            return
        if o.goes_on:                                   # "other, type it..." / "other languages...": not a voice
            self.query_one("#menu-status", Static).update("That line opens a next step: there is no voice to test.")
            return
        self.query_one("#menu-status", Static).update(f"Making {o.label} to a file (nothing is played) ...")
        self.run_voice_test(self.spec.testable, o.token, o.label)

    @work(thread=True, exclusive=True, group="acd-voice-test")
    def run_voice_test(self, lang: str, voice: str, label: str) -> None:
        try:
            ok, detail = self.tester(lang, voice)
        except Exception as e:                           # noqa: BLE001
            ok, detail = False, f"{type(e).__name__}: {e}"
        words = f"{'Test passed' if ok else 'Test FAILED'} for {label}: {detail}"
        self.app.call_from_thread(self.query_one("#menu-status", Static).update, words)


class NoticePopup(ModalScreen[bool]):
    """A message, or a yes / no question. Y (or Enter on a plain message) answers yes; Esc closes."""
    CSS = _POPUP_CSS.format(name="NoticePopup") + "#box-body { height: auto; max-height: 30; }"
    BINDINGS = [Binding("escape", "no", "close"), Binding("y", "yes", "yes"), Binding("enter", "enter", "ok")]

    def __init__(self, title: str, body: Text, ask: str = "") -> None:
        super().__init__()
        self.title_words, self.body, self.ask = title, body, ask

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.title_words, id="box-title")
            with VerticalScroll(id="box-body"):
                yield Static(self.body, id="box-text")
            yield Static(f"Y = {self.ask}     Esc = no, close" if self.ask else "Enter or Esc closes", id="box-keys")

    def action_yes(self) -> None:
        if self.ask:
            self.dismiss(True)

    def action_enter(self) -> None:
        if not self.ask:
            self.dismiss(False)

    def action_no(self) -> None:
        self.dismiss(False)


RESULT_KEYS = "Esc closes     any other key closes this and goes on to the table (Enter opens the chosen cell)"


class ResultPopup(ModalScreen[Optional[tuple]]):
    """What a change did ("Saved", "Dry run", "Not changed"). It only tells, it asks nothing, so it never eats a key:
    Esc closes it, and any other key closes it AND goes on to the table, so one Enter opens the chosen cell's
    choices (Kylie 2026-11-18: after a Saved box her first Enter only closed the box). Returns (key, character) of
    that key, or None for Esc."""
    CSS = _POPUP_CSS.format(name="ResultPopup") + "#box-body { height: auto; max-height: 30; }"

    def __init__(self, title: str, body: Text) -> None:
        super().__init__()
        self.title_words, self.body = title, body

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.title_words, id="box-title")
            with VerticalScroll(id="box-body", can_focus=False):
                yield Static(self.body, id="box-text")
            yield Static(RESULT_KEYS, id="box-keys")

    def on_mount(self) -> None:
        self.set_focus(None)

    def on_key(self, event: events.Key) -> None:
        event.stop()
        event.prevent_default()
        if self.is_current:
            self.dismiss(None if event.key == "escape" else (event.key, event.character))


RUNG_CODE = {"ag_claude": "2a", "ag_gemini": "2b", "codex": "3", "nvidia": "4"}
LADDER_ORDER = "1 the main model   2a Antigravity: Claude   2b Antigravity: Gemini   3 ChatGPT   4 NVIDIA Nemotron"
EXTRAS_WORDS = {"keep": "keep extras after rung 4", "drop": "drop extras"}


def ladder_words(pairs: list) -> str:
    """A backups list on one line, each entry with its rung: "2a Opus 5.5 · 2b Gemini Flash · 4 Nemotron 3.5"."""
    out = []
    for service, model in pairs:
        rung = D.rung_of(service, model)
        out.append(f"{RUNG_CODE[rung]} {D.short_model(model)}" if rung in RUNG_CODE else
                   f"extra {D.short_model(model)} ({D.SERVICE_TINY.get(service, D.service_name(service, short=True))})")
    return " · ".join(out) if out else "no backups"


def ladder_body(plans: list, mode: str, left_out: list[str], dry: Text, width: int = 108) -> Text:
    """The standard-ladder box: the order, the keep / drop choice with today's pick marked, then every agent's
    before and after on one line each, and who is left out and why."""
    body = [Text("The standard ladder, the same order for every agent:", style="bold"), Text("  " + LADDER_ORDER)]
    pick = Text("  Backups that are not on the ladder:  ")
    for key, token in (("k", "keep"), ("x", "drop")):
        on = mode == token
        pick.append(f"[{key}] {EXTRAS_WORDS[token]}" + ("  (selected)" if on else ""),
                    style=f"bold {COLOUR[D.BLUE]}" if on else DIM)
        pick.append("     ")
    body += [pick, Text("")]
    for plan in plans:
        body.append(Text(plan.name, style="bold"))
        if plan.error:
            body.append(Text(f"  could not be read: {plan.error}", style=COLOUR[D.RED]))
            continue
        if not plan.changes:
            body.append(Text("  already on the standard ladder: nothing changes", style=DIM))
            continue
        body.append(Text("  - before: " + ladder_words(plan.before), style=COLOUR[D.RED]))
        body.append(Text("  + after:  " + ladder_words(plan.after), style=COLOUR[D.GREEN]))
        for part in textwrap.wrap("; ".join(plan.notes), max(40, width - 4)):
            body.append(Text("    " + part, style=DIM))
    body.append(Text(""))
    for name in left_out:
        body.append(Text(f"{name} is left out: no backups by design, and the desk does not change that.", style=DIM))
    body += [Text("u undoes the newest of these changes, one agent at a time.", style=DIM), dry]
    return join(body)


class LadderPopup(NoticePopup):
    """The standard ladder for every agent: each before and after, read-only, with one choice inside the box:
    k keeps the backups that are not on the ladder (after rung 4), x drops them. The before and after follow the
    choice. Y sets it (returns "keep" or "drop"); Esc closes (returns None). When the list is longer than the box
    a line says there is more below."""
    CSS = _POPUP_CSS.format(name="LadderPopup") + """
    #box { width: 116; }
    #box-body { height: auto; max-height: 100%; }
    #box-more { height: auto; color: #d29922; display: none; }
    """
    BINDINGS = [Binding("escape", "no", "close"), Binding("y", "yes", "yes"), Binding("enter", "enter", "ok"),
                Binding("k", "mode('keep')", "keep extras"), Binding("x", "mode('drop')", "drop extras"),
                Binding("down", "scroll(1)", "down", show=False), Binding("up", "scroll(-1)", "up", show=False)]

    def __init__(self, plans: dict, left_out: list[str], dry: Text, mode: str = "keep") -> None:
        super().__init__("Put every agent on the standard ladder?", Text(""), ask="yes")
        self.plans, self.left_out, self.dry, self.mode = plans, left_out, dry, mode

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.title_words, id="box-title")
            with VerticalScroll(id="box-body"):
                yield Static("", id="box-text")
            yield Static("", id="box-more")
            yield Static("", id="box-keys")

    def on_mount(self) -> None:
        self.show()
        body = self.query_one("#box-body", VerticalScroll)
        self.watch(body, "scroll_y", lambda *_: self.more_hint(), init=False)      # however it was scrolled

    def on_resize(self) -> None:
        self.call_after_refresh(self.more_hint)

    def todo(self) -> int:
        return sum(1 for p in self.plans[self.mode] if p.changes)

    def show(self) -> None:
        self.query_one("#box-text", Static).update(ladder_body(self.plans[self.mode], self.mode, self.left_out, self.dry))
        n = self.todo()
        yes = f"y = yes, set it for {n} agent{'s' if n != 1 else ''}" if n else "nothing to change with this choice"
        self.query_one("#box-keys", Static).update(
            f"{yes}     k keep extras   x drop extras     up / down scroll     Esc = no, close")
        self.call_after_refresh(self.more_hint)

    def more_hint(self) -> None:
        try:
            body, more = self.query_one("#box-body", VerticalScroll), self.query_one("#box-more", Static)
        except Exception:                               # noqa: BLE001  the box is closing
            return
        below = body.max_scroll_y - body.scroll_y
        more.display = below > 0
        if below > 0:
            more.update(f"more below: {int(below)} more line{'s' if below != 1 else ''} (the down arrow scrolls)")

    def action_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.show()

    def action_scroll(self, by: int) -> None:
        body = self.query_one("#box-body", VerticalScroll)
        body.scroll_to(y=max(0, min(body.max_scroll_y, body.scroll_y + by)), animate=False, immediate=True)
        self.more_hint()

    def action_yes(self) -> None:
        if self.todo():
            self.dismiss(self.mode)

    def action_enter(self) -> None:
        pass

    def action_no(self) -> None:
        self.dismiss(None)


class PickPopup(ModalScreen[Optional[str]]):
    """A short list to pick one line from. Enter picks, Esc closes. Returns the line's token, or None."""
    CSS = _POPUP_CSS.format(name="PickPopup")
    BINDINGS = [Binding("escape", "cancel", "close")]

    def __init__(self, title: str, rows: list[tuple[str, str]], note: str = "") -> None:
        super().__init__()
        self.title_words, self.rows, self.note = title, rows, note

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.title_words, id="box-title")
            yield Static(self.note, id="box-note")
            yield EndsList(*[Option(label, disabled=not token) for token, label in self.rows], id="box-list")
            yield Static("Up / Down move   Enter open   Esc close", id="box-keys")

    def on_mount(self) -> None:
        lst = self.query_one("#box-list", OptionList)
        lst.focus()
        lst.highlighted = next((i for i, (token, _) in enumerate(self.rows) if token), None)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        token = self.rows[event.option_index][0]
        if token:
            self.dismiss(token)

    def action_cancel(self) -> None:
        self.dismiss(None)


SILENT = "::silent"             # the pick-list's token for "no voice"


class AskPopup(ModalScreen[Optional[str]]):
    """One line to type (a name). Enter answers, Esc cancels. Returns the text, or None."""
    CSS = _POPUP_CSS.format(name="AskPopup") + "#box-input { margin: 1 0; }"
    BINDINGS = [Binding("escape", "cancel", "cancel")]

    def __init__(self, title: str, note: str, value: str = "") -> None:
        super().__init__()
        self.title_words, self.note, self.value = title, note, value

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.title_words, id="box-title")
            yield Static(self.note, id="box-note")
            yield Input(value=self.value, id="box-input")
            yield Static("Enter goes on     Esc cancels, nothing is changed", id="box-keys")

    def on_mount(self) -> None:
        self.query_one("#box-input", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss(event.value.strip())

    def action_cancel(self) -> None:
        self.dismiss(None)


LISTENER_KEYS = ("m mute / unmute   h hush   n new conversation   x hand the microphone back   "
                 "r restart   k stop   Esc close")


class ListenerPopup(ModalScreen[None]):
    """The voice line: what the listener is doing, and its controls (the old dashboard's second screen). It never
    opens the microphone. It reads the listener's own small status file every two seconds while it is open."""
    CSS = _POPUP_CSS.format(name="ListenerPopup") + "#box-body { height: auto; }"
    BINDINGS = [Binding("escape", "close", "close"), Binding("m", "order('mute')", "mute"),
                Binding("h", "order('hush')", "hush"), Binding("n", "order('new_thread')", "new"),
                Binding("x", "order('release')", "hand back"), Binding("r", "order('restart')", "restart"),
                Binding("k", "order('stop')", "stop")]

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static("The voice line (the listener)", id="box-title")
            yield Static("", id="box-note")
            yield Static("", id="box-body")
            yield Static(LISTENER_KEYS, id="box-keys")

    def on_mount(self) -> None:
        self.loaded: Optional[bool] = None
        self.show()
        self.timer = self.set_interval(2, self.show)
        self.ask_loaded()

    @work(thread=True, exclusive=True, group="acd-listener-job")
    def ask_loaded(self) -> None:
        svc = self.app.listener_svc
        try:
            got = svc.loaded() if svc is not None else None
        except Exception:                                # noqa: BLE001
            got = None
        self.app.call_from_thread(self.set_loaded, got)

    def set_loaded(self, got: Optional[bool]) -> None:
        self.loaded = got
        self.show()

    def view(self) -> Optional["P.ListenerView"]:
        svc = self.app.listener_svc
        if svc is None:
            return None
        return dataclasses.replace(P.listener_view(svc, ask_loaded=False), loaded=self.loaded)

    def show(self) -> None:
        v = self.view()
        try:
            note, body = self.query_one("#box-note", Static), self.query_one("#box-body", Static)
        except Exception:                                # noqa: BLE001  the pop-up is closing
            return
        if v is None:
            note.update("This desk was not given the listener, so there is nothing to show or control here.")
            return
        armed = self.app.is_armed
        note.update(Text(("ARMED: an order is really sent." if armed else
                          "Dry run: a key shows what would happen, nothing is sent.")
                         + " Stop and restart stop the voice line, so the desk asks twice, and refuses while "
                           "someone is speaking or an agent is mid-reply.",
                         style=COLOUR[D.RED] if armed else COLOUR[D.YELLOW]))
        out = []
        for label, words in P.listener_text_lines(v):
            t = Text()
            t.append(label.ljust(14), style=DIM)
            t.append(words, style=COLOUR[D.RED] if (label == "State" and not v.running)
                     or (label == "Safe to stop" and v.busy) else "")
            out.append(t)
        body.update(join(out))

    def action_order(self, action: str) -> None:
        v = self.view()
        if v is None:
            return
        if action == "mute" and v.muted:
            action = "unmute"
        self.app.listener_order(action)

    def action_close(self) -> None:
        self.dismiss(None)


WIRING_KEYS = ("v voice reaches (per agent: window only, or background when the window is closed)     "
               "i full session ids on / off     up / down scroll     Esc closes")
WIRING_STYLE = {"title": "bold", "head": "bold", "dim": DIM, "": ""}


def wiring_text(snap: Optional[D.Snapshot], full: bool = False) -> Text:
    """The session wiring view as one Text (acd_wiring.lines): read-only, nothing in it is a switch."""
    if snap is None:
        return Text("nothing read yet", style=DIM)
    import acd_wiring
    out = []
    for kind, words in acd_wiring.lines(snap, full):
        if kind in COLOUR:                       # a light: the square, then the words (red words stay red)
            body = words.lstrip()
            t = Text(words[:len(words) - len(body)])
            t.append(MARK + " ", style=COLOUR[kind])
            t.append(body, style=COLOUR[kind] if kind == D.RED else "")
            out.append(t)
        else:
            out.append(Text(words, style=WIRING_STYLE.get(kind, "")))
    return join(out)


class WiringPopup(ModalScreen[None]):
    """w: every Hermes agent's open sessions and what is wired to which (voice -> window pane -> session, Telegram),
    with the voice check's word on each window. A picture, with ONE switch: v sets where voice reaches an agent when
    its window is closed (acd_reach.py: armed only, confirm box, backup, read back, u undoes it; unarmed = dry run)."""
    CSS = _POPUP_CSS.format(name="WiringPopup") + "#box { width: 150; } #box-body { height: auto; max-height: 40; }"
    BINDINGS = [Binding("escape", "close", "close"), Binding("i", "ids", "full ids"),
                Binding("v", "reach", "voice reaches"),
                Binding("down", "scroll(1)", show=False), Binding("up", "scroll(-1)", show=False)]

    def __init__(self) -> None:
        super().__init__()
        self.full = False

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            with VerticalScroll(id="box-body"):
                yield Static(wiring_text(self.app.snapshot), id="box-text")
            yield Static(WIRING_KEYS, id="box-keys")

    def redraw(self) -> None:
        try:
            self.query_one("#box-text", Static).update(wiring_text(self.app.snapshot, self.full))
        except Exception:                                # noqa: BLE001  the box is closing
            pass

    def on_screen_resume(self) -> None:
        """Back from the v boxes: the picture is drawn again from the newest read."""
        self.redraw()

    def action_ids(self) -> None:
        self.full = not self.full
        self.redraw()

    def action_reach(self) -> None:
        self.app.ask_voice_reach()

    def action_scroll(self, by: int) -> None:
        self.query_one("#box-body", VerticalScroll).scroll_relative(y=by * 3, animate=False)

    def action_close(self) -> None:
        self.dismiss(None)


REPAIR_KEYS = "Esc closes this box (a restart that has begun goes on; every step is also written to micfix.log)"
JOIN_KEYS = "Esc closes this box (a join that has begun goes on; every step is also written to tgjoin.log)"


class RepairPopup(ModalScreen[None]):
    """m, after Y: the restart of one agent's window, step by step as it happens (or, on a desk that is not armed,
    the dry run: the steps and what the desk sees now; nothing is pressed). The work runs on the desk itself
    (Desk.run_mic_repair), so closing this box never stops a restart half way."""
    CSS = _POPUP_CSS.format(name="RepairPopup") + "#box { width: 120; } #box-body { height: auto; max-height: 32; }"
    BINDINGS = [Binding("escape", "close", "close")]

    def __init__(self, title: str, intro: Text, keys: str = REPAIR_KEYS) -> None:
        super().__init__()
        self.title_words, self.lines, self.keys_words = title, [intro], keys

    def compose(self) -> ComposeResult:
        with Vertical(id="box"):
            yield Static(self.title_words, id="box-title")
            with VerticalScroll(id="box-body"):
                yield Static(join(self.lines), id="box-text")
            yield Static(self.keys_words, id="box-keys")

    def add(self, words: str, status: Optional[str] = None) -> None:
        self.lines.append(line(status, words, tint=status is not None) if status else Text("  " + words))
        try:
            self.query_one("#box-text", Static).update(join(self.lines))
            self.query_one("#box-body", VerticalScroll).scroll_end(animate=False)
        except Exception:                                # noqa: BLE001  the box was closed: the work goes on
            pass

    def action_close(self) -> None:
        self.dismiss(None)


def results_text(results: list[E.Result]) -> tuple[str, Text]:
    """(title, body) for what a save did, or would do."""
    dry = any(r.dry for r in results)
    failed = [r for r in results if not r.ok]
    title = ("Not changed" if failed and len(failed) == len(results) else
             "Dry run: nothing was written" if dry else "Saved")
    out: list[Text] = []
    for r in results:
        out.append(line(D.RED if not r.ok else D.YELLOW if r.dry else D.GREEN, r.message))
        for ln in r.lines[:16]:
            out.append(Text("      " + ln, style=COLOUR[D.RED] if ln.lstrip().startswith("- ") else
                            COLOUR[D.GREEN] if ln.lstrip().startswith("+ ") else DIM))
        if len(r.lines) > 16:
            out.append(Text(f"      ... and {len(r.lines) - 16} more lines", style=DIM))
        if r.needs and r.ok:
            for part in textwrap.wrap(r.needs, 92):
                out.append(Text("    " + part, style=DIM))
        out.append(Text(""))
    return title, join(out[:-1] if out else out)


# ---- the screen --------------------------------------------------------------------------------------------
_TOP_CSS = """
#title { height: 1; background: #161b22; padding: 0 1; }
#warnings { height: auto; padding: 0 1; }
#legend { height: auto; padding: 0 1; background: #161b22; }
#systems { height: auto; padding: 0 1; }
#keys { height: auto; padding: 0 1; background: #161b22; color: #8b949e; dock: bottom; }
"""
_SHARED_KEYS = [Binding("t", "app.voice_test", "voice test", show=False),
                Binding("l", "app.listener", "listener", show=False),
                Binding("n", "app.add_agent", "add an agent", show=False),
                Binding("d", "app.remove_agent", "remove an agent", show=False),
                Binding("s", "app.standard_ladder", "the standard ladder", show=False),
                Binding("c", "app.check_again", "read again", show=False), Binding("q", "app.quit", "close", show=False),
                Binding("g", "app.add_group", "add a Telegram group row", show=False),
                Binding("u", "app.undo", "undo", show=False), Binding("r", "app.restart_review", "restart", show=False),
                Binding("p", "app.pause_watcher", "pause the watcher", show=False),
                Binding("w", "app.wiring", "session wiring", show=False),
                Binding("m", "app.mic_repair", "restart a window whose microphone is stuck", show=False),
                Binding("j", "app.tg_join", "the window joins the Telegram chat's session", show=False),
                Binding("o", "app.mark_service", "mark a service out or back", show=False)]

# The letters are shown the way they are typed: plain lower-case keys, no Shift. Shown item by item, so a narrow
# window breaks the line between two keys and never cuts one off.
TABLE_KEYS = ("arrows move cell to cell", "Enter open the choices (on a row's name: for every agent)",
              "s standard ladder", "t voice test", "l listener", "w session wiring", "n add", "d remove",
              "g add Telegram group", "u undo", "r restart review", "p pause watcher", "c read again", "q close")
MIC_KEY = "m restart a window whose microphone is stuck"     # shown only while the voice check offers it
JOIN_KEY = "j window joins the Telegram chat's session"       # shown only while a window and its Telegram are apart
EDGE_WORDS = {"down": "that is the last row: nothing is below it", "up": "that is the first row: nothing is above it",
              "left": "that is the first column: the row names", "right": "that is the last column"}
LABEL_WIDTH = 28
COL_MIN, COL_MAX = 18, 34


def label_width(seen: int, width: int, columns: int, base: int = LABEL_WIDTH) -> int:
    """How wide the pinned row-names column is. When not every column fits beside it, it takes up the few
    characters left over, so that what scrolls is a whole number of columns: at either end of the sideways scroll
    no half column sticks out from under the row names. `base` is LABEL_WIDTH, or more for a would-be row's name
    (names_base)."""
    room, each = seen - (base + 2), width + 2
    if room <= 0 or columns * each <= room:
        return base
    return base + room % each


def names_base(rows: list, seen: int) -> int:
    """How wide the row names need to be before the leftover above: LABEL_WIDTH, or wider when a dry run's would-be
    group row is on the table, so its mark AND its group's name show whole (Kylie 2026-11-22, round 4: right after
    the first would-be row the column was narrow and the name was cut to "Test…"). That part is never more than a
    third of the table, so the agents keep room (label_width may add the few characters a half column would leave
    over); a name too long for it is cut after the mark, with an ellipsis (label_cell). Measured in screen cells: a
    Chinese name takes two per character."""
    need = max((2 + cell_len(r.label) for r in rows if r.group is not None and r.group.preview), default=0)
    return max(LABEL_WIDTH, min(need, seen // 3))


def keys_text(width: int, note: str = "", mic: bool = False, mark: bool = False, join: bool = False) -> Text:
    items = [Text(k, style=DIM) for k in TABLE_KEYS]
    if mark:                                    # the desk reads models.toml: o marks a service out or back
        items.insert(1 + TABLE_KEYS.index("s standard ladder"), Text(MARK_KEY, style=DIM))
    if mic:                                     # a window's microphone is stuck: the key that repairs it, in red
        items.insert(len(items) - 2, Text(MIC_KEY, style=COLOUR[D.RED]))
    if join:                                    # a window and its Telegram private chat are on two sessions
        items.insert(len(items) - 2, Text(JOIN_KEY, style=DIM))
    if note:
        items.append(Text(note, style=COLOUR[D.YELLOW]))
    return flow(items, width, gap="   ")


def column_width(snap: Optional[D.Snapshot], window: int, speed_why: Optional[dict] = None) -> int:
    """One width for every agent column: as wide as the longest cell needs, but never wider than what lets all
    the agents fit beside the row names. Whatever does not fit (the three assistants, in a narrow window) scrolls
    sideways; a cell that is cut ends in an ellipsis and the strip has the whole story."""
    cols, rows = columns_of(snap), rows_of(snap)
    if not cols:
        return COL_MIN
    need = max((len(cell_text(cell_of(r, c, speed_why, now=snap.read_at)).plain) for r in rows for c in cols),
               default=COL_MIN)
    need = max(need, max(len(c.name) for c in cols), COL_MIN)
    room = max(40, window) - (LABEL_WIDTH + 2) - 2
    fit = room // len(cols) - 2                                 # every column pads one on each side
    if fit < COL_MIN + 4:                                       # not all nine: the agents fit, the assistants scroll
        fit = room // max(1, len(snap.agents) if snap else 1) - 2
    return max(COL_MIN, min(COL_MAX, need, fit))


class DeskTable(DataTable):
    """The desk's one table. Three differences from a plain table: no faint band follows the mouse pointer (with
    the chosen cell also highlighted it looked like a second choice); the arrow keys step over the section
    headings; and they STOP at the first and the last row and column, and say so."""

    class Edge(Message):
        def __init__(self, direction: str) -> None:
            super().__init__()
            self.direction = direction

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.headings: set[int] = set()

    def _set_hover_cursor(self, active: bool) -> None:
        super()._set_hover_cursor(False)

    def on_resize(self, event: events.Resize) -> None:
        """The strip under the table grew a line and the table got shorter (a 30-row pane): the chosen row is
        scrolled back into sight instead of being left just under the bottom edge. A shorter table can also get a
        scroll bar that takes two characters of its width: the screen then checks the row names' width again
        (snap_then_hint), so no agent column is cut and the "more columns" line names the right ones (round 4: a
        would-be row's strip can take more than three lines)."""
        if self.row_count:
            self.call_after_refresh(self.keep_cursor_in_sight)
            recheck = getattr(self.screen, "snap_then_hint", None)
            if recheck is not None:
                self.call_after_refresh(recheck)

    def keep_cursor_in_sight(self) -> None:
        if self.row_count:
            r, c = self.cursor_coordinate
            self.move_cursor(row=r, column=c, scroll=True)

    def step_rows(self, direction: int) -> None:
        row, col = self.cursor_coordinate
        new = row + direction
        while 0 <= new < self.row_count and new in self.headings:
            new += direction
        if not 0 <= new < self.row_count:
            self.post_message(self.Edge("down" if direction > 0 else "up"))
            return
        self.move_cursor(row=new, column=col)

    def action_cursor_down(self) -> None:
        self.step_rows(1)

    def action_cursor_up(self) -> None:
        self.step_rows(-1)

    def action_cursor_right(self) -> None:
        if self.cursor_coordinate.column >= len(self.columns) - 1:
            self.post_message(self.Edge("right"))
            return
        self.move_cursor(column=self.cursor_coordinate.column + 1, animate=False)

    def action_cursor_left(self) -> None:
        if self.cursor_coordinate.column <= 0:
            self.post_message(self.Edge("left"))
            return
        self.move_cursor(column=self.cursor_coordinate.column - 1, animate=False)

    def snap_target(self) -> Optional[int]:
        """Where the sideways scroll must stand so that the first agent column beside the pinned row names is a
        WHOLE column (half a column sticking out from under the names looked broken), and the chosen column is
        fully in view. None when nothing scrolls sideways."""
        try:
            widths = [col.get_render_width(self) for col in self.ordered_columns]
        except Exception:                               # noqa: BLE001
            return None
        fixed, rest = sum(widths[:self.fixed_columns]), widths[self.fixed_columns:]
        seen = (self.scrollable_content_region.width or self.size.width) - fixed
        if not rest or seen <= 0 or sum(rest) <= seen:
            return 0
        starts = [sum(rest[:i]) for i in range(len(rest))]
        j = max(0, self.cursor_coordinate.column - self.fixed_columns)        # the chosen column among the scrolling ones
        k = max((i for i, x in enumerate(starts) if x <= self.scroll_x), default=0)     # the column now at the left edge
        k = min(k, j)                                                          # the chosen one is never left of the edge
        while k < j and starts[j] + rest[j] - starts[k] > seen:                # ... nor cut off on the right
            k += 1
        return starts[k]

    def snap_columns(self) -> None:
        target = self.snap_target()
        if target is not None and target != self.scroll_x:
            self.scroll_to(x=target, animate=False, force=True, immediate=True)

    def _scroll_cursor_into_view(self, animate: bool = False) -> None:
        """Up and down the plain table's way; sideways by WHOLE columns (see snap_target)."""
        try:
            region = self._get_cell_region(self.cursor_coordinate)
            self.scroll_to_region(region, animate=False, spacing=self._get_fixed_offset(), force=True,
                                  x_axis=False, immediate=True)
        except Exception:                               # noqa: BLE001  an empty table has no cell to show
            return
        self.snap_columns()


CURSOR_BG = "#1f4b82"             # the chosen cell: a clear blue block, the same on a filled cell and a blank one
PAGE_BG = "#0d1117"


class TableScreen(Screen):
    """The whole desk: one table. Rows are settings, columns are agents; the strip under it tells the full story
    of the chosen cell."""
    CSS = _TOP_CSS + """
    #table { height: 1fr; }
    #table > .datatable--cursor { background: %s; text-style: bold; }
    #table > .datatable--header { background: #161b22; color: #e6edf3; text-style: bold; }
    #table > .datatable--fixed { background: #0d1117; color: #8b949e; }
    #table > .datatable--fixed-cursor { background: %s; color: #e6edf3; }
    #more { height: auto; padding: 0 1; color: #d29922; display: none; }
    #strip { height: auto; max-height: 9; padding: 0 1; background: #161b22; border-top: solid #30363d; }
    """ % (CURSOR_BG, CURSOR_BG)
    BINDINGS = [*_SHARED_KEYS]

    def compose(self) -> ComposeResult:
        yield Static("", id="title")
        yield Static("reading every agent's settings and log ...", id="warnings")
        yield Static(legend_text(), id="legend")
        yield Static("", id="systems")
        yield DeskTable(id="table", cursor_type="cell", zebra_stripes=False, fixed_columns=1, header_height=2,
                        cursor_foreground_priority="renderable")      # the chosen cell keeps its green and red
        yield Static("", id="more")
        yield Static("", id="strip")
        yield Static("", id="keys")

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[Row] = []
        self.cols: list = []
        self.cells: dict = {}
        self.shape: tuple = ()
        self.note = ""

    def on_mount(self) -> None:
        self.query_one("#table", DataTable).focus()
        self.show(self.app.snapshot)

    def on_resize(self) -> None:
        self.show(self.app.snapshot)

    # -- drawing
    def show(self, snap: Optional[D.Snapshot]) -> None:
        app = self.app
        self.query_one("#title", Static).update(app.title_text())
        self.query_one("#legend", Static).update(legend_text(app.text_width()))
        self.query_one("#keys", Static).update(keys_text(app.text_width(), self.note,
                                                         mic=snap is not None and any(getattr(v, "mic_repair", "")
                                                                                      for v in snap.agents),
                                                         mark=snap is not None and snap.fallback is not None,
                                                         join=snap is not None and any(joinable(v)
                                                                                       for v in snap.agents)))
        if snap is None:
            return
        self.query_one("#warnings", Static).update(warnings_text(snap))
        self.query_one("#systems", Static).update(systems_text(snap, app.text_width(), app.listener_now))
        table = self.query_one("#table", DeskTable)
        rows, cols = rows_of(snap), columns_of(snap)
        width = column_width(snap, self.size.width or app.size.width, app.speed_why)
        keep_row = self.rows[table.cursor_coordinate.row].key if self.rows and table.row_count else ""
        keep_col = table.cursor_coordinate.column if table.row_count else 1
        keep_scroll = (table.scroll_x, table.scroll_y)
        names = self.names_width(table, width, len(cols), rows)
        shape = (tuple(r.key for r in rows), tuple((col_id(c), getattr(c, "preview", False)) for c in cols), width,
                 names)
        self.rows, self.cols = rows, cols
        self.cells = {(r.key, col_id(c)): cell_of(r, c, app.speed_why, snap.room_note, snap.read_at)
                      for r in rows for c in cols}
        fresh = shape != self.shape
        if fresh:
            table.clear(columns=True)
            table.add_column(Text("\nSetting", style=DIM), key="setting", width=names)
            for c in cols:
                if getattr(c, "preview", False):        # its mark first, whole (Kylie 2026-11-22), then the name
                    head = Text(PREVIEW, style=COLOUR[D.YELLOW])
                    head.append("\n" + c.name, style="bold")
                else:
                    head = Text(c.name, style="bold")
                    head.append("\n" + (getattr(c, "role", "") or ("called by name" if not is_agent(c) else "")),
                                style=DIM)
                table.add_column(head, key=col_id(c), width=width)
            self.shape = shape
        else:
            table.clear()
        table.headings = {i for i, r in enumerate(rows) if r.section}
        for r in rows:
            if r.section:
                table.add_row(Text(r.label, style=f"bold {COLOUR[D.BLUE]}"), *[Text("") for _ in cols], key=r.key)
            else:
                table.add_row(label_cell(r, names), *[cell_text(self.cells[(r.key, col_id(c))], width) for c in cols],
                              key=r.key)
        if rows:
            at = next((i for i, r in enumerate(rows) if r.key == keep_row), None)
            if at is None or rows[at].section:
                at = next((i for i, r in enumerate(rows) if not r.section), 0)
            had = bool(keep_row)
            table.move_cursor(row=at, column=min(max(keep_col, 0), len(cols)) if had else 1, scroll=not had)
            if had:
                table.scroll_to(x=keep_scroll[0], y=keep_scroll[1], animate=False)
        self.show_strip()
        self.call_after_refresh(self.snap_then_hint)

    def names_width(self, table: DataTable, width: int, columns: int, rows: list) -> int:
        seen = table.scrollable_content_region.width or self.size.width or self.app.size.width
        return label_width(seen, width, columns, names_base(rows, seen))

    def go(self, row_key: str, column: Any = None) -> bool:
        """Put the cursor on a row (by its key) and a column: a number (0 = the row names), an agent's name, or
        None to stay in the same column. False when there is no such row or column."""
        table = self.query_one("#table", DeskTable)
        r = next((i for i, row in enumerate(self.rows) if row.key == row_key), None)
        if r is None:
            return False
        if column is None:
            c = table.cursor_coordinate.column
        elif isinstance(column, int):
            c = column
        else:
            c = next((i + 1 for i, col in enumerate(self.cols) if col.name == column or col_id(col) == column), -1)
        if not 0 <= c <= len(self.cols):
            return False
        table.move_cursor(row=r, column=c)
        return True

    def land(self, row_key: str) -> bool:
        """Put the cursor on a row's first red cell (else its first cell with a light), so the strip under the table
        tells that cell's story, its red "what to do" line included. False when the row is not on the table."""
        if not any(r.key == row_key for r in self.rows):
            return False
        cells = [(i, self.cells.get((row_key, col_id(c)))) for i, c in enumerate(self.cols)]
        lit = [(i, c) for i, c in cells if c is not None and not c.blank]
        pick = next((i for i, c in lit if c.status == D.RED), lit[0][0] if lit else 0)
        self.go(row_key, pick + 1)
        self.show_strip()
        return True

    def at(self) -> tuple[Optional[Row], Any, Optional[Cell]]:
        """(the row, the column's agent or None for the row names, the cell) under the cursor."""
        table = self.query_one("#table", DeskTable)
        if not self.rows or not table.row_count:
            return None, None, None
        r, c = table.cursor_coordinate
        if not 0 <= r < len(self.rows):
            return None, None, None
        row = self.rows[r]
        if c <= 0 or c > len(self.cols):
            return row, None, None
        col = self.cols[c - 1]
        return row, col, self.cells.get((row.key, col_id(col)))

    def show_strip(self, extra: str = "", nudge: bool = False) -> None:
        row, col, cell = self.at()
        strip = self.query_one("#strip", Static)
        if row is None:
            strip.update("")
            return
        t = strip_text(row, col, cell or Cell(), self.app.text_width(), self.app.is_armed, nudge=nudge)
        if extra:
            t.append("\n" + extra, style=COLOUR[D.YELLOW])
        strip.update(t)

    def on_data_table_cell_highlighted(self, event: DataTable.CellHighlighted) -> None:
        self.show_strip()
        self.call_after_refresh(self.snap_then_hint)

    def snap_then_hint(self) -> None:
        try:
            table = self.query_one("#table", DeskTable)
        except Exception:                               # noqa: BLE001  the screen is closing
            return
        if self.shape and self.names_width(table, self.shape[2], len(self.cols), self.rows) != self.shape[3]:
            self.show(self.app.snapshot)                 # the table's real width is known now (a scroll bar came or went)
            return
        table.snap_columns()
        self.call_after_refresh(self.more_hint)

    def on_desk_table_edge(self, event: DeskTable.Edge) -> None:
        self.show_strip(EDGE_WORDS[event.direction] + ".")

    def more_hint(self) -> None:
        """One line under the table that NAMES whatever is off screen: agent columns to the left or right, and
        sections below. Nothing is cut off in silence."""
        try:
            table, more = self.query_one("#table", DeskTable), self.query_one("#more", Static)
        except Exception:                               # noqa: BLE001  the screen is closing
            return
        parts = []
        left, right = hidden_columns(table, self.cols)
        if right:
            parts.append("more columns to the right (right arrow): " + ", ".join(right))
        if left:
            parts.append("more columns to the left (left arrow): " + ", ".join(left))
        below = hidden_sections(table, self.rows)
        if below:
            parts.append("more rows below (down arrow): " + ", ".join(below))
        more.display = bool(parts)
        if parts:
            more.update(flow([Text(p) for p in parts], self.app.text_width()))

    def cell_anchor(self) -> Optional[tuple[int, int]]:
        """Where on the screen the chosen cell's bottom-left corner is: the floating menu opens right there."""
        table = self.query_one("#table", DeskTable)
        try:
            r, c = table.cursor_coordinate
            widths = [col.get_render_width(table) for col in table.ordered_columns]
            x = sum(widths[:c]) - (0 if c == 0 else int(table.scroll_x))
            y = table.header_height + r - int(table.scroll_y)
            return table.region.x + max(0, x), table.region.y + y + 1
        except Exception:                               # noqa: BLE001  the menu then opens in the middle
            return None

    # -- Enter
    def on_data_table_cell_selected(self, event: DataTable.CellSelected) -> None:
        event.stop()
        row, col, cell = self.at()
        if row is None or row.section:
            return
        if col is None:
            self.app.open_row(row, self.cell_anchor())
        elif cell is None or not cell.setting:
            self.show_strip(nudge=True)                  # the strip's own last sentence lights up: said once
        else:
            self.app.open_cell(row, col, cell, self.cell_anchor())


def hidden_columns(table: DataTable, cols: list) -> tuple[list[str], list[str]]:
    """(names of the columns cut off on the left, on the right) in a window too narrow for all of them."""
    try:
        widths = [col.get_render_width(table) for col in table.ordered_columns]
    except Exception:                                   # noqa: BLE001
        return [], []
    seen = table.scrollable_content_region.width or table.size.width
    if len(widths) != len(cols) + 1 or not seen:
        return [], []
    first, edge = widths[0], seen
    left, right, x = [], [], first
    for c, w in zip(cols, widths[1:]):
        start, end = x - table.scroll_x, x + w - table.scroll_x
        if start < first:
            left.append(c.name)
        elif end > edge:
            right.append(c.name)
        x += w
    return left, right


def hidden_sections(table: DataTable, rows: list) -> list[str]:
    """The sections that start below the table's bottom edge."""
    seen = table.scrollable_content_region.height or table.size.height
    if not seen:
        return []
    bottom = table.scroll_y + seen - table.header_height
    return [r.label.split(" (")[0] for i, r in enumerate(rows) if r.section and i >= bottom]


class Desk(App):
    """The Agent Control Desk. `collector` returns a Snapshot; tests pass their own, plus their own EditPaths."""
    TITLE = "Agent Control Desk"
    CSS = "Screen { background: #0d1117; color: #e6edf3; }"
    BINDINGS = [Binding("q", "quit", "close"), Binding("c", "check_again", "read again")]

    def __init__(self, collector: Optional[Callable[[], D.Snapshot]] = None, autostart: bool = True,
                 edit: Optional[E.EditPaths] = None, loader: Optional[E.Loader] = None,
                 tester: Optional[Callable[[A.Agent, str, str], tuple[bool, str]]] = E.real_voice_test,
                 launcher_armed: bool = False, runner: Optional[Callable[[list], tuple]] = None,
                 usage: Optional[H.UsageReader] = None, watching: bool = True, listener: Any = None,
                 synth: Optional[Callable] = None, probe: Optional[Callable] = None,
                 telegram: Optional[Callable] = None, mic_hands: Any = None, join_hands: Any = None) -> None:
        super().__init__()
        # the voice line's own plumbing. A desk built with its own collector (a test, a picture) gets none unless
        # it is handed one, so it can never reach the real listener by accident.
        self.listener_svc = listener if listener is not None else (P.RealListener() if collector is None else None)
        # the hands that may restart a window whose microphone is stuck (acd_micfix.Hands): the same rule. A test desk
        # gets none unless it is handed fakes, so no test can ever type into a real window.
        self.mic_hands = mic_hands
        self.mic_real = mic_hands is None and collector is None
        self.mic_running = ""                                    # the profile whose window is being restarted now
        # the hands that may type /resume into a window so it joins its Telegram chat's session (acd_tgjoin.Hands):
        # the same rule, so a test desk never types into a real window
        self.join_hands = join_hands
        self.join_real = join_hands is None and collector is None
        self.join_running = ""                                   # the agent whose window is being moved now
        # the one door to Telegram (getChatMember only, for the group rows): the same rule, so a test desk never
        # reaches the real Telegram by accident
        self.telegram = telegram if telegram is not None else (TG.telegram_ask if collector is None else None)
        self.group_checks: dict = {}                             # (group ID, profile) -> acd_groups.Check, in memory
        self.groups_asked = False                                # the one look at the start has been made
        # a dry run's would-be rows and columns, shown on the table and never saved (Kylie 2026-11-19)
        self.preview_groups: dict = {}                           # group ID -> D.GroupView (preview=True)
        self.preview_agents: dict = {}                           # profile -> the AgentView fields its entry would give
        # after g: the next read puts the cursor on the new row's first red cell, so the strip under the table shows
        # its reason and what to do at once, with no cursor move (Kylie 2026-11-22)
        self.land_on = ""
        self.raw_snapshot: Optional[D.Snapshot] = None           # the newest read, before the overlays
        self.listener_now: Optional[P.ListenerView] = None
        self.synth, self.probe = synth, probe                    # tests pass a fake voice maker
        self.runner = runner                                     # tests pass a fake Team Room command
        self.usage = usage                                       # the ONE shared allowance reader (None = not asked)
        self.watching = watching                                 # False = the watcher never acts from this desk
        self.snapshot: Optional[D.Snapshot] = None
        self.autostart = autostart
        self.edit = edit or E.EditPaths.default(launcher_armed=launcher_armed)
        self.loader, self.tester = loader, tester
        self.last_results: list[E.Result] = []
        self.speed_why: dict = {}                                # Voice Desk key -> why its speed cannot be changed
        self.speed_stamp: Optional[int] = None
        self.desk_paths: Optional[D.Paths] = None                # what the real desk reads (None on a test desk)
        if collector is None:
            paths = D.Paths.default()
            if self.edit.models is not None:             # the Fallback type row reads the same files o writes
                paths = dataclasses.replace(paths, fallback=self.fallback_reader())
            self.desk_paths = paths
            reader = D.LogReader(paths.profiles)                 # ONE reader, kept for the life of the desk
            edit_paths = self.edit
            if self.usage is None and os.environ.get("ACD_USAGE", "on") != "off":
                self.usage = H.UsageReader(keep=self.edit.state / "allowance_last_known.json")
            usage_reader = self.usage

            def collector() -> D.Snapshot:
                got = usage_reader.cached() if usage_reader is not None else None
                return D.collect(paths, reader, desk=E.record(edit_paths), usage=got or None,
                                 watch=W.view(edit_paths))
        self.collector = collector

    def on_mount(self) -> None:
        self.push_screen(TableScreen())
        self.look_at_listener()
        if self.autostart:
            self.action_reread()
            self.set_interval(REFRESH_SEC, self.action_reread)
            if self.listener_svc is not None:
                self.set_interval(LISTENER_SEC, self.look_at_listener)

    def look_at_listener(self) -> None:
        """The voice line's state for the status line: ONE small file read, never the microphone, never a command."""
        if self.listener_svc is None:
            return
        try:
            now = P.listener_view(self.listener_svc, ask_loaded=False)
        except Exception:                                # noqa: BLE001  a failed look must never take the desk down
            return
        if now == self.listener_now:
            return
        self.listener_now = now
        if self.snapshot is None:
            return
        for screen in self.screen_stack:
            if isinstance(screen, TableScreen):
                try:
                    screen.query_one("#systems", Static).update(
                        systems_text(self.snapshot, self.text_width(), now))
                except Exception:                        # noqa: BLE001
                    pass

    @property
    def is_armed(self) -> bool:
        return E.armed(self.edit)

    def text_width(self) -> int:
        """How many characters fit on one line of the strips at the top (they pad one column on each side)."""
        return max(20, self.size.width - 2)

    def title_text(self) -> Text:
        t = Text("AGENT CONTROL DESK", style="bold")
        if self.is_armed:
            t.append("     " + ARMED_LABEL, style=COLOUR[D.RED])
        else:
            t.append("     " + DRY_LABEL, style=COLOUR[D.YELLOW])
        if self.snapshot:
            t.append("     read " + dt.datetime.fromtimestamp(self.snapshot.read_at).strftime("%a %-d %b %H:%M:%S"),
                     style=DIM)
        return t

    def action_reread(self) -> None:
        self.read_in_background()

    @work(thread=True, exclusive=True, group="acd-read")
    def read_in_background(self) -> None:
        self.watch_step()
        try:
            snap = self.collector()
        except Exception as e:                       # noqa: BLE001  a failed read must never take the desk down
            self.call_from_thread(self.read_failed, f"{type(e).__name__}: {e}")
            return
        try:
            self.learn_speeds(snap)
        except Exception:                            # noqa: BLE001
            pass
        self.call_from_thread(self.apply_snapshot, snap)

    def watch_step(self) -> None:
        """The watcher's own look, on the same slow timer as the read. It runs only on an ARMED desk (an unarmed
        desk writes nothing at all), and it changes a setting only when automatic put-back is switched on too."""
        if not self.watching or not self.is_armed:
            return
        snap = self.snapshot
        overrides = {v.profile: v.override.model for v in snap.agents if v.override} if snap else {}
        try:
            self.last_watch = W.run_once(self.edit, act=True, loader=self.loader or E.default_loader(),
                                         overrides=overrides)
        except Exception:                            # noqa: BLE001  the watcher must never take the desk down
            self.last_watch = None

    def usage_services(self) -> dict:
        """service -> one agent that uses it (whose sign-in the usage check is asked as)."""
        out: dict = {}
        for v in (self.snapshot.agents if self.snapshot else ()):
            for h in v.health:
                out.setdefault(h.service, v.profile)
        return out

    @work(thread=True, exclusive=True, group="acd-usage")
    def read_usage_in_background(self) -> None:
        """Hermes' own usage check, at most once per service every ten minutes, never on the screen's thread."""
        try:
            ran = self.usage.refresh(self.usage_services()) if self.usage is not None else 0
        except Exception:                            # noqa: BLE001
            ran = 0
        if ran:
            self.call_from_thread(self.action_reread)

    def read_failed(self, why: str) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, TableScreen):
                screen.query_one("#warnings", Static).update(line(D.RED, f"this read failed ({why[:160]}); "
                                                                         "showing the last good one"))

    def apply_snapshot(self, snap: D.Snapshot) -> None:
        self.raw_snapshot = snap                         # the files as read; the overlay below is laid on again
        real_groups = bool(snap.groups)
        snap = self.with_checks(snap)
        self.snapshot = snap
        for screen in self.screen_stack:
            if isinstance(screen, TableScreen):
                screen.show(snap)
                if self.land_on and screen.land(self.land_on):
                    self.land_on = ""
            elif isinstance(screen, WiringPopup):        # an open wiring view shows the fresh read too (after v)
                screen.redraw()
        if self.usage is not None and self.autostart and self.usage.due(self.usage_services()):
            self.read_usage_in_background()
        if self.autostart and not self.groups_asked and real_groups and self.telegram is not None:
            self.groups_asked = True                     # ONE look at the start; after that only c and Enter ask
            self.check_groups_in_background()

    # -- the Telegram group rows: Telegram's answers are kept in memory and laid on every fresh read -----------------
    def with_checks(self, snap: Optional[D.Snapshot]) -> Optional[D.Snapshot]:
        """Lay on every fresh read what the desk keeps in memory: Telegram's answers, and a dry run's would-be
        rows and columns (shown, never saved). A would-be thing the real files now have is dropped."""
        if snap is None:
            return snap
        real = {g.id for g in snap.groups}
        for gid in [gid for gid in self.preview_groups if gid in real]:
            self.preview_groups.pop(gid, None)
        agents = snap.agents
        if self.preview_agents:
            listed = {v.profile for v in agents if v.voice_key}
            for profile in [p for p in self.preview_agents if p in listed]:
                self.preview_agents.pop(profile, None)
            agents = tuple(dataclasses.replace(v, **self.preview_agents[v.profile], preview=True)
                           if v.profile in self.preview_agents else v for v in agents)
        groups = tuple(snap.groups) + tuple(self.preview_groups.values())
        if not groups and agents is snap.agents:
            return snap
        rows = tuple(dataclasses.replace(g, checks={p: c for (gid, p), c in self.group_checks.items() if gid == g.id})
                     for g in groups)
        return dataclasses.replace(snap, groups=rows, agents=agents)

    def check_groups(self, gids: Optional[list] = None, profiles: Optional[list] = None) -> list[str]:
        """Ask Telegram about each agent marked in each group (or only these agents), with each agent's own bot.
        The answers are kept in memory. Returns one line per answer ("+ member" / "- anything else")."""
        snap = self.snapshot
        names = {v.profile: v.name for v in (snap.agents if snap else ())}
        out: list[str] = []
        for g in (snap.groups if snap else ()):
            if gids is not None and g.id not in gids:
                continue
            who = [p for p in (profiles if profiles is not None else [p for p, on in g.marks.items() if on])
                   if p in names]
            got = TG.check_group(g.id, who, self.edit.profiles, self.telegram)
            for p, c in got.items():
                self.group_checks[(g.id, p)] = c
                out.append(("+ " if c.state == TG.MEMBER else "- ") + f"{g.name}: {names.get(p, p)}: {c.words}, "
                           + c.why)
        return out

    def check_job(self, gids: Optional[list] = None, profiles: Optional[list] = None) -> E.Result:
        """The check as a job for run_jobs: Telegram is asked, nothing is written."""
        lines = self.check_groups(gids, profiles)
        if self.telegram is None:
            return E.Result(False, "Not checked: this desk was not given a way to ask Telegram.", lines=lines)
        n = len(lines)
        return E.Result(True, f"Asked Telegram about {n} bot{'s' if n != 1 else ''} (getChatMember, with each agent's "
                              "own bot). Nothing was changed or written.", lines=lines)

    @work(thread=True, exclusive=True, group="acd-tg-check")
    def check_groups_in_background(self) -> None:
        try:
            self.check_groups()
        except Exception:                                # noqa: BLE001  a failed look must never take the desk down
            pass
        self.call_from_thread(self.redraw_checks)

    def redraw_checks(self) -> None:
        if self.raw_snapshot is not None:
            self.apply_snapshot(self.raw_snapshot)

    def action_check_again(self) -> None:
        """c: read every file again now, and ask Telegram again about the group rows."""
        self.action_reread()
        if self.telegram is not None and self.snapshot is not None and self.snapshot.groups:
            self.check_groups_in_background()

    # -- changing a setting ------------------------------------------------------------------------------------
    def voice_agent(self, v) -> tuple[Optional[A.Agent], dict]:
        try:
            cfg = A.load(self.edit.voice.toml)
        except (OSError, ValueError):
            return None, {}
        key = getattr(v, "voice_key", "") or getattr(v, "key", "")
        return next((a for a in A.agents(cfg) if a.key == key), None), cfg

    def learn_speeds(self, snap: Optional[D.Snapshot]) -> None:
        """Which agents' speaking speed cannot be changed (their voice has no speed setting). Asked once per
        version of the Voice Desk list, by running the real change on throw-away copies; never on the live files."""
        if snap is None:
            return
        try:
            stamp = os.stat(self.edit.voice.toml).st_mtime_ns
        except OSError:
            return
        if stamp == self.speed_stamp:
            return
        why: dict = {}
        for v in snap.agents:
            if v.voice and v.voice_key:
                try:
                    why[v.voice_key] = E.speed_fixed(v.voice_key, self.edit)
                except Exception:                        # noqa: BLE001  a failed look must never take the desk down
                    why[v.voice_key] = ""
        self.speed_why, self.speed_stamp = why, stamp

    def spec_for(self, col: Any, setting: str) -> Optional[Spec]:
        """The menu for one cell: its choices, what each would change, and the jobs that change it."""
        if setting.startswith("drift:"):
            return self.spec_drift(col, setting)
        if setting.startswith("vplace:"):
            return self.spec_place(col, setting)
        if setting.startswith("rung:"):
            return self.spec_rung(col, setting.split(":", 1)[1])
        if setting.startswith("talk:"):
            return self.spec_talk(col, setting.split(":", 1)[1])
        if setting.startswith("wire:"):
            return self.spec_wire(col, setting.split(":", 1)[1])
        if setting == "mount":
            return self.spec_mount(col)
        if setting.startswith(GROUP_ROW):
            return self.spec_group(col, setting[len(GROUP_ROW):])
        if setting == "languages":
            return self.spec_languages(col)
        build = {"model": self.spec_model, "effort": self.spec_effort, "extras": self.spec_extras,
                 "team_room": self.spec_team_room}.get(setting)
        if build:
            return build(col)
        if setting in ("voice", "voice_zh", "speed", "effect"):
            return self.spec_voice(col, setting)
        return None

    def open_cell(self, row: Row, col: Any, cell: Cell, anchor: Optional[tuple[int, int]] = None) -> None:
        if cell.setting == "fallback":                   # the Fallback type row: the same as o
            self.action_mark_service()
            return
        if getattr(col, "preview", False) or (row.group is not None and row.group.preview):
            spec = self.spec_preview(row, col)
            self.push_screen(CellMenu(spec, anchor, dry=not self.is_armed),
                             lambda token: self.run_jobs(spec.jobs(token)) if token is not None else None)
            return
        spec = self.spec_for(col, cell.setting)
        if spec is None:
            return
        tester = None
        if spec.testable and spec.agent is not None and self.tester:
            agent = spec.agent
            tester = lambda lang, voice: self.tester(agent, lang, voice)        # noqa: E731
        def chosen(token: Optional[str]) -> None:
            if token is None:
                return
            if cell.setting.startswith("wire:") and token.startswith("phrase|"):
                self.ask_phrase(col, token.split("|", 1)[1])
                return
            if cell.setting in ("voice", "voice_zh") and token == E.OTHER_VOICE:
                self.ask_voice_name(col, cell.setting)
                return
            if token == LANG_MENU:                      # the Chinese voice menu's last line: the other languages
                self.open_cell(row, col, Cell(setting="languages"), anchor)
                return
            if cell.setting == "languages" and token == "extra":
                self.ask_extra(col)
                return
            if cell.setting == "mount" and token == M.TYPE:
                self.ask_mount_code(col)
                return
            self.run_jobs(spec.jobs(token))

        self.push_screen(CellMenu(spec, anchor, dry=not self.is_armed, tester=tester), chosen)

    def spec_wire(self, col: Any, which: str) -> Spec:
        """Here or not here at a place, and the activation phrase there: the Voice Desk list's own marks (the old
        dashboard's X and P keys). which = one place, or WIRE_ALL for every place in one menu."""
        edit = self.edit
        key = getattr(col, "voice_key", "") or getattr(col, "key", "")
        wires = [w for w in getattr(col, "wiring", ()) if which in (WIRE_ALL, w.place)]
        one = which != WIRE_ALL
        title = (f"{col.name}: {P.wire_place_name(which)}, here or not here" if one
                 else f"{col.name}: where it is marked here, and its activation phrases")
        if not key or not wires:
            return Spec(title, locked=f"{col.name} is not in the Voice Desk list, so there is nothing to mark.")
        by = {w.place: w for w in wires}
        options: list[Opt] = []
        for w in wires:
            place = P.wire_place_name(w.place)
            if one:
                options += [Opt(f"here|{w.place}", "here", w.here), Opt(f"nothere|{w.place}", "not here", not w.here)]
            else:
                options.append(Opt(f"nothere|{w.place}", f"{place}: mark it not here") if w.here
                               else Opt(f"here|{w.place}", f"{place}: mark it here"))
            if w.here:
                options.append(Opt(f"phrase|{w.place}", ("" if one else f"{place}: ") + "change the phrase... (now: "
                                   + phrase_words(w) + ")", goes_on=True))

        def describe(tok: str) -> list[str]:
            did, place = tok.split("|", 1)
            w, name = by[place], P.wire_place_name(place)
            if did == "phrase":
                return ["Next you type the phrase. Nothing is saved until you say yes to it."]
            out = [f"{col.name} is marked {'here' if did == 'here' else 'not here'} at {name} in the Voice Desk list.",
                   "Spoken replies there keep their own switch"         # the needs line below says it is only a mark
                   + (f": the row \"{VOICE_ROW['terminal']}\"." if place == "terminal" else ".")]
            if did == "here" and not w.wired:
                out.append(f"Nothing makes it speak there yet: {w.hint}.")
            if did == "nothere" and w.phrase_stored:
                out.append("Its stored activation phrase there is kept.")
            return out

        def jobs(tok: str) -> list:
            did, place = tok.split("|", 1)
            return [] if did == "phrase" else [lambda: P.set_here(edit, key, place, did == "here")]

        note = ("These are marks kept in the Voice Desk list (agents.toml). A phrase is stored "
                "and shown only: it does not rename a Siri shortcut or change the wake words yet.")
        if one and which == "terminal":
            note = (f"Not the voice switch: whether {col.name} speaks in its terminal window is the row "
                    f"\"{VOICE_ROW['terminal']}\". " + note)
        return Spec(title, options, describe, jobs, note=note, needs=P.NEEDS_HERE)

    def ask_phrase(self, col: Any, place: str) -> None:
        """A line to type the activation phrase of one place, then one yes / no line with the old and the new."""
        edit = self.edit
        key = getattr(col, "voice_key", "") or getattr(col, "key", "")
        name = P.wire_place_name(place)
        title = f"{col.name} at {name}: activation phrase"
        try:
            have, stored, default = P.phrase_now(edit, key, place)
        except Exception as exc:                         # noqa: BLE001
            self.push_screen(NoticePopup(title, Text(f"The Voice Desk list could not be read ({type(exc).__name__}). "
                                                     "Nothing was changed.")))
            return
        was = (have + ("" if stored else " (today's, none stored)")) if have else "none"
        note = (P.PHRASE_HINT.get(place, "") + " "
                + (f"Leave it empty to go back to today's: {default}. " if default else "Leave it empty for none. ")
                + P.ahead(P.NEEDS_PHRASE))

        def answered(text: Optional[str]) -> None:
            if text is None:
                return
            text = " ".join(text.split())
            if len(text) > P.PHRASE_MAX:
                self.push_screen(NoticePopup(title, Text(f"That is {len(text)} characters; a phrase of at most "
                                                         f"{P.PHRASE_MAX}, please. Nothing was changed.")))
                return
            if (text and stored and text == have) or (not text and not stored):
                self.push_screen(NoticePopup(title, Text("That is what it is now, so there is nothing to change.")))
                return
            new = text or (f"today's ({default})" if default else "none")
            body = [Text(f"  now    {was}"), Text(f"  new    {new}"), Text(""),
                    Text(P.ahead(P.NEEDS_PHRASE), style=DIM), Text(""), self.dry_line()]
            self.push_screen(NoticePopup(f"Store this phrase for {col.name} at {name}?", join(body),
                                         ask="yes, store it"),
                             lambda yes: self.run_jobs([lambda: P.set_phrase(edit, key, place, text)]) if yes else None)

        self.push_screen(AskPopup(title, note, have if stored else ""), answered)

    def ask_voice_name(self, col: Any, setting: str) -> None:
        """"other, type it…": a line to type any voice name in the bank, the same check as every pick (the bank, and
        whether this agent's own script can play it), then one yes / no line with the old and the new."""
        edit = self.edit
        agent, _cfg = self.voice_agent(col)
        lang = "English" if setting == "voice" else "Chinese"
        title = f"{col.name}: {lang} voice, typed"
        if agent is None:
            self.push_screen(NoticePopup(title, Text(f"{col.name} has no voice in the Voice Desk list. Nothing was "
                                                     "changed.")))
            return
        before = agent.voice if setting == "voice" else agent.voice_zh
        note = ("A Kokoro name (af_heart, bm_george ...) or a Microsoft name (en-US-AvaNeural ...)." if setting == "voice"
                else "A Taiwan Mandarin Microsoft name (zh-TW-HsiaoYuNeural ...).")

        def answered(text: Optional[str]) -> None:
            if text is None:
                return
            text = text.strip()
            if not text:
                return
            name, why = E.check_typed_voice(agent, setting, text)
            if why:
                self.push_screen(NoticePopup(title, Text(f"{why} Nothing was changed.")))
                return
            if name == before:
                self.push_screen(NoticePopup(title, Text("That is what it is now, so there is nothing to change.")))
                return
            body = [Text(f"  now    {D.voice_label(before) if before else 'silent'}"),
                    Text(f"  new    {D.voice_label(name)}")]
            if setting == "voice" and agent.effect and not E.effect_applies(agent, name):
                body.append(Text(f"  Her sound effect ({agent.effect}) does not apply to this voice: it is spoken plain.",
                                 style=DIM))
            body += [Text(""), Text(E.NEEDS["voice"], style=DIM), Text(""), self.dry_line()]
            self.push_screen(NoticePopup(f"{col.name}: change the {lang} voice?", join(body), ask="yes, change it"),
                             lambda yes: self.run_jobs([lambda: E.change_voice(agent.key, setting, name, edit)])
                             if yes else None)

        self.push_screen(AskPopup(title, note, ""), answered)

    def spec_languages(self, col: Any) -> Spec:
        """Other languages (the old dashboard's L and O keys): which language it speaks in, and the extra language
        voices. Stored and shown only: nothing speaks them yet, and the menu says so."""
        edit = self.edit
        key = getattr(col, "voice_key", "") or getattr(col, "key", "")
        title = f"{col.name}: other languages"
        try:
            lang = P.languages_now(edit, key) if key else None
        except Exception:                               # noqa: BLE001
            lang = None
        if lang is None:
            return Spec(title, locked=f"{col.name} is not in the Voice Desk list, so there is nothing to change.")
        options = [Opt(f"override|{c}", P.choice_words(c) + (" (the default)" if c == P.AUTO else ""),
                       c == lang.override) for c in P.choice_codes(lang)]
        if not lang.english_only:
            options.append(Opt("extra", f"extra languages: change... (now: {P.extra_words(lang.extra)})",
                               goes_on=True))

        def describe(tok: str) -> list[str]:
            if tok == "extra":
                return ["Next you type the extra languages. Nothing is saved until you say yes to it."]
            code = tok.split("|", 1)[1]
            return [f"{col.name}'s language choice changes from {P.choice_words(lang.override)} to "
                    f"{P.choice_words(code)}.",
                    "Nothing speaks by this choice yet: it is kept in the Voice Desk list for when something does."]

        def jobs(tok: str) -> list:
            if not tok.startswith("override|"):
                return []
            code = tok.split("|", 1)[1]
            return [lambda: P.set_override(edit, key, code)]

        note = ("Which language it speaks in, and voices for languages beyond English and Chinese (the old "
                "dashboard's L and O keys). " + ("English only: it follows the reply or speaks English. "
                                                 if lang.english_only else "") + "Stored and shown only.")
        return Spec(title, options, describe, jobs, note=note, needs=P.NEEDS_LANG)

    def ask_extra(self, col: Any) -> None:
        """A line to type the extra languages (code=voice, ...), then one yes / no line with the old and the new."""
        edit = self.edit
        key = getattr(col, "voice_key", "") or getattr(col, "key", "")
        title = f"{col.name}: extra languages"
        try:
            lang = P.languages_now(edit, key)
        except Exception as exc:                         # noqa: BLE001
            self.push_screen(NoticePopup(title, Text(f"The Voice Desk list could not be read ({type(exc).__name__}). "
                                                     "Nothing was changed.")))
            return

        def answered(text: Optional[str]) -> None:
            if text is None:
                return
            clean, why = P.check_extra(edit, key, text)
            if why:
                self.push_screen(NoticePopup(title, Text(f"{why} Nothing was changed.")))
                return
            if clean == lang.extra:
                self.push_screen(NoticePopup(title, Text("That is what it is now, so there is nothing to change.")))
                return
            body = [Text(f"  now    {P.extra_words(lang.extra)}"), Text(f"  new    {P.extra_words(clean)}"),
                    Text(""), Text(P.NEEDS_LANG, style=DIM), Text(""), self.dry_line()]
            self.push_screen(NoticePopup(f"Change {col.name}'s extra languages?", join(body), ask="yes, change it"),
                             lambda yes: self.run_jobs([lambda: P.set_extra(edit, key, text)]) if yes else None)

        self.push_screen(AskPopup(title, P.EXTRA_HINT, ", ".join(f"{c}={v}" for c, v in lang.extra.items())),
                         answered)

    # -- the one terminal session voice goes to (Claude, Gemini, Codex) -------------------------------------------
    def mount_view(self, col: Any) -> Optional["M.MountView"]:
        """The column's mount, read fresh (one read-only herdr call) so a window opened a moment ago is listed; the
        table's last read when the desk was not told where the pins and herdr are."""
        m = getattr(col, "mount", None)
        if m is None:
            return None
        if self.edit.pins is None or not self.edit.herdr:
            return m
        try:
            return M.view(self.edit.pins, self.edit.herdr, m.target)
        except Exception:                                # noqa: BLE001  a failed look must never take the desk down
            return m

    def spec_mount(self, col: Any) -> Spec:
        """Mount ONE open terminal session of this service onto voice: pick one of the open windows herdr lists,
        or type / paste a code; or unmount. Only the voice line's pin changes (backup, read back, u undoes it)."""
        edit = self.edit
        name = col.name
        title = f"{name}: the one session voice goes to"
        m = self.mount_view(col)
        if m is None or edit.pins is None:
            return Spec(title, locked=f"The desk does not know where the voice line keeps {name}'s mounted session, "
                                      "so nothing can be mounted from here.")
        target = m.target
        options: list[Opt] = []
        by: dict = {}
        if m.code and m.window is None:
            options.append(Opt(f"mount|{m.code}", f"{M.short(m.code)}  mounted, its window is not open", now=True))
        for s in m.sessions:
            if not s.code:
                if m.bound and m.window is not None and m.window.pane == s.pane:   # the mounted session's window
                    options.append(Opt(f"mount|{m.code}", M.no_code_words(s, name, m), now=True))
                else:
                    options.append(Opt(f"nocode|{s.pane}", M.no_code_words(s, name, m), disabled=True))
                continue
            by[s.code] = s
            options.append(Opt(f"mount|{s.code}", M.session_label(s), now=s.code == m.code))
        if m.bound and m.window is not None:
            by[m.code] = m.window
        if not m.sessions:
            options.append(Opt("none", f"no {name} window is open in herdr"
                                       + (f" ({m.error})" if m.error else ""), disabled=True))
        options.append(Opt(M.TYPE, "type or paste a session code...", goes_on=True))
        options.append(Opt(M.UNMOUNT, "unmount: nothing mounted", now=not m.code))
        was = f"session {m.code}" if m.code else "nothing mounted"

        def describe(tok: str) -> list[str]:
            if tok == M.UNMOUNT:
                return [f"Nothing is mounted for {name} any more (now: {was}).",
                        f"Voice {name} then uses its only open window when exactly one is open, otherwise a "
                        "separate background session, as before mounting."]
            code = tok.split("|", 1)[1]
            s = by.get(code)
            return [f"Voice {name} is mounted on session {code}" + (f" ({M.where_words(s)})." if s else "."),
                    f"Only this session gets the words. If its window is closed, a voice turn says the mounted "
                    f"{name} session is not open and starts nothing else.",
                    f"Before: {was}. u puts it back exactly."]

        def jobs(tok: str) -> list:
            if tok == M.UNMOUNT:
                return [lambda: M.unmount(edit, target)]
            if tok.startswith("mount|"):
                code = tok.split("|", 1)[1]
                return [lambda: M.mount(edit, target, code)]
            return []

        note = (f"The {name} windows open in herdr, newest activity first: code, window, folder, last activity. "
                "One mounted session at a time: voice types only into it, and says so when it is not open. "
                + M.APP_NOTE)
        return Spec(title, options, describe, jobs, note=note, needs=M.NEEDS_MOUNT)

    def ask_mount_code(self, col: Any) -> None:
        """"type or paste a session code...": a line to type the code, then one yes / no line with the old and the
        new, and whether that session's window is open now."""
        edit = self.edit
        m = self.mount_view(col)
        if m is None or edit.pins is None:
            return
        name, target = col.name, m.target
        title = f"{name}: mount a session by its code"
        note = (f"The {name} session's code: the long id its conversation is saved under (the list before this one "
                "shows the codes of the open windows). A code whose window is not open is mounted all the same: the "
                f"light stays yellow and voice says the mounted {name} session is not open until its window opens. "
                + M.APP_NOTE)

        def answered(text: Optional[str]) -> None:
            if text is None:
                return
            code = text.strip()
            if not code:
                return
            if not M.CODE_OK.match(code):
                self.push_screen(NoticePopup(title, Text("That does not look like a session code (letters, digits, "
                                                         "dots and dashes, 4 to 128 of them). Nothing was changed.")))
                return
            if code == m.code:
                self.push_screen(NoticePopup(title, Text("That is what it is now, so there is nothing to change.")))
                return
            s = next((x for x in m.sessions if x.code == code), None)
            body = [Text(f"  now    {('session ' + m.code) if m.code else 'nothing mounted'}"),
                    Text(f"  new    session {code}"), Text("")]
            blind, why = M.would_bind(target, code, m.sessions)
            if s:
                body.append(Text(f"Its window is open: {M.where_words(s)}.", style=COLOUR[D.GREEN]))
            elif blind:
                body.append(Text(f"No window shows this code, but voice will use {M.where_words(blind)}: {why}.",
                                 style=COLOUR[D.GREEN]))
            else:
                body.append(Text(f"No open {name} window has this code right now. It is mounted anyway: the light "
                                 f"stays yellow and voice says the mounted {name} session is not open until its "
                                 "window opens.", style=COLOUR[D.YELLOW]))
                if why:
                    body.append(Text(f"The {name} window that shows no session code is not used for it: {why}.",
                                     style=COLOUR[D.YELLOW]))
                if not M.known(target, code):
                    body.append(Text(f"No {name} conversation with this code was found on this Mac either: check "
                                     "the code.", style=COLOUR[D.YELLOW]))
            body += [Text(""), Text(M.NEEDS_MOUNT, style=DIM), Text(""), self.dry_line()]
            self.push_screen(NoticePopup(f"Mount this {name} session?", join(body), ask="yes, mount it"),
                             lambda yes: self.run_jobs([lambda: M.mount(edit, target, code)]) if yes else None)

        self.push_screen(AskPopup(title, note, ""), answered)

    def open_row(self, row: Row, anchor: Optional[tuple[int, int]] = None) -> None:
        """Enter on a row's name: the same choices, applied to every agent the row can be changed for, after one
        confirmation that lists each agent's before and after."""
        screen = self.table_screen()
        if screen is None:
            return
        if row.key == "fallback":                        # the Fallback type row's name: the same as o
            self.action_mark_service()
            return
        if row.key.startswith(GROUP_ROW):                # a Telegram group row's name: the row's own menu
            spec = (self.spec_preview(row, None) if row.group is not None and row.group.preview
                    else self.spec_group_row(row.key[len(GROUP_ROW):]))
            self.push_screen(CellMenu(spec, anchor, dry=not self.is_armed),
                             lambda token: self.run_jobs(spec.jobs(token)) if token is not None else None)
            return
        specs: list[tuple[Any, Spec]] = []
        skipped: list[tuple[str, str]] = []
        for col in screen.cols:
            cell = screen.cells.get((row.key, col_id(col)))
            if cell is None or cell.blank:
                continue
            if getattr(col, "preview", False):            # a dry run's picture: never changed, row-wide or not
                skipped.append((col.name, PREVIEW))
                continue
            same = (cell.setting == row.key or (row.key == "rung:main" and cell.setting == "model")
                    or (row.key.startswith("presence:") and cell.setting == "team_room"))
            if not cell.setting or not same:
                skipped.append((col.name, cell.fixed or "changed behind the desk's back: answer that on its own cell"))
                continue
            spec = self.spec_for(col, cell.setting)
            if spec is None or spec.locked or not spec.options:
                skipped.append((col.name, (spec.locked if spec else "") or "nothing to choose here"))
                continue
            specs.append((col, spec))
        if not specs or row.key == "extras":
            self.push_screen(NoticePopup(row.label.strip() + ": every agent", Text(
                "This row cannot be changed for every agent at once: change it cell by cell."
                if row.key == "extras" else "No agent can be changed on this row from the desk.")))
            return
        tokens: list[str] = []
        labels: dict = {}
        for _col, spec in specs:
            for o in spec.options:
                if not o.disabled and not o.goes_on and o.token not in labels:
                    labels[o.token] = o.label
                    tokens.append(o.token)
        options = [Opt(tok, labels[tok], now=all(any(o.token == tok and o.now for o in spec.options)
                                                 for _c, spec in specs)) for tok in tokens]

        def plan(token: str) -> tuple[list[str], list]:
            lines, jobs = [], []
            for col, spec in specs:
                cur = spec.current
                was = cur.label if cur else "not set"
                pick = next((o for o in spec.options if o.token == token), None)
                if pick is None or pick.disabled:
                    lines.append(f"{col.name}: stays {was} ({'not a choice for this agent' if pick is None else pick.note or 'not a choice here'})")
                elif pick.now:
                    lines.append(f"{col.name}: stays {was} (already)")
                else:
                    lines.append(f"{col.name}: {was} -> {pick.label}")
                    jobs += spec.jobs(token)
            lines += [f"{name}: not changed ({why})" for name, why in skipped]
            return lines, jobs

        def describe(token: str) -> list[str]:
            lines, jobs = plan(token)
            return lines if jobs else []

        combined = Spec(f"{row.label.strip()}: every agent", options, describe, lambda token: plan(token)[1],
                        note="One choice for every agent this row can be changed for. The next step lists each "
                             "agent's before and after.", needs=specs[0][1].needs)
        self.push_screen(CellMenu(combined, anchor, dry=not self.is_armed),
                         lambda token: self.run_jobs(combined.jobs(token)) if token is not None else None)

    # -- the hand-added Telegram group rows (acd_groups.py) -------------------------------------------------------------
    def group_names(self) -> dict:
        return {v.profile: v.name for v in (self.snapshot.agents if self.snapshot else ())}

    def spec_group(self, v: Any, gid: str) -> Spec:
        """One agent in one Telegram group: its voice mode there, mark it in or not in the group (blank), or ask
        Telegram again about its bot."""
        edit, names = self.edit, self.group_names()
        g = group_of(self.snapshot, gid)
        title = f"{v.name}: Telegram group \"{g.name if g else gid}\""
        if g is None or not is_agent(v):
            return Spec(title, locked="This group row is not on the desk any more.")
        group, profile, inside = g.name, v.profile, bool(g.marks.get(v.profile))
        options: list[Opt] = []
        modes: dict = {}
        if inside:
            mode, _said, can, why = group_mode(g, v)
            if g.team:
                try:
                    _t, menu, why2 = E.voice_place_menu(v.voice_key, "tg_group", edit) if v.voice_key else ("", [], "")
                except Exception as e:                   # noqa: BLE001
                    menu, why2 = [], f"the switch could not be read ({type(e).__name__})"
                for tok, label, cur in menu:
                    modes[tok] = label
                    options.append(Opt(f"mode|{tok}", label, cur))
                why = why or why2
            elif can and edit.grid is not None:
                import gridstate as G
                for tok, label in ((G.OFF, "Off — text only in this group"),
                                   (G.VOICE_BACK, "Voice-back — a voice note only after a voice message from Peter"),
                                   (G.ALWAYS, "Always — a voice note after every reply")):
                    modes[tok] = label
                    options.append(Opt(f"mode|{tok}", label, G.LABEL[tok] == mode))
            if not modes:
                options.append(Opt("mode|", f"voice mode: {mode or 'not known'}", disabled=True,
                                   note=(why or "no switch here")[:60]))
            options.append(Opt("check", f"check {v.name}'s bot again now (asks Telegram; changes nothing)"))
            options.append(Opt("mark|out", "mark it not in this group (the cell goes blank)"))
        else:
            options.append(Opt("mark|in", "mark it in this group (then the desk asks Telegram about its bot)"))

        def describe(tok: str) -> list[str]:
            if tok == "check":
                return [f"The desk asks Telegram, with {v.name}'s own bot, whether it is in \"{group}\" "
                        "(getChatMember). Nothing is changed or written."]
            if tok == "mark|in":
                chk = g.checks.get(profile)
                no_bot = chk is not None and chk.state == TG.NO_TOKEN
                return [f"{v.name} will be marked in the group \"{group}\" on the desk.",
                        f"Then the desk asks Telegram whether {v.name}'s bot is there: green if it is, red with what "
                        "to do if it is not. Nothing in Telegram changes."] + (
                    [f"{v.name} has no Telegram bot of its own, so its cell will show \"no bot\" in red.", NO_BOT_RULE]
                    if no_bot else [])
            if tok == "mark|out":
                return [f"{v.name} is marked not in the group \"{group}\": its cell goes blank.",
                        "A mark on the desk only: its bot stays in the group if it is there."]
            label = modes.get(tok.split("|", 1)[1], "")
            if g.team:
                return [f"{v.name}: spoken replies in the Team Room's Telegram group: {label}.",
                        "The same switch as the old row: the Team Room's voice notes file, backed up, written and "
                        "read back."]
            return [f"{v.name}: spoken replies in the Telegram group \"{group}\": {label}.",
                    f"The Hermes gateway's own voice mode for {v.name}'s bot in this group (its voice-mode file, the "
                    "same one as the Telegram private chat's switch), backed up, written and read back."]

        def jobs(tok: str) -> list:
            if tok == "check":
                return [lambda: self.check_job([gid], [profile])]
            if tok.startswith("mark|"):
                on = tok == "mark|in"
                out = [lambda: TG.set_mark(edit, gid, profile, on, name=v.name, names=names)]
                if on and self.telegram is not None:
                    out.append(lambda: self.check_job([gid], [profile]))
                return out
            mode_tok = tok.split("|", 1)[1]
            if g.team:
                return [lambda: E.set_voice_place(v.voice_key, "tg_group", mode_tok, edit)]
            return [lambda: TG.set_mode(edit, gid, profile, mode_tok, name=v.name, group=group)]

        note = ("The light says whether its bot is in the group (Telegram is asked); the voice mode is separate. "
                "Marks are the desk's own; nothing here adds a bot to a group or takes one out.")
        return Spec(title, options, describe, jobs, note=note, needs=TG.NEEDS_MODE if inside else TG.NEEDS)

    def spec_preview(self, row: Row, col: Any) -> Spec:
        """Enter on a dry run's would-be row or column: nothing in it can be changed (it is only a picture). It can
        be asked about again (a group row: Telegram, read-only) or taken off the screen; neither writes anything."""
        g = row.group if row.group is not None and row.group.preview else None
        gid, gname = (g.id, g.name) if g is not None else ("", "")
        if g is not None:
            title, what = f"Telegram group \"{gname}\" ({PREVIEW})", f"the would-be row \"{gname}\""
        else:
            title, what = f"{col.name} ({PREVIEW})", f"{col.name}'s would-be column"
        options = []
        if g is not None and self.telegram is not None:
            options.append(Opt("check", "check every marked agent's bot again now (asks Telegram; changes nothing)"))
        options.append(Opt("forget", "take this picture off the screen (nothing was saved, so nothing changes)"))

        def describe(tok: str) -> list[str]:
            if tok == "check":
                return [f"The desk will ask Telegram about every agent marked in \"{gname}\", each with its own bot "
                        "(getChatMember). Nothing will be changed or written."]
            return [f"{what[0].upper() + what[1:]} will go from the screen. Nothing will be written: it was never "
                    "saved."]

        def jobs(tok: str) -> list:
            if tok == "check" and gid:
                return [lambda: self.check_job([gid])]
            if tok == "forget":
                key = ("group", gid) if gid else ("agent", col.profile)
                return [lambda: self.forget_preview(*key)]
            return []

        return Spec(title, options, describe, jobs, note=PREVIEW_LOCKED)

    def forget_preview(self, kind: str, key: str) -> E.Result:
        """Take a dry run's picture off the screen. In memory only: nothing is written."""
        def drop() -> None:
            (self.preview_groups if kind == "group" else self.preview_agents).pop(key, None)
        self.call_from_thread(drop)
        return E.Result(True, "The dry-run picture is off the screen. Nothing was written: it was never saved.",
                        dry=True)

    def keep_preview(self, kind: str, key: str, value: Any) -> None:
        """Keep a dry run's would-be row or column on the table (from a job's thread; in memory only)."""
        def put() -> None:
            (self.preview_groups if kind == "group" else self.preview_agents)[key] = value
        self.call_from_thread(put)

    def spec_group_row(self, gid: str) -> Spec:
        """Enter on a group row's name: ask Telegram again for everyone, mark it as the Team Room's group (or not), or
        take the row off the desk."""
        edit, names = self.edit, self.group_names()
        g = group_of(self.snapshot, gid)
        if g is None:
            return Spec(f"Telegram group {gid}", locked="This group row is not on the desk any more.")
        other = next((x for x in self.snapshot.groups if x.team and x.id != gid), None) if self.snapshot else None
        options = [Opt("check", "check every marked agent's bot again now (asks Telegram; changes nothing)")]
        if g.team:
            options.append(Opt("team|off", "not the Team Room's group any more (the old row comes back)"))
        else:
            options.append(Opt("team|on", "this is the Team Room's group: the row \"Speaks in Telegram group\" moves "
                                          "into it", disabled=other is not None,
                               note=f"\"{other.name}\" has that mark" if other is not None else ""))
        options.append(Opt("remove", "remove this row from the desk (no bot leaves the group in Telegram)"))

        def describe(tok: str) -> list[str]:
            if tok == "check":
                return [f"The desk asks Telegram about every agent marked in \"{g.name}\", each with its own bot "
                        "(getChatMember). Nothing is changed or written."]
            if tok == "team|on":
                return [f"\"{g.name}\" is marked as the Team Room's own group.",
                        f"The row \"{VOICE_ROW['tg_group']}\" moves into this row: each cell's voice mode is then the "
                        "Team Room's voice notes, with the same switch and every setting unchanged (only the mark "
                        "is written, in the desk's own file).", "u undoes it."]
            if tok == "team|off":
                return [f"\"{g.name}\" is no longer marked as the Team Room's group; the row "
                        f"\"{VOICE_ROW['tg_group']}\" comes back as it was.", "u undoes it."]
            return [f"The row \"{g.name}\" ({g.id}) is taken off the desk, with its marks.",
                    "Nothing in Telegram changes: no bot leaves the group. Each agent's voice mode in that group "
                    "stays as it is in the gateway's file.", "u puts the row back."]

        def jobs(tok: str) -> list:
            if tok == "check":
                return [lambda: self.check_job([gid])]
            if tok.startswith("team|"):
                return [lambda: TG.set_team(edit, gid, tok == "team|on", names=names)]
            if tok == "remove":
                return [lambda: TG.remove_group(edit, gid, names=names)]
            return []

        inside = [names.get(p, p) for p, on in g.marks.items() if on]
        note = (f"ID {g.id}. Marked in it: {', '.join(inside) if inside else 'nobody'}."
                + (" The Team Room's own group." if g.team else ""))
        return Spec(f"Telegram group \"{g.name}\"", options, describe, jobs, note=note, needs=TG.NEEDS)

    def action_add_group(self) -> None:
        """g: a new Telegram group row. Its name, then its ID (a group the logs have seen is offered first: a
        suggestion only). On Enter the desk asks Telegram, with each agent's own bot, who is in it; then it asks who
        goes in the row, and adds it through the safe path."""
        snap = self.snapshot
        names = self.group_names()
        profiles = list(names)
        known = {g.id for g in (snap.groups if snap else ())}
        try:
            seen = TG.seen_groups(self.edit.profiles, profiles, known)[:6]
        except Exception:                                # noqa: BLE001  a suggestion must never stop the key
            seen = []

        def ask_id(name: str, prefill: str) -> None:
            def got(text: Optional[str]) -> None:
                if text is None:
                    return
                gid, why = TG.check_id(text)
                if not why and gid in known:
                    why = f"The group {gid} already has a row on the desk."
                if why:
                    self.push_screen(NoticePopup("Add a Telegram group row", Text(f"{why} Nothing was added.")))
                    return
                self.push_screen(NoticePopup("Add a Telegram group row", Text(
                    f"Asking Telegram, with each agent's own bot, who is in {gid} ...")))
                self.scan_new_group(gid, name, profiles, names)

            self.push_screen(AskPopup(f"\"{name}\": its Telegram ID", TG.ID_HINT + " Enter asks Telegram, with each "
                                      "agent's own bot, whether that bot is in the group.", prefill), got)

        def ask_name(prefill_id: str) -> None:
            def got(text: Optional[str]) -> None:
                if text is None:
                    return
                name, why = TG.check_name(text)
                if why:
                    self.push_screen(NoticePopup("Add a Telegram group row", Text(f"{why} Nothing was added.")))
                    return
                ask_id(name, prefill_id)

            self.push_screen(AskPopup("New Telegram group row: its name", "The name shown on the desk (the group's name "
                                      "in Telegram, or any name you like). Kept only in the desk's own settings "
                                      "file on this Mac.", ""), got)

        if not seen:
            ask_name("")
            return
        rows = [(gid, f"new group seen, add it? {gid} (in {names.get(p, p)}'s log, last {when(ts)})")
                for gid, p, ts in seen]
        rows.append(("::type", "type a group's ID by hand"))
        self.push_screen(PickPopup("Add a Telegram group row", rows,
                                   note="Groups the agents' logs have seen that have no row yet: suggestions only, "
                                        "nothing is added by itself."),
                         lambda tok: ask_name("" if tok == "::type" else tok) if tok else None)

    @work(thread=True, exclusive=True, group="acd-tg-check")
    def scan_new_group(self, gid: str, name: str, profiles: list, names: dict) -> None:
        try:
            got = TG.check_group(gid, profiles, self.edit.profiles, self.telegram)
        except Exception as e:                           # noqa: BLE001
            got = {p: TG.Check(TG.ERROR, "not confirmed", f"the check failed ({type(e).__name__})") for p in profiles}
        for p, c in got.items():
            self.group_checks[(gid, p)] = c
        self.call_from_thread(self.ask_who, gid, name, names, got)

    def land_on_group(self, gid: str) -> None:
        self.land_on = group_key(gid)

    def ask_who(self, gid: str, name: str, names: dict, got: dict) -> None:
        """After Telegram's answers: who goes in the new row (the agents found in it, or every agent)."""
        if isinstance(self.screen, NoticePopup) and self.screen.title_words == "Add a Telegram group row":
            self.screen.dismiss(False)                   # the "asking Telegram ..." box
        edit = self.edit
        found = [p for p, c in got.items() if c.state == TG.MEMBER]
        # an agent with no Telegram bot of its own can never be in a group: "every agent" means every agent that
        # can be in it, and the others are said by name (Kylie 2026-11-22: the box listed Builder and Gamer as "in
        # it" although the grid showed them "no bot")
        no_bot = [p for p, c in got.items() if c.state == TG.NO_TOKEN]
        can = [p for p in got if p not in no_bot]
        lines = [f"{names.get(p, p)}: {c.words} ({c.why})" for p, c in got.items()]
        n = len(found)
        out_words = (f" {', '.join(names.get(p, p) for p in no_bot)}." if no_bot else "")
        note = ("What Telegram said, bot by bot:\n" + "\n".join("  " + ln for ln in lines) + "\n\n"
                + (f"No bot of its own, so marked not in this group whichever you pick:{out_words}\n" if no_bot else "")
                + NO_BOT_RULE + "\n\n"
                + ("ARMED: the row will be written (backup, read back, u undoes it)." if self.is_armed else
                   f"DRY RUN ({E.why_not_armed(edit)}): nothing will be written. The row will be shown on the table, "
                   f"marked \"{PREVIEW}\", so its lights can be seen."))
        every = (f"add it with every agent that has a bot marked in ({len(can)}): anyone not in it shows red with "
                 "what to do" + (f"; {', '.join(names.get(p, p) for p in no_bot)}: {NO_BOT_OUT}" if no_bot else ""))
        rows = [("found", f"add it: the {n} agent{'s' if n != 1 else ''} found in it marked in, the others blank"),
                ("all", every)]
        profiles = list(got)

        def picked(tok: Optional[str]) -> None:
            if not tok:
                return
            marks = {p: ((tok == "all" and p in can) or p in found) for p in got}

            def add() -> E.Result:
                res = TG.add_group(edit, gid, name, marks, names=names)
                if res.ok and no_bot:                    # the box says what the grid shows for them
                    said = res.message.rstrip()
                    res = dataclasses.replace(res, message=said + ("" if said.endswith(".") else ".") + " Not in it: "
                                              + ", ".join(names.get(p, p) for p in no_bot) + f" ({NO_BOT_OUT}).")
                if res.ok and res.dry:                   # a dry run SHOWS the would-be row; it writes nothing
                    self.keep_preview("group", gid, D.preview_group(gid, name, marks, profiles, edit.grid,
                                                                    edit.gateway_state))
                    res = dataclasses.replace(res, message=res.message + f" The row is on the table, marked "
                                              f"\"{PREVIEW}\", until the desk closes.")
                if res.ok:
                    self.call_from_thread(self.land_on_group, gid)
                    res = dataclasses.replace(res, message=res.message + " The cursor is on the new row, on its "
                                              "first red cell if it has one: the line under the table says that "
                                              "cell's reason and what to do.")
                return res
            self.run_jobs([add])

        self.push_screen(PickPopup(f"Add the group row \"{name}\" ({gid})?", rows, note=note), picked)

    def spec_model(self, v: D.AgentView) -> Spec:
        edit, loader = self.edit, self.loader
        title = f"{v.name}: language model"
        if v.model_locked or not v.model:
            return Spec(title, locked=(f"{v.name}'s model is locked: it is shown here, never changed from the desk."
                                       if v.model else "The model could not be read, so it cannot be changed from here."))
        ms = v.model
        note = f"On {D.service_name(ms.service)}." + (f" Note for {v.name}: {v.model_note}." if v.model_note else "")
        return Spec(title, [Opt(m, D.model_name(m), m == ms.model) for m in E.model_choices(ms.service, ms.model)],
                    lambda m: [f"{v.name}'s model changes from {D.model_name(ms.model)} to {D.model_name(m)}."],
                    lambda m: [lambda: E.change_model(v.profile, m, edit, loader=loader)],
                    note=note, needs=E.NEEDS["model"])

    def spec_effort(self, v: D.AgentView) -> Spec:
        edit, loader = self.edit, self.loader
        title = f"{v.name}: thinking effort"
        if v.model_locked or not v.model:
            return Spec(title, locked=f"{v.name}'s thinking effort is locked with its model.")
        now = v.model.effort
        efforts = list(E.EFFORTS) if now in dict(E.EFFORTS) else [(now, effort_words(now))] + list(E.EFFORTS)
        return Spec(title, [Opt(e, words, e == now) for e, words in efforts],
                    lambda e: [f"{v.name}'s thinking effort changes from {now} to {e}."],
                    lambda e: [lambda: E.change_effort(v.profile, e, edit, loader=loader)],
                    note="How hard it thinks before it answers.", needs=E.NEEDS["effort"])

    def spec_rung(self, v: D.AgentView, rung: str) -> Spec:
        """One rung of the fallback ladder: the model this agent uses there, or off. The order is never a choice."""
        edit, loader = self.edit, self.loader
        if rung == D.MAIN_RUNG:
            return self.spec_model(v)
        title = f"{v.name}: {E.RUNG_NAME[rung]}"
        if v.backups_locked:
            return Spec(title, locked=f"{v.name} has no backups by design, and the desk does not change that.")
        lad = D.ladder(v)
        r = lad.rung(rung)
        b = r.backup if r else None
        on = bool(b and b.on)
        have = b.model if b else None
        options = [Opt(m, D.model_name(m), on and m == have) for m in E.rung_choices(rung, have)]
        options.append(Opt("", "off: skip this rung", not on))

        def describe(m: str) -> list[str]:
            was = D.model_name(have) if on else "off"
            out = [f"{v.name}'s {E.RUNG_NAME[rung]} changes from {was} to {D.model_name(m) if m else 'off'}."]
            if not m:
                out.append("The desk remembers it, so it can be switched on again.")
            if not lad.in_order:
                out.append("The same change writes the list in the standard order (it is not in it now).")
            return out

        note = ("The order of the ladder is fixed: Claude subscription, Antigravity (Claude, then Gemini), ChatGPT, "
                "NVIDIA. Here you only pick the model for this rung, or off.")
        return Spec(title, options, describe,
                    lambda m: [lambda: E.set_rung(v.profile, rung, m or None, edit, loader=loader)],
                    note=note, needs=E.NEEDS["ladder"])

    def spec_extras(self, v: D.AgentView) -> Spec:
        """Backups that are not on the ladder: take one off the list, or put a remembered one back."""
        edit, loader = self.edit, self.loader
        title = f"{v.name}: extra backups, not on the ladder"
        if v.backups_locked:
            return Spec(title, locked=f"{v.name} has no backups by design, and the desk does not change that.")
        lad = D.ladder(v)
        options = [Opt("", "leave it as it is", True)]
        by: dict = {}
        for b in lad.extras:
            tok = f"off|{b.service}|{b.model}"
            by[tok] = b
            options.append(Opt(tok, f"take {backup_words(b, short=False)} off the list"))
        for b in lad.extras_off:
            tok = f"on|{b.service}|{b.model}"
            by[tok] = b
            options.append(Opt(tok, f"put {backup_words(b, short=False)} back on the list", note=b.note))

        def describe(tok: str) -> list[str]:
            b = by[tok]
            on = tok.startswith("on|")
            return [f"{v.name}'s backup {backup_words(b, short=False)} is switched {'on' if on else 'off'}"
                    + ("." if on else " (the desk remembers it, so it can be switched on again).")]

        return Spec(title, options, describe,
                    lambda tok: [lambda: E.set_backup(v.profile, by[tok].service, by[tok].model,
                                                      tok.startswith("on|"), edit, loader=loader)],
                    note="These are on the list but not on the standard ladder.", needs=E.NEEDS["backup"])

    def spec_drift(self, v: D.AgentView, setting: str) -> Spec:
        """Something changed a setting behind the desk's back: put it back, or accept it."""
        edit, loader = self.edit, self.loader
        i = int(setting.split(":", 1)[1])
        if i >= len(v.drifts):
            return Spec(f"{v.name}: changed", locked="That change is no longer there.")
        d = v.drifts[i]

        def describe(tok: str) -> list[str]:
            if tok == "put":
                return [f"{v.name}'s {d.what} is put back to {d.words(d.want)}, through the desk's own safe path "
                        "(backup, read back, u undoes it)."]
            return [f"{v.name}'s {d.what} stays {d.words(d.have)}. Only the desk's own record changes; "
                    "no agent's settings file is touched."]

        return Spec(f"{v.name}: {d.what} was changed behind the desk's back",
                    [Opt("put", f"put it back: {d.words(d.want)} again (what the desk set)"),
                     Opt("accept", f"accept it: keep {d.words(d.have)}, and the desk expects that from now on")],
                    describe,
                    lambda tok: [lambda: W.put_back(d, edit, loader=loader)] if tok == "put"
                    else [lambda: W.accept(d, edit)], note=d.sentence)

    def spec_place(self, v, setting: str) -> Spec:
        """Spoken replies at one place: the old Voice Desk grid's own switch (its code does the change)."""
        edit = self.edit
        place = setting.split(":", 1)[1]
        key = getattr(v, "voice_key", "") or getattr(v, "key", "")
        name = D.place_words(place)
        title = f"{v.name}: spoken replies, {name}"
        try:
            _title, options, why = E.voice_place_menu(key, place, edit)
        except Exception as e:                           # noqa: BLE001
            options, why = [], f"the switch could not be read ({type(e).__name__})"
        if not options:
            why = why or "nothing to switch here"
            return Spec(title, locked=why[:1].upper() + why[1:])
        labels = {tok: label for tok, label, _ in options}
        note = "The switch writes the setting in the file where the agents read it."
        here = next((p for p in getattr(v, "voice_places", ()) if p.key == place), None)
        if here is not None and here.set_by in SET_BY_SAID:
            note = f"Now: {here.value}, {SET_BY_SAID[here.set_by]}. " + note
        return Spec(title, [Opt(tok, label, cur) for tok, label, cur in options],
                    lambda tok: [f"{v.name}: spoken replies, {name}: {labels[tok]}.",
                                 "The Voice Desk's own switch code makes the change: every file is backed up, "
                                 "written, read back and put back at once if it does not read back."],
                    lambda tok: [lambda: E.set_voice_place(key, place, tok, edit)],
                    note=note, needs=E.NEEDS["voice_place"])

    def spec_voice(self, v, setting: str) -> Spec:
        edit = self.edit
        agent, cfg = self.voice_agent(v)
        title = f"{v.name}: " + {"voice": "English voice", "voice_zh": "Chinese voice", "speed": "speaking speed",
                                 "effect": "voice effect"}[setting]
        if agent is None:
            return Spec(title, locked=f"{v.name} has no voice in the Voice Desk list, so there is nothing to change.")
        speeds = dict(E.SPEEDS)
        note = ("The whole voice bank: local Kokoro voices first, Microsoft below. A voice marked \"not playable yet\" "
                "cannot be picked until this agent's own script can play it. One voice, silent if it fails.")
        lands = getattr(v, "takes_effect", "")
        if lands:
            note += f" Where it lands: {lands}."
        testable = ""
        if setting == "effect":
            options = [Opt(tok, label, cur, off) for tok, label, cur, off in E.voice_options(agent, "effect", cfg)]
            note = (f"The effect on {D.voice_label(agent.voice)}. It works on Kokoro voices only: with a Microsoft "
                    "voice it does not apply (the voice is spoken plain).")
        elif setting == "speed":
            if agent.key not in self.speed_why:
                self.speed_why[agent.key] = E.speed_fixed(agent.key, edit)
            why = self.speed_why[agent.key]
            if why:
                return Spec(title, locked=why[0].upper() + why[1:] + ".")
            now = E.speed_word(agent.speed)
            options = [Opt(word, f"{word} ({value:g})", word == now) for word, value in E.SPEEDS]
            note = "How fast it speaks." + ("" if any(o.now for o in options) else f" Now: {now}.")
        else:
            options = [Opt(tok, label, cur, off, goes_on=tok == E.OTHER_VOICE)
                       for tok, label, cur, off in E.voice_options(agent, setting, cfg)]
            testable = "en" if setting == "voice" else "zh"
            if setting == "voice_zh" and not agent.english_only:     # the old dashboard's L and O, one line away
                extra, choice = dict(agent.voices_extra), str(agent.voice_override or P.AUTO).lower()
                now_words = P.extra_words(extra) if choice == P.AUTO else P.choice_words(choice)
                options.append(Opt(LANG_MENU, f"other languages... (stored only; now: {now_words})", goes_on=True))

        def describe(tok: str) -> list[str]:
            if setting == "speed":
                return [f"{v.name}'s speaking speed changes from {E.speed_word(agent.speed)} to {tok}."]
            if setting == "effect":
                return [f"{v.name}'s voice effect changes from {agent.effect or 'none'} to {tok}."]
            before = agent.voice if setting == "voice" else agent.voice_zh
            lang = "English" if setting == "voice" else "Chinese"
            out = [f"{v.name}'s {lang} voice changes from {D.voice_label(before)} to "
                   f"{D.voice_label(tok) if tok else 'silent'}."]
            if setting == "voice" and tok and agent.effect and not E.effect_applies(agent, tok):
                out.append(f"{v.name}'s sound effect ({agent.effect}) does not apply to this voice: it is spoken "
                           "plain. The effect stays stored and comes back with a Kokoro voice.")
            return out

        return Spec(title, options, describe,
                    lambda tok: [lambda: E.change_voice(agent.key, setting,
                                                        speeds[tok] if setting == "speed" else (tok or None), edit)],
                    note=note, needs=E.NEEDS["voice"], testable=testable, agent=agent)

    def spec_team_room(self, v: D.AgentView) -> Spec:
        """In or out of the Team Room: ONE switch for the terminal room and the Telegram group together."""
        edit, loader, runner = self.edit, self.loader, self.runner
        title = f"{v.name}: Team Room and Telegram team group"
        if v.room_lead or v.in_room is None:
            return Spec(title, locked=(f"{v.name} leads the Team Room and cannot be taken out of it." if v.room_lead
                                       else "The Team Room members file could not be read, so the desk will not change it."))
        has_bot = any(p.key == "tg_private" and p.state == D.ON for p in v.presence)

        def describe(tok: str) -> list[str]:
            joining = tok == "in"
            out = [f"{v.name} {'joins' if joining else 'leaves'} the Team Room: the terminal room and the Telegram "
                   "group change together, or not at all.",
                   "The room is rebuilt, so the chat on screen starts fresh. The old lines stay in the saved history."]
            if has_bot:
                out.append("Putting its bot into the Telegram group is Peter's own tap in Telegram; until then the "
                           "lead's bot speaks for it." if joining else
                           "Its bot is taken out of the Telegram group. Putting it back later is Peter's own tap in Telegram.")
            return out

        return Spec(title, [Opt("in", "in the room", bool(v.in_room)), Opt("out", "out of the room", not v.in_room)],
                    describe,
                    lambda tok: [lambda: E.set_team_room(v.profile, tok == "in", edit, loader=loader, runner=runner)],
                    note="One switch moves both places: the Team Room in the terminal and the Telegram team group.",
                    needs=E.NEEDS["team_room"])

    def spec_talk(self, v: D.AgentView, rule: str) -> Spec:
        """Who it may talk to: a few plain choices, kept in the one rules file the Team Room can read."""
        edit = self.edit
        rules = {r.key: r for r in v.talk_rules}
        title = f"{v.name}: " + dict(TALK_ROW).get(rule, rule).lower()
        if rule not in rules:
            return Spec(title, locked="The rules file could not be read, so there is nothing to change.")
        lead = next((a for a in (self.snapshot.agents if self.snapshot else ()) if a.room_lead), None)
        lead_name, lead_profile = (lead.name, lead.profile) if lead else ("the lead", "orchestrator")
        r = rules[rule]
        if rule == "speaks":
            options = [Opt("yes", "yes", r.token == "yes"),
                       Opt("no", "no", r.token == "no", disabled=bool(r.locked), note=r.locked)]
        elif rule == "hands_out":
            options = [Opt("yes", "yes", r.token == "yes"), Opt("no", "no", r.token == "no")]
        elif rule == "takes_from":
            options = [Opt("lead", lead_name, r.token == "lead", disabled=v.room_lead,
                           note="this is the lead" if v.room_lead else ""),
                       Opt("cards", "job cards only", r.token == "cards"),
                       Opt("nobody", "nobody (Peter only)", r.token == "nobody")]
        else:
            options = [Opt("always", "always", r.token == "always", disabled=bool(r.locked), note=r.locked),
                       Opt("when_named", "when named in the line", r.token == "when_named", disabled=bool(r.locked),
                           note=r.locked)]
        takes_words = {"lead": f"takes work from {lead_name}", "cards": "takes work only as job cards",
                       "nobody": "takes work from nobody (Peter only)"}
        follows = bool(self.snapshot and self.snapshot.room_follows_rules)

        def describe(tok: str) -> list[str]:
            if rule == "speaks":
                first = f"{v.name} {'may' if tok == 'yes' else 'may not'} speak in the Team Room."
            elif rule == "hands_out":
                first = f"{v.name} {'hands' if tok == 'yes' else 'does not hand'} out work."
            elif rule == "takes_from":
                first = f"{v.name} {takes_words[tok]}."
            else:
                first = f"{v.name} answers {'every line' if tok == 'always' else 'when named in the line'}."
            return [first, "The rule is written into the desk's rules file. " + (
                "The Team Room reads that file." if follows else
                "The Team Room does not read that file yet: recorded, not yet enforced.")]

        def changes_for(tok: str) -> dict:
            if rule == "speaks":
                return {"speaks_in_team_room": tok == "yes"}
            if rule == "hands_out":
                return {"hands_out_work": tok == "yes"}
            if rule == "takes_from":
                return {"only_job_cards": tok == "cards", "takes_work_from": "" if tok == "nobody" else lead_profile}
            return {"answers": tok}

        return Spec(title, options, describe,
                    lambda tok: [lambda: E.change_rules(v.profile, changes_for(tok), edit)],
                    note="Where the rule stands today: " + r.standing + ".", needs=E.NEEDS["rule"])

    @work(thread=True, group="acd-change")
    def run_jobs(self, jobs: list) -> None:
        results = []
        for job in jobs:
            try:
                got = job()
                results += got if isinstance(got, list) else [got]
            except Exception as e:                       # noqa: BLE001  a failed change must never take the desk down
                results.append(E.Result(False, f"Not changed. {type(e).__name__}: {e}"))
        self.call_from_thread(self.show_results, results)

    def show_results(self, results: list[E.Result]) -> None:
        self.last_results = results
        if results:
            title, body = results_text(results)
            self.push_screen(ResultPopup(title, body), self.key_goes_on)
        self.action_reread()

    def key_goes_on(self, pressed: Optional[tuple]) -> None:
        """The key that closed a result box goes on to the table as if the box had not been there."""
        if pressed:
            key, character = pressed
            self.post_message(events.Key(key, character))

    # -- the standard ladder, for every agent at once ------------------------------------------------------------
    def action_standard_ladder(self) -> None:
        """s: show what putting every agent on the standard ladder would change (read-only), then ask."""
        self.plan_ladder_in_background()

    @work(thread=True, exclusive=True, group="acd-ladder-plan")
    def plan_ladder_in_background(self) -> None:
        try:                                             # both plans only READ: nothing is written by showing them
            plans = {mode: E.plan_standard_ladder(self.edit, extras=mode, loader=self.loader)
                     for mode in ("keep", "drop")}
        except Exception as e:                           # noqa: BLE001
            self.call_from_thread(self.push_screen, NoticePopup(
                "The standard ladder", Text(f"The plan could not be made ({type(e).__name__}: {e}).")))
            return
        self.call_from_thread(self.ask_standard_ladder, plans)

    def ask_standard_ladder(self, plans: dict, mode: str = "keep") -> None:
        edit, loader = self.edit, self.loader
        left_out = [v.name for v in (self.snapshot.agents if self.snapshot else ()) if v.backups_locked]
        if not any(p.changes for some in plans.values() for p in some):
            body = ladder_body(plans[mode], mode, left_out, Text(""))
            body.append("\nEvery agent is already on the standard ladder: nothing to change.")
            self.push_screen(NoticePopup("The standard ladder", body))
            return
        self.push_screen(
            LadderPopup(plans, left_out, self.dry_line(), mode),
            lambda picked: self.run_jobs([lambda: E.apply_standard_ladder(edit, extras=picked, loader=loader)])
            if picked else None)

    # -- what only the old dashboard could do: the voice test, add / remove an agent, the listener ------------------
    def table_screen(self) -> Optional["TableScreen"]:
        return next((s for s in reversed(self.screen_stack) if isinstance(s, TableScreen)), None)

    def chosen(self) -> Any:
        """The agent (or assistant) whose column the cursor is in; None on the row names."""
        screen = self.table_screen()
        if screen is None or self.snapshot is None:
            return None
        return screen.at()[1]

    def dry_line(self) -> Text:
        if self.is_armed:
            return Text("The desk is ARMED: this is really done.", style=COLOUR[D.RED])
        return Text(f"DRY RUN ({E.why_not_armed(self.edit)}): the desk only shows what would happen.",
                    style=COLOUR[D.YELLOW])

    def action_voice_test(self) -> None:
        """t: the silent voice test, for the chosen agent or for everyone. Nothing is ever played."""
        edit = self.edit
        v = self.chosen()
        rows: list[tuple[str, str]] = []
        if v is not None and v.voice_key and not getattr(v, "preview", False):
            rows.append((v.voice_key, f"only {v.name}"))
        rows.append(("*", "everyone in the Voice Desk list"))

        def picked(token: Optional[str]) -> None:
            if not token:
                return
            keys = None if token == "*" else [token]
            try:
                plan, silent = P.test_plan(edit, keys)
            except (E.EditError, OSError, ValueError) as exc:
                self.push_screen(NoticePopup("Voice test", Text(f"The Voice Desk list could not be read ({exc}).")))
                return
            body = [Text("One sentence is made in each voice to a throw-away file and checked for real sound."),
                    Text("NOTHING IS PLAYED: no sound comes out of the Mac.", style="bold"), Text(""),
                    Text("What would be said, and in which voice:", style=DIM)]
            body += [Text("  " + ln) for ln in P.plan_lines(plan, silent)]
            body += [Text(""), self.dry_line()]
            self.push_screen(
                NoticePopup("Voice test", join(body), ask="yes, run the silent test"),
                lambda yes: self.run_jobs([lambda: P.test_voices(edit, keys, synth=self.synth, probe=self.probe)])
                if yes else None)

        self.push_screen(PickPopup("Voice test: who?", rows,
                                   note="A silent test: the voices are made to files and checked, never played."),
                         picked)

    def action_add_agent(self) -> None:
        """n: an agent's entry in the Voice Desk list: which one, its name, what it answers to, its voice, then one
        confirm line that says exactly what will be added. A Hermes profile that already has a column on the desk
        is offered as exactly that: only its entry is added (Kylie 2026-11-19: Builder was offered as NEW)."""
        edit = self.edit
        snap = self.raw_snapshot or self.snapshot
        on_desk = {v.profile for v in snap.agents} if snap is not None else None
        offered, left_out = P.offers(edit, on_desk)
        by = {o.profile: o for o in offered}
        rows = [(o.profile, P.offer_label(o)) for o in sorted(offered, key=lambda o: o.on_desk)]
        rows.append((P.CLI, "another assistant that runs in a terminal (like Claude, Gemini or Codex)"))
        note = "Only the Voice Desk list will get a new entry. No agent's own files will change."
        if left_out:
            they = "it is" if len(left_out) == 1 else "they are"
            note += (f" Not offered: {', '.join(left_out)} (the desk's rules say {they} not an agent, so an entry "
                     "would not give it a column).")

        def confirm(profile: Optional[str], display: str, names: str, voice: str) -> None:
            o = by.get(profile or "")
            entry_only = o is not None and o.on_desk
            head = (f"{display} already has a column on the desk. Only its entry will be added to the Voice Desk "
                    "list, and nothing else will be touched:" if entry_only else
                    "This will be added to the Voice Desk list, and nothing else will be touched:")
            body = [Text(head),
                    Text(f"  name            {display}"),
                    Text(f"  answers to      {', '.join(gridedit.parse_names(names, display))}"),
                    Text(f"  voice           {D.voice_label(voice) if voice else 'silent: no voice'}"),
                    Text("  it is           " + (f"the Hermes agent {profile}" if profile
                                                 else "another terminal assistant")),
                    Text(f"  kind            {gridedit.kind_for(profile)}")]
            if profile and entry_only:
                # Kylie 2026-11-22: the box said the desk would "fill its column" for a profile that already HAS a
                # column. What really happens: only its entry is added; the column stays and shows what it gives.
                body.append(Text(f"{display}'s column stays where it is. With the entry it will also show its voice "
                                 "and what it answers to, and the set-up check the desk makes for every listed "
                                 f"agent (read from {profile}'s own settings, only read): anything missing will show "
                                 "red with the reason.", style=DIM))
                if not self.is_armed:
                    body.append(Text(f"Dry run: its column will be shown that way, marked \"{PREVIEW}\", and nothing "
                                     "will be written.", style=COLOUR[D.YELLOW]))
            elif profile:
                body.append(Text(f"Then the desk will read {profile}'s own settings (only read them) and fill its "
                                 "column: model, thinking effort, sign-in, backups, Telegram bot, terminal window, "
                                 "Team Room. Anything missing will show red with the reason.", style=DIM))
                if not self.is_armed:
                    body.append(Text(f"Dry run: the column will be shown that way, marked \"{PREVIEW}\", and nothing "
                                     "will be written.", style=COLOUR[D.YELLOW]))
            body += [Text(""), Text(P.ahead(P.NEEDS_AGENT), style=DIM), Text(""), self.dry_line()]
            loader = self.loader
            shortcuts = self.desk_paths.shortcuts if self.desk_paths is not None else None

            def add() -> E.Result:
                res = P.add_agent(edit, display, names, voice or None, profile=profile)
                if profile and res.ok and res.dry:       # a dry run SHOWS the would-be column; it writes nothing
                    try:
                        self.keep_preview("agent", profile, P.preview_agent(edit, profile, display, names,
                                                                            voice or None, loader=loader,
                                                                            shortcuts=shortcuts))
                        res = dataclasses.replace(res, message=res.message + f" {display}'s column shows it, marked "
                                                  f"\"{PREVIEW}\", until the desk closes.")
                    except Exception as exc:             # noqa: BLE001  a picture must never take the desk down
                        res = dataclasses.replace(res, message=res.message + " (The would-be column could not be "
                                                  f"shown: {type(exc).__name__}.)")
                return res

            def jobs() -> list:
                out = [add]
                if profile:
                    who = profile
                    out.append(lambda: P.setup_report(edit, who, display, loader=loader))
                return out

            title = f"Add {display}'s entry to the Voice Desk list?" if entry_only else f"Add {display}?"
            self.push_screen(
                NoticePopup(title, join(body), ask=f"yes, add {display}" + ("'s entry" if entry_only else "")),
                lambda yes: self.run_jobs(jobs()) if yes else None)

        def typed_voice(profile: Optional[str], display: str, names: str) -> None:
            """"other, type it": any voice name in the bank, checked with the same check as every other edit."""
            draft = P.draft_agent(display, profile)

            def got(text: Optional[str]) -> None:
                if text is None:
                    return
                clean, why = E.check_typed_voice(draft, "voice", text.strip()) if text.strip() else ("", "")
                if why:
                    self.push_screen(NoticePopup("Add an agent", Text(f"Not that voice: {why} Nothing was added.")))
                    return
                confirm(profile, display, names, clean)

            self.push_screen(AskPopup(f"{display}: type its English voice",
                                      "Any voice name in the bank, for example af_heart or en-US-AvaNeural. Empty = "
                                      "silent."), got)

        def ask_voice(profile: Optional[str], display: str, names: str) -> None:
            try:
                cfg = A.load(edit.voice.toml)
                options = E.voice_options(P.draft_agent(display, profile), "voice", cfg)
            except Exception as exc:                     # noqa: BLE001
                self.push_screen(NoticePopup("Add an agent", Text(f"The voices could not be listed ({exc}).")))
                return
            # the same pick-list as every other agent's voice: Kokoro first, Microsoft below, silent, other
            voices = [(tok or SILENT, label) for tok, label, _cur, off in options if not off]
            if not any(tok == SILENT for tok, _ in voices):
                voices.insert(next((i for i, (t, _) in enumerate(voices) if t == E.OTHER_VOICE), len(voices)),
                              (SILENT, "silent: no voice"))

            def picked(tok: Optional[str]) -> None:
                if not tok:
                    return
                if tok == E.OTHER_VOICE:
                    typed_voice(profile, display, names)
                    return
                confirm(profile, display, names, "" if tok == SILENT else tok)

            self.push_screen(PickPopup(f"{display}: its English voice", voices,
                                       note="One voice, silent if it fails. A Chinese voice can be added later in its column."),
                             picked)

        def ask_names(profile: Optional[str], display: str) -> None:
            self.push_screen(AskPopup(f"{display}: what it answers to",
                                      "Every way the listener may hear the name, separated by commas. The name "
                                      "itself is always one of them.", display.lower()),
                             lambda text: ask_voice(profile, display, text) if text is not None else None)

        def ask_name(token: Optional[str]) -> None:
            if not token:
                return
            profile = None if token == P.CLI else token
            start = next((name for prof, name in P.addable(edit) if prof == profile), "")
            o = by.get(profile or "")
            entry_only = o is not None and o.on_desk

            def named(text: Optional[str]) -> None:
                if text is None:
                    return
                if not text:
                    self.push_screen(NoticePopup("Add an agent's entry" if entry_only else "Add an agent", Text(
                        ("Its entry needs a name." if entry_only else "A new agent needs a name.")
                        + " Nothing was added.")))
                    return
                ask_names(profile, text)

            if entry_only:                   # Kylie 2026-11-22: it already has a column, so it is not a new agent
                self.push_screen(AskPopup(f"{start or profile}'s entry in the Voice Desk list: its name",
                                          f"{start or profile} already has a column on the desk; only its entry will "
                                          "be added. The name shown on the desk and spoken back.", start), named)
                return
            self.push_screen(AskPopup("New agent: its name", "The name shown on the desk and spoken back.", start), named)

        self.push_screen(PickPopup("Add an agent's entry to the Voice Desk list", rows, note=note), ask_name)

    def action_remove_agent(self) -> None:
        """d: take an agent out of the Voice Desk list, after a confirm line that shows exactly what goes."""
        edit = self.edit
        try:
            listed = A.agents(A.load(edit.voice.toml))
        except (OSError, ValueError) as exc:
            self.push_screen(NoticePopup("Remove an agent", Text(f"The Voice Desk list could not be read ({exc}).")))
            return
        v = self.chosen()
        first = v.voice_key if v is not None else ""
        rows = sorted(((a.key, a.display) for a in listed), key=lambda r: r[0] != first)

        def picked(key: Optional[str]) -> None:
            if not key:
                return
            try:
                plan = P.removal_plan(edit, key)
            except Exception as exc:                     # noqa: BLE001
                self.push_screen(NoticePopup("Remove an agent", Text(f"Nothing was removed ({exc}).")))
                return
            body = [Text(f"Exactly these {len(plan.block)} lines will be removed from the Voice Desk list:")]
            body += [Text("  - " + ln, style=COLOUR[D.RED]) for ln in plan.block]
            body += [Text("")] + [Text(part) for part in textwrap.wrap(plan.stays, 92)]
            body += [Text("u puts it back.", style=DIM), Text(""), self.dry_line()]
            self.push_screen(
                NoticePopup(f"Remove {plan.name} from the Voice Desk list?", join(body),
                            ask=f"yes, remove {plan.name}"),
                lambda yes: self.run_jobs([lambda: P.remove_agent(edit, key)]) if yes else None)

        self.push_screen(PickPopup("Remove which agent from the Voice Desk list?", rows,
                                   note="The next step shows exactly what would be removed, and asks first."), picked)

    def action_listener(self) -> None:
        """l: the voice line: what the listener is doing, and its controls."""
        self.push_screen(ListenerPopup())

    def action_wiring(self) -> None:
        """w: the session wiring view (acd_wiring.py): every agent's open sessions, and voice -> window -> session."""
        self.push_screen(WiringPopup())

    # -- o: mark a service out or back (modelcfg; card t_2eb99c5a, Peter 2026-11-27 "split fallback ... green light") --
    def fallback_reader(self) -> Callable[[], Any]:
        """() -> modelcfg.DeskView from this desk's own models.toml, talk rules and marks file. Read-only."""
        import modelcfg
        edit = self.edit
        return lambda: modelcfg.desk_view(edit.models, edit.rules, edit.throttle)

    def action_mark_service(self) -> None:
        """o (or Enter on the Fallback type row): pick a service, see the dry run of marking it out or back, and only
        on an armed desk write it (modelcfg: the mark, then each profile with backup and read-back)."""
        edit = self.edit
        snap = self.snapshot
        view = snap.fallback if snap is not None else None
        if snap is None or edit.models is None or edit.throttle is None or view is None:
            self.push_screen(NoticePopup(MARK_TITLE, Text(
                "This desk does not read models.toml, so it has no fallback types and nothing to mark out.")))
            return
        if view.error and not view.agents:
            self.push_screen(NoticePopup(MARK_TITLE, Text(f"Not now: {view.error}.", style=COLOUR[D.RED])))
            return
        import modelcfg
        rows: list[tuple[str, str]] = []
        for word, words in view.services:
            since = view.throttled.get(word)
            rows.append((f"back:{word}", f"{words}: marked out since {since.replace('T', ' ')[:16]}  ->  mark it back")
                        if since is not None else (f"out:{word}", f"{words}: in use  ->  mark it out"))
        for word, since in sorted(view.throttled.items()):
            if word not in dict(view.services):         # a family or one family on one service, marked from the CLI
                rows.append((f"back:{word}", f"{modelcfg.word_words(word)}: marked out  ->  mark it back"))
        split = [v.name for v in snap.agents if getattr(v, "fallback", None) and v.fallback.mode == "split"]
        note = ((f"Only {', '.join(split)} (Split fallback) move" + ("s" if len(split) == 1 else "") +
                 "; Linear agents keep their fixed order. ") if split else "No agent has a Split fallback. ") + \
            "Enter shows the dry run first."

        def picked(token: Optional[str]) -> None:
            if token:
                verb, word = token.split(":", 1)
                self.preview_mark_in_background(word, verb == "out")
        self.push_screen(PickPopup(MARK_TITLE, rows, note), picked)

    @work(thread=True, exclusive=True, group="acd-mark-plan")
    def preview_mark_in_background(self, word: str, out: bool) -> None:
        """The dry run: reads models.toml, the marks and every profile; writes nothing, armed or not."""
        import modelcfg
        edit = self.edit
        try:
            mp = modelcfg.preview_mark(word, out, models=edit.models, profiles=edit.profiles, rules_path=edit.rules,
                                       throttle_file=edit.throttle)
        except Exception as e:                           # noqa: BLE001  a failed plan must never take the desk down
            self.call_from_thread(self.push_screen, NoticePopup(MARK_TITLE, Text(
                f"The dry run could not be made ({type(e).__name__}: {str(e)[:200]}). Nothing was written.",
                style=COLOUR[D.RED])))
            return
        self.call_from_thread(self.ask_mark, mp)

    def ask_mark(self, mp: Any) -> None:
        dry = not self.is_armed
        title = f"Mark {mp.words} {mp.verb}?" + (" (dry run)" if dry else "")
        body: list[Text] = []
        if mp.nothing:
            body.append(Text(f"Nothing to do: {mp.words} is " + ("already marked out" if mp.out else "not marked out")
                             + " and every settings file already matches models.toml."))
            self.push_screen(NoticePopup(f"Mark {mp.words} {mp.verb}", join(body)))
            return
        body.append(self.dry_line())                     # first, so it shows without scrolling
        body += [Text(""), Text("What moves:", style="bold")]
        body += [Text("  " + ln) for ln in mp.lines] or [Text("  nothing moves for any agent", style=DIM)]
        if mp.dangers:
            body += [Text(""), Text("REFUSED: the desk will not write this.", style=f"bold {COLOUR[D.RED]}")]
            body += [Text("  " + d, style=COLOUR[D.RED]) for d in mp.dangers]
        body += [Text(""), Text(NOT_RESTARTED, style=DIM)]
        if mp.already:
            body += [Text(""), Text("Already different from models.toml before this mark (writing puts these back to "
                                    "models.toml too):", style=COLOUR[D.YELLOW])]
            body += [Text("  " + d, style=COLOUR[D.YELLOW]) for d in mp.already]
        if mp.problems:
            body += [Text(""), Text("Cannot be written (left as they are):", style=COLOUR[D.RED])]
            body += [Text("  " + p, style=COLOUR[D.RED]) for p in mp.problems]
        diff = mp.diff()
        body += [Text(""), Text(f"The exact line changes ({len(mp.changes)} settings file"
                                f"{'s' if len(mp.changes) != 1 else ''}):", style="bold")]
        for ln in diff[:40]:
            s = ln.lstrip()
            body.append(Text("  " + ln, style=COLOUR[D.RED] if s.startswith("- ") else
                             COLOUR[D.GREEN] if s.startswith("+ ") else DIM))
        if len(diff) > 40:
            body.append(Text(f"  ... and {len(diff) - 40} more lines", style=DIM))
        if not diff:
            body.append(Text("  none: only the mark itself is recorded", style=DIM))
        body += [Text(""), Text(SAFE_WRITE, style=DIM)]
        if mp.dangers or dry:
            self.push_screen(NoticePopup(title, join(body)))   # a dry run or a refusal: shown, nothing to say yes to
            return
        files = len(mp.changes)
        ask = f"yes, mark {mp.words} {mp.verb} and write {files} settings file{'s' if files != 1 else ''}" if files \
            else f"yes, mark {mp.words} {mp.verb}"
        self.push_screen(NoticePopup(title, join(body), ask=ask),
                         lambda yes: self.run_jobs([lambda: self.apply_mark(mp)]) if yes else None)

    def apply_mark(self, mp: Any) -> list[E.Result]:
        """Y on an armed desk: modelcfg records the mark and writes the profiles (backup, read-back, put back). The
        desk's watcher is then told the new models and backups are the desk's own (accept lines in its history)."""
        import modelcfg
        edit = self.edit
        if not E.armed(edit):                            # armed when asked, but not now: still nothing written
            return [E.Result(True, f"DRY RUN, nothing written ({E.why_not_armed(edit)}).", dry=True)]
        now = dt.datetime.now()
        r = modelcfg.apply_mark(mp, models=edit.models, profiles=edit.profiles, rules_path=edit.rules,
                                throttle_file=edit.throttle,
                                backup_dir=edit.config_backups / f"{now:%Y-%m-%d}-modelcfg",
                                loader=self.loader or E.default_loader())
        for entry in modelcfg.watcher_entries(mp, r.written, E.WHO, now):
            E._append_history(edit, entry)
        said = " ".join(s for s in r.said if s != modelcfg.NEEDS)
        out = [E.Result(r.ok, said, lines=[f"wrote {d}" for d in r.done], needs=NOT_RESTARTED if r.done else "")]
        out += [E.Result(False, e) for e in r.errors]
        return out

    # -- v in the wiring view: where voice reaches an agent when its window is closed (acd_reach.py, card B) ---------
    def ask_voice_reach(self) -> None:
        """Pick an agent voice wakes by name, then window only / background when the window is closed, in the usual
        menu: today's choice marked, one confirm line that says exactly what changes (DRY RUN on an unarmed desk),
        then the safe write (backup, read back) and u undoes it."""
        import acd_reach
        import settings as VSET
        import voice_reach as VR
        edit = self.edit
        reach_file = getattr(edit, "reach", None)
        homes_file = acd_reach.homes_file(edit)
        if reach_file is None or homes_file is None:
            self.push_screen(NoticePopup("Voice reaches", Text(
                "This desk was not told where the voice reaches setting is kept, so nothing can be set from here.")))
            return
        modes = VR.read_modes(reach_file)
        homes = VR.read_home_records(homes_file)
        woken = dict(VSET.HERMES_DISPLAY_NAMES)
        snap = self.snapshot
        agents = [(v.profile, v.name) for v in (snap.agents if snap is not None else ()) if v.profile in woken]
        if not agents:
            self.push_screen(NoticePopup("Voice reaches", Text(
                "No agent on this desk is woken by voice (\"hello <name>\"), so there is nothing to set.")))
            return
        rows = [(p, f"{n}: voice reaches {acd_reach.words(VR.mode_for(p, modes))} now") for p, n in agents]
        named = dict(agents)

        def picked(profile: Optional[str]) -> None:
            if not profile:
                return
            spec = self.spec_reach(profile, named[profile], modes, homes)
            self.push_screen(CellMenu(spec, None, dry=not self.is_armed),
                             lambda token: self.run_jobs(spec.jobs(token)) if token is not None else None)

        self.push_screen(PickPopup("Voice reaches: which agent?", rows,
                                   note="Where \"hello <name>\" goes when that agent's window is closed. Off (window "
                                        "only) by default; the next step shows exactly what changes and asks first."),
                         picked)

    def spec_reach(self, profile: str, name: str, modes: dict, homes: dict) -> Spec:
        import acd_reach
        import voice_reach as VR
        edit = self.edit
        now = VR.mode_for(profile, modes)
        rec = homes.get(profile)
        if rec:
            when = dt.datetime.fromtimestamp(rec["seen_at"]).strftime("%-d %b %H:%M") if rec["seen_at"] else "?"
            home = f"session {VR.short(rec['session'])}, the one {name}'s window was last seen on ({when})"
        else:
            home = (f"none recorded yet: the voice check records it once a minute while {name}'s window is open; "
                    "until then voice says it does not know the home session and runs nothing")
        options = [Opt(VR.WINDOW, "window only (as before)", now=now == VR.WINDOW,
                       note="no window: voice says so"),
                   Opt(VR.BACKGROUND, "background when the window is closed", now=now == VR.BACKGROUND)]

        def describe(tok: str) -> list[str]:
            if tok == VR.BACKGROUND:
                return [f"Voice reaches {name}: background when the window is closed.",
                        f"When \"hello {name}\" finds no window, or one that cannot be read, the listener resumes "
                        f"{name}'s home session in the background with your words and speaks the answer in {name}'s "
                        "own voice (one voice; if it fails, silence).",
                        f"Home session: {home}.",
                        "A window that can be read always comes first. If Hermes says the session is open in a window "
                        "it cannot read, voice says so and tries nothing else.",
                        f"Before: {acd_reach.words(now)}. u puts it back exactly."]
            return [f"Voice reaches {name}: window only, as before.",
                    f"With no window open, \"hello {name}\" says {name}'s window is not open; nothing runs in the "
                    "background.",
                    f"Before: {acd_reach.words(now)}. u puts it back exactly."]

        return Spec(f"{name}: where voice reaches when the window is closed", options, describe,
                    lambda tok: [lambda: acd_reach.set_mode(edit, profile, tok, name=name)],
                    note=f"Home session now: {home}.", needs=acd_reach.NEEDS_REACH)

    # -- m: restart a window whose microphone is stuck (acd_micfix.py; brief 2026-11-25) -----------------------------
    def hands(self) -> Any:
        """The hands for a restart: the ones this desk was given, the real ones on the real desk, else None."""
        if self.mic_hands is None and self.mic_real:
            import acd_micfix
            self.mic_hands = acd_micfix.real_hands()
        return self.mic_hands

    def action_mic_repair(self) -> None:
        """m on an agent's column: offered only while the voice check says that agent's microphone is stuck inside its
        window. Asks first, in plain words. An unarmed desk only shows the dry run; nothing ever runs by itself."""
        import acd_micfix
        col = self.chosen()
        if col is None or not is_agent(col):
            self.push_screen(NoticePopup("Restart a window whose microphone is stuck", Text(
                "m restarts a Hermes agent's window whose microphone is stuck. Put the cursor on that agent's column "
                "first (the voice check marks it red on the Home session row).")))
            return
        name, profile, why = col.name, col.profile, getattr(col, "mic_repair", "")
        if not why:
            self.push_screen(NoticePopup(f"Restart {name}'s window", join([
                Text(f"The voice check does not say {name}'s microphone is stuck, so the desk offers no restart."),
                Text(f"It offers one when \"hello {name}\" ended mic-stuck {acd_micfix.STUCK_IN_A_ROW} times in a row, "
                     f"or {name}'s window logged that its microphone would not open (since that window started).",
                     style=DIM)])))
            return
        if self.mic_running:
            self.push_screen(NoticePopup(f"Restart {name}'s window", Text(
                f"A restart is already running ({self.mic_running}). One at a time.")))
            return
        dry = not self.is_armed
        body = [Text(f"Why: {why}."), Text(""),
                Text(f"What will happen: {name}'s window closes and reopens on the same conversation. Nothing in the "
                     "conversation is lost: Hermes keeps it, and the window comes back on it."),
                Text(f"Anything typed in {name}'s window and not sent WOULD be lost, so the desk will not start while "
                     "something is typed there, nor while a turn is running: it says so and presses nothing.",
                     style=COLOUR[D.YELLOW]),
                Text(""), Text("The steps:", style="bold")]
        body += [Text("  " + s) for s in acd_micfix.steps_words(name, profile)]
        body += [Text(""), self.dry_line()]
        ask = f"yes, restart {name}'s window now" if not dry else "yes, show the dry run (nothing is pressed)"
        title = f"Restart {name}'s window on its home session?" + (" (dry run)" if dry else "")

        def go(yes: bool) -> None:
            if not yes:
                return
            popup = RepairPopup(f"Restart {name}'s window" + (": dry run, nothing is pressed" if dry else ""),
                                Text("Dry run: the desk only reads; nothing is pressed or typed." if dry else
                                     f"Restarting {name}'s window. Every step is shown here as it happens.",
                                     style=COLOUR[D.YELLOW] if dry else COLOUR[D.RED]))
            self.push_screen(popup)
            if not dry:
                self.mic_running = name
            self.run_mic_repair(profile, name, dry, popup)
        self.push_screen(NoticePopup(title, join(body), ask=ask), go)

    @work(thread=True, group="acd-micfix")
    def run_mic_repair(self, profile: str, name: str, dry: bool, popup: "RepairPopup") -> None:
        """The restart itself, on the desk (closing the box never stops it half way). Each step goes to the box as it
        happens and, for a real restart, to ~/.voice_desk/micfix.log."""
        import acd_micfix

        def tell(words: str, status: Optional[str] = None) -> None:
            try:
                self.call_from_thread(popup.add, words, status)
            except Exception:                            # noqa: BLE001  the desk is closing: the log still has it
                pass
        try:
            hands = self.hands()
            if hands is None:
                if dry:
                    for s in acd_micfix.steps_words(name, profile):
                        tell(s)
                tell("This desk was not given a way to reach the windows (a test or picture desk): nothing was "
                     "looked at, pressed or typed.", D.YELLOW)
                return
            fix = acd_micfix.Repair(hands, log_path=None if dry else acd_micfix.log_path(),
                                    on_step=None if dry else tell)
            out = fix.run(profile, name, dry=dry)
            if dry:
                for s in out.steps[:-1]:                 # the last step is "right now ...": said once, below
                    tell(s)
                tell(out.said, D.YELLOW)
            else:
                tell(out.said, D.GREEN if out.ok else D.RED)
        except Exception as e:                           # noqa: BLE001  a failed repair must never take the desk down
            tell(f"The restart stopped on an error ({type(e).__name__}: {str(e)[:120]}). Look at {name}'s window; "
                 "nothing more was typed.", D.RED)
        finally:
            if not dry:
                self.mic_running = ""
                try:
                    self.call_from_thread(self.action_reread)
                except Exception:                        # noqa: BLE001
                    pass

    # -- j: the window joins the Telegram chat's session (acd_tgjoin.py; card C, Jarvis's decision 2026-12-04) --------
    def tg_hands(self) -> Any:
        """The hands for a join: the ones this desk was given, the real ones on the real desk, else None."""
        if self.join_hands is None and self.join_real:
            import acd_tgjoin
            self.join_hands = acd_tgjoin.real_hands()
        return self.join_hands

    def action_tg_join(self) -> None:
        """j on an agent's column: its window types /resume <the Telegram private chat's session>, so the window, voice
        and Telegram are on ONE conversation; j again (while the window is still there) puts it back. Asks first, in
        plain words. An unarmed desk only shows the dry run. Not proven live: the box says so."""
        import acd_tgjoin as TJ
        col = self.chosen()
        if col is None or not is_agent(col) or getattr(col, "home", None) is None:
            self.push_screen(NoticePopup("The window joins the Telegram chat's conversation", Text(
                "j puts a Hermes agent's window on the conversation its Telegram private chat uses. Put the cursor on "
                "that agent's column first (its Home session cell says \"TG separate\").")))
            return
        name, profile, h = col.name, col.profile, col.home
        if self.join_running:
            self.push_screen(NoticePopup(f"{name}: window and Telegram", Text(
                f"A join is already running ({self.join_running}). One at a time.")))
            return
        rec = TJ.undo_for(h, TJ.read_record(TJ.record_path(self.edit.state)))
        if rec is None and not joinable(col):
            why = (f"{name}'s window and Telegram private chat are already on ONE session." if h.status == HS.GREEN
                   else h.telegram_why if h.window == HS.ATTACHED else h.window_why)
            self.push_screen(NoticePopup(f"{name}: window and Telegram", join([
                Text(f"Nothing for j to do: {why}"),
                Text("j is offered when the window is on one session and the Telegram private chat on another (the "
                     "Home session cell says \"TG separate\").", style=DIM)])))
            return
        dry = not self.is_armed
        undo = rec is not None
        win = h.window_session
        if undo:
            old = TJ.named(str(rec.get("old_title") or ""), str(rec["old"]))
            title = f"Put {name}'s window back on its old conversation?" + (" (dry run)" if dry else "")
            body = [Text(f"Now: {name}'s window is on the Telegram chat's conversation {TJ.named(win.title, win.id)}; "
                         f"the desk moved it there from {old}."), Text(""),
                    Text(f"What will happen: the desk types /resume {TJ.short(str(rec['old']))} into {name}'s window. "
                         "The window stays open and goes back to its old conversation. The Telegram private chat stays "
                         "where it is; nothing is sent to Telegram.")]
            ask = f"yes, put {name}'s window back now" if not dry else "yes, show the dry run (nothing is typed)"
        else:
            tg = h.telegram_sessions[0]
            title = f"Put {name}'s window on its Telegram chat's conversation?" + (" (dry run)" if dry else "")
            body = [Text(f"Now: {name}'s window is on {TJ.named(win.title, win.id)}; {name}'s Telegram private chat is "
                         f"on {TJ.named(tg.title, tg.id)}: two conversations."), Text(""),
                    Text(f"What will happen: the desk types /resume {TJ.short(tg.id)} into {name}'s window. The window "
                         "stays open (nothing closes it) and switches to the Telegram chat's conversation, so the "
                         "window, voice and Telegram are on ONE conversation. Nothing is sent to Telegram."),
                    Text(f"The window's conversation now ({TJ.named(win.title, win.id)}) is not deleted: Hermes marks it "
                         f"left. Undo: j again on {name}'s column types /resume back to it.")]
            ask = f"yes, move {name}'s window now" if not dry else "yes, show the dry run (nothing is typed)"
        body += [Text(f"The desk will not start while a turn is running (in the window or in Telegram) or while "
                      f"something is typed and not sent in {name}'s window: it says so and types nothing.",
                      style=COLOUR[D.YELLOW]),
                 Text(TJ.NOT_PROVEN, style=COLOUR[D.YELLOW]),
                 Text(""), Text("The steps:", style="bold")]
        body += [Text("  " + s) for s in TJ.steps_words(name, profile, undo)]
        body += [Text(""), self.dry_line()]

        def go(yes: bool) -> None:
            if not yes:
                return
            head = f"{name}: window " + ("back to its old conversation" if undo else "joins the Telegram chat")
            popup = RepairPopup(head + (": dry run, nothing is typed" if dry else ""),
                                Text("Dry run: the desk only reads; nothing is typed or written." if dry else
                                     "Every step is shown here as it happens.",
                                     style=COLOUR[D.YELLOW] if dry else COLOUR[D.RED]),
                                keys="Esc closes this box" if dry else JOIN_KEYS)
            self.push_screen(popup)
            if not dry:
                self.join_running = name
            self.run_tg_join(profile, name, dry, undo, popup)
        self.push_screen(NoticePopup(title, join(body), ask=ask), go)

    @work(thread=True, group="acd-tgjoin")
    def run_tg_join(self, profile: str, name: str, dry: bool, undo: bool, popup: "RepairPopup") -> None:
        """The join (or its undo), on the desk (closing the box never stops it half way). Each step goes to the box
        and, for a real one, to tgjoin.log in the desk's own folder."""
        import acd_tgjoin as TJ

        def tell(words: str, status: Optional[str] = None) -> None:
            try:
                self.call_from_thread(popup.add, words, status)
            except Exception:                            # noqa: BLE001  the desk is closing: the log still has it
                pass
        try:
            hands = self.tg_hands()
            if hands is None:
                if dry:
                    for s in TJ.steps_words(name, profile, undo):
                        tell(s)
                tell("This desk was not given a way to reach the windows (a test or picture desk): nothing was "
                     "looked at, typed or written.", D.YELLOW)
                return
            folder = self.edit.state
            job = TJ.Join(hands, log_path=None if dry else TJ.log_path(folder), record_path=TJ.record_path(folder),
                          on_step=None if dry else tell)
            out = job.run(profile, name, dry=dry, undo=undo)
            if dry:
                for s in out.steps[:-1]:                 # the last step is "right now ...": said once, below
                    tell(s)
                tell(out.said, D.YELLOW)
                tell(TJ.NOT_PROVEN, D.YELLOW)
            else:
                tell(out.said, D.GREEN if out.ok else D.RED)
        except Exception as e:                           # noqa: BLE001  a failed join must never take the desk down
            tell(f"The join stopped on an error ({type(e).__name__}: {str(e)[:120]}). Look at {name}'s window; "
                 "nothing more was typed.", D.RED)
        finally:
            if not dry:
                self.join_running = ""
                try:
                    self.call_from_thread(self.action_reread)
                except Exception:                        # noqa: BLE001
                    pass

    def listener_order(self, action: str) -> None:
        edit, svc = self.edit, self.listener_svc
        if svc is None:
            return
        if action not in P.NEEDS_TWO:
            self.run_jobs([lambda: P.listener_do(action, edit, svc=svc)])
            return
        view = P.listener_view(svc, ask_loaded=False)
        verb = "Restart" if action == "restart" else "Stop"
        if view.busy:
            self.push_screen(NoticePopup(f"{verb} the listener", join([
                Text(f"Not now: {view.busy}.", style=COLOUR[D.RED]),
                Text("The desk never stops or restarts the voice line in the middle of that. Try again when it is quiet.")])))
            return
        first = [Text(f"{verb} the listener?"), Text(P.STOPS_THE_LINE[0].upper() + P.STOPS_THE_LINE[1:] + ".",
                                                      style=COLOUR[D.RED]),
                 Text(P.ACTIONS[action][0].upper() + P.ACTIONS[action][1:] + "."), Text(""),
                 Text("This is the first of two questions.", style=DIM)]
        second = [Text("Second and last question.", style="bold"),
                  Text(P.STOPS_THE_LINE[0].upper() + P.STOPS_THE_LINE[1:]
                       + ": nobody can talk to an agent by voice until it is running again.", style=COLOUR[D.RED]),
                  Text(""), self.dry_line()]

        def again(yes: bool) -> None:
            if yes:
                self.push_screen(
                    NoticePopup(f"{verb} the listener: are you sure?", join(second),
                                ask=f"yes, {action} the listener now"),
                    lambda sure: self.run_jobs([lambda: P.listener_do(action, edit, svc=svc, confirmed=2)])
                    if sure else None)

        self.push_screen(NoticePopup(f"{verb} the listener", join(first), ask="yes, go on"), again)

    def action_pause_watcher(self) -> None:
        """P: pause or resume the watcher. While paused it reports nothing and puts nothing back. The pause is the
        desk's own small file, so, like every other change, it is written only on an armed desk."""
        edit = self.edit
        paused = not W.is_paused(edit)
        word = "paused" if paused else "resumed"
        if not self.is_armed:
            self.push_screen(NoticePopup("Watcher", join([
                Text(f"DRY RUN, nothing written ({E.why_not_armed(edit)}). This would happen: the watcher is {word}"
                     + (": it reports nothing and puts nothing back until P is pressed again." if paused else ".")),
                Text("On a desk that is not armed the watcher only reports, and never changes a setting.", style=DIM)])))
            return
        try:
            W.set_paused(edit, paused)
        except OSError as e:
            self.push_screen(NoticePopup("Watcher", Text(f"The pause could not be saved ({e.strerror or e}).")))
            return
        out = [Text("The watcher is PAUSED: it reports nothing and puts nothing back. p resumes it." if paused else
                    "The watcher is running again: it reports what was changed behind the desk's back.")]
        if edit.grid is not None:
            try:
                import watcher as voice_watcher
                voice_watcher.set_paused(edit.grid, paused)
                out.append(Text(f"The Voice Desk's own watcher (the voice switches) was {word} as well.", style=DIM))
            except Exception as e:                       # noqa: BLE001
                out.append(Text(f"The Voice Desk's own watcher could not be {word} ({type(e).__name__}).", style=DIM))
        self.push_screen(NoticePopup("Watcher", join(out)))
        self.action_reread()

    def action_undo(self) -> None:
        """u: the newest change from the desk, run backwards. Kylie 2026-11-19: on an unarmed desk u offered to undo
        a REAL earlier change without a word about the dry run. Every undo path goes through the armed gate (proved
        by tests/test_acd_followup.py, with a tripwire on every write), and the box now says so before Y."""
        edit, loader, runner = self.edit, self.loader, self.runner
        last = E.last_undoable(edit)
        if last is None:
            self.push_screen(NoticePopup("Undo", Text("There is no change from the desk to undo.")))
            return
        dry = not self.is_armed
        lines = [Text("The newest change from the desk:"), Text("  " + str(last.get("what"))), Text("")]
        if dry:
            lines += [Text(UNDO_DRY, style=COLOUR[D.YELLOW]),
                      Text(f"Y will only show what undoing it would change ({E.why_not_armed(edit)}); no file will "
                           "be written, and the change stays as it is.", style=DIM)]
        else:
            lines += [Text("Undo will run it backwards through the same safe path (backup, read back).", style=DIM),
                      Text(""), self.dry_line()]
        title = "Undo the newest change?" + (" (dry run: nothing will change)" if dry else "")
        self.push_screen(NoticePopup(title, join(lines),
                                     ask="yes, show what undoing it would change" if dry else "yes, undo it"),
                         lambda yes: self.run_jobs([lambda: E.undo(edit, loader=loader, runner=runner)]) if yes else None)

    def action_restart_review(self) -> None:
        edit = self.edit
        waiting = list(self.snapshot.waiting) if self.snapshot else []
        out = []
        if waiting:
            out.append(Text(f"{len(waiting)} saved change{'s are' if len(waiting) != 1 else ' is'} waiting for a restart:",
                            style=COLOUR[D.YELLOW]))
            out += [Text("  - " + w) for w in waiting]
        else:
            out.append(Text("No saved change is waiting for a restart."))
            out.append(Text("Model, backup and voice changes need none: new chats pick them up; an open terminal chat "
                            "keeps its old setting until a fresh chat is started.", style=DIM))
            out.append(Text("A Team Room change needs one only when the agents' system did not reload its add-ons; "
                            "the desk lists it here when that happens.", style=DIM))
        out.append(Text(""))
        out += [Text(part) for part in textwrap.wrap(E.RESTART_WORDS, 92)]
        if edit.restart_request.exists():
            out.append(Text("A restart request is already waiting for a quiet moment.", style=COLOUR[D.YELLOW]))
        if not self.is_armed:
            out.append(Text(f"The desk is in dry run ({E.why_not_armed(edit)}): Y only shows the request, it is not written.",
                            style=COLOUR[D.YELLOW]))
        reason = "; ".join(waiting)[:180] if waiting else "asked for from the Agent Control Desk"
        self.push_screen(NoticePopup("Restart review", join(out), ask="leave a restart request for the helper"),
                         lambda yes: self.run_jobs([lambda: E.request_restart(edit, reason)]) if yes else None)


if __name__ == "__main__":
    Desk(launcher_armed="--armed" in sys.argv[1:]).run()
