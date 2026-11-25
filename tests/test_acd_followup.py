"""Offline tests: the follow-up fixes from Kylie's hands-on test of 2026-11-19 (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-19-acd-followup-from-kylie-test.md).

    1. n             offers only what is not a column yet; a profile that IS a column but has no Voice Desk list
                     entry is said plainly and n adds just the entry; a profile the rules hide is not offered
    2. team group    an agent with no Telegram bot is never "on" in a Telegram cell: the old team-group row and the
                     new group rows both say "no bot"; the old row's switch and settings are unchanged
    3. tense         every confirm box speaks in the future until Y; only a real result says what was done
    4. u, dry run    PROVED BY EXECUTION: every kind of change the desk can undo, made for real on an armed copy,
                     then u on an UNARMED desk with a tripwire on every way to write a file or start a program:
                     nothing is written, nothing is run, and the box says "dry run: nothing will change"
    5. dry run shows the would-be group row (green / red / blank and the red hint) and the would-be column are SHOWN
                     on the table, marked "dry run, not saved", and nothing is written

Throw-away folders only, made-up group IDs and bot tokens, a fake Telegram; urllib's urlopen is a tripwire for the
whole module. Nothing real is read, written or contacted.

    .venv/bin/python -m unittest tests.test_acd_followup -v
"""
import builtins
import contextlib
import dataclasses
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_edit as E  # noqa: E402
import acd_groups as TG  # noqa: E402
import acd_mount as M  # noqa: E402
import acd_reach as AR  # noqa: E402
import acd_parity as P  # noqa: E402
import gridstate as G  # noqa: E402
import voicecfg  # noqa: E402
from tests.test_acd_groups import BOT, FakeTelegram, TOKENS, member, screen_text, world  # noqa: E402
from tests.test_acd_table import make_app, menu_list, pick, settle, show  # noqa: E402
from textual.widgets import Input, OptionList  # noqa: E402

WHEN = dt.datetime(2026, 11, 19, 12, 0, 0)
L = F.lines_loader
FAMILY = "-1001000000011"           # made up: this repository is public
NV = ("nvidia", "nvidia/nemotron-3.5-lightning-30b-a3b")
# past tense that tells of the change itself as done (a confirm box must not say it before Y)
PAST = re.compile(r"(?<!be )(?<!been )\b(changed|were touched|was touched|was added|were added|was removed|"
                  r"were removed|was written|were written|was stored)\b|\bSaved:|\bUndone:", re.I)


def _tripwire(*_a, **_k):
    raise AssertionError("a test tried to reach the real Telegram (urllib.request.urlopen)")


_PATCH = mock.patch.object(urllib.request, "urlopen", _tripwire)


def setUpModule():
    _PATCH.start()


def tearDownModule():
    _PATCH.stop()


def body_text(app) -> str:
    out = []
    for name in ("box-title", "box-note", "box-text", "box-body", "box-confirm", "box-keys"):
        for wdg in app.screen.query(f"#{name}"):
            out.append(str(wdg.render()))
    return "\n".join(out)


def builder_world(armed: bool = False):
    """The desk's usual fake world, plus Builder: a Hermes profile folder (so a column on the desk) with no entry in
    the Voice Desk list and no Telegram bot, a Team Room member; and a "default" folder the rules hide."""
    w = F.with_grid(F.edit_world(armed=armed))
    for prof in ("builder", "default"):
        (w.profiles / prof / "logs").mkdir(parents=True, exist_ok=True)
        (w.profiles / prof / "config.yaml").write_text(F.config_yaml("claude-opus-5-5", "anthropic", "high"),
                                                       encoding="utf-8")
    room = json.loads((w.root / "members.json").read_text(encoding="utf-8"))
    room["members"].append({"profile": "builder", "handle": "builder", "name": "Builder"})
    (w.root / "members.json").write_text(json.dumps(room), encoding="utf-8")
    w.edit = dataclasses.replace(w.edit, herdr=str(w.root / "no-herdr-here"))
    return w


def agent(snap, profile):
    return next(v for v in snap.agents if v.profile == profile)


# ---- 1. n offers only what is not a column yet ------------------------------------------------------------------
class WhatNOffers(unittest.TestCase):
    def test_a_column_with_no_entry_is_offered_as_entry_only_and_a_hidden_profile_not_at_all(self):
        w = builder_world()
        self.assertIn("builder", D.discover_profiles(w.paths.profiles, D.load_rules(w.paths.rules)),
                      "Builder IS a column on the desk")
        self.assertIn("builder", [p for p, _ in P.addable(w.edit)], "and has no entry in the Voice Desk list")
        offered, left_out = P.offers(w.edit)
        self.assertIn(("builder", True), [(o.profile, o.on_desk) for o in offered])
        self.assertTrue(all(o.on_desk for o in offered), "every profile here is a column already: none is NEW")
        self.assertEqual(left_out, ["default"], "the rules hide it: an entry would not give it a column")
        label = P.offer_label(next(o for o in offered if o.profile == "builder"))
        self.assertIn("already has a column on the desk", label)
        self.assertIn("add only its entry", label)
        self.assertNotIn("new", label.lower().replace("knew", ""))

    def test_a_profile_that_is_not_a_column_yet_is_offered_as_new(self):
        w = builder_world()
        offered, _ = P.offers(w.edit, on_desk={"orchestrator", "assistant"})       # a desk read before Builder came
        o = next(x for x in offered if x.profile == "builder")
        self.assertEqual((o.profile, o.on_desk), ("builder", False))
        self.assertIn("new: no column on the desk yet", P.offer_label(o))


class NOnTheDesk(unittest.IsolatedAsyncioTestCase):
    async def walk_n(self, app, pilot) -> list:
        await pilot.press("n")
        await pilot.pause()
        self.assertIsInstance(app.screen, acd.PickPopup)
        rows = list(app.screen.rows)
        app.screen.query_one("#box-list", OptionList).highlighted = [t for t, _ in rows].index("builder")
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("enter")                       # its Hermes name, as offered
        await pilot.pause()
        app.screen.query_one("#box-input", Input).value = "builder, bob"
        await pilot.press("enter")
        await pilot.pause()
        rows2 = [t for t, _ in app.screen.rows]
        app.screen.query_one("#box-list", OptionList).highlighted = rows2.index(acd.SILENT)
        await pilot.press("enter")
        await pilot.pause()
        return rows

    async def test_n_says_builder_already_has_a_column_and_adds_only_its_entry(self):
        w = builder_world(armed=True)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            self.assertIn("builder", [v.profile for v in app.snapshot.agents], "Builder is a column before n")
            rows = await self.walk_n(app, pilot)
            labels = dict(rows)
            self.assertIn("already has a column on the desk", labels["builder"])
            self.assertNotIn("default", labels, "a profile the rules hide is never offered")
            words = body_text(app)
            self.assertIn("Add Builder's entry to the Voice Desk list?", words)
            self.assertIn("Builder already has a column on the desk. Only its entry will be added", words)
            self.assertIsNone(PAST.search(words), words)
            await pilot.press("y")
            await settle(app, pilot)
            added = app.last_results[0]
            self.assertTrue(added.ok and not added.dry, added.message)
        raw = Path(w.edit.voice.toml).read_text(encoding="utf-8")
        self.assertIn("[agents.builder]", raw)


# ---- 2. no bot is never "on" ------------------------------------------------------------------------------------
class NoBotIsNeverOn(unittest.TestCase):
    def test_the_old_team_group_row_says_no_bot_and_keeps_its_switch(self):
        w = builder_world()
        snap = F.edit_collect(w)
        b = agent(snap, "builder")
        p = next(x for x in b.presence if x.key == "tg_group")
        self.assertEqual(p.words, "no bot")
        c = acd.cell_at("presence:tg_group", b)
        self.assertEqual((c.words, c.status), ("no bot", D.GREY))
        self.assertEqual(c.setting, "team_room", "the same one switch as before: nothing about it changed")
        self.assertIn("no bot", c.detail[0])
        self.assertNotIn(": on:", c.detail[0])
        self.assertIn("copied into the group by the lead's bot", " ".join(c.detail))
        self.assertFalse([x.text for x in snap.warnings if "Builder" in x.text and "agree" in x.text],
                         "no false 'the two doors do not agree' warning comes with it")
        # an agent WITH a connected bot is still "on", green
        jarvis = acd.cell_at("presence:tg_group", agent(snap, "orchestrator"))
        self.assertEqual((jarvis.words, jarvis.status), ("on", D.GREEN))

    def test_the_old_row_and_the_new_group_rows_agree_for_every_agent_with_no_bot(self):
        w = world()                                                   # Esther has no bot token
        TG.add_group(w.edit, FAMILY, "Family", {p: True for p in ("orchestrator", "assistant", "tax_angel_esther",
                                                                  "wanna-buffet", "simba")}, now=WHEN)
        snap = F.edit_collect(w)
        checks = TG.check_group(FAMILY, [v.profile for v in snap.agents], w.edit.profiles,
                                FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        snap = dataclasses.replace(snap, groups=tuple(dataclasses.replace(g, checks=checks) for g in snap.groups))
        row = next(r for r in acd.rows_of(snap) if r.key == acd.group_key(FAMILY))
        esther = agent(snap, "tax_angel_esther")
        new = acd.cell_of(row, esther)
        old = acd.cell_at("presence:tg_group", esther)
        self.assertTrue(new.words.startswith("no bot"), new.words)
        self.assertEqual(old.words, "no bot")
        for v in snap.agents:
            has_bot = bool(TG.bot_token(w.edit.profiles, v.profile)) and \
                f"{v.profile}:telegram" in json.loads(w.edit.gateway_state.read_text())["platforms"]
            if has_bot:
                continue
            for c in (acd.cell_at("presence:tg_group", v), acd.cell_of(row, v)):
                self.assertNotEqual(c.words.split(acd.MODE_SPLIT)[0], "on", v.profile)
                self.assertNotEqual(c.status, D.GREEN, v.profile)


# ---- 3. the future tense until Y --------------------------------------------------------------------------------
class FutureTenseUntilY(unittest.IsolatedAsyncioTestCase):
    def test_the_needs_sentences_have_a_future_form_and_a_dry_result_uses_it(self):
        for past in (P.NEEDS_AGENT, P.NEEDS_HERE, P.NEEDS_PHRASE):
            self.assertIsNotNone(PAST.search(past), "the real result keeps its past tense")
            self.assertIsNone(PAST.search(P.ahead(past)), P.ahead(past))
            self.assertIn("will", P.ahead(past))
        w = builder_world()
        r = P.add_agent(w.edit, "Builder", "builder", None, profile="builder", now=WHEN)
        self.assertTrue(r.dry)
        self.assertEqual(r.needs, P.NEEDS_AGENT_AHEAD, "a dry run says what WOULD change, not what changed")

    async def test_every_cell_menu_confirm_on_the_desk_speaks_before_the_change(self):
        """Every cell of the desk that opens a menu: every choice's confirm lines and the sentence under them."""
        w = builder_world(armed=False)
        app = make_app(w)
        seen = 0
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            for (key, cid), cell in screen.cells.items():
                if not cell.setting:
                    continue
                col = next(c for c in screen.cols if acd.col_id(c) == cid)
                spec = app.spec_for(col, cell.setting)
                if spec is None or spec.locked:
                    continue
                for o in spec.options:
                    if o.disabled or o.now or o.goes_on:
                        continue
                    text = " ".join(spec.describe(o.token)) + " " + P.ahead(spec.needs)
                    self.assertIsNone(PAST.search(text), f"{key} / {cid} / {o.token}: {text}")
                    seen += 1
        self.assertGreater(seen, 100, "the audit really looked at the desk's menus")

    async def test_the_n_d_and_u_boxes_speak_before_the_change(self):
        w = builder_world(armed=True)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await NOnTheDesk.walk_n(self, app, pilot)
            n_box = body_text(app)
            self.assertIn("will be added", n_box)
            self.assertIn(P.NEEDS_AGENT_AHEAD, n_box.replace("\n", " "))
            self.assertIsNone(PAST.search(n_box), n_box)
            await pilot.press("y")
            await settle(app, pilot)
            self.assertIn(P.NEEDS_AGENT, " ".join(r.needs for r in app.last_results), "the result: past tense")
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            await pilot.press("d")
            await pilot.pause()
            app.screen.query_one("#box-list", OptionList).highlighted = \
                [t for t, _ in app.screen.rows].index("builder")
            await pilot.press("enter")
            await pilot.pause()
            d_box = body_text(app)
            self.assertIn("will be removed", d_box)
            self.assertIsNone(PAST.search(d_box), d_box)
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("u")
            await pilot.pause()
            u_box = body_text(app)
            self.assertIn("Undo will run it backwards", u_box)
            self.assertIsNone(PAST.search(u_box.split("The newest change from the desk:")[0]), u_box)


# ---- 4. u on a desk that is not armed: proved by running it --------------------------------------------------------
class Tripwire:
    """Every way the desk could write a file or start a program, replaced for the length of a `with`: a write
    anywhere but a dry run's own throw-away copy (a folder named acd-dryrun-*) raises, and so does any program."""

    WRITE = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC

    def __init__(self) -> None:
        self.blocked: list = []
        self.sandboxed = 0
        self.readbacks: list = []                         # Hermes' own reader, run on a throw-away copy only
        self.inside = False

    def allowed(self, path, dir_fd=None) -> bool:
        """A path inside a dry run's throw-away copy. A file descriptor (os.fdopen of what the guarded os.open made)
        and a name relative to an open folder (shutil.rmtree inside a checked folder) were checked one step before."""
        if isinstance(path, int) or dir_fd is not None:
            return True
        try:
            parts = Path(os.fsdecode(path)).parts
        except TypeError:
            return False
        ok = any(p.startswith("acd-dryrun-") for p in parts)
        self.sandboxed += ok
        return ok

    def refuse(self, what, path=""):
        self.blocked.append(f"{what} {path}")
        raise AssertionError(f"a dry run tried to {what} {path}")

    def __enter__(self):
        real_open, real_os_open, real_run, real_popen = builtins.open, os.open, subprocess.run, subprocess.Popen
        tw = self

        def guarded_open(file, mode="r", *a, **k):
            if any(c in str(mode) for c in "wax+") and not tw.allowed(file):
                tw.refuse("open for writing", file)
            return real_open(file, mode, *a, **k)

        def guarded_os_open(path, flags, *a, **k):
            if flags & Tripwire.WRITE and not tw.allowed(path, k.get("dir_fd")):
                tw.refuse("os.open for writing", path)
            return real_os_open(path, flags, *a, **k)

        def one_path(name, real):
            def guarded(path, *a, **k):
                if not tw.allowed(path, k.get("dir_fd")):
                    tw.refuse(name, path)
                return real(path, *a, **k)
            return guarded

        def two_paths(name, real):
            def guarded(src, dst, *a, **k):
                if not (tw.allowed(src) and tw.allowed(dst)) and not (name.startswith("copy") and tw.allowed(dst)):
                    tw.refuse(name, f"{src} -> {dst}")
                return real(src, dst, *a, **k)
            return guarded

        def no_program(*a, **k):
            argv = a[0] if a else k.get("args")
            # the one program a dry run may start: Hermes' own settings reader (voicecfg.hermes_readback), which only
            # parses a file and prints it, and only on a file inside the dry run's throw-away copy
            if isinstance(argv, (list, tuple)) and len(argv) == 5 and str(argv[0]) == str(voicecfg.HERMES_PY) \
                    and argv[1] == "-c" and "y.safe_load(open(sys.argv[2]" in str(argv[2]) \
                    and any(p.startswith("acd-dryrun-") for p in Path(str(argv[4])).parts):
                tw.readbacks.append(str(argv[4]))
                tw.inside = True
                try:
                    return real_run(*a, **k)
                finally:
                    tw.inside = False
            tw.refuse("start a program", str(argv))

        def guarded_popen(*a, **k):
            if tw.inside:                                 # the allowed reader above, on its way through run()
                return real_popen(*a, **k)
            tw.refuse("start a program", str(a[0] if a else k.get("args")))

        self.stack = contextlib.ExitStack()
        patch = lambda obj, name, new: self.stack.enter_context(mock.patch.object(obj, name, new))  # noqa: E731
        patch(builtins, "open", guarded_open)
        patch(io, "open", guarded_open)
        patch(os, "open", guarded_os_open)
        for name in ("remove", "unlink", "rmdir", "mkdir", "makedirs", "chmod", "truncate", "utime"):
            patch(os, name, one_path(f"os.{name}", getattr(os, name)))
        for name in ("replace", "rename", "link", "symlink"):
            patch(os, name, two_paths(f"os.{name}", getattr(os, name)))
        for name in ("copy", "copy2", "copyfile", "move"):
            patch(shutil, name, two_paths(name, getattr(shutil, name)))
        patch(shutil, "rmtree", one_path("shutil.rmtree", shutil.rmtree))
        for name in ("run", "call", "check_call", "check_output"):
            patch(subprocess, name, no_program)
        patch(subprocess, "Popen", guarded_popen)
        patch(os, "system", no_program)
        return self

    def __exit__(self, *exc):
        self.stack.close()
        return False


def armed_changes(w, room) -> dict:
    """One change of EVERY kind the desk can undo, made for real on the armed copy. kind -> the change's result."""
    gid = "-1001000000021"
    pins = w.root / "pins"
    pins.mkdir(exist_ok=True)
    w.edit = dataclasses.replace(w.edit, pins=pins, reach=pins / "voice_reach.json")
    steps = {
        "model": lambda: E.change_model("assistant", "claude-sonnet-5-5", w.edit, loader=L, now=WHEN),
        "effort": lambda: E.change_effort("assistant", "high", w.edit, loader=L, now=WHEN),
        "backup": lambda: E.set_backup("assistant", *NV, False, w.edit, loader=L, now=WHEN),
        "ladder": lambda: E.set_ladder("tax_angel_esther", [("openai-codex", "gpt-5.4-mini")], w.edit, loader=L,
                                       now=WHEN),
        "rule": lambda: E.change_rules("assistant", {"speaks_in_team_room": False}, w.edit, now=WHEN),
        "voice": lambda: E.change_voice("kylie", "voice", "en-US-AriaNeural", w.edit, now=WHEN),
        "voice_place": lambda: E.set_voice_place("kylie", "tg_group", G.OFF, w.edit, now=WHEN),
        "agent": lambda: P.add_agent(w.edit, "Builder", "builder", None, profile="builder", now=WHEN),
        "language": lambda: P.set_override(w.edit, "kylie", "zh", now=WHEN),
        "tg_groups": lambda: TG.add_group(w.edit, gid, "Family", {"orchestrator": True}, now=WHEN),
        "tg_group_mode": lambda: TG.set_mode(w.edit, gid, "orchestrator", G.ALWAYS, now=WHEN),
        "mount": lambda: M.mount(w.edit, "claude", "aaaaaaaa-1111-4111-8111-111111111111", now=WHEN),
        "voice_reach": lambda: AR.set_mode(w.edit, "assistant", "background", name="Kylie", now=WHEN),
        "team_room": lambda: E.set_team_room("assistant", False, w.edit, runner=room, now=WHEN, loader=L),
    }
    return {kind: step for kind, step in steps.items()}


class UndoOnADryRunDesk(unittest.TestCase):
    def test_every_kind_the_desk_can_undo_is_covered_here(self):
        w = builder_world(armed=True)
        self.assertEqual(set(armed_changes(w, None)), set(E.UNDOABLE),
                         "a new kind of change the desk can undo must be added to this proof")

    def test_u_on_an_unarmed_desk_writes_nothing_and_runs_nothing_for_every_kind(self):
        for kind in E.UNDOABLE:
            with self.subTest(kind=kind):
                w = builder_world(armed=True)
                room = F.FakeTeamRoom(w)
                steps = armed_changes(w, room)
                if kind == "tg_group_mode":
                    self.assertTrue(steps["tg_groups"]().ok)
                done = steps[kind]()
                self.assertTrue(done.ok and not done.dry, f"{kind}: {done.message}")
                last = E.last_undoable(w.edit)
                self.assertEqual(last["kind"], kind)
                E.set_armed(w.edit, False)                          # the desk is now NOT armed
                before = F.tree_hashes(w.root)
                calls = len(room.calls)
                with Tripwire() as tw:
                    r = E.undo(w.edit, loader=L, runner=room)
                self.assertEqual(tw.blocked, [], f"{kind}: a dry-run undo tried to write or run something")
                self.assertTrue(r.dry, f"{kind}: {r.message}")
                self.assertIn("DRY RUN, nothing written", r.message)
                self.assertEqual(F.tree_hashes(w.root), before, f"{kind}: a file changed")
                self.assertEqual(len(room.calls), calls, f"{kind}: the Team Room's command was run")
                self.assertEqual(E.last_undoable(w.edit)["id"], last["id"], "the change is still there to undo")

    def test_the_tripwire_really_trips(self):
        w = builder_world(armed=True)
        with Tripwire() as tw:
            with self.assertRaises(AssertionError):
                E.change_effort("assistant", "high", w.edit, loader=L, now=WHEN)
        self.assertTrue(tw.blocked, "an ARMED change is caught by the tripwire, so a silent dry run means something")


class UndoBoxOnTheDesk(unittest.IsolatedAsyncioTestCase):
    async def test_u_says_dry_run_nothing_will_change_and_y_writes_nothing(self):
        w = builder_world(armed=True)
        self.assertTrue(E.set_ladder("tax_angel_esther", [("openai-codex", "gpt-5.4-mini")], w.edit, loader=L,
                                     now=WHEN).ok)
        E.set_armed(w.edit, False)
        before = F.tree_hashes(w.root)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await pilot.press("u")
            await pilot.pause()
            words = body_text(app)
            self.assertIn("Undo the newest change? (dry run: nothing will change)", words)
            self.assertIn(acd.UNDO_DRY, words)
            self.assertIn("backups change from", words)
            await pilot.press("y")
            await settle(app, pilot)
            r = app.last_results[0]
            self.assertTrue(r.dry, r.message)
        self.assertEqual(F.tree_hashes(w.root), before)


# ---- 5. a dry run SHOWS the would-be row and column ------------------------------------------------------------
class DryRunShows(unittest.IsolatedAsyncioTestCase):
    async def type_in(self, app, pilot, text: str) -> None:
        self.assertIsInstance(app.screen, acd.AskPopup)
        app.screen.query_one("#box-input", Input).value = text
        await pilot.press("enter")
        await pilot.pause()

    async def add_row(self, app, pilot, which: int) -> None:
        await pilot.press("g")
        await pilot.pause()
        await self.type_in(app, pilot, "Family")
        await self.type_in(app, pilot, FAMILY)
        await settle(app, pilot)
        self.assertIn("nothing will be written", screen_text(app))
        app.screen.query_one("#box-list", OptionList).highlighted = which
        await pilot.press("enter")
        await settle(app, pilot)

    async def test_g_on_a_dry_run_shows_the_row_with_its_lights_and_writes_nothing(self):
        w = world(armed=False)
        before = F.tree_hashes(w.root)
        fake = FakeTelegram({(FAMILY, BOT["orchestrator"]): member("jarvis_fake_bot"),
                             (FAMILY, BOT["simba"]): member("simba_fake_bot")})
        app = make_app(w, telegram=fake)
        key = acd.group_key(FAMILY)
        async with app.run_test(size=(220, 62)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await self.add_row(app, pilot, 1)                     # every agent marked in
            r = app.last_results[0]
            self.assertTrue(r.ok and r.dry, r.message)
            self.assertIn("marked \"dry run, not saved\"", r.message)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            row = next(x for x in screen.rows if x.key == key)
            self.assertTrue(row.label.startswith(acd.PREVIEW + ": "), "the mark first (Kylie 2026-11-22)")
            self.assertTrue(screen.go(key, "Jarvis"))
            await pilot.pause()
            self.assertEqual(screen.at()[2].status, D.GREEN, "member, and its bot connected")
            self.assertTrue(screen.go(key, "Kylie"))
            await pilot.pause()
            kylie = screen.at()[2]
            self.assertEqual((kylie.status, kylie.short), (D.RED, "not a member"))
            strip = str(screen.query_one("#strip").render())
            self.assertIn("Dry run, not saved", strip)
            self.assertIn("add Kylie's bot", " ".join(kylie.detail))
            self.assertIn("press c to check again", " ".join(kylie.detail))
            self.assertTrue(screen.go(key, "Esther"))
            await pilot.pause()
            # no bot of its own: "every agent" leaves it marked not in, blank (Kylie 2026-11-22, round 3)
            self.assertTrue(screen.at()[2].blank)
            # c asks Telegram again about the would-be row too (read-only); Kylie's bot was added meanwhile
            fake.answers[(FAMILY, BOT["assistant"])] = member("kylie_fake_bot")
            await pilot.press("c")
            await settle(app, pilot)
            await show(app, pilot)
            screen = app.screen
            self.assertTrue(screen.go(key, "Kylie"))
            await pilot.pause()
            self.assertEqual(screen.at()[2].status, D.GREEN)
            # Enter on a would-be cell changes nothing: it only offers to take the picture away
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.CellMenu)
            self.assertIn("take this picture off the screen", menu_list(app))
            pick(app, "forget")
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("enter")
            await settle(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            self.assertNotIn(key, [x.key for x in app.screen.rows])
        self.assertEqual(F.tree_hashes(w.root), before, "the dry run wrote nothing at all")
        self.assertEqual({c[0] for c in fake.calls}, {"getChatMember"}, "only the read-only membership question")
        for text in (screen_text(app),):
            for tok in TOKENS.values():
                self.assertNotIn(tok, text)

    async def test_g_with_only_the_found_agents_shows_blank_cells(self):
        w = world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        async with app.run_test(size=(220, 62)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await self.add_row(app, pilot, 0)                     # only the agents found in it
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            key = acd.group_key(FAMILY)
            self.assertTrue(screen.go(key, "Kylie"))
            await pilot.pause()
            self.assertTrue(screen.at()[2].blank)
            self.assertTrue(screen.go(key, "Jarvis"))
            await pilot.pause()
            self.assertEqual(screen.at()[2].status, D.GREEN)
        self.assertEqual(F.tree_hashes(w.root), before)

    async def test_n_on_a_dry_run_shows_the_would_be_column_and_writes_nothing(self):
        w = builder_world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            self.assertIsNone(agent(app.snapshot, "builder").setup, "before n: the column as it always was")
            await NOnTheDesk.walk_n(self, app, pilot)
            self.assertIn("marked \"dry run, not saved\"", body_text(app).replace("\n", " "))
            await pilot.press("y")
            await settle(app, pilot)
            added = app.last_results[0]
            self.assertTrue(added.ok and added.dry, added.message)
            self.assertIn("column shows it", added.message)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            b = agent(app.snapshot, "builder")
            self.assertTrue(b.preview)
            self.assertEqual((b.kind, b.voice_key, b.call_names), ("hermes", "builder", ("builder", "bob")))
            self.assertIsNotNone(b.setup, "the column is filled as the entry would fill it")
            screen = app.screen
            self.assertTrue(screen.go("presence:tg_private", "Builder"))
            await pilot.pause()
            c = screen.at()[2]
            self.assertEqual(c.status, D.RED, "no Telegram bot token: red, not set up")
            self.assertEqual(c.detail[0], acd.PREVIEW_COLUMN)
            self.assertIn("Dry run, not saved", str(screen.query_one("#strip").render()))
            head = str(screen.query_one("#table").ordered_columns[[acd.col_id(x) for x in screen.cols]
                                                                  .index("builder") + 1].label)
            self.assertIn(acd.PREVIEW, head)
            # a would-be column is never changed: not by its cells, not by a whole row
            self.assertTrue(screen.go("effort", "Builder"))
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("take this picture off the screen", menu_list(app))
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            app.action_reread()                                    # a fresh read keeps the picture
            await settle(app, pilot)
            self.assertTrue(agent(app.snapshot, "builder").preview)
        self.assertEqual(F.tree_hashes(w.root), before, "the dry run wrote nothing at all")


if __name__ == "__main__":
    unittest.main()
