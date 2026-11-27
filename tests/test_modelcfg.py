"""Offline tests for models.toml and modelcfg (check / sync / status / throttle). Every write goes to a throw-away
copy: Peter's real profiles, backups folder and throttle state are never touched.

  .venv/bin/python -m unittest tests.test_modelcfg      (pytest tests/test_modelcfg.py works too)
"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401  (throw-away state folder, fake herdr)

import acd_data as D
import acd_edit as E
import modelcfg as M
import voicecfg

AGY = D.AGY
LIGHTNING = "nvidia/nemotron-3.5-lightning-30b-a3b"
STANDARD = [(AGY, "claude-sonnet-5-5"), (AGY, "gemini-3.8-flash"), ("openai-codex", "gpt-5.4-mini"), ("nvidia", LIGHTNING)]

BLUEPRINT = f'''
[ladder]
ag_claude = {{ provider = "{AGY}", model = "claude-sonnet-5-5" }}
ag_gemini = {{ provider = "{AGY}", model = "gemini-3.8-flash" }}
codex = {{ provider = "openai-codex", model = "gpt-5.4-mini" }}
nvidia = {{ provider = "nvidia", model = "{LIGHTNING}" }}

[agents.orchestrator]
mode = "ladder"
model = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
effort = "medium"

[agents.assistant]
mode = "dynamic"
model = {{ provider = "{AGY}", model = "gemini-4-argon-high" }}
effort = "medium"
delegation = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
vision = {{ provider = "{AGY}", model = "gemini-4-argon-high" }}
delegation_spares = [{{ provider = "{AGY}", model = "gemini-3.8-flash" }}, {{ provider = "openai-codex", model = "gpt-5.4-mini" }}]
vision_spares = [{{ provider = "{AGY}", model = "gemini-3.8-flash" }}, {{ provider = "openai-codex", model = "gpt-5.4-mini" }}]

[agents.simba]
mode = "ladder"
model = {{ provider = "anthropic", model = "claude-opus-5-5" }}
'''

RULES = '''
[defaults]
model_locked = false
[agents.simba]
model_locked = true
'''

ORCHESTRATOR = f'''model:
  default: claude-sonnet-5-5
  provider: anthropic
  base_url: ''
# Peter's own note above the list: must survive
fallback_providers:
  # 2026-11-17 Agent Control Desk: backups set in the standard ladder order
  - provider: {AGY}
    model: claude-sonnet-5-5
  - provider: {AGY}
    model: gemini-3.8-flash
  - provider: openai-codex
    model: gpt-5.4-mini
  - provider: nvidia
    model: {LIGHTNING}
agent:
  max_turns: 90
  reasoning_effort: medium
tts:
  provider: edge
'''

ASSISTANT = f'''model:
  provider: {AGY}
  default: gemini-4-argon-high
  base_url: ''
  api_mode: ''
fallback_providers:
  # 2026-11-03 Peter: a note of Peter's inside the list, must survive
  - provider: {AGY}
    model: claude-sonnet-5-5
  - provider: {AGY}
    model: gemini-3.8-flash
  - provider: openai-codex
    model: gpt-5.4-mini
  - provider: nvidia
    model: {LIGHTNING}
model_aliases:
  agy-claude:
    provider: {AGY}
    model: claude-sonnet-5-5
agent:
  # keep me
  reasoning_effort: medium
tts:
  provider: edge
delegation:
  model: claude-sonnet-5-5   # the helpers
  provider: anthropic
auxiliary:
  vision:
    provider: {AGY}
    model: gemini-4-argon-high
  web_extract:
    provider: {AGY}
    model: claude-sonnet-5-5
'''

SIMBA = '''model:
  provider: openrouter
  default: x-ai/grok-4.20
fallback_providers: []
agent:
  reasoning_effort: 'none'
'''


def line_loader(path: Path) -> dict:
    """A stand-in for Hermes' YAML loader (the tests need no YAML library): the managed keys, read by lines."""
    text = Path(path).read_text(encoding="utf-8")
    out: dict = {}
    for key, entry in voicecfg.scan(text).items():
        if entry.value == "":
            continue
        node = out
        parts = key.split(".")
        for p in parts[:-1]:
            node = node.setdefault(p, {})
            if not isinstance(node, dict):
                break
        else:
            node[parts[-1]] = voicecfg.parse_value(entry.value)
    try:
        out["fallback_providers"] = [{"provider": i.provider, "model": i.model} for i in E.read_block(text).items]
    except E.EditError:
        pass
    return out


class World:
    """A throw-away folder: profiles, models.toml, acd_rules.toml, backups, throttle state."""

    def __init__(self, blueprint: str = BLUEPRINT, files: dict | None = None):
        self.root = Path(tempfile.mkdtemp(prefix="modelcfg-test-"))
        self.profiles = self.root / "profiles"
        files = files if files is not None else {"orchestrator": ORCHESTRATOR, "assistant": ASSISTANT, "simba": SIMBA}
        for prof, text in files.items():
            (self.profiles / prof).mkdir(parents=True)
            (self.profiles / prof / "config.yaml").write_text(text, encoding="utf-8")
        self.models = self.root / "models.toml"
        self.models.write_text(blueprint, encoding="utf-8")
        self.rules_path = self.root / "acd_rules.toml"
        self.rules_path.write_text(RULES, encoding="utf-8")
        self.backups = self.root / "backups"
        self.throttle_file = self.root / "state" / "throttled.json"

    @property
    def rules(self) -> dict:
        return D.load_rules(self.rules_path)

    def cfg(self, prof: str) -> Path:
        return self.profiles / prof / "config.yaml"

    def text(self, prof: str) -> str:
        return self.cfg(prof).read_text(encoding="utf-8")

    def report(self, throttled: dict | None = None) -> M.Report:
        return M.collect(M.load(self.models), self.profiles, self.rules, throttled or {}, agents_cfg=None)

    def run(self, *argv: str) -> tuple[int, str]:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = M.main([*argv, "--models", str(self.models), "--profiles", str(self.profiles),
                           "--rules", str(self.rules_path), "--throttle-file", str(self.throttle_file),
                           "--backup-dir", str(self.backups)])
        return code, buf.getvalue()


def pairs(cs) -> list:
    return [c.pair() for c in cs]


def pr(c) -> tuple:
    assert c is not None
    return c.pair()


# ---- the blueprint -------------------------------------------------------------------------------------------
class TestRepoBlueprint(unittest.TestCase):
    def test_repo_models_toml_has_the_four_ladder_agents_and_kylie_dynamic(self):
        bp = M.load(M.REPO / "models.toml")
        for prof in ("orchestrator", "builder", "tax_angel_esther", "wanna-buffet"):
            self.assertEqual(bp.agents[prof].mode, "ladder", prof)
            self.assertIsNotNone(bp.agents[prof].effort, prof)
            rungs = [k for k, _ in bp.agents[prof].ladder]
            self.assertEqual(sorted(rungs), sorted(M.RUNGS), prof)          # all four rungs on
            if prof != "builder":                                           # builder: Peter's argon-first order
                self.assertEqual(rungs, list(M.RUNGS), prof)
        self.assertEqual(pairs(c for _, c in bp.agents["orchestrator"].ladder), STANDARD)
        kylie = bp.agents["assistant"]
        self.assertEqual(kylie.mode, "dynamic")
        self.assertIsNotNone(kylie.delegation)
        self.assertIsNotNone(kylie.vision)
        self.assertNotIn("simba", bp.agents)                # model_locked: not in the blueprint at all

    def test_repo_ladder_is_the_desks_standard_ladder(self):
        bp = M.load(M.REPO / "models.toml")
        self.assertEqual([D.rung_of(*c.pair()) for c in bp.ladder.values()], list(D.LADDER_KEYS))
        self.assertEqual([bp.ladder[k].pair() for k in M.RUNGS], STANDARD)


class TestParse(unittest.TestCase):
    def bad(self, text: str, words: str):
        with self.assertRaises(M.BlueprintError) as cm:
            M.parse(__import__("tomllib").loads(text))
        self.assertIn(words, str(cm.exception))

    def test_rung_on_the_wrong_service_is_refused(self):
        self.bad(BLUEPRINT.replace(f'ag_gemini = {{ provider = "{AGY}"', 'ag_gemini = { provider = "nvidia"'),
                 "does not belong on rung 2b")

    def test_agent_rung_override_must_fit_the_rung(self):
        self.bad(BLUEPRINT + '\n[agents.x]\nmodel = { provider = "anthropic", model = "claude-opus-5-5" }\n'
                             'ag_claude = "gemini-3.8-flash"\n', "does not belong on rung 2a")

    def test_unknown_key_bad_effort_bad_order_bad_mode(self):
        base = '\n[agents.x]\nmodel = { provider = "anthropic", model = "claude-opus-5-5" }\n'
        self.bad(BLUEPRINT + base + 'colour = "red"\n', "unknown key")
        self.bad(BLUEPRINT + base + 'effort = "huge"\n', "effort must be one of")
        self.bad(BLUEPRINT + base + 'order = ["codex", "codex"]\n', "order must list")
        self.bad(BLUEPRINT + base + 'mode = "random"\n', "mode must be one of")

    def test_dynamic_agent_needs_its_hands(self):
        self.bad(BLUEPRINT + '\n[agents.x]\nmode = "dynamic"\n'
                             'model = { provider = "anthropic", model = "claude-opus-5-5" }\n'
                             'delegation = { provider = "anthropic", model = "claude-sonnet-5-5" }\n',
                 "needs both delegation and vision")

    def test_ladder_must_name_every_rung(self):
        self.bad(BLUEPRINT.replace(f'nvidia = {{ provider = "nvidia", model = "{LIGHTNING}" }}\n', ""),
                 "exactly the rungs")


# ---- standard ladder generation -------------------------------------------------------------------------------
class TestStandardLadder(unittest.TestCase):
    def plan(self, extra: str) -> M.Plan:
        bp = M.parse(__import__("tomllib").loads(
            BLUEPRINT + '\n[agents.x]\nmodel = { provider = "anthropic", model = "claude-opus-5-5" }\n' + extra))
        return bp.agents["x"]

    def test_default_is_the_four_rung_ladder_in_order(self):
        w = M.effective(self.plan(""), set())
        self.assertEqual(w.main.pair(), ("anthropic", "claude-opus-5-5"))
        self.assertEqual(pairs(w.fallback), STANDARD)
        self.assertEqual(w.state, "fixed ladder")

    def test_rung_2a_follows_the_agents_role(self):
        w = M.effective(self.plan('ag_claude = "claude-opus-5-5"\n'), set())
        self.assertEqual(pairs(w.fallback)[0], (AGY, "claude-opus-5-5"))
        self.assertEqual(pairs(w.fallback)[1:], STANDARD[1:])

    def test_a_rung_can_be_off_and_the_order_changed(self):
        w = M.effective(self.plan('nvidia = false\norder = ["ag_gemini", "ag_claude", "codex", "nvidia"]\n'
                                  'ag_gemini = "gemini-4-argon"\n'), set())
        self.assertEqual(pairs(w.fallback), [(AGY, "gemini-4-argon"), (AGY, "claude-sonnet-5-5"),
                                             ("openai-codex", "gpt-5.4-mini")])

    def test_a_ladder_agent_ignores_a_throttle_flag(self):
        plan = self.plan("")
        self.assertEqual(pairs(M.effective(plan, {"claude", "anthropic"}).fallback), STANDARD)
        self.assertEqual(M.effective(plan, {"claude"}).main.pair(), ("anthropic", "claude-opus-5-5"))
        self.assertEqual(M.effective(plan, {"claude"}).hits, [])

    def test_wanna_buffet_and_builder_keep_their_recorded_exceptions(self):
        bp = M.load(M.REPO / "models.toml")
        wb = M.effective(bp.agents["wanna-buffet"], set())
        self.assertEqual(pairs(wb.fallback)[:3], STANDARD[:3])
        self.assertEqual(pairs(wb.fallback)[3], ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"))
        b = M.effective(bp.agents["builder"], set())
        self.assertEqual(pairs(b.fallback), [(AGY, "gemini-4-argon"), (AGY, "claude-sonnet-5-5"),
                                             ("openai-codex", "gpt-5.4-mini"), ("nvidia", LIGHTNING)])


# ---- Kylie: normal split and throttled mode ---------------------------------------------------------------------
class TestKylie(unittest.TestCase):
    def setUp(self):
        self.plan = M.load(M.REPO / "models.toml").agents["assistant"]
        self.test_plan = M.parse(__import__("tomllib").loads(BLUEPRINT)).agents["assistant"]

    def test_normal_mode_splits_brain_from_hands(self):
        w = M.effective(self.test_plan, set())
        self.assertEqual(w.state, "normal (Brain and Hands split)")
        self.assertEqual(w.main.pair(), (AGY, "gemini-4-argon-high"))
        self.assertEqual(pr(w.delegation), ("anthropic", "claude-sonnet-5-5"))
        self.assertEqual(pr(w.vision), (AGY, "gemini-4-argon-high"))
        self.assertEqual(pairs(w.fallback), STANDARD)
        self.assertEqual(dict(M.wants(w))["delegation.model"], "claude-sonnet-5-5")
        self.assertEqual(dict(M.wants(w))["auxiliary.vision.provider"], AGY)

    def test_throttled_claude_moves_helpers_and_backups_away_from_claude(self):
        w = M.effective(self.test_plan, {"claude"})
        self.assertEqual(w.hits, ["claude"])
        self.assertEqual(w.main.pair(), (AGY, "gemini-4-argon-high"))           # the Brain is not Claude: stays
        self.assertEqual(pr(w.delegation), (AGY, "gemini-3.8-flash"))         # first spare that is not Claude
        self.assertEqual(pr(w.vision), (AGY, "gemini-4-argon-high"))
        self.assertEqual(pairs(w.fallback), STANDARD[1:])
        self.assertTrue(all(M.family(c.model) != "claude" for c in [w.main, w.delegation, w.vision, *w.fallback]))

    def test_throttled_brain_falls_back_to_the_tier_ladder(self):
        w = M.effective(self.test_plan, {"antigravity-subscription-directsdk"})
        self.assertEqual(w.main.pair(), ("openai-codex", "gpt-5.4-mini"))        # the ladder's first free rung
        self.assertEqual(pairs(w.fallback), [("nvidia", LIGHTNING)])             # main is not repeated as a backup
        self.assertEqual(pr(w.vision), ("openai-codex", "gpt-5.4-mini"))
        self.assertEqual(pr(w.delegation), ("anthropic", "claude-sonnet-5-5"))  # not throttled: stays
        self.assertTrue(w.state.startswith("throttled"))

    def test_throttling_the_anthropic_service_only(self):
        w = M.effective(self.test_plan, {"anthropic"})
        self.assertEqual(pr(w.delegation), (AGY, "gemini-3.8-flash"))
        self.assertEqual(pairs(w.fallback), STANDARD)                           # Claude on Antigravity is fine

    def test_one_family_on_one_service(self):
        w = M.effective(self.test_plan, {M.canon("antigravity:claude")})
        self.assertEqual(pr(w.delegation), ("anthropic", "claude-sonnet-5-5"))  # Claude on the Claude sub.: fine
        self.assertEqual(pairs(w.fallback), STANDARD[1:])

    def test_every_choice_throttled_keeps_the_blueprint_and_says_so(self):
        w = M.effective(self.test_plan, {"claude", "gemini", "gpt", "nemotron"})
        self.assertEqual(w.main.pair(), (AGY, "gemini-4-argon-high"))
        self.assertEqual(w.fallback, [])
        self.assertTrue(any("every rung is throttled" in n for n in w.notes))

    def test_repo_kylie_spares_avoid_claude(self):
        w = M.effective(self.plan, {"claude"})
        self.assertNotEqual(M.family(pr(w.delegation)[1]), "claude")
        self.assertNotEqual(M.family(pr(w.vision)[1]), "claude")


class TestThrottleWords(unittest.TestCase):
    def test_aliases_and_families(self):
        known = {AGY, "anthropic", "openai-codex", "nvidia"}
        self.assertEqual(M.canon("Antigravity", known), AGY)
        self.assertEqual(M.canon("chatgpt", known), "openai-codex")
        self.assertEqual(M.canon("Claude", known), "claude")
        self.assertEqual(M.canon("agy:claude", known), f"{AGY}:claude")
        for word in ("bogus", "agy:llama", "", "nowhere:claude"):
            with self.assertRaises(M.BlueprintError):
                M.canon(word, known)

    def test_family(self):
        self.assertEqual(M.family("claude-sonnet-5-5"), "claude")
        self.assertEqual(M.family(LIGHTNING), "nemotron")
        self.assertEqual(M.family("gpt-5.4-mini"), "gpt")
        self.assertEqual(M.family("x-ai/grok-4.20"), "")


# ---- check, dry run, apply ----------------------------------------------------------------------------------------
class TestCheckAndDryRun(unittest.TestCase):
    def test_no_drift_when_the_profiles_match(self):
        w = World()
        self.assertEqual(M.drift(w.report().items), [])
        code, out = w.run("check")
        self.assertEqual(code, 0, out)
        self.assertIn("No drift", out)
        self.assertIn("Simba (simba): model locked", out)

    def test_check_reports_drift_and_exits_1(self):
        w = World(blueprint=BLUEPRINT.replace('effort = "medium"\n\n[agents.assistant]', 'effort = "high"\n\n[agents.assistant]'))
        code, out = w.run("check")
        self.assertEqual(code, 1, out)
        self.assertIn("agent.reasoning_effort", out)
        self.assertIn("is 'medium', models.toml says 'high'", out)

    def test_dry_run_shows_the_exact_diff_and_writes_nothing(self):
        w = World()
        before = {p: w.text(p) for p in ("orchestrator", "assistant", "simba")}
        code, out = w.run("sync", "--dry-run", "--throttle", "claude")
        self.assertEqual(code, 0, out)
        self.assertIn("-  model: claude-sonnet-5-5   # the helpers", out)
        self.assertIn("+  model: gemini-3.8-flash   # the helpers", out)
        self.assertIn(f"+  provider: {AGY}", out)
        self.assertIn("throttled: claude", out)
        self.assertIn("1 files would change", out)
        self.assertEqual({p: w.text(p) for p in before}, before)
        self.assertFalse(w.backups.exists())
        self.assertFalse(w.throttle_file.exists())          # --throttle is for this run only

    def test_missing_line_is_inserted_under_its_block_missing_block_is_a_problem(self):
        text = ORCHESTRATOR.replace("  reasoning_effort: medium\n", "")
        w = World(files={"orchestrator": text, "assistant": ASSISTANT.replace("delegation:\n  model: claude-sonnet-5-5"
                                                                             "   # the helpers\n  provider: anthropic\n", "")})
        rep = w.report()
        eff = next(i for i in rep.items if i.profile == "orchestrator" and i.key == "agent.reasoning_effort")
        self.assertIsNone(eff.have)
        self.assertEqual(eff.insert_indent, 2)
        dele = [i for i in rep.items if i.profile == "assistant" and i.key.startswith("delegation.")]
        self.assertTrue(all("no `delegation:` block" in i.problem for i in dele))
        code, out = w.run("sync", "--apply")
        self.assertEqual(code, 1, out)                      # the problem is reported ...
        self.assertIn("agent:\n  reasoning_effort: medium\n  max_turns: 90\n", w.text("orchestrator"))   # ... the rest lands


class TestApply(unittest.TestCase):
    def test_apply_backs_up_writes_only_managed_lines_and_reads_back(self):
        w = World()
        old = w.text("assistant")
        rep = w.report({"claude": ""})
        done, errors = M.apply(rep, w.backups, line_loader)
        self.assertEqual(errors, [])
        self.assertEqual(len(done), 1)
        new = w.text("assistant")
        bak = w.backups / "assistant-config.yaml"
        self.assertEqual(bak.read_text(encoding="utf-8"), old)          # backup = the file exactly as it was
        self.assertIn("# 2026-11-03 Peter: a note of Peter's inside the list, must survive", new)
        self.assertIn("  # keep me\n  reasoning_effort: medium\n", new)
        self.assertIn("  model: gemini-3.8-flash   # the helpers\n", new)  # inline comment kept
        self.assertIn(f"  web_extract:\n    provider: {AGY}\n    model: claude-sonnet-5-5\n", new)  # not managed
        self.assertIn(f"  agy-claude:\n    provider: {AGY}\n    model: claude-sonnet-5-5\n", new)
        changed = [ln for ln in E.diff_lines(old, new)]
        self.assertTrue(all("model" in ln or "provider" in ln or "Agent Control Desk" in ln or "#" in ln
                            for ln in changed), changed)
        data = line_loader(w.cfg("assistant"))
        self.assertEqual(data["delegation"], {"model": "gemini-3.8-flash", "provider": AGY})
        self.assertEqual([tuple(d.values()) for d in data["fallback_providers"]], STANDARD[1:])
        self.assertEqual(w.text("orchestrator"), ORCHESTRATOR)          # nothing to change there: not touched
        self.assertEqual(M.drift(w.report({"claude": ""}).items), [])   # a second sync has nothing to do
        done2, errors2 = M.apply(w.report({"claude": ""}), w.backups, line_loader)
        self.assertEqual((done2, errors2), ([], []))

    def test_unthrottle_puts_kylie_back_to_normal(self):
        w = World()
        M.apply(w.report({"claude": ""}), w.backups, line_loader)
        done, errors = M.apply(w.report({}), w.backups, line_loader)
        self.assertEqual(errors, [])
        data = line_loader(w.cfg("assistant"))
        self.assertEqual(data["delegation"], {"model": "claude-sonnet-5-5", "provider": "anthropic"})
        self.assertEqual([tuple(d.values()) for d in data["fallback_providers"]], STANDARD)
        self.assertEqual(len(list(w.backups.iterdir())), 2)             # a second backup, the first kept

    def test_a_write_that_does_not_read_back_is_put_back_exactly(self):
        w = World()
        old = w.text("assistant")
        calls = []

        def stale_loader(path: Path) -> dict:                           # reads fine before, says "old" after
            calls.append(path)
            return line_loader(path) if len(calls) == 1 else {"delegation": {"model": "claude-sonnet-5-5"}}

        done, errors = M.apply(w.report({"claude": ""}), w.backups, stale_loader)
        self.assertEqual(done, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("put back from the backup", errors[0])
        self.assertIn("Hermes reads delegation.model as 'claude-sonnet-5-5'", errors[0])
        self.assertEqual(w.text("assistant"), old)

    def test_a_file_hermes_cannot_read_is_left_alone(self):
        w = World()
        old = w.text("assistant")

        def broken(path: Path) -> dict:
            raise ValueError("Hermes cannot parse it")

        done, errors = M.apply(w.report({"claude": ""}), w.backups, broken)
        self.assertEqual(done, [])
        self.assertIn("left alone", errors[0])
        self.assertEqual(w.text("assistant"), old)
        self.assertFalse(w.backups.exists())

    def test_model_locked_profile_is_never_written(self):
        w = World()
        rep = w.report({"claude": ""})
        self.assertEqual(rep.locked, ["simba"])
        self.assertNotIn("simba", {i.profile for i in rep.items})
        code, out = w.run("sync", "--apply", "--throttle", "claude")
        self.assertEqual(code, 0, out)
        self.assertEqual(w.text("simba"), SIMBA)
        self.assertFalse((w.backups / "simba-config.yaml").exists())
        self.assertIn("Simba (simba): model locked in acd_rules.toml, left alone", out)

    def test_a_custom_base_url_blocks_a_change_of_service(self):
        text = ASSISTANT.replace("  base_url: ''\n", "  base_url: http://localhost:9999/v1\n")
        w = World(files={"assistant": text})
        rep = w.report({AGY: ""})
        prov = next(i for i in rep.items if i.key == "model.provider")
        self.assertIn("base_url", prov.problem)
        self.assertNotIn("localhost", prov.problem)

    @unittest.skipUnless(voicecfg.HERMES_PY.exists(), "Hermes is not installed on this machine")
    def test_read_back_with_hermes_own_parser(self):
        w = World()
        loader = M.default_loader()
        self.assertIsNotNone(loader)
        done, errors = M.apply(w.report({"claude": ""}), w.backups, loader)
        self.assertEqual(errors, [])
        data = voicecfg.hermes_readback(w.cfg("assistant"))
        self.assertEqual(data["delegation"], {"model": "gemini-3.8-flash", "provider": AGY})
        self.assertEqual(M._pairs(data["fallback_providers"]), STANDARD[1:])
        self.assertEqual(data["model"]["default"], "gemini-4-argon-high")
        self.assertEqual(data["auxiliary"]["web_extract"]["model"], "claude-sonnet-5-5")


# ---- the throttle switch ------------------------------------------------------------------------------------------
class TestThrottleCommand(unittest.TestCase):
    def test_throttle_records_shows_and_unthrottle_clears(self):
        w = World()
        before = w.text("assistant")
        code, out = w.run("throttle", "claude")
        self.assertEqual(code, 0, out)
        self.assertIn("claude throttled", out)
        self.assertIn("+  model: gemini-3.8-flash   # the helpers", out)       # shown, not written
        self.assertEqual(w.text("assistant"), before)
        self.assertEqual(json.loads(w.throttle_file.read_text())["throttled"][0]["what"], "claude")
        code, out = w.run("check")
        self.assertEqual(code, 1, out)                                          # the recorded flag counts
        code, out = w.run("status")
        self.assertIn("Kylie (assistant): throttled (claude)", out)
        code, out = w.run("unthrottle", "claude")
        self.assertIn("nothing is throttled", out)
        code, out = w.run("check")
        self.assertEqual(code, 0, out)

    def test_throttle_with_apply_reroutes_at_once(self):
        w = World()
        code, out = w.run("throttle", "claude", "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("wrote", out)
        self.assertIn("Nothing was restarted", out)
        self.assertIn("  model: gemini-3.8-flash   # the helpers", w.text("assistant"))

    def test_bad_words_exit_2_and_record_nothing(self):
        w = World()
        self.assertEqual(w.run("throttle", "bogus")[0], 2)
        self.assertEqual(w.run("throttle")[0], 2)
        self.assertEqual(w.run("check", "--throttle", "bogus")[0], 2)
        self.assertFalse(w.throttle_file.exists())

    def test_bad_blueprint_exits_2(self):
        w = World(blueprint="[ladder]\n")
        code, out = w.run("check")
        self.assertEqual(code, 2)
        self.assertIn("ERROR", out)


if __name__ == "__main__":
    unittest.main()
