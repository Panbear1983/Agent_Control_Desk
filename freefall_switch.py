"""Freefall's Live mode by voice (Peter 2026-12-17): "Freefall on" / "Freefall off".

Freefall (~/GitHub/freefall) is a separate voice + screen agent. Its Live mode listens all the time, so
Peter wants to switch it from this always-on listener. The phrase is a command for this listener only:
it is never sent to an agent.

How: Freefall's brain has an owner-only control socket (~/.freefall/control-<port>.sock, JSON lines). Its
`live` op presses the app's own Live switch, so the app's checks (consent, mic) still apply, and answers
{"value": {"live": bool, "changed": bool, "error"?: str}}. Nothing else is sent and no key is involved.

    phrase("Freefall on.")      -> True
    phrase("free fall live off") -> False
    phrase("Freefall said hi")  -> None
    switch(True)                -> (True, "Freefall live on.")
"""
from __future__ import annotations

import json
import re
import socket
from pathlib import Path
from typing import Optional

import settings as S
import stt

# "freefall on", "free fall off", "freefall live on", "turn freefall live mode off please".
# ON is strict (it starts streaming the mic to Freefall's Live model, so a mis-hearing must not switch it on).
# OFF is tolerant (Peter 2026-12-17, brief 5): whisper wrote his "Freefall off" as "Free for off.", "We fall off."
# and "freefall of"; turning Live off by mistake costs nothing.
_ON = re.compile(r"^(?:turn\s+)?free\s?fall(?:\s+live(?:\s+mode)?)?\s+on(?:\s+please)?$")
_OFF_WORD = r"(?:free\s?fall|free\s?for|free\s?full|free\s?foul|free\s?far|we\s?fall|three\s?fall|tree\s?fall)"
_OFF = re.compile(rf"^(?:turn\s+)?{_OFF_WORD}(?:\s+live(?:\s+mode)?)?\s+(?:off|of)(?:\s+please)?$")


def phrase(text: str) -> Optional[bool]:
    """True for an "on" phrase, False for "off", None for anything else (a whole-sentence match only)."""
    norm = " ".join(stt.normalize((text or "").replace("-", "")).split())
    if _ON.match(norm):
        return True
    if _OFF.match(norm):
        return False
    return None


# A pause in "Freefall, off." makes the listener hear two sentences: "Freefall." then "Off." (measured 2026-12-17).
# The bare name is remembered for SPLIT_SEC and a bare "off" right after it counts as the off phrase (never on).
SPLIT_SEC = 6.0
_NAME = re.compile(rf"^{_OFF_WORD}(?:\s+live(?:\s+mode)?)?$")
_BARE_OFF = re.compile(r"^(?:off|of|live off)(?:\s+please)?$")


def bare_name(text: str) -> bool:
    """The utterance is only "Freefall" (or a mis-hearing of it): the first half of a split "Freefall, off"."""
    return bool(_NAME.match(" ".join(stt.normalize((text or "").replace("-", "")).split())))


def bare_off(text: str) -> bool:
    return bool(_BARE_OFF.match(" ".join(stt.normalize(text or "").split())))


def _sockets() -> list[Path]:
    if S.FREEFALL_CONTROL_SOCK:
        return [Path(S.FREEFALL_CONTROL_SOCK).expanduser()]
    d = Path(S.FREEFALL_DIR).expanduser()
    return sorted(d.glob("control-*.sock"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []


def ask(op: dict, timeout: float = S.FREEFALL_TIMEOUT_SEC) -> dict:
    """One request on the newest Freefall control socket that answers. Raises OSError/ValueError."""
    last: Exception = FileNotFoundError("Freefall is not running (no control socket)")
    for path in _sockets():
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect(str(path))
                s.sendall(json.dumps(op).encode() + b"\n")
                buf = b""
                while not buf.endswith(b"\n"):
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
            return json.loads(buf or b"{}")
        except (OSError, ValueError) as exc:     # a stale socket from an earlier run: try the next one
            last = exc
    raise last


def switch(on: bool, request=ask) -> tuple[bool, str]:
    """Turn Freefall's Live mode on or off. (worked, the short line to say)."""
    state = "on" if on else "off"
    try:
        answer = request({"op": "live", "state": state})
    except (OSError, ValueError):
        return False, "Freefall isn't running."
    if answer.get("offline"):
        return False, "Freefall isn't connected yet."
    if "error" in answer:
        return False, "Freefall didn't switch."
    value = answer.get("value") or {}
    if bool(value.get("live")) == on:
        return True, f"Freefall live {state}."
    return False, "Freefall didn't switch. Check its menu."
