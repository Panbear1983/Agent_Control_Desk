"""The desk's Fallback type row and its o key (card t_2eb99c5a): each agent's type (Linear / Split), the marks on the
top strip, and marking a service out or back through modelcfg, a dry run first and a write only on an armed desk.
Everything runs on a throw-away world (tests/acdfix.py): Peter's real profiles, marks and backups are never read or
written.

  .venv/bin/python -m unittest tests.test_acd_fallback
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import unittest

import tests  # noqa: F401  (throw-away state folder, fake herdr)
from tests import acdfix as F
from tests.test_modelcfg import line_loader

import acd
import acd_data as D
import acd_edit as E
import acd_watch as W
import modelcfg as M
from textual.widgets import OptionList

AGY = F.AGY
LIGHTNING = "nvidia/nemotron-3.5-lightning-30b-a3b"

# matches tests/acdfix.config_yaml: backups AGY Claude Opus, AGY Gemini 3.8 Flash, NVIDIA (no ChatGPT rung)
BLUEPRINT = f'''
[ladder]
ag_claude = {{ provider = "{AGY}", model = "claude-sonnet-5-5" }}
ag_gemini = {{ provider = "{AGY}", model = "gemini-3.8-flash" }}
codex = {{ provider = "openai-codex", model = "gpt-5.4-mini" }}
nvidia = {{ provider = "nvidia", model = "{LIGHTNING}" }}

[agents.orchestrator]
mode = "linear"
model = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
effort = "medium"
ag_claude = "claude-opus-5-5"
codex = false

[agents.assistant]
mode = "split"
model = {{ provider = "anthropic", model = "claude-opus-5-5" }}
effort = "medium"
ag_claude = "claude-opus-5-5"
codex = false
delegation = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
vision = {{ provider = "anthropic", model = "claude-sonnet-5-5" }}
delegation_spares = [{{ provider = "{AGY}", model = "gemini-3.8-flash" }}, {{ provider = "nvidia", model = "{LIGHTNING}" }}]
vision_spares = [{{ provider = "{AGY}", model = "gemini-3.8-flash" }}]

[agents.tax_angel_esther]
mode = "linear"
model = {{ provider = "anthropic", model = "claude-opus-5-5" }}
effort = "medium"
ag_claude = "claude-opus-5-5"
codex = false

[agents.wanna-buffet]
mode = "linear"
model = {{ provider = "anthropic", model = "claude-opus-5-5" }}
effort = "medium"
ag_claude = "claude-opus-5-5"
codex = false
'''

HANDS = ("delegation:\n  model: claude-sonnet-5-5\n  provider: anthropic\n"
         "auxiliary:\n  vision:\n    provider: anthropic\n    model: claude-sonnet-5-5\n")


def fallback_world(armed: bool = False):
    """F.edit_world plus models.toml, the marks file and Kylie's Hands blocks, all in the throw-away folder."""
    w = F.edit_world(armed=armed)
    cfg = w.profiles / "assistant" / "config.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8") + HANDS, encoding="utf-8")
    models = w.root / "models.toml"
    models.write_text(BLUEPRINT, encoding="utf-8")
    throttle = w.root / "acd-state" / "throttled.json"
    w.edit = dataclasses.replace(w.edit, models=models, throttle=throttle)
    w.paths = dataclasses.replace(w.paths, fallback=lambda: M.desk_view(models, w.edit.rules, throttle))
    w.models, w.throttle = models, throttle
    return w


def make_app(w, **more):
    more.setdefault("tester", None)
    more.setdefault("watching", False)
    return acd.Desk(collector=lambda: D.collect(w.paths, yaml_loader=F.lines_loader, now=w.now,
                                                desk=E.record(w.edit), watch=W.view(w.edit, now=w.now)),
                    autostart=False, edit=w.edit, loader=line_loader, **more)


async def show(app, pilot) -> None:
    app.apply_snapshot(await asyncio.to_thread(app.collector))
    await pilot.pause()


async def settle(app, pilot) -> None:
    for _ in range(3):
        await app.workers.wait_for_complete()
        await pilot.pause()


def flat(app) -> str:
    parts = [str(app.screen.query_one(f"#{x}").render()) for x in ("box-title", "box-text", "box-keys")]
    return " ".join(" ".join(parts).split())


def cell(snap, row_key: str, profile: str) -> acd.Cell:
    return acd.cell_of(acd.Row(row_key, row_key), F.agent(snap, profile))


class TheRowAndTheStrip(unittest.TestCase):
    def test_each_agent_shows_its_type_and_the_strip_says_what_is_marked_out(self):
        w = fallback_world()
        snap = F.edit_collect(w)
        self.assertIn("fallback", [r.key for r in acd.rows_of(snap)])
        rows = [r.key for r in acd.rows_of(snap)]
        self.assertEqual(rows[rows.index("section:ladder") + 1], "fallback")       # first row of the ladder section
        self.assertEqual((cell(snap, "fallback", "orchestrator").status, cell(snap, "fallback", "orchestrator").words),
                         (D.GREEN, "Linear"))
        kylie = cell(snap, "fallback", "assistant")
        self.assertEqual((kylie.status, kylie.words, kylie.setting), (D.GREEN, "Split", "fallback"))
        self.assertIn("Kylie: Split fallback. The main model (the Brain) talks", " ".join(kylie.detail))
        simba = cell(snap, "fallback", "simba")
        self.assertEqual((simba.status, simba.words), (D.GREY, "locked"))
        strip = acd.systems_text(snap).plain
        self.assertIn("marked out: nothing (o marks a service out)", strip)
        self.assertIn(acd.MARK_KEY, acd.keys_text(300, mark=True).plain)
        self.assertNotIn(acd.MARK_KEY, acd.keys_text(300).plain)

    def test_a_mark_turns_kylie_blue_and_an_unsafe_one_red(self):
        w = fallback_world()
        M.write_throttled(w.throttle, {"anthropic": "2026-11-27T22:40:00"})
        snap = F.edit_collect(w)
        kylie = cell(snap, "fallback", "assistant")
        self.assertEqual((kylie.status, kylie.words), (D.BLUE, "Split · rerouted"))
        self.assertIn("Main model now: Claude Opus 5.5 via Antigravity", " ".join(kylie.detail))
        self.assertEqual(cell(snap, "fallback", "orchestrator").words, "Linear")    # a linear agent never moves
        self.assertIn(f"marked out: {D.service_name('anthropic')} since 2026-11-27 22:40", acd.systems_text(snap).plain)
        M.write_throttled(w.throttle, {"anthropic": "x", AGY: "y"})
        kylie = cell(F.edit_collect(w), "fallback", "assistant")
        self.assertEqual((kylie.status, kylie.words), (D.RED, "Split · unsafe"))
        self.assertIn("no live model for picture reading", kylie.detail[0])

    def test_a_desk_without_models_toml_has_no_row_and_no_key(self):
        w = F.edit_world()
        snap = F.edit_collect(w)
        self.assertIsNone(snap.fallback)
        self.assertNotIn("fallback", [r.key for r in acd.rows_of(snap)])
        self.assertNotIn("marked out", acd.systems_text(snap).plain)


class OnTheDesk(unittest.IsolatedAsyncioTestCase):
    async def pick(self, app, pilot, token: str) -> None:
        await pilot.press("o")
        await pilot.pause()
        self.assertIsInstance(app.screen, acd.PickPopup)
        tokens = [t for t, _ in app.screen.rows]
        app.screen.query_one("#box-list", OptionList).highlighted = tokens.index(token)
        await pilot.press("enter")
        await settle(app, pilot)

    async def test_unarmed_o_shows_the_dry_run_offers_no_yes_and_writes_nothing(self):
        w = fallback_world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await show(app, pilot)
            await pilot.press("o")
            await pilot.pause()
            rows = dict(app.screen.rows)
            self.assertEqual(rows["out:anthropic"], f"{D.service_name('anthropic')}: in use  ->  mark it out")
            self.assertIn(f"out:{AGY}", rows)
            self.assertIn("Only Kylie (Split fallback) moves; Linear agents keep their fixed order.",
                          str(app.screen.query_one("#box-note").render()))
            await pilot.press("escape")
            await pilot.pause()
            await self.pick(app, pilot, "out:anthropic")
            self.assertIsInstance(app.screen, acd.NoticePopup)
            box = flat(app)
            for words in (f"Mark {D.service_name('anthropic')} out? (dry run)", "What moves:",
                          "Kylie (assistant): main model Claude Opus 5.5 via Claude sub. -> Claude Opus 5.5 via "
                          "Antigravity", "helpers Claude Sonnet 5.5 via Claude sub. -> Gemini 3.8 Flash via Antigravity",
                          "picture reading Claude Sonnet 5.5 via Claude sub. -> Gemini 3.8 Flash via Antigravity",
                          "Jarvis, Esther, Wanna Buffet: Linear fallback, nothing moves",
                          "The exact line changes (1 settings file)", "assistant/config.yaml:",
                          "+ provider: antigravity-subscription-directsdk",
                          "an open terminal chat keeps the old model until a fresh chat is started",
                          "read back with Hermes' own parser", "DRY RUN", "Enter or Esc closes"):
                self.assertIn(words, box)
            self.assertNotIn("Y =", box, "an unarmed desk offers nothing to say yes to")
            await pilot.press("y")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.TableScreen)
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing")

    async def test_armed_o_then_y_marks_out_writes_with_backup_and_marks_back(self):
        w = fallback_world(armed=True)
        cfg = w.profiles / "assistant" / "config.yaml"
        old = cfg.read_text(encoding="utf-8")
        jarvis = (w.profiles / "orchestrator" / "config.yaml").read_text(encoding="utf-8")
        app = make_app(w, launcher_armed=True)
        async with app.run_test(size=(220, 60)) as pilot:
            await show(app, pilot)
            self.assertTrue(app.is_armed)
            await self.pick(app, pilot, f"out:{AGY}")
            box = flat(app)
            self.assertIn("Kylie (assistant): backups Claude Opus 5.5 via Antigravity, then Gemini 3.8 Flash via "
                          "Antigravity, then NVIDIA Nemotron 3.5 Lightning via NVIDIA -> NVIDIA Nemotron 3.5 "
                          "Lightning via NVIDIA", box)
            self.assertIn(f"Y = yes, mark {D.service_name(AGY)} out and write 1 settings file", box)
            await pilot.press("y")
            await settle(app, pilot)
            self.assertIsInstance(app.screen, acd.ResultPopup)
            said = flat(app)
            self.assertIn("marked out", said)
            self.assertIn("wrote", said)
            await pilot.press("escape")
            await show(app, pilot)
            self.assertEqual(cell(app.snapshot, "fallback", "assistant").words, "Split · rerouted")
            self.assertIn("marked out: " + D.service_name(AGY), acd.systems_text(app.snapshot).plain)
            # ... and back
            await self.pick(app, pilot, f"back:{AGY}")
            await pilot.press("y")
            await settle(app, pilot)
            await pilot.press("escape")
            await show(app, pilot)
            self.assertEqual(cell(app.snapshot, "fallback", "assistant").words, "Split")
        self.assertEqual(json.loads(w.throttle.read_text(encoding="utf-8")), {"throttled": []})
        backups = list((w.edit.config_backups).glob("*-modelcfg/assistant-config*.yaml"))
        self.assertEqual(len(backups), 2)
        first = next(b for b in backups if b.name == "assistant-config.yaml")
        self.assertEqual(first.read_text(encoding="utf-8"), old)                 # the first backup: as it was
        self.assertEqual((w.profiles / "orchestrator" / "config.yaml").read_text(encoding="utf-8"), jarvis)
        back = cfg.read_text(encoding="utf-8")
        self.assertEqual([ln for ln in back.splitlines() if "Agent Control Desk" not in ln],
                         [ln for ln in old.splitlines() if "Agent Control Desk" not in ln])
        hist = E.read_history(w.edit)
        self.assertTrue(hist and all(e["kind"] == "accept" for e in hist))
        self.assertEqual(W.look(w.edit, now=w.now), [], "the desk's watcher sees no drift after its own mark")

    async def test_armed_desk_refuses_an_unsafe_mark_in_red_and_offers_no_yes(self):
        w = fallback_world(armed=True)
        M.write_throttled(w.throttle, {AGY: "earlier"})
        before = F.tree_hashes(w.root)
        app = make_app(w, launcher_armed=True)
        async with app.run_test(size=(220, 60)) as pilot:
            await show(app, pilot)
            await self.pick(app, pilot, "out:anthropic")
            box = flat(app)
            self.assertIn("REFUSED: the desk will not write this.", box)
            self.assertIn("no live model for picture reading", box)
            self.assertIn("main model falls to NVIDIA Nemotron 3.5 Lightning via NVIDIA with NO backup", box)
            self.assertNotIn("Y =", box)
            await pilot.press("y")
            await settle(app, pilot)
        self.assertEqual(F.tree_hashes(w.root), before, "nothing written")

    async def test_enter_on_the_fallback_row_is_the_same_as_o(self):
        w = fallback_world()
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await show(app, pilot)
            self.assertTrue(app.screen.go("fallback", "Kylie"))
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.PickPopup)
            self.assertEqual(str(app.screen.query_one("#box-title").render()), acd.MARK_TITLE)

    async def test_a_desk_without_models_toml_says_so_on_o(self):
        w = F.edit_world()
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await show(app, pilot)
            await pilot.press("o")
            await pilot.pause()
            self.assertIn("does not read models.toml", flat(app))


if __name__ == "__main__":
    unittest.main()
