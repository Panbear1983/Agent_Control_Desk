"""Offline tests: the desk is clone-ready (portability brief 2026-11-25, JOB 2).

    agents.example.toml   made-up agents only; a person's own agents.toml is not in git
    ./acd.sh --setup      checks the Mac, says what to install, makes a blank desk and the state folders, never
                          changes an existing setting, offers the armed switch and the desk's n key
    a fresh clone         in a throw-away folder with a throw-away HOME: setup, the blank desk, n adds a fake agent

Throw-away folders and fake programs only (a fake hermes, a fake herdr that reports no windows). The one real
program read is System Information's list of microphones (read-only). No package is downloaded: the fresh clone
borrows the Python environment these tests run in.

    .venv/bin/python -m unittest tests.test_firstrun -v
"""
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401

import acd_firstrun as F  # noqa: E402
import agents as A  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
WHEN = dt.datetime(2026, 12, 4, 12, 0, 0)
# The author's own agents' names and profiles: none may be in the example (it is made-up, for anyone who clones)
OWN_WORDS = ("Peter", "Kylie", "Jarvis", "Esther", "Simba", "Wanna Buffet", "orchestrator", "tax_angel_esther",
             "wanna-buffet", "Peter_Tax", "/Users/")
OWN_PROFILES = {"orchestrator", "assistant", "builder", "tax_angel_esther", "wanna-buffet", "simba"}


def fake_world(root: Path, *, profiles=("owl",), hermes=True, herdr=True, venv=True, mics=("Built-in Microphone",),
               system="Darwin", hermes_code=False) -> F.Mac:
    home = root / "home"
    repo = root / "repo"
    repo.mkdir(parents=True)
    shutil.copy(REPO / F.EXAMPLE, repo / F.EXAMPLE)
    for p in profiles:
        (home / ".hermes/profiles" / p).mkdir(parents=True)
    if hermes_code:
        (home / ".hermes/hermes-agent/.git").mkdir(parents=True)
    (repo / "hermes_patches.py").write_text("# stand-in\n")
    bins = root / "bin"
    bins.mkdir()
    made = {}
    for name, want in (("hermes", hermes), ("herdr", herdr)):
        if want:
            p = bins / name
            p.write_text("#!/bin/sh\nexit 0\n")
            p.chmod(0o755)
            made[name] = str(p)
    venv_dir = repo / ".venv"
    if venv:
        (venv_dir / "bin").mkdir(parents=True)
        py = venv_dir / "bin/python"               # stands in for the Python these tests run in: textual is there
        py.write_text(f"#!/bin/sh\nexec '{sys.executable}' \"$@\"\n")
        py.chmod(0o755)
    return F.Mac(home=home, repo=repo, state=home / ".voice_desk", hermes_home=home / ".hermes",
                 agents_toml=repo / "agents.toml", venv=venv_dir, hermes_bin=made.get("hermes"),
                 herdr_bin=made.get("herdr"), system=system, python=(3, 11, 9),
                 tools={"whisper-server": None, "ffmpeg": "/x/ffmpeg"},
                 audio=(lambda: None) if mics is None else (lambda: list(mics)))


class Answers:
    """Typed answers, in order; the questions asked are kept. Running out = end of input (= no)."""

    def __init__(self, *answers):
        self.left = list(answers)
        self.asked = []

    def __call__(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.left:
            raise EOFError
        return self.left.pop(0)


class FakeRunner:
    """Stands in for subprocess.run: records every command; `acd_edit.py arm` writes the armed file as the real
    one does; `hermes_patches.py check` prints what it is given."""

    def __init__(self, mac: F.Mac, check_out: str = ""):
        self.mac, self.check_out, self.calls = mac, check_out, []

    def __call__(self, argv, **kw):
        self.calls.append([str(a) for a in argv])
        if argv[-1] == "arm":
            F.armed_file(self.mac).parent.mkdir(parents=True, exist_ok=True)
            F.armed_file(self.mac).write_text(json.dumps({"armed": True, "at": "2026-12-04T12:00:00"}) + "\n")
        out = self.check_out if argv[-1] == "check" else ""
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


def tree(root: Path) -> dict:
    """Every file under root with its bytes, so 'nothing was written' is checked exactly."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def quiet(fn, *a, **kw):
    with mock.patch("builtins.print"):
        return fn(*a, **kw)


class TheExample(unittest.TestCase):
    def test_the_example_is_made_up_and_loads(self):
        text = (REPO / F.EXAMPLE).read_text(encoding="utf-8")
        cfg = A.load(REPO / F.EXAMPLE)
        listed = A.agents(cfg)
        self.assertGreaterEqual(len([a for a in listed if a.profile]), 2, "made-up Hermes agents to copy from")
        for word in OWN_WORDS:
            self.assertFalse(word in text, f"the example must not carry the author's own {word!r}")
        self.assertFalse({a.profile for a in listed} & OWN_PROFILES, "made-up profiles only")
        self.assertTrue(A.greetings(cfg) and A.whisper_prompt(cfg) and A.mic(cfg) and A.end_phrases(cfg))

    def test_a_persons_own_agents_toml_is_not_in_git(self):
        ignore = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("/agents.toml", ignore)
        if shutil.which("git") and (REPO / ".git").exists():
            tracked = subprocess.run(["git", "-C", str(REPO), "ls-files", "agents.toml", F.EXAMPLE],
                                     capture_output=True, text=True).stdout.split()
            self.assertNotIn("agents.toml", tracked)

    def test_no_list_of_agents_says_run_setup(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileNotFoundError) as got:
                A.load(Path(d) / "agents.toml")
        self.assertIsInstance(got.exception, A.NoDesk)
        self.assertIn("./acd.sh --setup", str(got.exception))

    def test_the_desk_reads_this_folders_list(self):
        import acd_data as D
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VOICE_DESK_AGENTS", None)
            self.assertEqual(D.Paths.default().agents_toml, REPO / "agents.toml")


class TheBlankDesk(unittest.TestCase):
    def test_blank_is_the_shared_part_with_no_agents(self):
        example = (REPO / F.EXAMPLE).read_text(encoding="utf-8")
        cfg = tomllib.loads(F.blank_desk_text(example, WHEN))
        full = tomllib.loads(example)
        self.assertEqual(cfg.get("agents"), None)
        self.assertEqual(cfg["shared"]["mic"], full["shared"]["mic"])
        self.assertEqual(cfg["shared"]["end_phrases"], full["shared"]["end_phrases"])
        self.assertEqual(cfg["shared"]["greetings"], full["shared"]["greetings"])
        self.assertEqual(cfg["team_room"], full["team_room"])
        self.assertEqual(cfg["shared"]["whisper_prompt"], F.BLANK_HINT, "no made-up names in a real desk's hints")

    def test_a_broken_example_is_refused(self):
        with self.assertRaises(ValueError):
            F.blank_desk_text("[shared]\ngreetings = []\n")            # no '# ---- the agents' line

    def test_an_existing_desk_is_never_changed(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d))
            mac.agents_toml.write_bytes(b"# my own\n[shared]\n")
            made, words = F.make_blank_desk(mac, WHEN)
            self.assertFalse(made)
            self.assertIn("left exactly as it is", words)
            self.assertEqual(mac.agents_toml.read_bytes(), b"# my own\n[shared]\n")

    def test_state_folders_only_when_missing(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d))
            mac.state.mkdir(parents=True)
            (mac.state / "keep.json").write_text("{}")
            made = F.make_state_folders(mac)
            self.assertEqual(made, [mac.state / "acd"])
            self.assertEqual((mac.state / "keep.json").read_text(), "{}")
            self.assertEqual(F.make_state_folders(mac), [])


class TheChecks(unittest.TestCase):
    def by_name(self, mac):
        return {c.name: c for c in F.checks(mac)}

    def test_all_there(self):
        with tempfile.TemporaryDirectory() as d:
            got = self.by_name(fake_world(Path(d)))
        for name in ("macOS", "Python 3.11 or newer", "Hermes", "herdr", "the desk's Python environment",
                     "a microphone"):
            self.assertEqual(got[name].state, F.OK, (name, got[name]))
        self.assertIn("1 profile", got["Hermes"].found)
        self.assertEqual(got["whisper-server (for the voice)"].state, F.MISSING)
        self.assertFalse(got["whisper-server (for the voice)"].bad, "the voice parts never stop the desk")

    def test_missing_things_say_what_to_install(self):
        with tempfile.TemporaryDirectory() as d:
            got = self.by_name(fake_world(Path(d), hermes=False, herdr=False, venv=False, mics=(), system="Linux",
                                          profiles=()))
        self.assertTrue(got["macOS"].bad)
        self.assertIn("Hermes Agent", got["Hermes"].fix)
        self.assertIn("brew install herdr", got["herdr"].fix)
        self.assertIn("Setup can make it now", got["the desk's Python environment"].fix)
        self.assertEqual(got["a microphone"].state, F.MISSING)
        self.assertFalse(got["a microphone"].bad, "the desk itself opens without a microphone")
        text = F.render_checks(list(got.values()))
        self.assertIn("MISSING  herdr", text)
        self.assertIn("-> Install herdr", text)

    def test_a_microphone_that_cannot_be_told_is_not_a_green_light(self):
        with tempfile.TemporaryDirectory() as d:
            got = self.by_name(fake_world(Path(d), mics=None))
        self.assertEqual(got["a microphone"].state, F.UNKNOWN)

    def test_hermes_without_profiles(self):
        with tempfile.TemporaryDirectory() as d:
            got = self.by_name(fake_world(Path(d), profiles=()))
        self.assertEqual(got["Hermes"].state, F.OK)
        self.assertIn("no profiles yet", got["Hermes"].found)
        self.assertIn("hermes profile create", got["Hermes"].fix)

    def test_patch_counts(self):
        out = ("cli-voice-fixes              in\n"
               "gateway-live-voice-mode      in — live in the running gateway\n"
               "voice-rearm-after-stop       missing, fits (can be put back)\n"
               "vault-iframe                 missing, conflicts with the new Hermes code (needs a person)  [x]\n"
               "Hermes fixes missing (2/4) — ...\n")
        self.assertEqual(F.patch_counts(out), "4 patches: 2 in, 1 missing and fit, 1 conflict with this Hermes "
                                              "(details: .venv/bin/python hermes_patches.py check)")
        self.assertEqual(F.patch_counts("a\n"), "the patch check gave no answer: a")


class TheConversation(unittest.TestCase):
    def test_check_only_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d))
            before = tree(Path(d))
            read = Answers()
            rc = quiet(F.run, ["--check"], mac=mac, read=read, runner=FakeRunner(mac))
            self.assertEqual(rc, 1, "no desk yet")
            self.assertEqual(tree(Path(d)), before)
            self.assertEqual(read.asked, [], "no questions in check-only")

    def test_first_run_makes_the_desk_arms_on_yes_and_opens_on_yes(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d))
            read, runner = Answers("y", "y"), FakeRunner(mac)
            rc = quiet(F.run, [], mac=mac, read=read, runner=runner, now=WHEN)
            self.assertEqual(rc, 3, "the person chose to open the desk")
            self.assertEqual(tomllib.loads(mac.agents_toml.read_text()).get("agents"), None)
            self.assertTrue((mac.state / "acd").is_dir())
            self.assertTrue(F.is_armed(mac))
            self.assertEqual([c[-1] for c in runner.calls], ["arm"], "no venv, no patch step: only the arm")
            self.assertIn("Arm it now", read.asked[0])
            self.assertIn("Open the desk now", read.asked[1])

    def test_no_answers_means_no(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d), venv=False)
            runner = FakeRunner(mac)
            rc = quiet(F.run, [], mac=mac, read=Answers(), runner=runner, now=WHEN)
            self.assertEqual(rc, 1, "no desk Python yet")
            self.assertEqual(runner.calls, [], "nothing was run without a yes")
            self.assertTrue(mac.agents_toml.exists(), "the blank desk is made all the same (nothing is lost)")
            self.assertFalse(F.is_armed(mac))

    def test_yes_to_the_python_environment_runs_the_two_commands(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d), venv=False)
            runner = FakeRunner(mac)
            quiet(F.run, [], mac=mac, read=Answers("y"), runner=runner, now=WHEN)
            self.assertEqual(len(runner.calls), 2)
            self.assertIn("-r", runner.calls[1])
            self.assertEqual(runner.calls[1][-1], str(mac.repo / "requirements.txt"))

    def test_an_existing_desk_and_armed_switch_are_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d))
            mac.agents_toml.write_text("[shared]\ngreetings = [\"hello\"]\n")
            F.armed_file(mac).parent.mkdir(parents=True)
            F.armed_file(mac).write_text('{"armed": true, "at": "earlier"}\n')
            before = tree(mac.repo), tree(mac.home)
            read = Answers("n")
            rc = quiet(F.run, [], mac=mac, read=read, runner=FakeRunner(mac), now=WHEN)
            self.assertEqual(rc, 0)
            self.assertEqual((tree(mac.repo), tree(mac.home)), before)
            self.assertEqual(len(read.asked), 1, "armed already: only 'open the desk?'")

    def test_profiles_already_on_the_desk_are_not_offered(self):
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d), profiles=("owl", "lark"))
            mac.agents_toml.write_text('[shared]\n[agents.owl]\nprofile = "owl"\ndisplay = "Owl"\n')
            self.assertEqual(F.addable_profiles(mac), ["lark"])

    def test_patches_are_offered_only_where_hermes_code_is_and_only_when_some_fit(self):
        fits = "voice-rearm-after-stop       missing, fits (can be put back)\n"
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d), hermes_code=True)
            runner = FakeRunner(mac, check_out=fits)
            read = Answers("n", "n", "n")
            quiet(F.run, [], mac=mac, read=read, runner=runner, now=WHEN)
            self.assertIn("Put the missing ones that fit", read.asked[0])
            self.assertEqual([c[-1] for c in runner.calls], ["check"], "a no: apply never runs")
        with tempfile.TemporaryDirectory() as d:
            mac = fake_world(Path(d), hermes_code=False)
            runner = FakeRunner(mac, check_out=fits)
            quiet(F.run, [], mac=mac, read=Answers("n", "n"), runner=runner, now=WHEN)
            self.assertEqual(runner.calls, [], "no Hermes program folder: not even checked")


@unittest.skipUnless(shutil.which("git") and (REPO / ".git").exists() and sys.platform == "darwin",
                     "needs this repository's git files and a Mac")
class AFreshClone(unittest.TestCase):
    """The repository's files (as git would hand them to a new clone: tracked and new, never ignored ones such as
    agents.toml) in a throw-away folder, with a throw-away HOME that holds one fake Hermes profile."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="acd-clone-"))
        cls.clone, cls.home = cls.tmp / "clone", cls.tmp / "home"
        listed = subprocess.run(["git", "-C", str(REPO), "ls-files", "-co", "--exclude-standard", "-z"],
                                capture_output=True, check=True).stdout.decode().split("\0")
        for f in filter(None, listed):
            if (REPO / f).is_file():
                (cls.clone / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / f, cls.clone / f)
        os.symlink(sys.prefix, cls.clone / ".venv")             # no download: the Python these tests run in
        (cls.home / ".hermes/profiles/owl").mkdir(parents=True)
        (cls.home / ".hermes/profiles/owl/config.yaml").write_text("model:\n  provider: anthropic\n  default: m\n")
        bins = cls.tmp / "bin"
        bins.mkdir()
        for name in ("hermes", "herdr"):
            (bins / name).write_text("#!/bin/sh\necho '{\"result\": {\"panes\": []}}'\nexit 0\n")
            (bins / name).chmod(0o755)
        # nothing from this run's own world: the other tests set HERMES_PROFILES_DIR, TEAM_ROOM_* and VOICE_DESK_*
        cls.env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("VOICE_DESK_", "ACD_", "HERMES_", "TEAM_ROOM_"))}
        cls.env.update(HOME=str(cls.home), VOICE_DESK_HERMES_BIN=str(bins / "hermes"),
                       VOICE_DESK_HERDR_BIN=str(bins / "herdr"), ACD_USAGE="off")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def sh(self, args, stdin=""):
        return subprocess.run(args, cwd=self.clone, env=self.env, input=stdin, capture_output=True, text=True,
                              timeout=300)

    def test_setup_the_blank_desk_and_n_adds_a_fake_agent(self):
        self.assertFalse((self.clone / "agents.toml").exists(), "a fresh clone has no list of agents")
        self.assertTrue((self.clone / F.EXAMPLE).exists())
        r = self.sh(["/bin/bash", "acd.sh"])
        self.assertEqual(r.returncode, 1)
        self.assertIn("run ./acd.sh --setup first", r.stdout)

        r = self.sh(["/bin/bash", "acd.sh", "--setup", "--check"])
        self.assertIn("none yet (setup makes a blank one)", r.stdout, r.stdout + r.stderr)
        self.assertFalse((self.clone / "agents.toml").exists(), "check only: nothing written")
        self.assertFalse((self.home / ".voice_desk").exists())

        r = self.sh(["/bin/bash", "acd.sh", "--setup"], stdin="y\nn\n")      # arm: yes; open the desk now: no
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out)
        for words in ("Made a blank desk", "Made the desk's state folders: ~/.voice_desk, ~/.voice_desk/acd",
                      "not on the desk yet: owl", "Armed.", "Later: ./acd.sh --armed, then press n."):
            self.assertIn(words, out)
        self.assertIsNone(tomllib.loads((self.clone / "agents.toml").read_text()).get("agents"))
        self.assertTrue(json.loads((self.home / ".voice_desk/acd/armed.json").read_text())["armed"])

        r = self.sh(["/bin/bash", "acd.sh", "--setup"], stdin="")          # again: nothing changes
        self.assertIn("already there: left exactly as it is", r.stdout)

        r = self.sh([str(self.clone / ".venv/bin/python"), "tests/firstrun_desk_driver.py"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-3000:])
        got = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertTrue(got["armed"])
        self.assertEqual(got["listed_before"], [], "the blank desk lists nobody")
        self.assertEqual(got["columns_before"], ["owl"], "only the one Hermes profile on this (fake) Mac shows")
        self.assertIn("owl", got["offered"])
        self.assertTrue(got["results"][0]["ok"] and not got["results"][0]["dry"], got["results"])
        self.assertEqual(got["listed_after"], {"owl": {"profile": "owl", "kind": "hermes", "display": "Owl",
                                                       "names": ["owl", "the owl"], "voice": None}})


if __name__ == "__main__":
    unittest.main()
