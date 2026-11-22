"""Offline tests: round 4 of the follow-up fixes, from Kylie's retest of d580f4a (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-22-acd-followup-round4.md).

    1. the sentence  the strip under the table, on a red cell of a dry run's would-be group row, keeps the whole
                     sentence "Dry run, not saved: this row is only shown, so its lights can be seen; ..." (and the red
                     "what to do") whatever the length of the group's name and the width of the window; on main a
                     long name, or a 120-wide window, dropped it and left only "(dry run, not saved)" in the head
    2. the column    right after the FIRST would-be row is added, the row-name column is already wide enough for the
                     mark and the group's name (on main it was cut to "Test…" until a second row came)
    2b. Chinese      the same, measured in screen cells: a Chinese character takes two, so af94951 (which counted
                     characters) drew "家庭與朋友群組" as "家庭與朋" at 160x45, clipped with no ellipsis

Both proved on the drawn screen of a headless desk, not only in the data. Throw-away folders only, made-up group IDs
and bot tokens, a fake Telegram; urllib's urlopen is a tripwire for the whole module.

    .venv/bin/python -m unittest tests.test_acd_round4 -v

ACD_PROOF_OUT=<folder> also writes what the headless desk drew (plain text of the screen and the strip) there.
"""
import dataclasses
import re
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from rich.cells import cell_len

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_groups as TG  # noqa: E402
from tests.test_acd_groups import BOT, FakeTelegram, member, world  # noqa: E402
from tests.test_acd_round3 import (FAMILY, LONG, NOT_MEMBER_HINT, _tripwire, keep, screen_lines, strip,  # noqa: E402
                                   walk_g)
from tests.test_acd_table import make_app, show  # noqa: E402

_PATCH = mock.patch.object(urllib.request, "urlopen", _tripwire)
SENTENCE = ("Dry run, not saved: this row is only shown, so its lights can be seen; nothing was written, the desk's "
            "group list does not have it.")                     # Kylie's words, as the brief quotes them
SHORT = "Test group"


def setUpModule():
    _PATCH.start()


def tearDownModule():
    _PATCH.stop()


def drawn(app) -> str:
    """The whole drawn screen as one line of words: a sentence the strip wrapped over lines reads whole again."""
    return " ".join(" ".join(ln.replace("│", " ").split()) for ln in screen_lines(app))


def columns_agree(test, app) -> None:
    """Each agent column is either on the screen (its name whole in the header) or named by the "more columns" line,
    never both: the wider row names and the taller strip leave no column cut and no stale note."""
    lines = screen_lines(app)
    header = lines[next(i for i, ln in enumerate(lines) if ln.lstrip().startswith("Setting")) - 1]
    at = next((i for i, ln in enumerate(lines) if "more columns to the" in ln), len(lines))
    end = next((i for i in range(at, len(lines)) if lines[i].startswith("───")), len(lines))
    more = " ".join(" ".join(lines[at:end]).split())    # the note wraps in a narrow window
    for c in app.screen.cols:
        seen, named = c.name in header, re.search(rf"(?:: |, ){re.escape(c.name)}\b", more) is not None
        test.assertTrue(seen != named, f"{c.name}: on screen {seen}, named as off screen {named}\n" + "\n".join(lines))


def would_be_row(name: str):
    """A would-be row of a group called `name`, every agent marked in, Telegram (fake) answering "chat not found"
    for every bot but Jarvis's: Kylie's cell is red "not a member"."""
    w = world()
    snap = F.edit_collect(w)
    profiles = [v.profile for v in snap.agents]
    fake = FakeTelegram({(FAMILY, BOT["orchestrator"]): member()})
    g = D.GroupView(FAMILY, name, False, {p: True for p in profiles}, {}, {},
                    checks=TG.check_group(FAMILY, profiles, w.edit.profiles, fake), preview=True)
    snap = dataclasses.replace(snap, groups=(g,))
    row = next(r for r in acd.rows_of(snap) if r.key == acd.group_key(FAMILY))
    return snap, row


# ---- 1. the dry-run sentence is always in the strip --------------------------------------------------------------
class TheSentenceStays(unittest.TestCase):
    def test_every_name_length_and_window_width_keeps_the_sentence_and_what_to_do(self):
        for name in (SHORT, LONG):
            snap, row = would_be_row(name)
            for v in snap.agents:
                cell = acd.cell_of(row, v)
                if cell.blank and not cell.setting:
                    continue
                for width in (218, 158, 118, 98, 78):           # what text_width gives for 220 ... 80 wide windows
                    with self.subTest(name=name, agent=v.name, width=width):
                        said = acd.strip_text(row, v, cell, width).plain
                        flat = said.replace("\n", " ")          # textwrap breaks only at spaces
                        self.assertIn(SENTENCE, flat)
                        self.assertTrue(flat.startswith(f"{v.name}, Telegram group \"{name}\" (dry run, not saved): "))
                        if cell.short == "not a member":
                            self.assertIn(NOT_MEMBER_HINT.format(g=name).replace("Kylie", v.name), flat,
                                          "the red what to do stays too")
                        self.assertTrue(all(len(ln) <= width for ln in said.split("\n")), said)

    def test_a_saved_row_and_other_cells_still_keep_to_three_lines(self):
        snap, row = would_be_row(LONG)
        g = dataclasses.replace(row.group, preview=False)
        saved = acd.Row(acd.group_key(FAMILY), acd.group_label(g), group=g)
        kylie = next(v for v in snap.agents if v.profile == "assistant")
        cell = acd.cell_of(saved, kylie)
        said = acd.strip_text(saved, kylie, cell, 218).plain
        self.assertNotIn(SENTENCE, said.replace("\n", " "), "a saved row is not a dry run")
        self.assertLessEqual(len(said.split("\n")), acd.STRIP_LINES)


class TheSentenceOnTheScreen(unittest.IsolatedAsyncioTestCase):
    async def test_the_drawn_strip_has_the_whole_sentence_for_a_long_name(self):
        for size in ((200, 60), (120, 50), (80, 50)):
            for name in (LONG, SHORT):
                with self.subTest(size=size, name=name):
                    w = world(armed=False)
                    before = F.tree_hashes(w.root)
                    app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
                    async with app.run_test(size=size) as pilot:
                        await pilot.pause()
                        await show(app, pilot)
                        await walk_g(self, app, pilot, name, 1)
                        await pilot.press("escape")             # the result box closes; the cursor is on a red cell
                        await pilot.pause()
                        row, col, cell = app.screen.at()
                        self.assertEqual((row.key, col.name, cell.status), (acd.group_key(FAMILY), "Kylie", D.RED))
                        self.assertIn(SENTENCE, strip(app))
                        self.assertIn(NOT_MEMBER_HINT.format(g=name), strip(app))
                        self.assertIn(SENTENCE, drawn(app), "the sentence is drawn whole, not clipped")
                        self.assertIn(NOT_MEMBER_HINT.format(g=name), drawn(app))
                        columns_agree(self, app)
                        if name == LONG:
                            keep(f"r4_1_long_name_red_cell_{size[0]}x{size[1]}", app)
                    self.assertEqual(F.tree_hashes(w.root), before, "the dry run wrote nothing")


# ---- 2. the row-name column is wide enough from the first would-be row -------------------------------------------
class WideFromTheFirstRow(unittest.TestCase):
    def test_the_names_column_makes_room_for_a_would_be_rows_name(self):
        snap, row = would_be_row(SHORT)
        need = 2 + len(f"{acd.PREVIEW}: {SHORT}")
        self.assertEqual(acd.names_base([row], 200), need)
        self.assertEqual(acd.names_base([], 200), acd.LABEL_WIDTH, "no would-be row: as before")
        _snap, long_row = would_be_row(LONG)
        self.assertEqual(acd.names_base([long_row], 120), 40, "never more than a third of the table")
        self.assertEqual(acd.names_base([long_row], 198), 2 + len(long_row.label), "room enough: the whole name")
        self.assertEqual(acd.names_base([long_row], 60), acd.LABEL_WIDTH)
        for room in (acd.names_base([long_row], 120), acd.LABEL_WIDTH):
            got = acd.label_cell(long_row, room).plain
            self.assertTrue(got.startswith("  " + acd.PREVIEW + ": "), "the mark is always whole")
            self.assertTrue(got.endswith("…"))


class WideOnTheScreen(unittest.IsolatedAsyncioTestCase):
    def columns_agree(self, app) -> None:
        columns_agree(self, app)

    async def first_row(self, size, name):
        w = world(armed=False)
        before = F.tree_hashes(w.root)
        app = make_app(w, telegram=FakeTelegram({(FAMILY, BOT["orchestrator"]): member()}))
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await show(app, pilot)
            await walk_g(self, app, pilot, name, 1)             # the first and only would-be row
            await pilot.press("escape")
            await pilot.pause()
            rows = [ln for ln in screen_lines(app) if "dry run, not saved: " in ln and "Telegram group" not in ln]
            self.assertEqual(len(rows), 1, "\n".join(screen_lines(app)))
            self.assertIn(SENTENCE, drawn(app))
            self.columns_agree(app)
            label = {LONG: "long", SHORT: "short", CHINESE: "chinese", CHINESE_LONG: "chinese_long"}[name]
            keep(f"r4_2_first_row_{label}_name_{size[0]}x{size[1]}", app)
        self.assertEqual(F.tree_hashes(w.root), before, "the dry run wrote nothing")
        return rows[0]

    async def test_right_after_the_first_would_be_row_its_name_is_whole(self):
        for size, name in (((160, 45), SHORT), ((200, 60), SHORT), ((120, 50), SHORT), ((100, 50), SHORT),
                           ((200, 60), LONG)):
            with self.subTest(size=size, name=name):
                self.assertRegex(await self.first_row(size, name), rf"^\s+dry run, not saved: {name}\s+■",
                                 "the mark and the whole name, then the first light")

    async def test_a_narrower_window_keeps_the_mark_and_cuts_only_the_name(self):
        for size in ((160, 45), (120, 50), (100, 50)):
            with self.subTest(size=size):
                self.assertRegex(await self.first_row(size, LONG), r"^\s+dry run, not saved: Family and[^■]*… +■")


# ---- 2b. the same for a Chinese group name (Kylie's review of af94951) -------------------------------------------
# A Chinese character takes two screen cells. af94951 measured the name in characters, so at 160x45 the first
# would-be row "家庭與朋友群組" was drawn as "家庭與朋", clipped by the table with no ellipsis.
CHINESE = "家庭與朋友群組"
CHINESE_LONG = "家庭與朋友週末聚會群組"            # too long for the row names of a narrow window


class ChineseNameMeasuredOnTheScreen(unittest.TestCase):
    def test_the_names_column_counts_screen_cells_not_characters(self):
        _snap, row = would_be_row(CHINESE)
        need = 2 + cell_len(f"{acd.PREVIEW}: {CHINESE}")
        self.assertEqual(need, 2 + len(acd.PREVIEW) + 2 + 2 * len(CHINESE))
        self.assertEqual(acd.names_base([row], 200), need)

    def test_a_cut_chinese_name_fits_its_column_and_ends_in_an_ellipsis(self):
        _snap, row = would_be_row(CHINESE)
        head = "  " + acd.PREVIEW + ": "
        for room in range(acd.LABEL_WIDTH, 2 + cell_len(row.label) + 1):
            with self.subTest(room=room):
                got = acd.label_cell(row, room).plain
                self.assertTrue(got.startswith(head), "the mark is always whole")
                self.assertLessEqual(cell_len(got), room, f"{got!r} is wider than its column: the table clips it")
                if got != head + CHINESE:
                    self.assertTrue(got.endswith("…"), got)
                    self.assertTrue(CHINESE.startswith(got[len(head):-1]), got)


class ChineseNameOnTheScreen(WideOnTheScreen):
    async def test_right_after_the_first_would_be_row_its_name_is_whole(self):
        for size in ((160, 45), (200, 60), (80, 50)):
            with self.subTest(size=size):
                self.assertRegex(await self.first_row(size, CHINESE), rf"^\s+dry run, not saved: {CHINESE}\s+■",
                                 "the mark and the whole Chinese name, then the first light")

    async def test_a_narrower_window_keeps_the_mark_and_cuts_only_the_name(self):
        for size in ((100, 50), (80, 50)):
            with self.subTest(size=size):
                got = await self.first_row(size, CHINESE_LONG)
                self.assertRegex(got, r"^\s+dry run, not saved: \S+… +■", "the name ends in an ellipsis, not clipped "
                                 "silently by the table")
                kept = re.sub(r"^\s+dry run, not saved: (\S+)… +■.*$", r"\1", got)
                self.assertTrue(CHINESE_LONG.startswith(kept), got)


if __name__ == "__main__":
    unittest.main()
