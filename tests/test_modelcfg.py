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
STANDARD = [(AGY, "claude-sonnet-5-5"), (AGY, "gemini-helium"), ("openai-codex", "gpt-5.4-mini"), ("nvidia", LIGHTNING)]

BLUEPRINT = f'''
[ladder]
ag_claude = {{ provider = "{AGY}", model = "claude-sonnet-5-5" }}
ag_gemini = {{ provider = "{AGY}", model = "gemini-helium" }}
codex = {{ provider = "openai-codex", model = "gpt-5.4-mini" }}
nvidia = {{ provider = "nvidia", model = "{LIGHTNING}" }}

[agents.orchestrator]
mode = "linear"
model = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
effort = "medium"

[agents.assistant]
mode = "split"
model = {{ provider = "{AGY}", model = "gemini-4-neon-high" }}
effort = "medium"
delegation = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
vision = {{ provider = "{AGY}", model = "gemini-4-neon-high" }}
delegation_spares = [{{ provider = "{AGY}", model = "gemini-helium" }}, {{ provider = "openai-codex", model = "gpt-5.4-mini" }}]
vision_spares = [{{ provider = "{AGY}", model = "gemini-helium" }}, {{ provider = "openai-codex", model = "gpt-5.4-mini" }}]

[agents.simba]
mode = "linear"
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
    model: gemini-helium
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
  default: gemini-4-neon-high
  base_url: ''
  api_mode: ''
fallback_providers:
  # 2026-11-03 Peter: a note of Peter's inside the list, must survive
  - provider: {AGY}
    model: claude-sonnet-5-5
  - provider: {AGY}
    model: gemini-helium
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
    model: gemini-4-neon-high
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
    def test_repo_models_toml_has_the_four_linear_agents_and_kylie_split(self):
        bp = M.load(M.REPO / "models.toml")
        for prof in ("orchestrator", "builder", "tax_angel_esther", "wanna-buffet"):
            self.assertEqual(bp.agents[prof].mode, "linear", prof)
            self.assertIsNotNone(bp.agents[prof].effort, prof)
            rungs = [k for k, _ in bp.agents[prof].ladder]
            self.assertEqual(sorted(rungs), sorted(M.RUNGS), prof)          # all four rungs on
            if prof != "builder":                                           # builder: Peter's argon-first order
                self.assertEqual(rungs, list(M.RUNGS), prof)
        self.assertEqual(pairs(c for _, c in bp.agents["orchestrator"].ladder), STANDARD)
        kylie = bp.agents["assistant"]
        self.assertEqual(kylie.mode, "split")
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
                             'ag_claude = "gemini-helium"\n', "does not belong on rung 2a")

    def test_unknown_key_bad_effort_bad_order_bad_mode(self):
        base = '\n[agents.x]\nmodel = { provider = "anthropic", model = "claude-opus-5-5" }\n'
        self.bad(BLUEPRINT + base + 'colour = "red"\n', "unknown key")
        self.bad(BLUEPRINT + base + 'effort = "huge"\n', "effort must be one of")
        self.bad(BLUEPRINT + base + 'order = ["codex", "codex"]\n', "order must list")
        self.bad(BLUEPRINT + base + 'mode = "random"\n', "mode must be one of")

    def test_split_agent_needs_its_hands(self):
        self.bad(BLUEPRINT + '\n[agents.x]\nmode = "split"\n'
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
        self.assertEqual(w.state, "Linear fallback (fixed order: a mark-out changes nothing)")

    def test_rung_2a_follows_the_agents_role(self):
        w = M.effective(self.plan('ag_claude = "claude-opus-5-5"\n'), set())
        self.assertEqual(pairs(w.fallback)[0], (AGY, "claude-opus-5-5"))
        self.assertEqual(pairs(w.fallback)[1:], STANDARD[1:])

    def test_a_rung_can_be_off_and_the_order_changed(self):
        w = M.effective(self.plan('nvidia = false\norder = ["ag_gemini", "ag_claude", "codex", "nvidia"]\n'
                                  'ag_gemini = "gemini-4-neon"\n'), set())
        self.assertEqual(pairs(w.fallback), [(AGY, "gemini-4-neon"), (AGY, "claude-sonnet-5-5"),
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
        self.assertEqual(pairs(b.fallback), [(AGY, "gemini-4-neon"), (AGY, "claude-sonnet-5-5"),
                                             ("openai-codex", "gpt-5.4-mini"), ("nvidia", LIGHTNING)])


# ---- Kylie: normal split and throttled mode ---------------------------------------------------------------------
class TestKylie(unittest.TestCase):
    def setUp(self):
        self.plan = M.load(M.REPO / "models.toml").agents["assistant"]
        self.test_plan = M.parse(__import__("tomllib").loads(BLUEPRINT)).agents["assistant"]

    def test_normal_mode_splits_brain_from_hands(self):
        w = M.effective(self.test_plan, set())
        self.assertEqual(w.state, "Split fallback, normal (Brain and Hands split)")
        self.assertEqual(w.main.pair(), (AGY, "gemini-4-neon-high"))
        self.assertEqual(pr(w.delegation), ("anthropic", "claude-sonnet-5-5"))
        self.assertEqual(pr(w.vision), (AGY, "gemini-4-neon-high"))
        self.assertEqual(pairs(w.fallback), STANDARD)
        self.assertEqual(dict(M.wants(w))["delegation.model"], "claude-sonnet-5-5")
        self.assertEqual(dict(M.wants(w))["auxiliary.vision.provider"], AGY)

    def test_throttled_claude_moves_helpers_and_backups_away_from_claude(self):
        w = M.effective(self.test_plan, {"claude"})
        self.assertEqual(w.hits, ["claude"])
        self.assertEqual(w.main.pair(), (AGY, "gemini-4-neon-high"))           # the Brain is not Claude: stays
        self.assertEqual(pr(w.delegation), (AGY, "gemini-helium"))         # first spare that is not Claude
        self.assertEqual(pr(w.vision), (AGY, "gemini-4-neon-high"))
        self.assertEqual(pairs(w.fallback), STANDARD[1:])
        self.assertTrue(all(M.family(c.model) != "claude" for c in [w.main, w.delegation, w.vision, *w.fallback]))

    def test_throttled_brain_falls_back_to_the_tier_ladder(self):
        w = M.effective(self.test_plan, {"antigravity-subscription-directsdk"})
        self.assertEqual(w.main.pair(), ("openai-codex", "gpt-5.4-mini"))        # the ladder's first free rung
        self.assertEqual(pairs(w.fallback), [("nvidia", LIGHTNING)])             # main is not repeated as a backup
        self.assertEqual(pr(w.vision), ("openai-codex", "gpt-5.4-mini"))
        self.assertEqual(pr(w.delegation), ("anthropic", "claude-sonnet-5-5"))  # not throttled: stays
        self.assertTrue(w.state.startswith("Split fallback, rerouted"), w.state)

    def test_throttling_the_anthropic_service_only(self):
        w = M.effective(self.test_plan, {"anthropic"})
        self.assertEqual(pr(w.delegation), (AGY, "gemini-helium"))
        self.assertEqual(pairs(w.fallback), STANDARD)                           # Claude on Antigravity is fine

    def test_one_family_on_one_service(self):
        w = M.effective(self.test_plan, {M.canon("antigravity:claude")})
        self.assertEqual(pr(w.delegation), ("anthropic", "claude-sonnet-5-5"))  # Claude on the Claude sub.: fine
        self.assertEqual(pairs(w.fallback), STANDARD[1:])

    def test_every_choice_throttled_keeps_the_blueprint_and_says_so(self):
        w = M.effective(self.test_plan, {"claude", "gemini", "gpt", "nemotron"})
        self.assertEqual(w.main.pair(), (AGY, "gemini-4-neon-high"))
        self.assertEqual(w.fallback, [])
        self.assertTrue(any("every rung is marked out" in n for n in w.notes))
        self.assertTrue(w.main_dead)
        self.assertIn("no live main model", " ".join(w.dangers))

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
        self.assertIn("+  model: gemini-helium   # the helpers", out)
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
        self.assertIn("  model: gemini-helium   # the helpers\n", new)  # inline comment kept
        self.assertIn(f"  web_extract:\n    provider: {AGY}\n    model: claude-sonnet-5-5\n", new)  # not managed
        self.assertIn(f"  agy-claude:\n    provider: {AGY}\n    model: claude-sonnet-5-5\n", new)
        changed = [ln for ln in E.diff_lines(old, new)]
        self.assertTrue(all("model" in ln or "provider" in ln or "Agent Control Desk" in ln or "#" in ln
                            for ln in changed), changed)
        data = line_loader(w.cfg("assistant"))
        self.assertEqual(data["delegation"], {"model": "gemini-helium", "provider": AGY})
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
        self.assertEqual(data["delegation"], {"model": "gemini-helium", "provider": AGY})
        self.assertEqual(M._pairs(data["fallback_providers"]), STANDARD[1:])
        self.assertEqual(data["model"]["default"], "gemini-4-neon-high")
        self.assertEqual(data["auxiliary"]["web_extract"]["model"], "claude-sonnet-5-5")


# ---- the throttle switch ------------------------------------------------------------------------------------------
class TestThrottleCommand(unittest.TestCase):
    def test_throttle_records_shows_and_unthrottle_clears(self):
        w = World()
        before = w.text("assistant")
        code, out = w.run("throttle", "claude")
        self.assertEqual(code, 0, out)
        self.assertIn("claude throttled", out)
        self.assertIn("+  model: gemini-helium   # the helpers", out)       # shown, not written
        self.assertEqual(w.text("assistant"), before)
        self.assertEqual(json.loads(w.throttle_file.read_text())["throttled"][0]["what"], "claude")
        code, out = w.run("check")
        self.assertEqual(code, 1, out)                                          # the recorded flag counts
        code, out = w.run("status")
        self.assertIn("Kylie (assistant): Split fallback, rerouted (marked out: claude)", out)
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
        self.assertIn("  model: gemini-helium   # the helpers", w.text("assistant"))

    def test_sync_apply_tells_the_desks_watcher(self):
        """2026-12-29 (t_e6b38319): the first live `sync --apply` left the desk's watcher painting every changed
        backup red ("the desk set on, the file now says off") and offering to put the dead model back."""
        import dataclasses
        import os
        from unittest import mock

        import acd_watch as W
        w = World()
        state = w.root / "acd"
        paths = dataclasses.replace(E.EditPaths.default(), state=state, profiles=w.profiles)
        seed = {"id": "seed", "ts": 1.0, "who": E.WHO, "kind": "backup", "profile": "assistant", "provider": AGY,
                "model": "claude-sonnet-5-5", "before": False, "after": True, "ok": True}
        E._append_history(paths, seed)                       # the desk once switched Kylie's Sonnet backup on
        self.assertEqual(W.look(paths), [])
        with mock.patch.dict(os.environ, {"ACD_STATE": str(state)}):
            code, out = w.run("sync", "--apply", "--throttle", "claude")   # ... and the sync takes it off
        self.assertEqual(code, 0, out)
        self.assertIn("Recorded in the desk's history", out)
        hist = E.read_history(paths)
        self.assertTrue(any(e["kind"] == "accept" and e["key"] == f"backup|{AGY}|claude-sonnet-5-5"
                            and e["after"] is False and "modelcfg sync" in e["who"] for e in hist), hist)
        self.assertEqual(W.look(paths), [])                  # no drift: the watcher expects what sync wrote
        paths.history.write_text(json.dumps(seed) + "\n", encoding="utf-8")
        self.assertEqual([d.key for d in W.look(paths)], [f"backup|{AGY}|claude-sonnet-5-5"])   # without them: red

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


# ---- rework t_2eb99c5a: names, Kylie's blueprint, safety, normalised words ------------------------------------------
SERVICES = ("anthropic", AGY, "openai-codex", "nvidia")


class TestNames(unittest.TestCase):
    def test_the_two_types_are_linear_and_split(self):
        self.assertEqual(M.MODES, ("linear", "split"))
        self.assertEqual(M.MODE_WORDS, {"linear": "Linear fallback", "split": "Split fallback"})

    def test_the_old_mode_names_are_refused(self):
        import tomllib
        for old in ("ladder", "dyn" + "amic"):
            with self.assertRaises(M.BlueprintError) as cm:
                M.parse(tomllib.loads(BLUEPRINT.replace('mode = "split"', f'mode = "{old}"')))
            self.assertIn("mode must be one of linear, split", str(cm.exception))

    def test_no_mode_is_called_dynamic_anywhere(self):
        """Peter ruled out dynamic routing (2026-11-27): the word must not stand for a fallback type anywhere."""
        import re
        word = "dyn" + "amic"
        for name in ("models.toml", "modelcfg.py", "README.md", "acd.py", "tests/test_modelcfg.py",
                     "tests/test_acd_fallback.py"):
            text = (M.REPO / name).read_text(encoding="utf-8")
            self.assertIsNone(re.search(rf"mode\s*=\s*[\"']{word}", text), name)
            self.assertNotIn(f'"{word}"', text, name)
            if name in ("models.toml", "modelcfg.py"):
                self.assertNotIn(word, text.lower(), name)


class TestRepoKylieSplit(unittest.TestCase):
    def setUp(self):
        self.bp = M.load(M.REPO / "models.toml")
        self.kylie = self.bp.agents["assistant"]

    def test_main_is_claude_opus_via_the_claude_subscription(self):
        self.assertEqual(self.kylie.main.pair(), ("anthropic", "claude-opus-5-5"))
        self.assertEqual(self.kylie.effort, "medium")

    def test_vision_is_claude_sonnet_and_antigravity_only_a_later_spare(self):
        """Kylie 2026-11-27: picture reading on Claude Sonnet via Anthropic; Antigravity is out until about 3 Dec."""
        self.assertEqual(pr(self.kylie.vision), ("anthropic", "claude-sonnet-5-5"))
        self.assertNotEqual(self.kylie.vision_spares[0].provider, AGY)
        self.assertEqual(self.kylie.vision_spares[-1].provider, AGY)

    def test_a_mark_on_anthropic_or_claude_now_moves_her_main(self):
        for word in ("anthropic", "claude"):
            w = M.effective(self.kylie, {word})
            self.assertNotEqual(w.main.pair(), ("anthropic", "claude-opus-5-5"), word)
            self.assertEqual(M.hit(w.main, {word}), "", word)
        self.assertEqual(M.effective(self.kylie, {AGY}).main.pair(), ("anthropic", "claude-opus-5-5"))
        self.assertEqual(pr(M.effective(self.kylie, {AGY}).vision), ("anthropic", "claude-sonnet-5-5"))

    def test_one_or_two_marks_never_leave_vision_or_helpers_without_a_live_model(self):
        """Every single mark and every pair of marks (services and families): the main model, helpers and picture
        reading all land on something not marked out, and nothing is unsafe."""
        import itertools
        words = list(SERVICES) + list(M.FAMILIES)
        for n in (1, 2):
            for combo in itertools.combinations(words, n):
                marks: set[str] = set(combo)
                w = M.effective(self.kylie, marks)
                for what, c in (("main", w.main), ("helpers", w.delegation), ("vision", w.vision)):
                    self.assertEqual(M.hit(c, marks), "", f"{what} with {combo}: {c}")
                self.assertEqual(w.stranded, [], combo)
                self.assertEqual(w.dangers, [], combo)

    def test_three_services_out_is_unsafe_and_said_loudly(self):
        w = M.effective(self.kylie, {"anthropic", AGY, "openai-codex"})
        self.assertEqual(w.main.provider, "nvidia")
        self.assertEqual(w.fallback, [])
        self.assertIn("picture reading", w.stranded)
        said = " ".join(w.dangers)
        self.assertIn("no live model for picture reading", said)
        self.assertIn("falls to NVIDIA Nemotron 3.5 Lightning via NVIDIA with NO backup", said)
        self.assertIn("UNSAFE", w.state)
        every = M.effective(self.kylie, set(SERVICES))
        self.assertTrue(every.main_dead)
        self.assertEqual(sorted(every.stranded), ["helpers", "picture reading"])

    def test_split_spares_must_reach_another_service(self):
        import tomllib
        text = BLUEPRINT.replace(f'vision_spares = [{{ provider = "{AGY}", model = "gemini-helium" }}, '
                                 '{ provider = "openai-codex", model = "gpt-5.4-mini" }]',
                                 f'vision_spares = [{{ provider = "{AGY}", model = "gemini-helium" }}]')
        self.assertNotEqual(text, BLUEPRINT)
        with self.assertRaises(M.BlueprintError) as cm:
            M.parse(tomllib.loads(text))
        self.assertIn("vision_spares needs at least one model on a service other than", str(cm.exception))


class TestWordsAreNormalised(unittest.TestCase):
    def test_effective_normalises_an_alias(self):
        plan = M.parse(__import__("tomllib").loads(BLUEPRINT)).agents["assistant"]
        self.assertEqual(M.effective(plan, {"Antigravity"}).main.pair(), M.effective(plan, {AGY}).main.pair())
        self.assertEqual(M.effective(plan, {"Antigravity"}).hits, [AGY])
        self.assertEqual(pairs(M.effective(plan, {"codex"}).fallback),
                         pairs(M.effective(plan, {"openai-codex"}).fallback))

    def test_collect_normalises_and_refuses_a_word_that_names_nothing(self):
        w = World()
        rep = w.report({"agy": "x", "Claude": "y"})
        self.assertEqual(rep.throttled, {AGY: "x", "claude": "y"})
        with self.assertRaises(M.BlueprintError):
            w.report({"bogus": ""})

    def test_a_marks_file_written_by_hand_with_an_alias_counts(self):
        w = World()
        w.throttle_file.parent.mkdir(parents=True)
        w.throttle_file.write_text(json.dumps({"throttled": [{"what": "Antigravity", "since": "2026-11-27T22:00"}]}))
        code, out = w.run("status")
        self.assertIn(f"Marked out (throttled) now: {AGY} (since 2026-11-27T22:00)", out)
        self.assertIn("Kylie (assistant): Split fallback, rerouted", out)
        view = M.desk_view(w.models, w.rules_path, w.throttle_file)
        self.assertEqual(view.throttled, {AGY: "2026-11-27T22:00"})
        w.throttle_file.write_text(json.dumps({"throttled": [{"what": "bogus"}]}))
        view = M.desk_view(w.models, w.rules_path, w.throttle_file)
        self.assertIn("bogus", view.error)
        self.assertEqual(view.throttled, {})
        self.assertIn("assistant", view.agents)                         # the rest is still shown
        self.assertEqual(w.run("check")[0], 2)                          # the command line refuses it outright


class TestRefusesUnsafe(unittest.TestCase):
    MARKS = ("--throttle", "antigravity", "--throttle", "openai-codex")    # the test Kylie: vision has nothing left

    def test_sync_apply_refuses_and_writes_nothing(self):
        w = World()
        before = {p: w.text(p) for p in ("orchestrator", "assistant", "simba")}
        code, out = w.run("sync", "--apply", *self.MARKS)
        self.assertEqual(code, 1, out)
        self.assertIn("REFUSED, nothing written: Kylie (assistant): no live model for picture reading", out)
        self.assertIn("main model falls to NVIDIA Nemotron 3.5 Lightning via NVIDIA with NO backup", out)
        self.assertEqual({p: w.text(p) for p in before}, before)
        self.assertFalse(w.backups.exists())

    def test_dry_run_check_and_status_say_danger(self):
        w = World()
        for cmd in ("check", "status"):
            code, out = w.run(cmd, *self.MARKS)
            self.assertIn("DANGER Kylie (assistant): no live model for picture reading", out, cmd)
            self.assertIn("sync --apply refuses to write this (--force overrides)", out, cmd)
        code, out = w.run("sync", "--dry-run", *self.MARKS)
        self.assertEqual(code, 1, out)
        self.assertIn("DANGER", out)

    def test_force_overrides_on_the_command_line(self):
        w = World()
        code, out = w.run("sync", "--apply", "--force", *self.MARKS)
        self.assertEqual(code, 0, out)
        self.assertIn("wrote", out)

    def test_throttle_apply_refuses_and_records_nothing(self):
        w = World()
        code, out = w.run("throttle", "antigravity", "openai-codex", "--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("Nothing recorded and no settings file written", out)
        self.assertFalse(w.throttle_file.exists())
        self.assertEqual(w.text("assistant"), ASSISTANT)

    def test_a_failed_put_back_is_said_with_the_backup(self):
        w = World()
        real = voicecfg._atomic_write
        calls = []

        def flaky(path, text):
            calls.append(path)
            if len(calls) > 1:
                raise OSError(28, "No space left on device")
            real(path, text)

        def stale_loader(path: Path) -> dict:
            return line_loader(path) if not calls else {"delegation": {"model": "claude-sonnet-5-5"}}

        from unittest import mock
        with mock.patch.object(M.voicecfg, "_atomic_write", flaky):
            done, errors = M.apply(w.report({"claude": ""}), w.backups, stale_loader)
        self.assertEqual(done, [])
        self.assertIn("could NOT be put back (No space left on device)", errors[0])
        self.assertIn(str(w.backups / "assistant-config.yaml"), errors[0])


# ---- the desk's control: preview, then apply (always on a throw-away copy) ----------------------------------------
class TestDeskControl(unittest.TestCase):
    def kw(self, w: World) -> dict:
        return dict(models=w.models, profiles=w.profiles, rules_path=w.rules_path, throttle_file=w.throttle_file)

    def test_desk_view_types_and_marks_read_no_profile(self):
        w = World()
        view = M.desk_view(w.models, w.rules_path, w.throttle_file)
        self.assertEqual(view.agents["orchestrator"].short, "Linear")
        self.assertEqual(view.agents["assistant"].kind, "Split fallback")
        self.assertEqual(view.throttled, {})
        self.assertTrue(view.agents["simba"].locked)
        self.assertEqual([wd for wd, _ in view.services], list(SERVICES))
        w.run("throttle", "claude")
        view = M.desk_view(w.models, w.rules_path, w.throttle_file)
        self.assertEqual(list(view.throttled), ["claude"])
        self.assertEqual(view.agents["assistant"].hits, ("claude",))
        self.assertIn("Gemini Helium", view.agents["assistant"].helpers)

    def test_preview_shows_what_moves_and_writes_nothing(self):
        w = World()
        before = {p: w.text(p) for p in ("orchestrator", "assistant", "simba")}
        mp = M.preview_mark("claude", True, **self.kw(w))
        self.assertEqual((mp.word, mp.out, mp.before), ("claude", True, {}))
        self.assertEqual(list(mp.after), ["claude"])
        self.assertEqual([p.parent.name for p in mp.changes], ["assistant"])
        said = "\n".join(mp.lines)
        self.assertIn("Kylie (assistant): backups Claude Sonnet 5.5 via Antigravity, then", said)
        self.assertIn("helpers Claude Sonnet 5.5 via Claude sub. -> Gemini Helium via Antigravity", said)
        self.assertIn("Jarvis: Linear fallback, nothing moves", said)
        self.assertTrue(any(ln.strip().startswith("+ ") and "gemini-helium" in ln for ln in mp.diff()))
        self.assertEqual((mp.dangers, mp.problems, mp.already), ([], [], []))
        self.assertEqual({p: w.text(p) for p in before}, before)
        self.assertFalse(w.throttle_file.exists())
        self.assertFalse(w.backups.exists())

    def test_apply_does_what_the_preview_showed_with_backup_and_read_back(self):
        w = World()
        old = w.text("assistant")
        mp = M.preview_mark("claude", True, **self.kw(w))
        r = M.apply_mark(mp, backup_dir=w.backups, loader=line_loader, **self.kw(w))
        self.assertTrue(r.ok, r)
        self.assertTrue(r.recorded)
        self.assertEqual(r.written, ["assistant"])
        self.assertEqual(w.text("assistant"), mp.changes[w.cfg("assistant")][1])      # exactly the previewed text
        self.assertEqual((w.backups / "assistant-config.yaml").read_text(encoding="utf-8"), old)
        self.assertEqual(json.loads(w.throttle_file.read_text())["throttled"][0]["what"], "claude")
        self.assertEqual(w.text("orchestrator"), ORCHESTRATOR)
        self.assertIn(M.NEEDS, r.said)
        self.assertIn("open terminal chats keep the old model until a fresh chat is started", M.NEEDS)
        # ... and back: the profile reads as models.toml says with nothing marked
        back = M.preview_mark("claude", False, **self.kw(w))
        r2 = M.apply_mark(back, backup_dir=w.backups, loader=line_loader, **self.kw(w))
        self.assertTrue(r2.ok, r2)
        self.assertEqual(M.read_throttled(w.throttle_file), {})
        self.assertEqual(M.drift(w.report({}).items), [])

    def test_apply_refuses_when_the_marks_or_a_file_changed_since_the_preview(self):
        w = World()
        mp = M.preview_mark("claude", True, **self.kw(w))
        M.write_throttled(w.throttle_file, {"nvidia": "now"})
        r = M.apply_mark(mp, backup_dir=w.backups, loader=line_loader, **self.kw(w))
        self.assertFalse(r.ok)
        self.assertIn("the marks changed since the dry run", r.said[0])
        w.throttle_file.unlink()
        w.cfg("assistant").write_text(ASSISTANT.replace("# keep me", "# Peter edited this meanwhile"))
        r = M.apply_mark(mp, backup_dir=w.backups, loader=line_loader, **self.kw(w))
        self.assertFalse(r.ok)
        self.assertIn("changed since the dry run", r.said[0])
        self.assertFalse(w.throttle_file.exists())
        self.assertFalse(w.backups.exists())

    def test_apply_refuses_an_unsafe_mark_and_records_nothing(self):
        w = World()
        M.write_throttled(w.throttle_file, {AGY: "earlier"})
        mp = M.preview_mark("openai-codex", True, **self.kw(w))
        self.assertTrue(any("no live model for picture reading" in d for d in mp.dangers))
        r = M.apply_mark(mp, backup_dir=w.backups, loader=line_loader, **self.kw(w))
        self.assertFalse(r.ok)
        self.assertTrue(r.said[0].startswith(M.REFUSED))
        self.assertEqual(M.read_throttled(w.throttle_file), {AGY: "earlier"})
        self.assertEqual(w.text("assistant"), ASSISTANT)
        self.assertFalse(w.backups.exists())

    def test_watcher_entries_make_the_desks_watcher_expect_the_new_values(self):
        import acd_watch
        w = World()
        mp = M.preview_mark(AGY, True, **self.kw(w))
        r = M.apply_mark(mp, backup_dir=w.backups, loader=line_loader, **self.kw(w))
        self.assertTrue(r.ok, r)
        entries = M.watcher_entries(mp, r.written, "Agent Control Desk")
        self.assertTrue(entries)
        self.assertTrue(all(e["kind"] == "accept" and e["profile"] == "assistant" for e in entries))
        want = acd_watch.expected(entries)
        self.assertEqual(want[("assistant", "model")]["want"], "gpt-5.4-mini")
        self.assertFalse(want[("assistant", f"backup|{AGY}|claude-sonnet-5-5")]["want"])
        listed = {(d["provider"], d["model"]) for d in line_loader(w.cfg("assistant"))["fallback_providers"]}
        for (prof, key), rec in want.items():
            if key.startswith("backup|"):
                _, svc, model = key.split("|", 2)
                self.assertEqual((svc, model) in listed, rec["want"], key)


# ---- model_aliases (card t_bdf57900) ---------------------------------------------------------------------------------
# The aliases still pointed at names agy 1.6.5 had dropped, and the desk did not manage them at all.
ALIAS_BP = BLUEPRINT.replace("\n[agents.assistant]\n", '''aliases = { agy = false, agy-pro = false, agy-claude = false }

[agents.assistant]
''') + f'''
[aliases]
agy = {{ provider = "{AGY}", model = "gemini-helium" }}
agy-pro = {{ provider = "{AGY}", model = "gemini-4-neon" }}
agy-claude = {{ provider = "{AGY}", model = "claude-sonnet-5-5" }}
'''
ALIAS_BP_KYLIE_FLASH = ALIAS_BP.replace('effort = "medium"\ndelegation =', 'effort = "medium"\n'
                                        f'aliases.agy-flash = {{ provider = "{AGY}", model = "gemini-helium" }}\n'
                                        'delegation =')

ALIASED = ASSISTANT.replace(f'''model_aliases:
  agy-claude:
    provider: {AGY}
    model: claude-sonnet-5-5
''', f'''model_aliases:
  # Peter's note inside the aliases: must survive
  agy:
    provider: {AGY}
    model: gemini-3.8-flash   # the quick one
  agy-claude:
    provider: {AGY}
    model: claude-sonnet-5-5
  agy-pro:
    model: gemini-4-argon
    provider: {AGY}
  gpt:
    model: gpt-6.1-sol
    provider: openai-codex
''')


class TestAliases(unittest.TestCase):
    def world(self, bp: str = ALIAS_BP, assistant: str = ALIASED) -> World:
        return World(blueprint=bp, files={"orchestrator": ORCHESTRATOR, "assistant": assistant, "simba": SIMBA})

    def test_parse_standard_set_agent_override_and_off(self):
        bp = M.parse(__import__("tomllib").loads(ALIAS_BP_KYLIE_FLASH))
        self.assertEqual({k: c.pair() for k, c in bp.aliases.items()},
                         {"agy": (AGY, "gemini-helium"), "agy-pro": (AGY, "gemini-4-neon"),
                          "agy-claude": (AGY, "claude-sonnet-5-5")})
        self.assertEqual(bp.agents["orchestrator"].aliases, {})                     # all three left out (false)
        self.assertEqual(list(bp.agents["assistant"].aliases),
                         ["agy", "agy-pro", "agy-claude", "agy-flash"])
        self.assertEqual(bp.agents["simba"].aliases["agy"].pair(), (AGY, "gemini-helium"))

    def test_bad_alias_tables_are_refused(self):
        def bad(text: str, words: str):
            with self.assertRaises(M.BlueprintError) as cm:
                M.parse(__import__("tomllib").loads(text))
            self.assertIn(words, str(cm.exception))
        bad(ALIAS_BP + f'"agy.pro" = {{ provider = "{AGY}", model = "gemini-4-neon" }}\n', "alias name")
        bad(ALIAS_BP + 'agy-flash = "gemini-helium"\n', "expected { provider")
        bad(ALIAS_BP + "agy-flash = false\n", "expected { provider")     # false only in an agent's own table
        bad(BLUEPRINT + '\naliases = "agy"\n', "must be a table of aliases")

    def test_alias_targets_are_not_throttle_words_and_no_mark_moves_them(self):
        bp = M.parse(__import__("tomllib").loads(ALIAS_BP + 'gpt = { provider = "copilot", model = "x" }\n'))
        self.assertNotIn("copilot", bp.providers())
        w = M.effective(bp.agents["assistant"], {"gemini", AGY})
        self.assertTrue(w.hits)                                                     # the mark moved her models ...
        self.assertEqual(w.aliases["agy"].pair(), (AGY, "gemini-helium"))           # ... but never an alias

    def test_check_reports_each_alias_target_that_differs(self):
        w = self.world()
        code, out = w.run("check")
        self.assertEqual(code, 1, out)
        self.assertIn("Kylie (assistant)  model_aliases.agy.model (line 20): is 'gemini-3.8-flash', "
                      "models.toml says 'gemini-helium'", out)
        self.assertIn("model_aliases.agy-pro.model (line 25): is 'gemini-4-argon', models.toml says 'gemini-4-neon'",
                      out)
        self.assertIn("2 differences", out)                       # the providers and agy-claude match; gpt not managed
        self.assertNotIn("gpt", out)
        self.assertNotIn("(orchestrator)", out)                   # its aliases are all left out: nothing to say

    def test_sync_apply_rewrites_only_the_alias_targets(self):
        w = self.world()
        old = w.text("assistant")
        code, out = w.run("sync", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("-    model: gemini-3.8-flash   # the quick one", out)
        self.assertIn("+    model: gemini-helium   # the quick one", out)
        self.assertEqual(w.text("assistant"), old)                                  # a dry run writes nothing
        done, errors = M.apply(w.report(), w.backups, line_loader)
        self.assertEqual(errors, [])
        self.assertEqual(len(done), 1)
        new = w.text("assistant")
        self.assertEqual((w.backups / "assistant-config.yaml").read_text(encoding="utf-8"), old)
        changed = [ln for ln in difflib_lines(old, new) if ln[:1] in "+-"]
        self.assertEqual(changed, ["-    model: gemini-3.8-flash   # the quick one",
                                   "+    model: gemini-helium   # the quick one",
                                   "-    model: gemini-4-argon",
                                   "+    model: gemini-4-neon"])
        self.assertIn("  # Peter's note inside the aliases: must survive\n", new)
        self.assertIn("  gpt:\n    model: gpt-6.1-sol\n    provider: openai-codex\n", new)  # not managed: untouched
        self.assertEqual(w.text("orchestrator"), ORCHESTRATOR)
        data = line_loader(w.cfg("assistant"))
        self.assertEqual(data["model_aliases"]["agy-pro"], {"model": "gemini-4-neon", "provider": AGY})
        self.assertEqual(M.drift(w.report().items), [])
        self.assertEqual(w.run("check")[0], 0)

    def test_a_missing_alias_is_added_whole_and_a_missing_block_is_a_problem(self):
        w = self.world(ALIAS_BP_KYLIE_FLASH)
        done, errors = M.apply(w.report(), w.backups, line_loader)
        self.assertEqual(errors, [])
        self.assertIn(f"model_aliases:\n  agy-flash:\n    provider: {AGY}\n    model: gemini-helium\n"
                      "  # Peter's note inside the aliases: must survive\n", w.text("assistant"))
        self.assertEqual(M.drift(w.report().items), [])
        w2 = self.world(ALIAS_BP_KYLIE_FLASH, assistant=ASSISTANT.replace(
            f"model_aliases:\n  agy-claude:\n    provider: {AGY}\n    model: claude-sonnet-5-5\n", ""))
        probs = [i for i in M.drift(w2.report().items) if i.profile == "assistant"]
        self.assertTrue(probs)
        self.assertTrue(all(i.problem == "no `model_aliases:` block to put it in" for i in probs), probs)
        code, out = w2.run("sync", "--apply")
        self.assertEqual(code, 1, out)
        self.assertIn("no `model_aliases:` block", out)

    def test_an_alias_only_sync_tells_the_watcher_nothing(self):
        """The desk's watcher follows model, effort and backups only; an alias line it does not know must not be
        put in its history (its look() reads every key there as model/effort/backup)."""
        import dataclasses
        import os
        from unittest import mock

        import acd_watch as W
        w = self.world()
        rep = w.report()
        self.assertEqual(M.accept_entries(rep, ["assistant"], "t", "(test)"), [])
        state = w.root / "acd"
        paths = dataclasses.replace(E.EditPaths.default(), state=state, profiles=w.profiles)
        with mock.patch.dict(os.environ, {"ACD_STATE": str(state)}):
            code, out = w.run("sync", "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("its history is left as it is", out)
        self.assertEqual(E.read_history(paths), [])
        self.assertEqual(W.look(paths), [])

    def test_status_names_the_aliases(self):
        code, out = self.world().run("status")
        self.assertIn("aliases   agy: Gemini Helium via Antigravity; agy-pro: ", out)

    @unittest.skipUnless(voicecfg.HERMES_PY.exists(), "Hermes is not installed on this machine")
    def test_read_back_with_hermes_own_parser(self):
        w = self.world(ALIAS_BP_KYLIE_FLASH)
        done, errors = M.apply(w.report(), w.backups, M.default_loader())
        self.assertEqual(errors, [])
        data = voicecfg.hermes_readback(w.cfg("assistant"))
        self.assertEqual(data["model_aliases"]["agy"], {"provider": AGY, "model": "gemini-helium"})
        self.assertEqual(data["model_aliases"]["agy-flash"], {"provider": AGY, "model": "gemini-helium"})
        self.assertEqual(data["model_aliases"]["agy-pro"], {"model": "gemini-4-neon", "provider": AGY})
        self.assertEqual(data["model_aliases"]["gpt"], {"model": "gpt-6.1-sol", "provider": "openai-codex"})


class TestRepoAliases(unittest.TestCase):
    def setUp(self):
        self.bp = M.load(M.REPO / "models.toml")

    def test_jarviss_mapping_flash_and_default_to_helium_pro_to_neon(self):
        for prof in ("orchestrator", "builder", "assistant", "tax_angel_esther", "wanna-buffet", "gamer"):
            al = self.bp.agents[prof].aliases
            for name in ("agy", "agy-flash"):
                self.assertEqual(al[name].pair(), (AGY, "gemini-helium"), (prof, name))
            self.assertEqual(al["agy-pro"].pair(), (AGY, "gemini-4-neon"), prof)
            if prof != "gamer":
                self.assertEqual(al["antigravity"].pair(), (AGY, "gemini-helium"), prof)
                self.assertEqual(al["agy-claude"].pair(), (AGY, "claude-sonnet-5-5"), prof)
                self.assertEqual(al["agy-opus"].pair(), (AGY, "claude-opus-5-5"), prof)

    def test_gamer_has_no_claude_alias(self):
        al = self.bp.agents["gamer"].aliases
        self.assertEqual(sorted(al), ["agy", "agy-flash", "agy-pro"])
        self.assertFalse(any(M.family(c.model) == "claude" for c in al.values()))

    def test_no_alias_names_a_retired_model(self):
        for prof, plan in self.bp.agents.items():
            for name, c in plan.aliases.items():
                self.assertNotIn(c.model, ("gemini-3.8-flash", "gemini-4-argon", "gemini-4-carbon-medium",
                                           "gemini-4-neon-medium"), (prof, name))


def difflib_lines(old: str, new: str) -> list[str]:
    import difflib
    return [ln.rstrip("\n") for ln in difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                                            n=0) if not ln.startswith(("---", "+++", "@@"))]

if __name__ == "__main__":
    unittest.main()
