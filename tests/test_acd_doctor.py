"""Offline tests of acd_doctor.py (portability brief 2026-11-25, JOB 1 step 1): a throw-away home folder stands in for
Peter's Mac. Nothing here reads his real Hermes, Claude or Gemini files, and the doctor must never write anything.

    .venv/bin/python -m unittest tests.test_acd_doctor -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401

import acd_doctor as D  # noqa: E402
import agents  # noqa: E402

ORCH_CONFIG = """model: x
tts:
  provider: jarvis_local
  edge:
    voice: en-US-JennyNeural
  providers:
    natural:
      type: command
      command: {home}/.hermes/scripts/tts_natural.sh {{input_path}} {{output_path}} {{voice}}
    jarvis_local:   # a comment after the name, as in the real file
      type: command
      command: {home}/.hermes/profiles/orchestrator/scripts/tts_jarvis_local.sh {{input_path}} {{output_path}} {{voice}}
      voice: am_puck
voice:
  auto_tts: true
"""
KYLIE_CONFIG = """tts:
  provider: edge
  edge:
    voice: en-US-AvaNeural
"""
TOML = """[shared]
greetings = ["hello"]

[agents.claude]
target = "claude"
display = "Claude"
names = ["claude"]
voice = "af_heart"

[agents.jarvis]
profile = "orchestrator"
display = "Jarvis"
names = ["jarvis"]
voice = "am_puck"
command = ["/bin/bash", "{home}/.hermes/profiles/orchestrator/scripts/tts_jarvis_local.sh"]

[agents.kylie]
profile = "assistant"
display = "Kylie"
names = ["kylie"]
voice = "en-US-AvaNeural"
"""


class Home:
    """A fake Mac where everything the voice needs is present (optional things can be added)."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        h = self.h = Path(self.tmp.name)
        exe = ["bin/hermes", "bin/herdr", "bin/ffmpeg", "bin/afplay", "bin/whisper-server", "bin/git", "venv/bin/python",
               ".local/share/claude-voice/venv/bin/python", "py/bin/python3"]
        files = [".local/share/whisper-models/ggml-small.bin", ".local/share/claude-voice/kokoro-v1.0.onnx",
                 ".local/share/claude-voice/voices-v1.0.bin", ".claude/hooks/kokoro_say.py",
                 ".claude/hooks/speak-response.sh", ".claude/hooks/speak-natural.py", ".claude/hooks/kokoro_speak.py",
                 ".claude/voice-defaults.conf", ".local/bin/edge_tts_newhost.py",
                 "py/lib/python3.11/site-packages/edge_tts/__init__.py", ".hermes/scripts/tts_natural.sh",
                 ".hermes/profiles/orchestrator/scripts/tts_jarvis_local.sh",
                 "Library/LaunchAgents/com.peter.voice-desk-listener.plist"]
        for f in exe + files:
            p = h / f
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x\n")
            if f in exe:
                p.chmod(0o755)
        (h / ".voice_desk").mkdir()
        (h / ".hermes/backups/local-patches").mkdir(parents=True)       # empty: the repo copy is used
        (h / ".hermes/hermes-agent").mkdir()
        (h / ".claude/settings.json").write_text('{"hooks": {"Stop": [{"command": "~/.claude/hooks/speak-response.sh"}]}}')
        for prof, text in (("orchestrator", ORCH_CONFIG), ("assistant", KYLIE_CONFIG)):
            (h / f".hermes/profiles/{prof}").mkdir(parents=True, exist_ok=True)
            (h / f".hermes/profiles/{prof}/config.yaml").write_text(text.format(home=h))
        self.toml = h / "agents.toml"
        self.toml.write_text(TOML.format(home=h))
        b = h / "bin"
        self.w = D.Where(home=h, state=h / ".voice_desk", hermes_home=h / ".hermes", agents_toml=self.toml,
                         venv=h / "venv", hermes_bin=b / "hermes", herdr_bin=b / "herdr",
                         launch_agents=h / "Library/LaunchAgents", voicelock=h / "VoiceLock",
                         edge_pythons=(str(h / "py/bin/python3"),),
                         tools={"ffmpeg": str(b / "ffmpeg"), "afplay": str(b / "afplay"),
                                "whisper-server": str(b / "whisper-server"), "git": str(b / "git")})
        env = {"HOME": str(h), "VOICE_DESK_STATE": str(h / ".voice_desk"), "VOICE_DESK_VOICELOCK_DIR": str(h / "VoiceLock")}
        self.patches = [mock.patch.dict(os.environ, env),
                        mock.patch.object(agents, "KOKORO_COMMAND", (str(h / ".local/share/claude-voice/venv/bin/python"),
                                                                     str(h / ".claude/hooks/kokoro_say.py")))]
        for p in self.patches:
            p.start()
        for k in ("VOICE_DESK_KOKORO_PY", "VOICE_DESK_KOKORO_DIR", "VOICE_DESK_VOICE_ENV"):
            os.environ.pop(k, None)

    def files(self):
        return sorted(str(p) for p in self.h.rglob("*"))

    def close(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()


class Doctor(unittest.TestCase):
    def setUp(self):
        self.home = Home()
        self.addCleanup(self.home.close)
        D._light_cache.clear()

    def items(self, light=True):
        return D.collect(self.home.w, light=light)

    def find(self, items, words):
        return [i for i in items if words in i.name]

    def test_everything_present_is_green_and_says_how_many(self):
        items = self.items()
        self.assertEqual([i for i in items if i.bad], [])
        ok, label, _ = D.light(self.home.w)
        self.assertIs(ok, True)
        self.assertRegex(label, r"voice needs: all \d+ present")

    def test_a_missing_program_is_red_and_named(self):
        (self.home.h / "bin/herdr").unlink()
        bad = [i for i in self.items() if i.bad]
        self.assertEqual([i.name for i in bad], ["herdr (the agents' windows)"])
        ok, label, detail = D.light(self.home.w)
        self.assertIs(ok, False)
        self.assertIn("1 missing", label)
        self.assertIn("herdr", detail)

    def test_an_agents_script_and_its_hidden_needs_are_checked(self):
        (self.home.h / ".claude/hooks/kokoro_say.py").unlink()          # Jarvis's original loads it, Claude runs it
        bad = {(i.group, i.name.strip()) for i in self.items() if i.bad}
        self.assertIn(("Agent: Jarvis", "Claude's Kokoro script"), bad)
        self.assertIn(("Agent: Claude", "kokoro_say.py"), bad)

    def test_the_telegram_voice_script_is_read_from_the_profile_even_with_a_comment_after_its_name(self):
        provider, command = D.tts_command(ORCH_CONFIG.format(home="/h"))
        self.assertEqual(provider, "jarvis_local")
        self.assertIn("tts_jarvis_local.sh", command)
        self.assertEqual(D.tts_command(KYLIE_CONFIG), ("edge", ""))
        (self.home.h / ".hermes/profiles/orchestrator/scripts/tts_jarvis_local.sh").unlink()
        names = [i.name.strip() for i in self.items() if i.bad and i.group == "Agent: Jarvis"]
        self.assertIn("its own voice for Telegram and its window (jarvis_local)", names)

    def test_optional_things_absent_say_not_installed_in_words_and_are_never_green_or_red(self):
        items = self.items()
        team = self.find(items, "Team Room members")[0]
        self.assertEqual((team.state, team.needed, team.bad), (D.NOT_INSTALLED, False, False))
        simba = self.find(items, "panbear-daily")[0]
        self.assertEqual(simba.state, D.NOT_INSTALLED)
        text = D.render(items, color=False)
        self.assertIn("Team Room members (members.json)", text)
        self.assertIn("not installed", text)
        self.assertNotIn("✓ Team Room", text)

    def test_optional_things_present_are_green(self):
        team = self.home.h / "GitHub/Team_Room"
        team.mkdir(parents=True)
        (team / "members.json").write_text("{}")
        self.assertEqual(self.find(self.items(), "Team Room members")[0].state, D.PRESENT)

    def test_an_empty_patch_backup_folder_uses_the_repo_copy_and_says_so(self):
        item = self.find(self.items(), "local patches to Hermes")[0]
        self.assertEqual(item.state, D.PRESENT)
        self.assertIn("docs/hermes-patches", item.where)
        self.assertIn("repository's copy", item.note)

    def test_a_missing_voice_patch_is_red_a_missing_vault_patch_is_not(self):
        items = self.items(light=False)                                  # the fake Hermes has none of them
        by_id = {i.name.strip().replace("patch ", ""): i for i in items if i.name.strip().startswith("patch ")}
        self.assertTrue(by_id["voice-rearm-after-stop"].bad)
        self.assertTrue(by_id["terminal-voice-switch"].bad)
        self.assertEqual(by_id["agent-vault"].state, D.MISSING)
        self.assertFalse(by_id["agent-vault"].bad)

    def test_the_desks_voice_env_is_needed_only_once_esther_or_simba_uses_the_copy(self):
        item = self.find(self.items(), "own voice Python")[0]
        self.assertEqual((item.state, item.bad), ("not made yet", False))
        (self.home.h / ".voice_desk/voice_copies.json").write_text('{"repo_copy": {"esther": "2026-12-04 21:00"}}')
        item = self.find(self.items(), "own voice Python")[0]
        self.assertTrue(item.bad)

    def test_the_doctor_writes_nothing(self):
        before = self.home.files()
        D.collect(self.home.w, light=False)
        D.render(D.collect(self.home.w), color=False)
        D.light(self.home.w)
        self.assertEqual(self.home.files(), before)

    def test_a_missing_state_folder_is_reported_not_created(self):
        (self.home.h / ".voice_desk").rmdir()
        bad = [i.name for i in self.items() if i.bad]
        self.assertIn("the desk's state folder", bad)
        self.assertFalse((self.home.h / ".voice_desk").exists())


if __name__ == "__main__":
    unittest.main()
