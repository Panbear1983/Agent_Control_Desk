"""Offline tests of voice_copies.py and the repository's copies of the agents' speaking scripts (portability brief
2026-11-25, JOB 1 steps 2-3). Fakes only: a fake voice lock, a fake Kokoro, a fake shared speaker. Nothing is played,
no real agent is switched, and Peter's real ~/.voice_desk is never read or written.

    .venv/bin/python -m unittest tests.test_voice_copies -v
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401

import agents  # noqa: E402
import voice_copies as VC  # noqa: E402
import voices  # noqa: E402
import voicescripts  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt "
OGG = b"OggS\x00\x02" + b"\x00" * 20


def jarvis() -> agents.Agent:
    return agents._agent("jarvis", {"profile": "orchestrator", "display": "Jarvis", "voice": "am_puck",
                                    "command": ["/bin/bash", "/original/tts_jarvis_local.sh"]})


def wanna() -> agents.Agent:
    return agents._agent("wanna_buffet", {"profile": "wanna-buffet", "display": "Wanna Buffet", "voice": "am_santa"})


class World(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = Path(self.tmp.name)
        self.lock_dir = self.t / "VoiceLock"
        self.lock_dir.mkdir()
        env = mock.patch.dict(os.environ, {"VOICE_DESK_STATE": str(self.t / "state"),
                                           "VOICE_DESK_VOICELOCK_DIR": str(self.lock_dir)})
        env.start()
        self.addCleanup(env.stop)

    def open_lock(self, minutes=10):
        (self.lock_dir / "unlocked_until").write_text(str(time.time() + minutes * 60))

    def passing_test(self, key):
        return VC.TestResult(key, True, "wav", "wav", "both made wav")


class Switch(World):
    def test_no_switch_file_means_every_agent_uses_its_original(self):
        self.assertEqual(VC.read_switches(), {})
        self.assertEqual(voices.resolve(jarvis()).command, ("/bin/bash", "/original/tts_jarvis_local.sh"))
        self.assertEqual(voices.resolve(wanna()).command, agents.KOKORO_COMMAND)

    def test_a_broken_switch_file_means_originals_too(self):
        VC.switch_path().parent.mkdir(parents=True)
        VC.switch_path().write_text("{half")
        self.assertEqual(voices.resolve(jarvis()).command, ("/bin/bash", "/original/tts_jarvis_local.sh"))

    def test_lock_closed_refuses_and_writes_nothing(self):
        ok, msg = VC.switch("jarvis", True, test=self.passing_test)
        self.assertFalse(ok)
        self.assertIn("voice lock is closed", msg)
        self.assertFalse(VC.switch_path().exists())

    def test_an_expired_unlock_counts_as_closed(self):
        self.open_lock(minutes=-1)
        self.assertFalse(VC.lock_open())
        self.assertFalse(VC.switch("jarvis", True, test=self.passing_test)[0])

    def test_on_with_the_lock_open_switches_exactly_one_agent(self):
        self.open_lock()
        with mock.patch.object(VC, "problems", return_value=[]):
            ok, msg = VC.switch("jarvis", True, test=self.passing_test)
        self.assertTrue(ok, msg)
        self.assertEqual(list(VC.read_switches()), ["jarvis"])
        self.assertEqual(voices.resolve(jarvis()).command, VC.COPIES["jarvis"].command())
        self.assertEqual(voices.resolve(wanna()).command, agents.KOKORO_COMMAND)       # the others are untouched
        self.assertTrue(str(REPO / "scripts/voices/jarvis/tts_jarvis_local.sh") in voices.resolve(jarvis()).command)

    def test_off_goes_back_to_the_original_and_keeps_the_others(self):
        self.open_lock()
        with mock.patch.object(VC, "problems", return_value=[]):
            VC.switch("jarvis", True, test=self.passing_test)
            VC.switch("wanna_buffet", True, test=self.passing_test)
        ok, _ = VC.switch("jarvis", False)
        self.assertTrue(ok)
        self.assertEqual(list(VC.read_switches()), ["wanna_buffet"])
        self.assertEqual(voices.resolve(jarvis()).command, ("/bin/bash", "/original/tts_jarvis_local.sh"))

    def test_a_failed_silent_test_refuses(self):
        self.open_lock()
        bad = lambda k: VC.TestResult(k, False, "wav", "", "the repo copy made no audio (exit 1)")  # noqa: E731
        with mock.patch.object(VC, "problems", return_value=[]):
            ok, msg = VC.switch("esther", True, test=bad)
        self.assertFalse(ok)
        self.assertIn("silent test failed", msg)
        self.assertEqual(VC.read_switches(), {})

    def test_a_copy_that_is_not_ready_refuses_before_any_test(self):
        self.open_lock()
        ran = []
        with mock.patch.object(VC, "problems", return_value=["the voice Python is missing"]):
            ok, msg = VC.switch("esther", True, test=lambda k: ran.append(k) or self.passing_test(k))
        self.assertFalse(ok)
        self.assertIn("not ready", msg)
        self.assertEqual(ran, [])

    def test_unknown_agent_is_refused(self):
        self.open_lock()
        ok, msg = VC.switch("kylie", True, test=self.passing_test)
        self.assertFalse(ok)
        self.assertIn("no repo copy for kylie", msg)

    def test_command_line_on_needs_exactly_one_agent(self):
        self.assertEqual(VC.main(["voice_copies", "on"]), 2)
        self.assertEqual(VC.main(["voice_copies", "on", "jarvis", "esther"]), 2)


class SilentTest(World):
    def runner(self, original_bytes, copy_bytes):
        calls = []

        def run(words, extra, timeout):
            calls.append((words, extra))
            data = copy_bytes if "ESTHER_VOICE_SERVICE" in extra else original_bytes
            if data is not None:
                Path(words[-2] if words[-1] in ("am_puck",) else words[-2]).write_bytes(data)
            return 0 if data else 1
        return run, calls

    def entry(self):
        return mock.patch.object(VC, "agent_entry", return_value=(("/bin/bash", "/orig.sh"), "am_puck", None))

    def test_same_type_passes_and_nothing_is_played(self):
        run, calls = self.runner(WAV, WAV)
        with self.entry():
            r = VC.silent_test("jarvis", runner=run, out_dir=self.t / "out")
        self.assertTrue(r.ok, r.detail)
        self.assertEqual((r.original, r.copy), ("wav", "wav"))
        self.assertFalse(any("afplay" in " ".join(w) for w, _ in calls))
        self.assertEqual(calls[1][1], {"ESTHER_VOICE_SERVICE": "off"})       # no voice service left running
        self.assertEqual(calls[1][0][:2], list(VC.COPIES["jarvis"].command()))

    def test_different_type_fails(self):
        run, _ = self.runner(WAV, OGG)
        with self.entry():
            r = VC.silent_test("jarvis", runner=run, out_dir=self.t / "out")
        self.assertFalse(r.ok)
        self.assertIn("different file types", r.detail)

    def test_copy_making_nothing_fails(self):
        run, _ = self.runner(WAV, None)
        with self.entry():
            r = VC.silent_test("jarvis", runner=run, out_dir=self.t / "out")
        self.assertFalse(r.ok)
        self.assertIn("repo copy made no audio", r.detail)

    def test_audio_type_reads_the_first_bytes(self):
        p = self.t / "a"
        for data, kind in ((WAV, "wav"), (OGG, "ogg"), (b"ID3\x04", "mp3"), (b"", ""), (b"hello", "")):
            p.write_bytes(data)
            self.assertEqual(VC.audio_type(p), kind)
        self.assertEqual(VC.audio_type(self.t / "none"), "")

    def test_a_piped_wav_with_a_placeholder_length_is_measured_by_its_size(self):
        import struct
        import wave
        p = self.t / "piped.wav"
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes(b"\x00\x00" * 48000)                    # one second
        data = bytearray(p.read_bytes())
        data[40:44] = struct.pack("<I", 0xFFFFFFFF)               # what ffmpeg writes when it cannot seek back
        p.write_bytes(bytes(data))
        self.assertEqual(VC.wav_seconds(p), 1.0)


class TheCopies(World):
    def test_every_copy_file_is_in_the_repository(self):
        for c in VC.COPIES.values():
            for f in c.files:
                self.assertTrue((REPO / f).is_file(), f)

    def test_no_copy_names_a_real_home_folder(self):
        for p in (REPO / "scripts/voices").rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                self.assertNotIn("/Users/", p.read_text(encoding="utf-8", errors="replace"), p)

    def test_the_copies_keep_the_shared_speaker_mark(self):
        # the desk offers the whole voice bank only to scripts with this mark (voicescripts.speaker_problem)
        for f in ("scripts/voices/jarvis/tts_jarvis_local.sh", "scripts/voices/esther/esther_tts.py"):
            self.assertIn(voicescripts.MARK, (REPO / f).read_text(encoding="utf-8"), f)

    def test_kokoro_dir_never_uses_the_tax_project(self):
        self.assertFalse(any("Peter_Tax" in str(d) for d in VC.kokoro_dirs()))

    def test_kokoro_dir_finds_the_first_folder_with_both_files(self):
        d = self.t / "state/kokoro"
        d.mkdir(parents=True)
        (d / "kokoro-v1.0.onnx").write_text("m")
        self.assertNotEqual(VC.kokoro_dir(), d)                   # one file is not enough
        (d / "voices-v1.0.bin").write_text("v")
        with mock.patch.dict(os.environ, {"VOICE_DESK_KOKORO_DIR": str(self.t / "nowhere")}):
            self.assertEqual(VC.kokoro_dir(), d)


def fake_exe(path: Path, body: str) -> Path:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)
    return path


class JarvisCopyRuns(World):
    """The copied shell script itself, run with a fake Kokoro and a fake shared speaker."""

    def run_copy(self, text, voice, **env):
        txt, out = self.t / "line.txt", self.t / "out.wav"
        txt.write_text(text, encoding="utf-8")
        if out.exists():
            out.unlink()
        e = {**os.environ, "JARVIS_TTS_LOG": str(self.t / "jarvis.log"), "JARVIS_TTS_SPEED": "1.0", **env}
        r = subprocess.run(["/bin/bash", str(REPO / "scripts/voices/jarvis/tts_jarvis_local.sh"), str(txt), str(out), voice],
                           capture_output=True, env=e, timeout=30)
        return r.returncode, (out.read_bytes() if out.exists() else b"")

    def test_his_own_kokoro_voice_goes_through_the_repo_copy_of_kokoro_say(self):
        kpy = fake_exe(self.t / "kpy", 'case "$1" in */scripts/voices/kokoro/kokoro_say.py) printf "KOKORO:%s" "$4" > "$3";; *) exit 9;; esac\n')
        rc, data = self.run_copy("Good evening, Peter.", "am_puck", VOICE_DESK_KOKORO_PY=str(kpy))
        self.assertEqual((rc, data), (0, b"KOKORO:am_puck"))

    def test_another_bank_voice_goes_to_the_shared_speaker_never_puck(self):
        spy = fake_exe(self.t / "spy", 'printf "SHARED:%s" "$4" > "$3"\n')
        sa = self.t / "speak_any.py"
        sa.write_text("")
        kpy = fake_exe(self.t / "kpy", 'printf "PUCK" > "$3"\n')
        rc, data = self.run_copy("Good evening.", "en-US-AvaNeural", VOICE_DESK_SPEAK_PY=str(spy),
                                 VOICE_DESK_SPEAK_ANY=str(sa), VOICE_DESK_KOKORO_PY=str(kpy))
        self.assertEqual((rc, data), (0, b"SHARED:en-US-AvaNeural"))

    def test_a_chinese_line_stays_silent(self):
        kpy = fake_exe(self.t / "kpy", 'printf "X" > "$3"\n')
        rc, data = self.run_copy("晚安，彼得。今天的工作都完成了。", "am_puck", VOICE_DESK_KOKORO_PY=str(kpy))
        self.assertEqual((rc, data), (1, b""))

    def test_a_failing_kokoro_stays_silent(self):
        kpy = fake_exe(self.t / "kpy", "exit 1\n")
        rc, data = self.run_copy("Good evening.", "am_puck", VOICE_DESK_KOKORO_PY=str(kpy))
        self.assertEqual((rc, data), (1, b""))


class EstherCopyRuns(World):
    """Esther's copied script with the desk's own Python, without Kokoro: a voice that is not hers goes to the shared
    speaker; her own voice with no model files makes nothing (silent), and never starts a service in the test."""

    def run_copy(self, voice, **env):
        txt, out = self.t / "line.txt", self.t / "out.wav"
        txt.write_text("Your refund is one hundred dollars.", encoding="utf-8")
        e = {**os.environ, "ESTHER_VOICE_SERVICE": "off", "VOICE_DESK_KOKORO_DIR": str(self.t / "no-model"),
             "HOME": str(self.t), **env}
        r = subprocess.run([sys.executable, str(REPO / "scripts/voices/esther/esther_tts.py"), str(txt), str(out), voice],
                           capture_output=True, env=e, timeout=60)
        return r.returncode, (out.read_bytes() if out.exists() else b"")

    def test_a_voice_that_is_not_hers_goes_to_the_shared_speaker(self):
        spy = fake_exe(self.t / "spy", 'printf "SHARED:%s" "$4" > "$3"\n')
        rc, data = self.run_copy("en-US-AvaNeural", VOICE_DESK_SPEAK_PY=str(spy), VOICE_DESK_SPEAK_ANY="/dev/null")
        self.assertEqual((rc, data), (0, b"SHARED:en-US-AvaNeural"))

    def test_her_own_voice_without_model_files_makes_nothing(self):
        rc, data = self.run_copy("alloy")
        self.assertNotEqual(rc, 0)
        self.assertEqual(data, b"")

    def test_her_voice_table_is_the_same_as_the_tax_projects(self):
        sys.path.insert(0, str(REPO / "scripts/voices/esther"))
        try:
            import esther_voice
        finally:
            sys.path.pop(0)
        self.assertEqual(esther_voice.DEFAULT_VOICE, "alloy")
        self.assertEqual(esther_voice.resolve("af_alloy"), "alloy")
        self.assertIsNone(esther_voice.resolve("en-US-AvaNeural"))


if __name__ == "__main__":
    unittest.main()
