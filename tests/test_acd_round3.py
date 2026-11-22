"""Offline tests: round 3 of the follow-up fixes, from Kylie's retest of e03b018 (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-22-acd-followup-round3.md).

    1. the mark      a would-be group row's name STARTS with "dry run, not saved" (the row-name column is about 26
                     characters wide; the mark at the end was cut off), its group name is what gets cut, with "…";
                     a would-be column has the mark above its name. Proved on the drawn screen, not only in the data.
    2. g's box       "every agent marked in" marks only agents that HAVE a bot; the ones with no bot are named as
                     "no bot, marked not in this group" in the choice, the box and the result, and their cells are
                     blank: the box and the grid agree, agent by agent
    3. n, entry only a profile that already has a column: the name step and the confirm never say "new agent" or
                     "fill its column"; they say only its entry is added and its column stays
    4. the red line  after g the cursor lands on the new row's first red cell, so the strip under the table says its
                     "what to do" at once; the full line is there for a not-a-member cell and for a no-bot cell,
                     also in a narrow window (the strip's three-line cut drops other facts first)
    5. one rule      "no bot" is red only where the agent is marked in a group row; grey in the old team-group row;
                     said in the g box, the "mark it in" confirm and the README

Throw-away folders only, made-up group IDs and bot tokens, a fake Telegram; urllib's urlopen is a tripwire for the
whole module. Nothing real is read, written or contacted.

    .venv/bin/python -m unittest tests.test_acd_round3 -v

ACD_PROOF_OUT=<folder> also writes what the headless desk drew (plain text of the screen and the strip) there.
"""
import dataclasses
import io
import os
import re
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
from tests.test_acd_followup import NOnTheDesk, WHEN, agent, body_text, builder_world  # noqa: E402
from tests.test_acd_groups import BOT, FakeTelegram, member, world  # noqa: E402
from tests.test_acd_table import make_app, menu_list, pick, settle, show  # noqa: E402
from textual.widgets import Input, OptionList  # noqa: E402

FAMILY = "-1001000000031"           # made up: this repository is public
LONG = "Family and friends of the whole team 26"          # 39 characters, under the 40 a name may have
NOT_MEMBER_HINT = ("What to do: in Telegram, add Kylie's bot (the bot of Kylie's Telegram private chat) to \"{g}\"; "
                   "only a person can add a bot. Then press c to check again.")
NO_BOT_HINT = ("What to do: Esther needs a Telegram bot of its own first (the row \"Telegram private chat\"), or Enter "
               "marks it not in this group.")
PROOF = Path(os.environ["ACD_PROOF_OUT"]) if os.environ.get("ACD_PROOF_OUT") else None


def _tripwire(*_a, **_k):
    raise AssertionError("a test tried to reach the real Telegram (urllib.request.urlopen)")


_PATCH = mock.patch.object(urllib.request, "urlopen", _tripwire)


def setUpModule():
    _PATCH.start()


def tearDownModule():
    _PATCH.stop()


def screen_lines(app) -> list:
    """What the headless terminal shows, character for character: the same picture export_screenshot draws."""
    from rich.console import Console
    width, height = app.size
    con = Console(width=width, height=height, file=io.StringIO(), force_terminal=True, color_system="truecolor",
                  record=True, legacy_windows=False, safe_box=False)
    con.print(app.screen._compositor.render_update(full=True, screen_stack=app._background_screens, simplify=False))
    return con.export_text(styles=False).splitlines()


def table_screen(app):
    return next(s for s in reversed(app.screen_stack) if isinstance(s, acd.TableScreen))


def strip(app) -> str:
    """The strip under the table, its wrapped lines joined again (textwrap breaks only at spaces)."""
    return str(table_screen(app).query_one("#strip").render()).replace("\n", " ")


def keep(name: str, app, *more: str) -> None:
    if PROOF is None:
        return
    PROOF.mkdir(parents=True, exist_ok=True)
    text = "\n".join(screen_lines(app)) + "\n\n---- the strip under the table ----\n" \
        + str(table_screen(app).query_one("#strip").render()) + "\n" + "".join("\n" + m for m in more)
    (PROOF / f"{name}.txt").write_text(text, encoding="utf-8")


async def walk_g(test, app, pilot, name: str, which: int) -> str:
    """g on the desk: a name, the made-up ID, Telegram's (fake) answers, then a choice. Returns the box's text."""
    await pilot.press("g")
    await pilot.pause()
    for text in (name, FAMILY):
        test.assertIsInstance(app.screen, acd.AskPopup)
        app.screen.query_one("#box-input", Input).value = text
        await pilot.press("enter")
        await pilot.pause()
    await settle(app, pilot)
    box = body_text(app) + "\n" + "\n".join(lbl for _t, lbl in app.screen.rows)
    app.screen.query_one("#box-list", OptionList).highlighted = which
    await pilot.press("enter")
    await settle(app, pilot)
    return box


# ---- 1. the mark can be seen ------------------------------------------------------------------------------------
class TheMarkComesFirst(unittest.TestCase):
    def test_a_would_be_rows_name_starts_with_the_mark_and_only_the_group_name_is_cut(self):
        g = D.GroupView(FAMILY, LONG, False, {}, {}, {}, preview=True)
        row = acd.Row(acd.group_key(FAMILY), acd.group_label(g), group=g)
        self.assertTrue(row.label.startswith(acd.PREVIEW + ": "), row.label)
        drawn = acd.label_cell(row, acd.LABEL_WIDTH).plain
        self.assertLessEqual(len(drawn), acd.LABEL_WIDTH, drawn)
        self.assertTrue(drawn.startswith("  " + acd.PREVIEW + ": "), drawn)
        self.assertTrue(drawn.endswith("…"), "a long name says it was cut")
        short = dataclasses.replace(g, name="Family")
        self.assertEqual(acd.label_cell(acd.Row("k", acd.group_label(short), group=short), 28).plain,
                         "  dry run, not saved: Family")
        saved = dataclasses.replace(g, preview=False)
        self.assertEqual(acd.group_label(saved), f"Telegram group: {LONG}", "a saved row's name is as before")
        self.assertEqual(acd.strip_name(row), f"Telegram group \"{LONG}\" ({acd.PREVIEW})")


class TheMarkOnTheScreen(unittest.IsolatedAsyncioTestCase):
    async def test_the_drawn_row_shows_the_mark(self):
        w = world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w, telegram=FakeTelegram())
        async with app.run_test(size=(200, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await walk_g(self, app, pilot, LONG, 1)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            self.assertTrue(screen.go(acd.group_key(FAMILY), "Kylie"))
            await pilot.pause()
            lines = screen_lines(app)
            row_lines = [ln for ln in lines if "dry run, not saved: " in ln]
            self.assertEqual(len(row_lines), 1, "the would-be row is on the screen, its mark visible\n"
                             + "\n".join(lines))
            self.assertRegex(row_lines[0], rf"^\s+dry run, not saved: {LONG}\s+■",
                             "the mark whole; since round 4 the row names make room, so the long name is whole too")
            self.assertIn("not a member", row_lines[0], "the mark is on the same line as the row's lights")
            keep("1_would_be_row_long_name", app)
        self.assertEqual(F.tree_hashes(w.root), before, "the dry run wrote nothing")

    async def test_the_drawn_column_shows_the_mark(self):
        w = builder_world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w)
        async with app.run_test(size=(200, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await NOnTheDesk.walk_n(self, app, pilot)
            await pilot.press("y")
            await settle(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            self.assertTrue(screen.go("model", "Builder"))
            await pilot.pause()
            lines = screen_lines(app)
            head = next(i for i, ln in enumerate(lines) if acd.PREVIEW in ln and "Setting" not in ln)
            self.assertIn("Builder", lines[head + 1], "the name right under the mark")
            keep("1_would_be_column", app)
        self.assertEqual(F.tree_hashes(w.root), before, "the dry runs wrote nothing")


# ---- 2. g's box and the grid agree ------------------------------------------------------------------------------
class TheBoxAndTheGridAgree(unittest.IsolatedAsyncioTestCase):
    async def test_every_agent_marked_in_means_every_agent_with_a_bot(self):
        w = world(armed=False)                                       # Esther has no bot token
        before = F.tree_hashes(w.root)
        fake = FakeTelegram({(FAMILY, BOT["orchestrator"]): member("jarvis_fake_bot")})
        app = make_app(w, telegram=fake)
        async with app.run_test(size=(220, 62)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            box = await walk_g(self, app, pilot, "Family", 1)
            self.assertIn("add it with every agent that has a bot marked in (4)", box)
            self.assertIn("Esther: no bot, marked not in this group", box)
            self.assertIn("No bot of its own, so marked not in this group whichever you pick: Esther.", box)
            r = app.last_results[0]
            self.assertTrue(r.ok and r.dry, r.message)
            inside = re.search(r"\(in it: ([^)]*)\)", r.message).group(1).split(", ")
            self.assertEqual(sorted(inside), ["Jarvis", "Kylie", "Simba", "Wanna Buffet"], r.message)
            self.assertIn("Not in it: Esther (no bot, marked not in this group).", r.message)
            keep("2_g_result_box", app, r.message)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            row = next(x for x in screen.rows if x.key == acd.group_key(FAMILY))
            for v in app.snapshot.agents:
                cell = acd.cell_of(row, v)
                self.assertEqual(not cell.blank, v.name in inside, f"{v.name}: the box and the grid disagree")
            self.assertTrue(screen.go(row.key, "Esther"))
            await pilot.pause()
            self.assertTrue(screen.at()[2].blank)
            self.assertIn("No bot: Esther has no Telegram bot of its own, so it is marked not in the Telegram group "
                          "\"Family\".", strip(app))
        self.assertEqual(F.tree_hashes(w.root), before)

    async def test_only_the_found_agents_still_leaves_the_no_bot_agent_out_and_says_so(self):
        w = world(armed=False)
        app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        async with app.run_test(size=(220, 62)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await walk_g(self, app, pilot, "Family", 0)
            r = app.last_results[0]
            self.assertIn("(in it: Jarvis)", r.message)
            self.assertIn("Not in it: Esther (no bot, marked not in this group).", r.message)


# ---- 3. n for a profile that already has a column -------------------------------------------------------------
class EntryOnlyWords(unittest.IsolatedAsyncioTestCase):
    async def test_the_name_step_and_the_confirm_never_say_new_agent_or_fill_its_column(self):
        w = builder_world(armed=False)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await pilot.press("n")
            await pilot.pause()
            rows = [t for t, _ in app.screen.rows]
            app.screen.query_one("#box-list", OptionList).highlighted = rows.index("builder")
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.AskPopup)
            name_step = body_text(app)
            self.assertIn("Builder's entry in the Voice Desk list: its name", name_step)
            self.assertIn("Builder already has a column on the desk; only its entry will be added", name_step)
            self.assertNotIn("new agent", name_step.lower())
            keep("3_n_name_step", app)
            await pilot.press("escape")
            await pilot.pause()
            await NOnTheDesk.walk_n(self, app, pilot)
            words = body_text(app).replace("\n", " ")
            self.assertNotIn("fill its column", words)
            self.assertNotIn("new agent", words.lower())
            self.assertIn("Builder already has a column on the desk. Only its entry will be added", words)
            self.assertIn("Builder's column stays where it is.", words)
            self.assertIn("Dry run: its column will be shown that way", words)
            keep("3_n_confirm", app)

    async def test_a_profile_with_no_column_yet_is_still_a_new_agent(self):
        w = builder_world(armed=False)
        app = make_app(w)
        async with app.run_test(size=(220, 60)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            app.raw_snapshot = app.snapshot = dataclasses.replace(
                app.snapshot, agents=tuple(v for v in app.snapshot.agents if v.profile != "builder"))
            await pilot.press("n")
            await pilot.pause()
            rows = dict(app.screen.rows)
            self.assertIn("new: no column on the desk yet", rows["builder"])
            app.screen.query_one("#box-list", OptionList).highlighted = list(rows).index("builder")
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("New agent: its name", body_text(app))


# ---- 4. the red "what to do" line, seen without moving the cursor --------------------------------------------------
class TheRedLineIsSeen(unittest.IsolatedAsyncioTestCase):
    async def test_after_g_the_cursor_is_on_the_first_red_cell_and_the_strip_says_what_to_do(self):
        for size in ((220, 62), (120, 50)):                       # a wide window, and a narrow one
            with self.subTest(size=size):
                w = world(armed=False)
                before = F.tree_hashes(w.root)
                app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
                async with app.run_test(size=size) as pilot:
                    await pilot.pause()
                    await show(app, pilot)
                    await walk_g(self, app, pilot, "Family", 1)
                    self.assertIn("The cursor is on the new row, on its first red cell", app.last_results[0].message)
                    await pilot.press("escape")                   # the result box closes: nothing else is pressed
                    await pilot.pause()
                    row, col, cell = app.screen.at()
                    self.assertEqual((row.key, col.name, cell.status), (acd.group_key(FAMILY), "Kylie", D.RED))
                    said = strip(app)
                    self.assertIn(NOT_MEMBER_HINT.format(g="Family"), said)
                    self.assertIn("Kylie, Telegram group \"Family\" (dry run, not saved): ", said)
                    keep(f"4_not_a_member_{size[0]}x{size[1]}", app)
                self.assertEqual(F.tree_hashes(w.root), before)

    async def test_the_no_bot_cell_marked_in_shows_red_with_what_to_do(self):
        w = world(armed=True)
        self.assertTrue(TG.add_group(w.edit, FAMILY, "Family", {p: True for p in ("orchestrator", "assistant",
                                     "tax_angel_esther", "wanna-buffet", "simba")}, now=WHEN).ok)
        E.set_armed(w.edit, False)                                # a saved row, on a desk that is not armed
        before = F.tree_hashes(w.root)
        app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        async with app.run_test(size=(120, 50)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await pilot.press("c")                                # read-only: asks the (fake) Telegram again
            await settle(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            screen = app.screen
            self.assertTrue(screen.go(acd.group_key(FAMILY), "Esther"))
            await pilot.pause()
            cell = screen.at()[2]
            self.assertEqual((cell.status, cell.short), (D.RED, "no bot"))
            self.assertIn(NO_BOT_HINT, strip(app))
            keep("4_no_bot_marked_in_120x50", app)
            self.assertTrue(screen.go(acd.group_key(FAMILY), "Kylie"))
            await pilot.pause()
            self.assertIn(NOT_MEMBER_HINT.format(g="Family"), strip(app))
            keep("4_not_a_member_saved_row_120x50", app)
        self.assertEqual(F.tree_hashes(w.root), before)


# ---- 5. one rule for "no bot" ------------------------------------------------------------------------------------
class OneNoBotRule(unittest.IsolatedAsyncioTestCase):
    def test_red_only_where_marked_in_grey_in_the_old_row_blank_where_not_in(self):
        w = world()
        TG.add_group(w.edit, FAMILY, "Family", {"tax_angel_esther": True}, now=WHEN)
        TG.add_group(w.edit, "-1001000000032", "Work", {"tax_angel_esther": False}, now=WHEN)
        snap = F.edit_collect(w)
        checks = TG.check_group(FAMILY, [v.profile for v in snap.agents], w.edit.profiles, FakeTelegram())
        snap = dataclasses.replace(snap, groups=tuple(dataclasses.replace(g, checks=checks) for g in snap.groups))
        esther = agent(snap, "tax_angel_esther")
        rows = {r.key: r for r in acd.rows_of(snap)}
        marked_in = acd.cell_of(rows[acd.group_key(FAMILY)], esther)
        not_in = acd.cell_of(rows[acd.group_key("-1001000000032")], esther)
        old = acd.cell_at("presence:tg_group", esther)
        self.assertEqual((marked_in.status, marked_in.short), (D.RED, "no bot"))
        self.assertTrue(not_in.blank)
        self.assertEqual((old.status, old.words), (D.GREY, "no bot"), "the old row's colour is unchanged")
        self.assertIn("red only where an agent with no Telegram bot of its own is marked in a group row",
                      acd.NO_BOT_RULE)
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        self.assertIn("red only where the agent is marked in a group row", readme)

    async def test_the_rule_is_in_the_g_box_and_in_the_mark_it_in_confirm(self):
        w = world(armed=False)
        app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        async with app.run_test(size=(220, 62)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            box = await walk_g(self, app, pilot, "Family", 1)
            self.assertIn(acd.NO_BOT_RULE, box.replace("\n", " "))
            await pilot.press("escape")
            await pilot.pause()
        w = world(armed=True)
        TG.add_group(w.edit, FAMILY, "Family", {"orchestrator": True}, now=WHEN)
        E.set_armed(w.edit, False)
        app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        async with app.run_test(size=(220, 62)) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await pilot.press("c")
            await settle(app, pilot)
            await pilot.press("escape")
            await pilot.pause()
            await show(app, pilot)
            app.group_checks[(FAMILY, "tax_angel_esther")] = TG.check_one("", FAMILY, FakeTelegram())
            await show(app, pilot)
            self.assertTrue(app.screen.go(acd.group_key(FAMILY), "Esther"))
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertIn("mark it in this group", menu_list(app))
            spec = app.screen.spec
            said = " ".join(spec.describe("mark|in"))
            self.assertIn("Esther has no Telegram bot of its own, so its cell will show \"no bot\" in red.", said)
            self.assertIn(acd.NO_BOT_RULE, said)
            pick(app, "mark|in")
            await pilot.pause()
            await pilot.press("enter")                            # the confirm step: what Y would do, said before Y
            await pilot.pause()
            drawn = " ".join(" ".join(ln.replace("│", " ").split()) for ln in screen_lines(app))
            self.assertIn("will show \"no bot\" in red", drawn)
            self.assertIn("is red only where an agent with no Telegram bot of its own is marked in a group row",
                          drawn)
            keep("5_mark_in_confirm", app)
            await pilot.press("escape")                           # no: nothing is marked, nothing written


if __name__ == "__main__":
    unittest.main()
