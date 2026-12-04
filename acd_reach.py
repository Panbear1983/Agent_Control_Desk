"""The desk's "voice reaches" switch (brief 2026-11-25 red boxes, card B): per agent, where "hello <name>" goes when
its window is closed.

    window       today's behaviour and the default: with no window, voice says the window is not open
    background   when the window is closed or cannot be read, the listener resumes the agent's home session (the
                 session its window last held) headless with Peter's words and speaks the answer in the agent's own
                 voice. A readable window always comes first. (voice_reach.py does it; listener.py asks it.)

The setting is ONE small file the listener reads at every "hello <name>": ~/.voice_desk/voice_reach.json
({"assistant": "background"}; an agent that is not in it is "window"). It is changed only here, like every desk
edit: the armed gate (an unarmed desk only shows the dry run), the confirm box (acd.py), a dated backup of the old file,
an atomic write, a read back through the listener's own reader (put back exactly at once if it does not read right),
one history line, and u undoes it (the old bytes, or no file at all).
"""
from __future__ import annotations

import base64
import datetime as _dt
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Optional

import acd_edit as E
import voice_reach as VR

NEEDS_REACH = ("No restart needed: the listener reads this setting at every \"hello <name>\". The voice check records "
               "the session each window holds once a minute, so a window opened for the first time needs a minute "
               "before its session can be resumed.")
_PROFILE_OK = re.compile(r"^[A-Za-z0-9_\-]+$")
WORDS = {VR.WINDOW: "window only (as before)", VR.BACKGROUND: "background when the window is closed"}


def words(mode: str) -> str:
    return WORDS.get(mode, mode)


def _file(paths: E.EditPaths) -> Path:
    f = getattr(paths, "reach", None)
    if f is None:
        raise E.EditError("the desk does not know where the voice reaches setting is kept; nothing changed")
    return Path(f)


def homes_file(paths: E.EditPaths) -> Optional[Path]:
    """The home-session record next to the setting (voice_homes.json), or None when the desk is not told."""
    f = getattr(paths, "reach", None)
    return Path(f).with_name(VR.HOMES_FILE) if f is not None else None


def _read_bytes(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _parse(data: Optional[bytes]) -> dict:
    """The file's dict (everything in it is kept, also what the desk does not know). Raises EditError on a file that
    is not a JSON object: the desk never writes over a file it does not recognise."""
    if data is None:
        return {}
    try:
        got = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise E.EditError("the voice reaches file cannot be read as it stands; nothing changed") from exc
    if not isinstance(got, dict):
        raise E.EditError("the voice reaches file is not in the shape the desk knows; nothing changed")
    return got


def _put(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".acd", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _b64(data: Optional[bytes]) -> Optional[str]:
    return None if data is None else base64.b64encode(data).decode("ascii")


def _unb64(text: Optional[str]) -> Optional[bytes]:
    return None if text is None else base64.b64decode(text)


def _write(paths: E.EditPaths, profile: str, before: Optional[bytes], after: Optional[bytes], expect: dict, what: str,
           now: _dt.datetime, before_mode: str, after_mode: str, undoes: Optional[str] = None,
           who: str = "") -> E.Result:
    """The one safe path: armed gate, backup, atomic write, read back (put back on any doubt), history."""
    f = _file(paths)
    who = who or profile
    lines = [f"- voice reaches {who}: {words(before_mode)}", f"+ voice reaches {who}: {words(after_mode)}"]
    if not E.armed(paths):
        return E.Result(True, f"DRY RUN, nothing written ({E.why_not_armed(paths)}). This would happen: {what}",
                        dry=True, lines=lines, needs=NEEDS_REACH)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    bak: Optional[Path] = None
    mode = 0o644
    try:
        if _read_bytes(f) != before:
            raise E.EditError("the voice reaches file changed while the change was prepared; nothing written, try again")
        if before is not None:
            folder = paths.state / "reach-backups"
            folder.mkdir(parents=True, exist_ok=True)
            bak = folder / f"{stamp}-{f.name}"
            n = 1
            while bak.exists():
                n += 1
                bak = folder / f"{stamp}-{n}-{f.name}"
            shutil.copy2(f, bak)
            if bak.read_bytes() != before:
                raise E.EditError("the backup of the old setting did not read back; nothing written")
            mode = f.stat().st_mode & 0o777
        try:
            if after is None:
                f.unlink()
            else:
                _put(f, after, mode)
            ok = _read_bytes(f) == after and VR.read_modes(f) == expect
        except OSError:
            ok = False
        if not ok:
            if before is None:
                f.unlink(missing_ok=True)
            else:
                _put(f, before, mode)
            raise E.EditError("the change did not read back right, so the setting was put back exactly as it was")
    except (E.EditError, OSError) as exc:
        return E.Result(False, f"Not changed. {exc}", lines=lines)
    entry = {"id": f"{stamp}-{profile}-voice_reach", "ts": now.timestamp(), "who": E.WHO, "kind": "voice_reach",
             "profile": profile, "name": who, "what": what, "before": before_mode, "after": after_mode, "ok": True,
             "file": str(f), "backup": str(bak) if bak else None, "before_b64": _b64(before), "after_b64": _b64(after)}
    if undoes:
        entry["undoes"] = undoes
        entry["id"] += "-undo"
    taken = {e.get("id") for e in E.read_history(paths)}
    base, n = entry["id"], 1
    while entry["id"] in taken:                  # two changes in the same second keep their own ids
        n += 1
        entry["id"] = f"{base}-{n}"
    E._append_history(paths, entry)
    return E.Result(True, ("Undone: " if undoes else "Saved: ") + what, lines=lines, needs=NEEDS_REACH, entry=entry)


def set_mode(paths: E.EditPaths, profile: str, mode: str, *, name: str = "",
             now: Optional[_dt.datetime] = None) -> E.Result:
    """Set where voice reaches one agent. "window" takes the agent's line out of the file (the default again)."""
    now = now or _dt.datetime.now()
    name = name or profile
    try:
        if not _PROFILE_OK.match(profile or ""):
            raise E.EditError(f"{profile!r} is not an agent name the desk can write; nothing changed")
        if mode not in VR.MODES:
            raise E.EditError(f"voice reaches cannot be set to {mode!r}; nothing changed")
        f = _file(paths)
        before = _read_bytes(f)
        data = _parse(before)
    except (E.EditError, OSError) as exc:
        return E.Result(False, f"Not changed. {exc}")
    was = VR.mode_for(profile, VR.modes_of(data))
    if was == mode and (mode == VR.BACKGROUND or profile not in data):
        return E.Result(True, f"Voice already reaches {name}: {words(mode)}; nothing to change")
    new = dict(data)
    if mode == VR.WINDOW:
        new.pop(profile, None)
    else:
        new[profile] = mode
    expect = VR.modes_of(new)
    after = (json.dumps(new, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    what = (f"voice reaches {name}: background when the window is closed (the home session is resumed and the answer "
            f"spoken in {name}'s own voice)" if mode == VR.BACKGROUND else
            f"voice reaches {name}: window only, as before (no window: voice says the window is not open)")
    return _write(paths, profile, before, after, expect, what, now, was, mode, who=name)


def undo_mode(last: dict, paths: E.EditPaths, *, now: Optional[_dt.datetime] = None) -> E.Result:
    """Put the file back exactly as it was before the newest voice-reaches change: the same bytes, or no file.
    Refused when the file was changed since (the desk never writes over a change it did not make)."""
    now = now or _dt.datetime.now()
    try:
        f = _file(paths)
        old = _unb64(last.get("before_b64"))
        made = _unb64(last.get("after_b64"))
        there = _read_bytes(f)
        profile = str(last.get("profile") or "")
    except (E.EditError, OSError, ValueError) as exc:
        return E.Result(False, f"Not undone. {exc}")
    if there != made:
        return E.Result(False, "Not undone. The voice reaches setting was changed since, so the desk will not put the "
                               "old one over it.")
    try:
        expect = VR.modes_of(_parse(old)) if old is not None else {}
    except E.EditError as exc:
        return E.Result(False, f"Not undone. {exc}")
    before_mode, after_mode = str(last.get("after") or VR.WINDOW), str(last.get("before") or VR.WINDOW)
    return _write(paths, profile, there, old, expect, "undo of: " + str(last.get("what")), now, before_mode,
                  after_mode, undoes=str(last["id"]), who=str(last.get("name") or profile))
