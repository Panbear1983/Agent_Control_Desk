"""The session wiring view (w on the desk): per Hermes agent, which sessions are still open and what is wired to which.

Built on the home-session picture (acd_sessions.HomeView, card t_642c34d9), the voice check (acd_voicewatch) and the
"voice reaches" setting (voice_reach). For every agent:

    voice      -> the window pane voice presses Ctrl+B in -> the session that window holds; or, with "voice reaches:
                  background", the home session resumed in the background when the window is closed or unreadable
    the voice check's word on that window and the last "hello <agent>"
    sessions still open: title, short id (i shows the full ids), and what uses each one (the window, Telegram's
                  private chat, a Telegram group, a running board card ...)

READ ONLY, like everything it is built on: it opens nothing, changes nothing, and nothing here is saved. Titles are
Peter's own and appear only on the screen, never in a file.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Optional

import acd_sessions as HS
import acd_voicewatch as VW
import voice_reach as VR

SHORT = 14                       # characters of a session id shown before the ellipsis (i shows them whole)


def sid(s: str, full: bool) -> str:
    return s if full or len(s) <= SHORT + 1 else s[:SHORT] + "…"


def _title(s: HS.Saved, width: int = 52) -> str:
    t = s.name()
    return '"' + (t if len(t) <= width else t[:width - 1] + "…") + '"'


def open_sessions(h: HS.HomeView) -> list:
    """[(Saved, [what uses it])] for the sessions still open, the wired ones first. Finished strays are left out
    (they are counted, and acd_sessions.py lists them)."""
    seen: dict = {}

    def add(s: Optional[HS.Saved], why: str) -> None:
        if s is None:
            return
        uses = seen.setdefault(s.id, (s, []))[1]
        if why not in uses:
            uses.append(why)
    add(h.window_session, "the window holds it; voice goes here")
    if h.window_session is None and h.home is not None:
        add(h.home, "home (no window session known)")
    for s in h.telegram_sessions:
        add(s, "Telegram private chat uses it")
    for s in h.groups:
        add(s, "a Telegram group chat uses it")
    for x in h.held:
        add(x.session, x.why)
    for x in h.live:
        add(x.session, x.why)
    return list(seen.values())


def voice_path(name: str, h: Optional[HS.HomeView], check: Optional[VW.AgentCheck], mode: str,
               full: bool, recorded: str = "") -> tuple[str, str]:
    """(status, the "voice -> window pane -> session" line). recorded: the session the agent's window last held
    (voice_homes.json): what a background turn resumes."""
    pane = check.pane if check is not None and check.pane else ""
    if not pane and h is not None and h.window_panes:
        pane = h.window_panes[0]
    if check is not None:
        window = check.window
    elif pane:
        window = "open"
    elif h is not None and h.window == HS.NOT_OPEN:
        window = "not open"
    else:
        window = "unknown"
    r = VR.route(name, mode, window, recorded)
    if r.to == VR.TO_BACKGROUND:
        return VW.YELLOW, (f"voice -> home session {sid(recorded, full)} in the background (the window is {window}; "
                           "the session the window last held)")
    if r.to == VR.TO_NOWHERE:
        return VW.GREY, f"voice -> nowhere: {r.why}"
    sess = h.window_session if h is not None else None
    where = f"window {pane}" if pane else "the window"
    if check is not None and check.pane:
        where += f" ({check.voice_words})"
    if sess is not None:
        return VW.GREEN, f"voice -> {where} -> session {sid(sess.id, full)} {_title(sess, 40)}"
    if h is None:
        why = "no session picture"
    elif h.window == HS.UNKNOWN:
        why = h.window_why
    else:
        why = "Hermes has no record of a live terminal chat for this window"
    return VW.YELLOW, f"voice -> {where} -> session not known ({why})"


def lines(snap: Any, full: bool = False) -> list:
    """[(kind, text)] for the view: kind is "title", "head" (an agent's name), a status word (green / yellow / red /
    grey) or "dim". snap: acd_data.Snapshot (its agents' home pictures, its voice check and the voice reach setting)."""
    now = getattr(snap, "read_at", 0.0) or 0.0
    wv = getattr(snap, "voicewatch", None)
    modes = getattr(snap, "reach", None) or {}
    homes = getattr(snap, "reach_homes", None) or {}
    out = [("title", f"Session wiring, read at {dt.datetime.fromtimestamp(now):%H:%M}" if now else "Session wiring")]
    if wv is None:
        out.append(("dim", "the voice check is not known to this desk"))
    elif wv.watch is None or wv.stale:
        out.append(("yellow", wv.why[:1].upper() + wv.why[1:]))
    else:
        w = wv.watch
        out.append((VW.GREEN if w.listener.running else VW.RED,
                    f"Voice check at {dt.datetime.fromtimestamp(w.read_at):%H:%M}: {w.listener.why}"
                    + (f"; microphone: {w.listener.mic}" if w.listener.mic else "")))
    shown = 0
    for v in getattr(snap, "agents", ()):
        h = getattr(v, "home", None)
        check = wv.agent(v.profile) if wv is not None and not wv.stale else None
        if h is None and check is None:
            continue
        shown += 1
        mode = VR.mode_for(v.profile, modes)
        out.append(("", ""))
        status = h.status if h is not None else VW.GREY
        if check is not None and check.status == VW.RED:
            status = VW.RED
        out.append(("head", f"{v.name} ({v.profile})  ·  voice reaches: {mode}"
                            + (" when the window is closed" if mode == VR.BACKGROUND else " only")))
        if wv is not None and wv.watch is not None and not wv.stale and check is None:
            out.append((VW.GREY, f"  voice -> no \"hello {v.name}\": voice does not wake {v.name} by name"))
        else:
            st, words = voice_path(v.name, h, check, mode, full, homes.get(v.profile, ""))
            out.append((st, "  " + words))
        if check is not None:
            out.append((check.status, "  voice check: " + check.why))
        if h is None:
            continue
        if h.error:
            out.append((VW.GREY, "  " + h.error))
            continue
        sessions = open_sessions(h)
        out.append((status, f"  sessions still open: {len(sessions)}  ({h.line()})"))
        for s, uses in sessions:
            short = sid(s.id, full) if full else f"{sid(s.id, full):<{SHORT + 1}}"
            out.append(("", f"    {short}  {_title(s)}  ·  " + "; ".join(uses)))
        fin = len(h.finished)
        if fin:
            out.append(("dim", f"    and {fin} finished one{'s' if fin != 1 else ''} not listed (soft-hidden "
                               "later, only with Peter's yes; acd_sessions.py lists them)"))
    if not shown:
        out.append(("dim", "no Hermes agent has a session picture yet"))
    return out
