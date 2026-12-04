"""Simba's voice through the desk's own voice Python: <text file> <out file> <voice> <effect>.

The desk has always spoken Simba with simba_tts.py from this repository, but on the tax project's Python and with the
tax project's copy of the Kokoro model (agents.toml `command`). This wrapper is the repository-only way (portability
brief 2026-11-25, JOB 1): run it with ~/.voice_desk/voice-env/bin/python (scripts/voices/make_env.sh) and it runs the
very same simba_tts.py, with the model files from voice_copies.kokoro_dir() unless SIMBA_KOKORO_DIR already says
where they are. Same voice, same effect, same file types; nothing else changes.
"""
import os
import runpy
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
import voice_copies  # noqa: E402

if not os.environ.get("SIMBA_KOKORO_DIR"):
    found = voice_copies.kokoro_dir()
    if found:
        os.environ["SIMBA_KOKORO_DIR"] = str(found)
sys.argv[0] = str(REPO / "simba_tts.py")
runpy.run_path(str(REPO / "simba_tts.py"), run_name="__main__")
