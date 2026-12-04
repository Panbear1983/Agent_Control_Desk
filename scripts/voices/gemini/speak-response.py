#!/Library/Frameworks/Python.framework/Versions/3.11/bin/python3
"""
speak-response.py — Antigravity Global Natural Voice Response System.

Applies globally across all interactive Antigravity sessions.
Uses high-fidelity Microsoft Neural voices via edge-tts. Since 2026-11-09 (Voice Desk step 5) the voices are
Gemini's own, set in Voice Desk's panel (agents.toml [agents.gemini]) and written by Voice Desk into
voice-defaults.conf beside this file (NEURAL_VOICE_EN / NEURAL_VOICE_ZH), read before every reply. Without that
file, or with a value that is not an Edge voice name, the old defaults stay:
  - English: en-US-JennyNeural (Soft, Natural, Conversational)
  - Chinese: zh-TW-HsiaoChenNeural (Taiwan Gentle & Warm Neural)
Guarantees:
  1. Full speech output: reads the ENTIRE response without truncation.
  2. Background batch isolation: automatically ignores unmanned/background research loop JSON outputs.
  3. No overlapping: terminates prior playback before speaking.
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

VOICE_DIR = Path.home() / ".gemini/config/hooks/audio_cache"
VOICE_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = Path.home() / ".gemini/config/hooks/voice.log"

VOICE_EN = "en-US-JennyNeural"          # defaults when voice-defaults.conf is missing or unreadable
VOICE_ZH = "zh-TW-HsiaoChenNeural"
VOICE_CONF = Path.home() / ".gemini/config/hooks/voice-defaults.conf"
_EDGE_VOICE = re.compile(r"^(en|zh)-[A-Z]{2}-[A-Za-z]+Neural$")
# voice-desk: any bank voice (shared speaker), 2026-11-18 (Peter: "yes" to the full voice list for every agent). A Microsoft
# voice is made below exactly as before. Any other English voice in the bank (a Kokoro voice such as af_heart or
# bm_george) is made by Voice Desk's shared speaker (speak_any.py), exactly that voice. No fallback: if the voice
# cannot be made the reply stays silent (the Mac voice is never used any more), and a voice line in
# voice-defaults.conf that names no usable voice means silent, not the default above.
_KOKORO_VOICE = re.compile(r"^[ab][fm]_[a-z]+$")
SPEAK_ANY = os.environ.get("VOICE_DESK_SPEAK_ANY") or str(Path.home() / "GitHub/Agent_Control_Desk/speak_any.py")
SPEAK_PY = os.environ.get("VOICE_DESK_SPEAK_PY") or str(Path.home() / "GitHub/Agent_Control_Desk/.venv/bin/python")
PYTHON_BIN = "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3"
if not Path(PYTHON_BIN).exists():
    PYTHON_BIN = sys.executable


def log(msg: str) -> None:
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{msg}\n")
    except Exception:
        pass


def gemini_voices() -> tuple:
    """(English, Mandarin) Edge voice for this reply: Voice Desk's voice-defaults.conf, else the defaults above.
    The file is KEY="value" lines; only an Edge voice of the right language is taken."""
    en, zh = VOICE_EN, VOICE_ZH
    try:
        text = VOICE_CONF.read_text(encoding="utf-8")
    except OSError:
        return en, zh
    for line in text.splitlines():
        m = re.match(r"""^(NEURAL_VOICE_EN|NEURAL_VOICE_ZH)=["']?([^"'\s#]*)["']?""", line.strip())
        if not m:
            continue
        v = _EDGE_VOICE.match(m.group(2))
        if m.group(1) == "NEURAL_VOICE_EN":
            en = m.group(2) if (v and v.group(1) == "en") or _KOKORO_VOICE.match(m.group(2)) else ""
        elif m.group(1) == "NEURAL_VOICE_ZH":
            zh = m.group(2) if v and v.group(1) == "zh" else ""
    return en, zh


def clean_markdown_for_speech(text: str) -> str:
    """Clean markdown formatting for clean, natural speech without cutting off content."""
    # Remove code blocks
    cleaned = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    # Remove markdown tables formatting lines like |---|---|
    cleaned = re.sub(r"\|[-:\s|]+\|", " ", cleaned)
    # Replace table column dividers with spaces or commas
    cleaned = re.sub(r"\|", " ", cleaned)
    # Remove markdown links [text](url) -> text
    cleaned = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", cleaned)
    # Remove images
    cleaned = re.sub(r"!\[.*?\]\(.*?\)", " ", cleaned)
    # Strip markdown headers (e.g., "### Title" -> "Title.")
    cleaned = re.sub(r"^\s*#{1,6}\s+(.+)$", r"\1.", cleaned, flags=re.MULTILINE)
    # Convert bullet points into natural clauses
    cleaned = re.sub(r"^\s*[-*+]\s+", "", cleaned, flags=re.MULTILINE)
    # Remove inline code marks and formatting characters
    cleaned = re.sub(r"[`*_~#>]", " ", cleaned)
    # Remove HTML tags
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    # Remove decorative symbols and emojis
    cleaned = re.sub(r"[✓✔❌⚠️●■▶•—–]", " ", cleaned)
    # Clean up repeated punctuation
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    # Collapse whitespace into single spaces
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    return cleaned


def is_predominantly_chinese(text: str) -> bool:
    """Calculate whether Chinese or English occupies more of the text totality."""
    zh_count = len(re.findall(r"[\u4e00-\u9fff]", text))
    en_count = len(re.findall(r"[A-Za-z]", text))
    return zh_count >= en_count


def stop_prior_speech() -> None:
    """Kill any running speech synthesizer or audio player so responses never overlap.
    Not while the Voice Desk speech queue is on (2026-11-09): `killall afplay` would also cut off what
    Jarvis, Kylie or Claude are saying; Gemini's reply waits its turn in the queue instead."""
    if queue_player():
        return
    try:
        subprocess.run(["killall", "afplay"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["killall", "say"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def voice_desk_state() -> Path:
    return Path(os.environ.get("VOICE_DESK_STATE") or (Path.home() / ".voice_desk"))


def queue_player():
    """Voice Desk step 4: join the speech queue ("the train station", ~/GitHub/Agent_Control_Desk/speechq.py).
    ~/bin/afplay is its stand-in: it waits its turn, plays with the real afplay, and falls back to it if Voice
    Desk is missing. Returns its path, or None when the queue is off (~/.voice_desk/speech/off exists) or the
    stand-in is not installed -- then Gemini plays straight with afplay, exactly as before."""
    stand_in = os.environ.get("VOICE_DESK_AFPLAY_STANDIN") or str(Path.home() / "bin" / "afplay")
    if (voice_desk_state() / "speech" / "off").exists() or not os.access(stand_in, os.X_OK):
        return None
    return stand_in


async def synthesize_edge_tts(text: str, voice: str, out_path: Path) -> bool:
    try:
        import edge_tts
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(str(out_path))
        return out_path.exists() and out_path.stat().st_size > 0
    except Exception as e:
        log(f"Edge-TTS failed ({e}); the reply stays silent (no stand-in voice)")
        return False


def shared_speaker(text: str, voice: str, out_path: Path) -> bool:
    """Voice Desk's shared speaker makes exactly this voice into out_path (nothing is played here)."""
    fd, tmp = tempfile.mkstemp(prefix="gemini-say-", suffix=".txt")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        r = subprocess.run([SPEAK_PY, SPEAK_ANY, tmp, str(out_path), voice], stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=240)
        if r.returncode != 0:
            log(f"Shared speaker could not make {voice} (exit {r.returncode}): "
                f"{(r.stderr or b'').decode(errors='replace').strip()[-160:]}")
        return r.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0
    except Exception as e:
        log(f"Shared speaker error for {voice}: {e}")
        return False
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def play_audio(audio_path: Path) -> None:
    stop_prior_speech()
    player = queue_player()
    if player:                                   # in the queue: the stand-in lists this voice as Gemini
        subprocess.run([player, str(audio_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env=dict(os.environ, VOICE_DESK_SPEAKER="gemini"))
        return
    subprocess.run(["afplay", str(audio_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def speak_worker(text: str, is_zh: bool, voice: str = "") -> None:
    """Detached background worker that synthesizes and plays audio (voice: picked by main(), else read here)."""
    stop_prior_speech()
    if not voice:
        en, zh = gemini_voices()
        voice = zh if is_zh else en
    h = hashlib.sha256(f"{voice}:{text}".encode("utf-8")).hexdigest()[:16]
    audio_path = VOICE_DIR / f"{h}.mp3"

    if not voice:
        log("Skipping speech: no usable voice is set for this language (silent, no stand-in voice)")
        return
    success = False
    if not audio_path.exists():
        try:
            if _EDGE_VOICE.match(voice):
                success = asyncio.run(synthesize_edge_tts(text, voice, audio_path))
            else:
                success = shared_speaker(text, voice, audio_path)
        except Exception as e:
            log(f"TTS error: {e}")
            success = False
    else:
        success = True

    if success and audio_path.exists():
        play_audio(audio_path)
    else:
        # No fallback (2026-11-18): the Mac's own voice is never used. The reply stays silent.
        log(f"Voice {voice} could not be made: the reply stays silent (no stand-in voice)")


def main() -> None:
    # Immediate stdout acknowledgment to avoid blocking Antigravity
    print(json.dumps({"decision": "stop"}))
    sys.stdout.flush()

    # Voice Desk (~/GitHub/Agent_Control_Desk) runs Gemini headless for the phone and the Mac listener and
    # speaks the answer itself, on the device that asked. It sets VOICE_DESK_LOOP=1; without this
    # check the Mac read every phone answer aloud a second time (found 2026-10-25).
    if os.environ.get("VOICE_DESK_LOOP") == "1":
        log("Skipping speech: Voice Desk turn (it speaks the answer itself)")
        return
    # Voice Desk can also type into Peter's live Gemini window in herdr (live_session.py); the flag
    # file exists while such a turn runs. Older than 15 minutes = a leftover from a crash.
    flag = Path.home() / ".voice_desk/live_turn"
    if flag.exists() and time.time() - flag.stat().st_mtime < 900:
        log("Skipping speech: Voice Desk live-window turn (it speaks the answer itself)")
        return
    # Peter switches Gemini's voice off from the Voice Desk grid (step 3/4): the marker file exists = silent.
    # Same convention as ~/.voice_desk/speech/off. See ~/GitHub/Agent_Control_Desk/docs/gemini-switch-file.md.
    if (voice_desk_state() / "gemini_voice_off").exists():
        log("Skipping speech: gemini_voice_off is set in the Voice Desk grid")
        return

    try:
        raw_input = sys.stdin.read()
        payload = json.loads(raw_input) if raw_input.strip() else {}
    except Exception as e:
        log(f"Error parsing stdin: {e}")
        payload = {}

    transcript_path_str = payload.get("transcriptPath")
    conv_id = payload.get("conversationId")

    transcript_path = None
    if transcript_path_str:
        transcript_path = Path(transcript_path_str)
    elif conv_id:
        candidate = Path.home() / f".gemini/antigravity-cli/brain/{conv_id}/.system_generated/logs/transcript.jsonl"
        if candidate.exists():
            transcript_path = candidate

    if not transcript_path or not transcript_path.exists():
        log(f"Transcript path not found: {transcript_path}")
        return

    # Extract transcript lines
    try:
        with open(transcript_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception as e:
        log(f"Error reading transcript: {e}")
        return

    # 1. Skip background batch research sessions (unmanned research loop)
    for line in lines[:8]:
        if "無人值守" in line or "批次作業" in line or "僅輸出一個 JSON 物件" in line or "這是無人值守" in line:
            log("Skipping speech: detected background research loop session")
            return

    # 2. Extract latest model text response
    last_content = ""
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            step = json.loads(line)
            if (
                step.get("source") == "MODEL"
                and step.get("type") == "PLANNER_RESPONSE"
                and step.get("content")
            ):
                last_content = str(step["content"]).strip()
                break
        except Exception:
            continue

    if not last_content:
        return

    # 3. Skip raw JSON objects/arrays (e.g. database payloads or headless command outputs)
    trimmed = last_content.strip()
    if (trimmed.startswith("{") and trimmed.endswith("}")) or (trimmed.startswith("[") and trimmed.endswith("]")):
        log(f"Skipping speech: detected raw JSON output ({trimmed[:40]}...)")
        return

    speech_text = clean_markdown_for_speech(last_content)
    if not speech_text:
        return

    is_zh = is_predominantly_chinese(speech_text)
    voice_en, voice_zh = gemini_voices()
    voice_name = voice_zh if is_zh else voice_en
    log(f"Dispatching full speech [{voice_name}] (ZH={is_zh}, chars={len(speech_text)}): {speech_text[:90]}...")

    # Spawn detached background process to synthesize & play audio
    worker_cmd = [
        PYTHON_BIN,
        "-c",
        (
            f"from pathlib import Path; "
            f"import sys; "
            f"sys.path.insert(0, '{str(Path(__file__).parent)}'); "
            f"import importlib; "
            f"mod = importlib.import_module('speak-response'); "
            f"mod.speak_worker({repr(speech_text)}, {is_zh}, {repr(voice_name)})"
        ),
    ]

    try:
        subprocess.Popen(
            worker_cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:
        log(f"Failed to spawn background speech worker: {e}")


if __name__ == "__main__":
    main()
