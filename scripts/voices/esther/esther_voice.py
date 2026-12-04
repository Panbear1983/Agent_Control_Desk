# Copy of Esther's voice module from the tax project (tax_engine/telegram/voice.py), taken 2026-12-04 for the
# Agent Control Desk's portability work (brief 2026-11-25, JOB 1). Unchanged: same voices, blends and pronunciation
# rules. The tax project keeps its own copy for Esther's Telegram bot; this one lets the desk's copy of her speaking
# script run without the tax project. Standard library only; kokoro-onnx and ffmpeg are needed only to speak.
"""Esther's voice. Every reply the bot sends as text can also go out as a spoken voice message.

Two parts, kept apart on purpose:

  speakable(text)   pure function. Turns a written reply into words a speech engine reads correctly.
                    It may change how a figure is PRONOUNCED, never what the figure IS. A raw speech
                    engine reads "-$100.38" as "dollar one hundred point three eight": the minus sign
                    is simply gone, and a loss is heard as a gain. That is the class of error this
                    system exists to prevent, so money, signs, form numbers, dates and masked
                    identifiers are all rewritten here, deterministically, and tested in test_units.py.

  Voice             loads the local Kokoro model once and turns speakable text into an OGG/Opus clip
                    held in memory. ffmpeg is fed through pipes, so a spoken tax answer never touches
                    the disk.

The speech engine runs entirely on this Mac. No reply text is sent to any speech service.
A voice failure must never cost the user the text answer: callers send text first, voice second.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

# Esther's voices, by the name the user types after /voice. A plain string is a voice shipped in the Kokoro
# voices file (af_ = American female, bf_ = British female). A tuple is a BLEND: the two most natural voices
# (heart, bella) sit fairly high, so the "deep" ones mix in a share of a male voice, which lowers and thickens
# the tone while it still reads as a woman. Measured median pitch on one test sentence, 2026-09-21:
# heart 192 Hz, bella 203, deepheart 178, deepbella 179, kore 150, alloy 143 (a male voice: 122).
VOICES: dict[str, str | tuple[tuple[str, float], ...]] = {
    "heart": "af_heart", "bella": "af_bella", "nicole": "af_nicole", "sarah": "af_sarah", "sky": "af_sky",
    "aoede": "af_aoede", "kore": "af_kore", "nova": "af_nova", "jessica": "af_jessica", "river": "af_river",
    "alloy": "af_alloy", "emma": "bf_emma", "isabella": "bf_isabella", "alice": "bf_alice", "lily": "bf_lily",
    "deepheart": (("af_heart", 0.75), ("am_michael", 0.25)),
    "deeperheart": (("af_heart", 0.65), ("am_michael", 0.35)),
    "deepbella": (("af_bella", 0.70), ("am_michael", 0.30)),
    # The Alloy family (Peter's preferred style: low and dark). Likeness to plain alloy, 1.0 = identical:
    # nova 0.81, sky 0.66, alloynova 0.97, alloyheart 0.96, alloykore 0.94, deepalloy 0.99.
    "alloynova": (("af_alloy", 0.60), ("af_nova", 0.40)),
    "alloyheart": (("af_alloy", 0.65), ("af_heart", 0.35)),
    "alloykore": (("af_alloy", 0.60), ("af_kore", 0.40)),
    "deepalloy": (("af_alloy", 0.85), ("am_michael", 0.15)),
    # Throaty but NOT deep (Peter, 2026-09-21: "more coming from the back of her throat but not deep"). Huskiness was
    # measured as harmonics-to-noise ratio, lower = more breath and rasp: nicole 9.2 dB and river 10.5 are the
    # huskiest but sit low (160-168 Hz); jessica is husky at a normal pitch (207 Hz, 11.6 dB); bella is the
    # clearest (14.0). These mix jessica's pitch with river's and nicole's throat: smoky 190 Hz / 10.9 dB,
    # husky 182 / 11.1, velvet 179 / 11.9 (heart base, the smoothest of the three).
    "smoky": (("af_jessica", 0.50), ("af_river", 0.50)),
    "husky": (("af_jessica", 0.50), ("af_river", 0.30), ("af_nicole", 0.20)),
    "velvet": (("af_heart", 0.40), ("af_jessica", 0.30), ("af_nicole", 0.30)),
}
DEFAULT_VOICE = "alloy"          # Peter's pick, 2026-09-21: the closest to the real Esther


def resolve(name: str | None) -> str | None:
    """'Bella', 'af_bella' and 'bella' all mean bella. None when the name is not one of Esther's voices."""
    n = (name or "").strip().lower()
    if n in VOICES:
        return n
    return next((k for k, v in VOICES.items() if v == n), None)
MODEL_FILE = "kokoro-v1.0.onnx"
VOICES_FILE = "voices-v1.0.bin"
MODEL_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"

_ONES = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")


def _two(n: int) -> str:
    """0..99 in words."""
    if n < 20:
        return _ONES[n]
    t, o = divmod(n, 10)
    return _TENS[t] + ("-" + _ONES[o] if o else "")


def _form_number(digits: str) -> str:
    """IRS form numbers are read in pairs: 8949 'eighty-nine forty-nine', 1040 'ten forty', 8606 'eighty-six oh six'."""
    if len(digits) == 4:
        a, b = int(digits[:2]), int(digits[2:])
        if b == 0:
            return f"{_two(a)} hundred"
        return f"{_two(a)} {'oh ' + _ONES[b] if b < 10 else _two(b)}"
    if len(digits) == 5:                                    # 14653 -> fourteen six fifty-three
        a, m, b = int(digits[:2]), int(digits[2]), int(digits[3:])
        return f"{_two(a)} {_ONES[m]} {'oh ' + _ONES[b] if b < 10 else _two(b)}"
    return digits


# ---------------------------------------------------------------- money
_CUR_NAME = {"$": "dollars", "US$": "U S dollars", "NT$": "New Taiwan dollars",
             "USD": "U S dollars", "TWD": "New Taiwan dollars", "NTD": "New Taiwan dollars"}
_SCALE = {"k": "thousand", "m": "million", "b": "billion", "thousand": "thousand", "million": "million", "billion": "billion"}
_NUM = r"(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?"

# A sign counts only when it touches the currency symbol and nothing word-like sits before it:
# "exclusion -$1,500" is minus; "$100-$200" is a range; "- $500" was a bullet (bullets are stripped first).
_MONEY_PREFIX = re.compile(
    r"(?<![\w.])(?P<sign>[-−–+])?(?P<cur>NT\$|US\$|\$)\s?(?P<sign2>[-−–])?" + _NUM +
    r"(?P<scale>\s?(?:thousand|million|billion)\b|[kKmMbB](?![A-Za-z]))?")
_MONEY_CODE_AFTER = re.compile(r"(?<![\w.])(?P<sign>[-−–+])?" + _NUM + r"\s?(?P<cur>USD|TWD|NTD)\b")
_MONEY_CODE_BEFORE = re.compile(r"\b(?P<cur>USD|TWD|NTD)\s?(?P<sign>[-−–+])?" + _NUM)


def _say_money(m: re.Match) -> str:
    g = m.groupdict()
    sign = g.get("sign") or ""
    negative = sign in ("-", "−", "–") or bool(g.get("sign2"))
    lead = "minus " if negative else ("plus " if sign == "+" else "")
    whole = (g["int"] or "0").replace(",", "")
    dec = g.get("dec") or ""
    name = _CUR_NAME[g["cur"]]
    one = name.replace("dollars", "dollar")
    scale = (g.get("scale") or "").strip().lower()
    if scale:
        return f" {lead}{whole}{'.' + dec if dec else ''} {_SCALE[scale]} {name} "
    if len(dec) > 2:                                        # $0.0045: not cents, read the digits
        return f" {lead}{whole}.{dec} {name} "
    cents = int((dec + "00")[:2]) if dec else 0
    n = int(whole)
    if n == 0 and cents:
        return f" {lead}{cents} {'cent' if cents == 1 else 'cents'} "
    out = f"{lead}{n} {one if n == 1 else name}"
    if cents:
        out += f" and {cents} {'cent' if cents == 1 else 'cents'}"
    return f" {out} "


# ---------------------------------------------------------------- everything else
_CITATION = re.compile(r"\[[^\[\]\n]*?(?:\.(?:pdf|csv|jpe?g|png|xlsx?|numbers|txt|json|ya?ml)\b|\bp\d+)[^\[\]\n]*\]", re.I)
_URL = re.compile(r"https?://\S+")
_MASK = re.compile(r"•+(?:[-\s]?•+)*")
_BULLET = re.compile(r"^\s*(?:[-*·•▪◦]|\d{1,2}[.)])\s+", re.M)
_ISO_DATE = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_US_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")
_NOT_AMOUNT = r"(?!\.\d)(?!\s*(?:dollars?|cents?|New Taiwan|U S dollars|percent|point|thousand|million|billion)\b)"
_KNOWN_FORMS = ("8949", "8621", "8938", "3520", "1116", "2555", "4868", "8606", "8833", "8854", "8965", "5471", "8865", "14653")
_SUFFIX_WORD = {"DIV": "div", "INT": "int", "MISC": "misc", "BEN": "ben"}

# Checked one by one against the engine's own pronunciation: left alone, it says "ah-gee" for AGI,
# "fay" for FEIE, "fick" for PFIC, "etf" as a word, and "ine" for EIN.
_ACRONYMS = {"AGI": "Eh G I", "FEIE": "F E I E", "PFIC": "pee fick", "ETF": "E T F", "ETFs": "E T Fs", "EIN": "E I N",
             "ITIN": "eye tin", "QOF": "Q O F", "MFS": "M F S", "MFJ": "M F J", "FTC": "F T C", "FX": "F X",
             "NRA": "N R A", "US": "U S", "USA": "U S A", "UK": "U K"}


def _say_date(y: int, mo: int, d: int, original: str) -> str:
    if 1 <= mo <= 12 and 1 <= d <= 31 and 1900 <= y <= 2100:
        return f"{_MONTHS[mo - 1]} {d}, {y}"
    return original


def _suffix(s: str) -> str:
    s = s.upper()
    return _SUFFIX_WORD.get(s, " ".join(s))


def speakable(text: str) -> str:
    """Rewrite a written reply so a speech engine says it correctly. Never alters a figure."""
    t = text.replace(" ", " ")
    t = _CITATION.sub(" ", t)                               # [file.pdf p3] stays in the text message
    t = _URL.sub(" the link in the text message ", t)
    t = _EMOJI.sub("", t)
    t = _MASK.sub(" a hidden number ", t)
    t = _BULLET.sub("", t)                                  # before money: "- $500" must not become "minus"
    t = re.sub(r"[*`]+", "", t)
    t = re.sub(r"^#+\s*", "", t, flags=re.M)
    t = re.sub(r"(?<=\w)_(?=\w)", " ", t)

    t = _ISO_DATE.sub(lambda m: _say_date(int(m[1]), int(m[2]), int(m[3]), m[0]), t)
    t = _US_DATE.sub(lambda m: _say_date(int(m[3]), int(m[1]), int(m[2]), m[0]), t)

    t = _MONEY_PREFIX.sub(_say_money, t)
    t = _MONEY_CODE_AFTER.sub(_say_money, t)
    t = _MONEY_CODE_BEFORE.sub(_say_money, t)
    t = re.sub(r"(?<=dollars)\s*[-–]\s*(?=(?:minus |plus )?\d)", " to ", t)      # $100-$200

    t = re.sub(r"(?<![\w.,])[-−](?=\d)", "minus ", t)       # capital -100.38
    t = re.sub(r"(?<![\w.,])\+(?=\d)", "plus ", t)          # capital +2,162.00
    t = re.sub(r"(?<=\d)\s?%", " percent", t)
    t = re.sub(r"\b((?:19|20)\d{2})/((?:19|20)?\d{2})\b", r"\1 and \2", t)      # 2023/2024
    t = re.sub(r"\b(\d{1,3})/(\d{1,3})\b", r"\1 of \2", t)                      # 3/12 documents

    t = re.sub(r"\b1040[-\s]?(X|SR|NR|ES)\b", lambda m: "ten forty " + _suffix(m[1]), t)
    t = re.sub(r"\b1099[-\s]?(B|DIV|INT|MISC|NEC|K|R|G)\b", lambda m: "ten ninety-nine " + _suffix(m[1]), t)
    t = re.sub(r"\bW-?([2489])(?:-?(BEN))?\b", lambda m: f"W {m[1]}" + (" ben" if m[2] else ""), t)
    t = re.sub(r"\bFinCEN\s+(?:Form\s+)?114\b", "FinCEN one fourteen", t)
    t = re.sub(r"\b([Ff]orms?)\s+(\d{4,5})\b" + _NOT_AMOUNT, lambda m: f"{m[1]} {_form_number(m[2])}", t)
    t = re.sub(r"(?<![\w.,])(?<!minus )(?<!plus )(1040|1099|" + "|".join(_KNOWN_FORMS) + r")\b" + _NOT_AMOUNT, lambda m: _form_number(m[1]), t)

    t = re.sub(r"\b(" + "|".join(sorted(map(re.escape, _ACRONYMS), key=len, reverse=True)) + r")\b",
               lambda m: _ACRONYMS[m[1]], t)

    # Only now: "1,040 shares" kept its comma through the form-number step, so it was never read as Form 1040.
    t = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", t)           # 1,034,451 -> 1034451 (read as one number)
    t = re.sub(r"(?<=\d)\.00(?!\d)", "", t)                   # 2162.00 is 2162; "point zero zero" is noise
    t = re.sub(r"\b(\d{1,2}):(\d)(?!\d)", r"\1 to \2", t)      # a 4:1 split

    t = re.sub(r"(?<!\w)/(?=[a-z])", "slash ", t)           # /status
    t = t.replace("and/or", "and or").replace("|", " or ")
    t = re.sub(r"(?<=\w)/(?=\w)", " or ", t)
    t = re.sub(r"\s[—–]\s*(?=[.,;:)\n]|$)", " not available", t, flags=re.M)     # usd(None) prints a lone dash
    t = re.sub(r"\s*[—–]\s*", ", ", t)
    t = t.replace("→", " to ").replace("≈", " about ").replace("≥", " at least ").replace("≤", " at most ")
    t = re.sub(r"~(?=\s?\d)", "about ", t)
    t = t.replace(" = ", " equals ").replace("&", " and ").replace("§", "section ").replace(" · ", ", ")
    t = t.replace(" > ", " more than ").replace(" < ", " less than ")

    lines = []
    for line in t.splitlines():
        line = line.strip()
        if not line:
            continue
        if line[-1] not in ".!?:;,":
            line += "."
        lines.append(line)
    t = " ".join(lines)
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"\s+([.,;:!?)])", r"\1", t)
    t = re.sub(r"\(\s+", "(", t)
    t = re.sub(r"([,;:])\s*([.!?])", r"\2", t)
    t = re.sub(r"([.!?])(?:\s*[.,;:])+", r"\1", t)
    return t.strip()


def clip(text: str, max_chars: int) -> str:
    """Keep whole sentences up to max_chars, and say so out loud when something was left off."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    cut = cut[:end + 1] if end > max_chars // 2 else cut
    return cut.rstrip() + " The rest is in the text message."


# ---------------------------------------------------------------- the engine
class VoiceUnavailable(RuntimeError):
    pass


class Voice:
    def __init__(self, model_dir: Path, voice: str = DEFAULT_VOICE, speed: float = 1.0, max_chars: int = 3000):
        self.model_dir = Path(model_dir)
        self.voice = resolve(voice) or DEFAULT_VOICE
        self._styles: dict = {}
        self.speed = min(max(speed, 0.7), 1.3)
        self.max_chars = max_chars
        self._kokoro = None
        self._ffmpeg = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if Path(p).exists()), None)

    def why_unavailable(self) -> str:
        """Empty string when everything needed is present; otherwise one plain sentence saying what is missing."""
        try:
            import kokoro_onnx  # noqa: F401
        except ImportError:
            return "the speech engine is not installed (pip install kokoro-onnx)"
        missing = [f for f in (MODEL_FILE, VOICES_FILE) if not (self.model_dir / f).exists()]
        if missing:
            return f"voice model files missing from {self.model_dir}: {', '.join(missing)} (download from {MODEL_URL})"
        if not self._ffmpeg:
            return "ffmpeg is not installed (brew install ffmpeg)"
        return ""

    def load(self) -> None:
        if self._kokoro is None:
            why = self.why_unavailable()
            if why:
                raise VoiceUnavailable(why)
            import warnings
            warnings.filterwarnings("ignore")
            from kokoro_onnx import Kokoro
            self._kokoro = Kokoro(str(self.model_dir / MODEL_FILE), str(self.model_dir / VOICES_FILE))

    def _style(self, key: str):
        """What Kokoro is handed for this voice: a shipped voice's name, or a blended style array (made once)."""
        spec = VOICES[key]
        if isinstance(spec, str):
            return spec
        if key not in self._styles:
            self._styles[key] = sum(self._kokoro.get_voice_style(n) * w for n, w in spec)
        return self._styles[key]

    def self_test(self) -> float:
        """Run the whole chain once (model, then ffmpeg) in THIS process's environment and return the seconds it took.
        "The model file exists" is not the same as "a clip can be made": a missing or broken ffmpeg only shows up here."""
        import time
        t0 = time.time()
        clip, _ = self.ogg("Voice check.")
        if not clip.startswith(b"OggS"):
            raise VoiceUnavailable("the test clip is not a valid OGG file")
        return time.time() - t0

    def ogg(self, reply_text: str, voice: str | None = None) -> tuple[bytes, int]:
        """Written reply in, (OGG/Opus bytes, duration in seconds) out. Nothing is written to disk."""
        self.load()
        spoken = clip(speakable(reply_text), self.max_chars)
        if not re.search(r"[A-Za-z0-9]", spoken):
            raise VoiceUnavailable("nothing speakable in this reply")
        key = resolve(voice) or self.voice
        spec = VOICES[key]
        british = (spec if isinstance(spec, str) else spec[0][0]).startswith("b")
        samples, rate = self._kokoro.create(spoken, voice=self._style(key), speed=self.speed, lang="en-gb" if british else "en-us")
        pcm = samples.astype("<f4").tobytes()
        p = subprocess.run([self._ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0",
                            "-c:a", "libopus", "-b:a", "48k", "-application", "voip", "-f", "ogg", "pipe:1"],
                           input=pcm, capture_output=True, timeout=120)
        if p.returncode != 0 or not p.stdout:
            raise VoiceUnavailable(f"ffmpeg could not encode the clip: {p.stderr.decode(errors='replace')[:200]}")
        return p.stdout, max(1, round(len(samples) / rate))
