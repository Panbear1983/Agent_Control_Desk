"""The Antigravity model names the desk offers must be names `agy` actually lists.

agy updated itself to 1.6.5 on 2026-12-28 and dropped Gemini 3.8 Flash and Gemini 4 Argon. The desk kept offering
them, models.toml kept writing them, and Gamer (the one agent with a Gemini main model) died on every run
(card t_521f9ed2 -> t_e6b38319). These tests hold every Antigravity name in the desk against agy 1.6.5's list.

  .venv/bin/python -m unittest tests.test_agy_models
  ACD_LIVE_AGY_MODELS=1 .venv/bin/python -m unittest tests.test_agy_models    (also asks the real `agy models`;
                                                                             lists models only, no model turn)
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import unittest

import tests  # noqa: F401  (throw-away state folder, fake herdr)

import acd_data as D
import acd_edit as E
import modelcfg as M
import settings as S

AGY = D.AGY

# `agy models` on 2026-12-29, agy 1.6.5 (id, then agy's own label)
AGY_165 = """Fetching available models...
gemini-4-neon-high\tGemini Neon (High)
gemini-4-neon-xhigh\tGemini Neon (XHigh)
gemini-4-neon-medium\tGemini Neon (Medium)
gemini-4-neon-low\tGemini Neon (Low)
gemini-4-carbon-medium\tGemini Carbon (Medium)
gemini-4-carbon-high\tGemini Carbon (High)
gemini-4-carbon-low\tGemini Carbon (Low)
gemini-helium-high\tGemini Helium (High)
gemini-helium-xhigh\tGemini Helium (XHigh)
gemini-helium-medium\tGemini Helium (Medium)
gemini-helium-low\tGemini Helium (Low)
gemini-4-hydrogen-high\tGemini Hydrogen (High)
gemini-4-hydrogen-xhigh\tGemini Hydrogen (XHigh)
gemini-4-hydrogen-medium\tGemini Hydrogen (Medium)
gemini-4-hydrogen-low\tGemini Hydrogen (Low)
gemini-pro-orchestrator-neon\tOrchestrator (Neon)
gemini-pro-orchestrator\tOrchestrator (Carbon)
claude-opus-5-5-low\tClaude Opus 5.5 (Low)
claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
claude-sonnet-5-5-low\tClaude Sonnet 5.5 (Low)
claude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)
claude-sonnet-5-5-high\tClaude Sonnet 5.5 (High)
"""
RETIRED = ("gemini-3.8-flash", "gemini-4-argon")
EFFORT = re.compile(r"-(low|medium|high|xhigh)$")


def listed(text: str) -> tuple[set[str], set[str]]:
    """(every id agy prints, every base name: an id without its effort ending)."""
    ids = {ln.split()[0] for ln in text.splitlines() if ln.strip() and not ln.lower().startswith("fetching")}
    return ids, {EFFORT.sub("", i) for i in ids}


def on_list(model: str, text: str) -> bool:
    """agy takes a base name with an effort, or an exact id."""
    ids, bases = listed(text)
    return model in ids or model in bases or EFFORT.sub("", model) in bases


def desk_antigravity_names() -> dict[str, str]:
    """Every Antigravity model name the desk can offer or write -> where it comes from."""
    out = {m: "acd_edit.MODELS" for m in E.MODELS[AGY]}
    for rung, (service, models) in E.LADDER_MODELS.items():
        if service == AGY:
            out.update({m: f"acd_edit.LADDER_MODELS[{rung}]" for m in models})
    bp = M.load(M.REPO / "models.toml")
    out.update({c.model: f"models.toml [ladder] {k}" for k, c in bp.ladder.items() if c.provider == AGY})
    for prof, plan in bp.agents.items():
        for what, c in [("model", plan.main), ("delegation", plan.delegation), ("vision", plan.vision),
                        *plan.ladder, *(("spare", s) for s in plan.delegation_spares + plan.vision_spares)]:
            if c is not None and c.provider == AGY:
                out[c.model] = f"models.toml [agents.{prof}] {what}"
        for name, c in plan.aliases.items():
            if c.provider == AGY:
                out[c.model] = f"models.toml [agents.{prof}] alias {name}"
    return out


class TestDeskNamesAreOnAgysList(unittest.TestCase):
    def test_every_antigravity_name_the_desk_offers_is_on_agy_165s_list(self):
        for model, where in desk_antigravity_names().items():
            self.assertTrue(on_list(model, AGY_165), f"{model} ({where}) is not on agy 1.6.5's list")

    def test_the_voice_desks_own_gemini_is_on_the_list(self):
        self.assertTrue(on_list(S.GEMINI_MODEL, AGY_165), S.GEMINI_MODEL)

    def test_the_retired_names_are_no_longer_offered_but_still_read_plainly(self):
        names = desk_antigravity_names()
        for old in RETIRED:
            self.assertNotIn(old, names)
            self.assertFalse(on_list(old, AGY_165), old)
            self.assertNotEqual(D.model_name(old), old)          # an old log line still says "Gemini 3.8 Flash"

    def test_every_new_gemini_has_a_plain_name(self):
        for model in E.LADDER_MODELS["ag_gemini"][1]:
            self.assertTrue(D.model_name(model).startswith("Gemini "), model)
            self.assertEqual(D.model_family(model), "Gemini", model)
            self.assertEqual(D.rung_of(AGY, model), "ag_gemini", model)

    def test_a_desk_name_that_is_gone_is_caught(self):
        self.assertFalse(on_list("gemini-3.8-flash", AGY_165))
        self.assertTrue(on_list("gemini-helium", AGY_165))
        self.assertTrue(on_list("gemini-4-neon-medium", AGY_165))


class TestGamerStaysOnGemini(unittest.TestCase):
    """Jarvis 2026-12-29: Gamer never runs on Claude (it must not touch Peter's Claude allowance)."""

    def setUp(self):
        self.plan = M.load(M.REPO / "models.toml").agents["gamer"]
        self.want = M.effective(self.plan, set())

    def test_main_is_the_fast_gemini_and_the_first_backup_a_stronger_one(self):
        self.assertEqual(self.want.main.pair(), (AGY, "gemini-helium"))
        self.assertEqual(self.want.effort, "low")
        self.assertEqual(self.want.fallback[0].pair(), (AGY, "gemini-4-neon"))

    def test_no_claude_anywhere(self):
        for c in [self.want.main, *self.want.fallback]:
            self.assertNotEqual(M.family(c.model), "claude", c)
            self.assertNotEqual(c.provider, "anthropic", c)
        self.assertNotIn("ag_claude", [k for k, _ in self.plan.ladder])


@unittest.skipUnless(os.environ.get("ACD_LIVE_AGY_MODELS") == "1" and shutil.which("agy"),
                     "live check only with ACD_LIVE_AGY_MODELS=1 and agy installed")
class TestLiveAgyModels(unittest.TestCase):
    def test_every_desk_name_is_on_the_live_list(self):
        res = subprocess.run(["agy", "models"], capture_output=True, text=True, timeout=60)
        if res.returncode != 0 or not listed(res.stdout)[0]:
            self.skipTest(f"agy models gave nothing usable (exit {res.returncode})")
        for model, where in desk_antigravity_names().items():
            self.assertTrue(on_list(model, res.stdout), f"{model} ({where}) is not on the live `agy models` list")
        self.assertTrue(on_list(S.GEMINI_MODEL, res.stdout), S.GEMINI_MODEL)


if __name__ == "__main__":
    unittest.main()
