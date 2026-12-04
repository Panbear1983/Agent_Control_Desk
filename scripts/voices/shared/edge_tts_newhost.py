#!/usr/bin/env python3
"""edge-tts, but through Microsoft's current speech address.

Why this exists: on 2026-10-10 Microsoft moved Edge "Read Aloud" from
speech.platform.bing.com to api.msedgeservices.com and the old address began
answering every third-party request with 403 (rany2/edge-tts issue #490). The
edge-tts library (7.2.8) still points at the old host; its pull request #491 is
unmerged. The new host accepts the library's existing token unchanged, so the
whole fix is the WebSocket URL. Everything else (voices, rate, mp3 output) is
the library's own.

Behaviour: try the new host first; if that 403s too, retry the library's own
URL once (covers the day Microsoft flips the old host back on, or the library
ships its fix and the override becomes redundant).

Usage (same flags the edge-tts CLI takes for these three):
    edge_tts_newhost.py --voice en-US-JennyNeural --text "hi" --write-media out.mp3
    edge_tts_newhost.py --voice en-US-JennyNeural --file in.txt --write-media out.mp3 [--rate +0%]

Also importable: `from edge_tts_newhost import synth; synth(text, voice, path, rate)`.
Run with whichever Python has edge-tts installed; it shares one copy across the
Telegram bridge, the Hermes bots and the Claude Code speak hook.
"""
import argparse
import asyncio
import sys

NEW_HOST = "wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1"
OLD_HOST = "speech.platform.bing.com"


def _urls():
    import edge_tts.communicate as cm
    from edge_tts.constants import TRUSTED_CLIENT_TOKEN
    new = f"{NEW_HOST}?Ocp-Apim-Subscription-Key={TRUSTED_CLIENT_TOKEN}"
    lib = cm.WSS_URL
    # Library already moved on (fix released)? Then its URL is first choice.
    return [lib] if OLD_HOST not in lib else [new, lib]


async def _save(text, voice, path, rate):
    import edge_tts
    import edge_tts.communicate as cm
    last = None
    for url in _urls():
        cm.WSS_URL = url
        try:
            await edge_tts.Communicate(text, voice, rate=rate).save(path)
            return
        except Exception as e:  # noqa: BLE001 — any handshake/connection failure: try the other host
            last = e
    raise last


def synth(text: str, voice: str, path: str, rate: str = "+0%") -> None:
    """Blocking: write mp3 of `text` to `path`. Raises on failure."""
    asyncio.run(_save(text, voice, path, rate))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--voice", "-v", required=True)
    ap.add_argument("--text", "-t")
    ap.add_argument("--file", "-f")
    ap.add_argument("--rate", default="+0%")
    ap.add_argument("--write-media", required=True)
    a = ap.parse_args(argv)
    if a.file:
        with open(a.file, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    elif a.text is not None:
        text = a.text
    else:
        text = sys.stdin.read()
    text = text.strip()
    if not text:
        sys.exit("no text")
    synth(text, a.voice, a.write_media, a.rate)


if __name__ == "__main__":
    main()
