"""Offline tests: card C stage 2, the window joins the Telegram private chat's conversation (brief
~/.hermes/profiles/orchestrator/jarvis/briefs/2026-11-25-acd-red-boxes-loop.md, Jarvis's decision 2026-12-04, option 1).

    1. the join      a FAKE window on a fake Hermes home (the session picture is the real acd_sessions reader over
                     fake files): attached (green only when the picture shows ONE session), refused (Hermes' own
                     words in the window), the window not attaching, the window moving somewhere else
    2. before typing a turn in the window or in Telegram, unsent typing, a busy window, no window, two windows, already
                     one session, no Telegram private chat, an id that is not safe to type: each stops and types nothing
    3. the undo      the note kept before typing; /resume back to the old session; nothing to undo without a note or
                     after the window moved on
    4. the desk      a headless desk: the Home session cell names j, the keys line shows it, the plain-English box
                     (dry run, not proven live), the dry run types and writes nothing; an armed desk with fake hands
                     joins, re-reads green, and j again offers and runs the undo

Made-up names, panes and session ids only. No test reaches a real window or Telegram: the window is a fake that
records every line typed into it and plays Hermes' part by rewriting the fake terminal note.

    .venv/bin/python -m unittest tests.test_acd_tgjoin -v
"""
import dataclasses
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tests  # noqa: E402,F401
from tests import acdfix as F  # noqa: E402
from tests.test_acd_home_session import NAMES, PANES, crumb, desk_world, hermes_world  # noqa: E402
from tests.test_acd_micfix import BUSY, IDLE, TYPED, plain  # noqa: E402

import acd  # noqa: E402
import acd_data as D  # noqa: E402
import acd_sessions as HS  # noqa: E402
import acd_tgjoin as TJ  # noqa: E402

KYLIE = "assistant"
TTY = "ttys041"                  # Kylie's window's terminal in the fake world (her chat pid 4101)


class FakeJoinWindow:
    """Kylie's ONE herdr window with a fake Hermes in it, on a fake clock. Typing `/resume <id>` plays Hermes' part
    as asked: "attach" rewrites the terminal's own note to that session (what Hermes does on /resume) and prints the
    resumed line; "refuse" prints Hermes' refusal; "silent" does nothing; "printed" prints the resumed line but the
    note does not move; "elsewhere" moves the window to another session."""

    def __init__(self, hw, *, mode="attach", screen=IDLE, panes=None, turning=(), title="Hermes — assistant"):
        self.hw, self.mode, self.now_screen, self.t = hw, mode, screen, 0.0
        self.panes = [("wH:pT", "title")] if panes is None else panes
        self.turning_now, self.window_title, self.typed, self.printed = set(turning), title, [], []

    def hands(self) -> TJ.Hands:
        return TJ.Hands(find_all=lambda p: list(self.panes) if p == KYLIE else [],
                        screen=lambda pane: plain(self.read()), screen_ansi=lambda pane: self.read(),
                        title=lambda pane: self.window_title, type_line=self.type_line, picture=self.picture,
                        turning=lambda p, sid: sid in self.turning_now, sleep=self.sleep, clock=lambda: self.t)

    def picture(self, profile: str, name: str):
        return HS.views(self.hw.root, [profile], {profile: name}, panes=lambda: PANES, procs=self.hw.ps,
                        now=self.hw.now)[profile]

    def sleep(self, s: float) -> None:
        self.t += s

    def read(self) -> str:
        return "".join(p + "\n" for p in self.printed) + self.now_screen

    def type_line(self, pane: str, text: str) -> None:
        self.typed.append((pane, text))
        sid = text.split(" ", 1)[1] if text.startswith("/resume ") else ""
        home = self.hw.root / "profiles" / KYLIE
        if self.mode == "attach" and sid:
            crumb(home, TTY, sid, self.hw.now)
            self.printed.append(f"  ↻ Resumed session {sid} \"x\" (3 user messages, 9 total)")
        elif self.mode == "refuse":
            self.printed.append(f"  Failed to switch session. {sid} (permission_denied)")
        elif self.mode == "printed":
            self.printed.append(f"  ↻ Resumed session {sid} — no messages, starting fresh.")
        elif self.mode == "elsewhere":
            crumb(home, TTY, "s-k-open", self.hw.now)


def run(win: FakeJoinWindow, dry=False, undo=False, folder=None):
    folder = folder or Path(tempfile.mkdtemp(prefix="acd-tj-"))
    seen = []
    job = TJ.Join(win.hands(), log_path=folder / "tgjoin.log", record_path=folder / "tgjoin.json", on_step=seen.append)
    return job.run(KYLIE, "Kylie", dry=dry, undo=undo), folder, seen


def kylie(hw):
    return HS.views(hw.root, [KYLIE], NAMES, panes=lambda: PANES, procs=hw.ps, now=hw.now)[KYLIE]


# ---- 1. the join ----------------------------------------------------------------------------------------------------
class TheJoin(unittest.TestCase):
    def setUp(self):
        self.hw = hermes_world(time.time())
        before = kylie(self.hw)
        self.assertEqual((before.window, before.telegram, before.status), (HS.ATTACHED, HS.SEPARATE, HS.RED))

    def test_attached_is_green_only_after_the_picture_shows_one_session(self):
        win = FakeJoinWindow(self.hw)
        out, folder, seen = run(win)
        self.assertTrue(out.ok, out.steps)
        self.assertEqual(out.kind, "attached")
        self.assertEqual(win.typed, [("wH:pT", "/resume s-k-dm")], "exactly one line, nothing else")
        self.assertIn("Kylie's window and Telegram private chat are on ONE session now", out.said)
        self.assertIn('"Trip questions" (s-k-dm)', out.said)
        self.assertIn('puts the window back on "Plan the week" (s-k-window)', out.said)
        after = kylie(self.hw)
        self.assertEqual((after.window, after.telegram, after.status), (HS.ATTACHED, HS.ATTACHED, HS.GREEN))
        note = json.loads((folder / "tgjoin.json").read_text(encoding="utf-8"))[KYLIE]
        self.assertEqual((note["old"], note["joined"]), ("s-k-window", "s-k-dm"), "the undo note")
        log = (folder / "tgjoin.log").read_text(encoding="utf-8")
        for words in ("assistant: Checked: window wH:pT is idle", "Kept the undo note", "Typed /resume s-k-dm and Enter.",
                      "One session after"):
            self.assertIn(words, log)
        self.assertEqual(seen, out.steps, "each step is said on screen as it is logged")

    def test_refused_by_hermes_stops_at_once_and_says_its_words(self):
        win = FakeJoinWindow(self.hw, mode="refuse")
        out, folder, _ = run(win)
        self.assertFalse(out.ok)
        self.assertEqual(out.kind, "refused")
        self.assertIn('Hermes refused: "Failed to switch session. s-k-dm (permission_denied)"', out.said)
        self.assertIn("stayed on its own conversation", out.said)
        self.assertEqual(len(win.typed), 1, "nothing more was typed")
        self.assertLess(win.t, TJ.JOIN_WAIT_SEC, "it stops when Hermes says no, it does not wait out the minute")
        self.assertEqual(kylie(self.hw).status, HS.RED, "never green")
        self.assertNotIn(KYLIE, TJ.read_record(folder / "tgjoin.json"), "nothing to undo: the window never moved")

    def test_a_window_that_does_not_attach_is_said_and_nothing_more_is_typed(self):
        win = FakeJoinWindow(self.hw, mode="silent")
        out, folder, _ = run(win)
        self.assertFalse(out.ok)
        self.assertEqual(out.kind, "not moved")
        self.assertIn("did not join the Telegram chat's conversation", out.said)
        self.assertIn("Not green", out.said)
        self.assertGreaterEqual(win.t, TJ.JOIN_WAIT_SEC)
        self.assertEqual(win.typed, [("wH:pT", "/resume s-k-dm")])
        win2 = FakeJoinWindow(hermes_world(time.time()), mode="printed")
        out2, _, _ = run(win2)
        self.assertEqual(out2.kind, "not moved")
        self.assertIn("Hermes printed that it resumed, but the picture does not show it", out2.steps[-1],
                      "Hermes' own words are not proof: only the picture turns it green")

    def test_a_window_that_lands_elsewhere_is_not_green_and_can_be_undone(self):
        win = FakeJoinWindow(self.hw, mode="elsewhere")
        out, folder, _ = run(win)
        self.assertFalse(out.ok)
        self.assertEqual(out.kind, "elsewhere")
        self.assertIn("moved to s-k-open", out.said)
        self.assertIn("Not green", out.said)
        self.assertEqual(TJ.read_record(folder / "tgjoin.json")[KYLIE]["joined"], "s-k-open",
                         "the note follows where the window really is, so j can put it back")
        back = FakeJoinWindow(self.hw)
        out2, _, _ = run(back, undo=True, folder=folder)
        self.assertTrue(out2.ok, out2.steps)
        self.assertEqual(back.typed, [("wH:pT", "/resume s-k-window")])

    def test_the_dry_run_reads_and_types_and_writes_nothing(self):
        win = FakeJoinWindow(self.hw)
        before = F.tree_hashes(self.hw.root)
        out, folder, seen = run(win, dry=True)
        self.assertTrue(out.dry)
        self.assertEqual(out.kind, "dry")
        self.assertEqual(win.typed, [])
        self.assertEqual(list(folder.iterdir()), [], "no note, no log")
        self.assertEqual(seen, [])
        self.assertEqual(len(out.steps), 5)
        self.assertIn('Right now it would go ahead: window wH:pT is on "Plan the week" (s-k-window); it would type '
                      '/resume s-k-dm (the Telegram private chat\'s conversation, "Trip questions" (s-k-dm))',
                      out.steps[-1])
        self.assertEqual(F.tree_hashes(self.hw.root), before)


# ---- 2. before typing -----------------------------------------------------------------------------------------------
class BeforeTyping(unittest.TestCase):
    def refused(self, win, words, profile=KYLIE, name="Kylie"):
        folder = Path(tempfile.mkdtemp(prefix="acd-tj-"))
        job = TJ.Join(win.hands(), log_path=folder / "tgjoin.log", record_path=folder / "tgjoin.json")
        out = job.run(profile, name)
        self.assertEqual(out.kind, "not started", out.said)
        self.assertIn(words, out.said)
        self.assertEqual(win.typed, [], words)
        self.assertFalse((folder / "tgjoin.json").exists(), "no note either")
        self.assertIn("Nothing was typed", (folder / "tgjoin.log").read_text(encoding="utf-8"))
        return out

    def test_a_turn_in_the_window_or_in_telegram_is_refused(self):
        hw = hermes_world(time.time())
        self.refused(FakeJoinWindow(hw, turning={"s-k-window"}),
                     "a turn is running in Kylie's window's session right now")
        self.refused(FakeJoinWindow(hw, turning={"s-k-dm"}), "a turn is running in the Telegram chat's session s-k-dm")
        self.refused(FakeJoinWindow(hw, screen=BUSY), "Kylie's window is not idle: a turn is running in it")

    def test_unsent_typing_is_refused_and_said(self):
        out = self.refused(FakeJoinWindow(hermes_world(time.time()), screen=TYPED),
                           "something is typed in Kylie's window and not sent (\"please also check the printer\")")
        self.assertIn("the desk would type on top of it", out.said)

    def test_which_window(self):
        hw = hermes_world(time.time())
        self.refused(FakeJoinWindow(hw, panes=[]), 'no window titled "Hermes — assistant" is open')
        self.refused(FakeJoinWindow(hw, panes=[("wH:pT", "title"), ("wV:p9", "title+")]),
                     "2 windows are titled for Kylie")
        self.refused(FakeJoinWindow(hw, panes=[("wZ:p0", "title")]), "is not the one the session picture names (wH:pT)")
        self.refused(FakeJoinWindow(hw, title="zsh"), 'no longer titled "Hermes — assistant"')

    def test_nothing_to_join(self):
        hw = hermes_world(time.time())
        win = FakeJoinWindow(hw)
        self.refused(win, "already on ONE session: nothing to do", "orchestrator", "Jarvis")
        self.refused(win, "the desk does not know which session Simba's window is on", "simba", "Simba")
        self.refused(win, "Esther has no terminal window open", "tax_angel_esther", "Esther")
        self.refused(win, "is not a profile name the desk can type safely", "assistant; rm -rf x")

    def test_no_private_chat_two_private_chats_and_an_unsafe_id(self):
        hw = hermes_world(time.time())
        base = kylie(hw)
        for change, words in (
                (dict(telegram=HS.NO_DM, telegram_sessions=()), "Kylie has no Telegram private chat on the gateway"),
                (dict(telegram_sessions=(HS.Saved("s-a", "telegram"), HS.Saved("s-b", "telegram"))),
                 "Kylie has 2 Telegram private chats on different sessions"),
                (dict(telegram_sessions=(HS.Saved("s-k-dm; /quit", "telegram"),)), "is not one the desk can type")):
            win = FakeJoinWindow(hw)
            fixed = dataclasses.replace(base, **change)
            hands = dataclasses.replace(win.hands(), picture=lambda p, n, v=fixed: v)
            out = TJ.Join(hands).run(KYLIE, "Kylie")
            self.assertIn(words, out.said)
            self.assertEqual(win.typed, [])

    def test_the_only_line_ever_typed_is_resume(self):
        text = (Path(acd.__file__).parent / "acd_tgjoin.py").read_text(encoding="utf-8")
        self.assertEqual(text.count("type_line("), 1, "one place types")
        self.assertIn("h.type_line(plan.pane, line)", text)
        self.assertIn('line = f"/resume {plan.target_id}"', text)
        for never in ("ctrl+c", "send-keys", "sendMessage", "api.telegram.org", "subprocess"):
            self.assertNotIn(never, text)
        root = Path(acd.__file__).parent
        for name in ("listener.py", "panes.py", "acd_voicewatch.py", "acd_data.py", "watcher.py", "acd_watch.py"):
            self.assertNotIn("acd_tgjoin", (root / name).read_text(encoding="utf-8"), f"{name}: only the j key joins")


# ---- 3. the undo ----------------------------------------------------------------------------------------------------
class TheUndo(unittest.TestCase):
    def test_undo_puts_the_window_back_and_clears_the_note(self):
        hw = hermes_world(time.time())
        win = FakeJoinWindow(hw)
        out, folder, _ = run(win)
        self.assertTrue(out.ok)
        self.assertIsNotNone(TJ.undo_for(kylie(hw), TJ.read_record(folder / "tgjoin.json")))
        dry, _, _ = run(win, dry=True, undo=True, folder=folder)
        self.assertIn("it would type /resume s-k-window (back to its old conversation)", dry.said)
        self.assertEqual(len(win.typed), 1, "the undo's dry run typed nothing")
        back, _, _ = run(win, undo=True, folder=folder)
        self.assertTrue(back.ok, back.steps)
        self.assertEqual(back.kind, "back")
        self.assertEqual(win.typed[-1], ("wH:pT", "/resume s-k-window"))
        self.assertIn('back on its old conversation "Plan the week" (s-k-window); Telegram stays on its own', back.said)
        v = kylie(hw)
        self.assertEqual((v.window_session.id, v.telegram), ("s-k-window", HS.SEPARATE), "as it was before the join")
        self.assertEqual(TJ.read_record(folder / "tgjoin.json"), {}, "the note is used up")

    def test_nothing_to_undo_without_a_note_or_after_the_window_moved_on(self):
        hw = hermes_world(time.time())
        win = FakeJoinWindow(hw)
        out, _, _ = run(win, undo=True)
        self.assertIn("the desk has no note of moving Kylie's window", out.said)
        out, folder, _ = run(win)
        self.assertTrue(out.ok)
        crumb(hw.root / "profiles" / KYLIE, TTY, "s-k-open", hw.now)         # someone /resumed it elsewhere by hand
        out, _, _ = run(win, undo=True, folder=folder)
        self.assertIn("is no longer on the conversation the desk moved it to", out.said)
        self.assertEqual(len(win.typed), 1)

    def test_an_undo_hermes_refuses_keeps_the_note(self):
        hw = hermes_world(time.time())
        out, folder, _ = run(FakeJoinWindow(hw))
        self.assertTrue(out.ok)
        no = FakeJoinWindow(hw, mode="refuse")
        out, _, _ = run(no, undo=True, folder=folder)
        self.assertEqual(out.kind, "refused")
        self.assertIn(KYLIE, TJ.read_record(folder / "tgjoin.json"), "still there to try again")


# ---- 4. the desk ----------------------------------------------------------------------------------------------------
class TheDeskCell(unittest.TestCase):
    def test_the_cell_and_the_keys_line_name_j_only_where_it_applies(self):
        w, _hw = desk_world()
        snap = F.edit_collect(w)
        k, j = F.agent(snap, KYLIE), F.agent(snap, "orchestrator")
        self.assertTrue(acd.joinable(k))
        self.assertFalse(acd.joinable(j), "Jarvis is already on one session")
        said = acd.strip_text(acd.Row("home", acd.HOME_ROW), k, acd.cell_at("home", k), 400).plain.replace("\n", " ")
        self.assertIn("j puts the window on the Telegram chat's conversation", said)
        self.assertIn("not proven live yet", said)
        self.assertEqual(acd.cell_at("home", j).fixed, acd.HOME_FIXED)
        self.assertIn(acd.JOIN_KEY, acd.keys_text(300, join=True).plain.replace("\n", " "))
        self.assertNotIn(acd.JOIN_KEY, acd.keys_text(300).plain.replace("\n", " "))


class TheDeskOnScreen(unittest.IsolatedAsyncioTestCase):
    async def to(self, app, pilot, who="Kylie"):
        from tests.test_acd_table import show
        await pilot.pause()
        await show(app, pilot)
        self.assertTrue(app.screen.go("home", who))
        app.screen.show_strip()
        await pilot.pause()
        await pilot.press("j")
        await pilot.pause()

    async def test_unarmed_j_shows_the_box_and_a_dry_run_that_types_nothing(self):
        from tests.test_acd_round3 import PROOF, keep, screen_lines
        from tests.test_acd_table import make_app
        w, hw = desk_world()
        before, hbefore = F.tree_hashes(w.root), F.tree_hashes(hw.root)
        win = FakeJoinWindow(hw)
        app = make_app(w, join_hands=win.hands())
        async with app.run_test(size=(200, 60)) as pilot:
            await self.to(app, pilot)
            self.assertIn(acd.JOIN_KEY, "\n".join(screen_lines(app)), "the key is on the keys line")
            self.assertIsInstance(app.screen, acd.NoticePopup)
            box = flat(app)
            for words in ("Put Kylie's window on its Telegram chat's conversation? (dry run)",
                          'Kylie\'s window is on "Plan the week" (s-k-window); Kylie\'s Telegram private chat is on '
                          '"Trip questions" (s-k-dm): two conversations',
                          "the desk types /resume s-k-dm into Kylie's window", "The window stays open",
                          "Nothing is sent to Telegram", "is not deleted", "Undo: j again on Kylie's column",
                          "will not start while a turn is running", "something is typed and not sent",
                          "Not proven live yet", "Claude Code and Kylie", "DRY RUN",
                          "Y = yes, show the dry run (nothing is typed)"):
                self.assertIn(words, box)
            if PROOF is not None:
                PROOF.mkdir(parents=True, exist_ok=True)
                (PROOF / "tgjoin_confirm_box_200x60.txt").write_text("\n".join(screen_lines(app)) + "\n",
                                                                     encoding="utf-8")
            await pilot.press("y")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            self.assertIsInstance(app.screen, acd.RepairPopup)
            dry = flat(app)
            self.assertIn("Dry run: the desk only reads; nothing is typed or written.", dry)
            self.assertIn("Right now it would go ahead: window wH:pT", dry)
            self.assertIn("Not proven live yet", dry)
            keep("tgjoin_dry_run_200x60", app)
            await pilot.press("escape")
            await pilot.pause()
        self.assertEqual(win.typed, [], "the dry run typed nothing into the (fake) window")
        self.assertEqual(F.tree_hashes(w.root), before, "the desk wrote nothing, not even the undo note")
        self.assertEqual(F.tree_hashes(hw.root), hbefore)

    async def test_armed_y_joins_rereads_green_and_j_again_undoes(self):
        from tests.test_acd_table import make_app, settle
        w, hw = desk_world()
        import acd_edit as E
        E.set_armed(w.edit, True)
        win = FakeJoinWindow(hw)
        app = make_app(w, join_hands=win.hands(), launcher_armed=True)
        async with app.run_test(size=(200, 60)) as pilot:
            await self.to(app, pilot)
            self.assertIn("Y = yes, move Kylie's window now", flat(app))
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(win.typed, [], "Esc: nothing")
            await pilot.press("j")
            await pilot.pause()
            await pilot.press("y")
            await settle(app, pilot)
            shown = flat(app)
            self.assertIn("Typed /resume s-k-dm and Enter.", shown)
            self.assertIn("Kylie's window and Telegram private chat are on ONE session now", shown)
            self.assertEqual(app.join_running, "")
            await pilot.press("escape")
            await pilot.pause()
            await settle(app, pilot)
            self.assertTrue(app.screen.go("home", "Kylie"))
            await pilot.pause()
            self.assertEqual(app.screen.at()[2].status, D.GREEN, "the re-read picture: one session")
            await pilot.press("j")
            await pilot.pause()
            box = flat(app)
            self.assertIn("Put Kylie's window back on its old conversation?", box)
            self.assertIn('the desk moved it there from "Plan the week" (s-k-window)', box)
            await pilot.press("y")
            await settle(app, pilot)
            self.assertIn("Kylie's window is back on its old conversation", flat(app))
        self.assertEqual([t for _, t in win.typed], ["/resume s-k-dm", "/resume s-k-window"])
        log = (w.edit.state / "tgjoin.log").read_text(encoding="utf-8")
        self.assertIn("Kept the undo note", log)
        self.assertIn("Back after", log)

    async def test_j_where_there_is_nothing_to_join_and_a_desk_without_hands(self):
        from tests.test_acd_table import make_app, settle
        w, hw = desk_world()
        win = FakeJoinWindow(hw)
        app = make_app(w, join_hands=win.hands())
        async with app.run_test(size=(200, 60)) as pilot:
            await self.to(app, pilot, "Jarvis")
            self.assertIn("Nothing for j to do: Jarvis's window and Telegram private chat are already on ONE session",
                          flat(app))
        self.assertEqual(win.typed, [])
        bare = make_app(w)
        self.assertIsNone(bare.tg_hands(), "a desk built with its own collector gets no real hands")
        async with bare.run_test(size=(200, 60)) as pilot:
            await self.to(bare, pilot)
            await pilot.press("y")
            await settle(bare, pilot)
            self.assertIn("This desk was not given a way to reach the windows", flat(bare))


def flat(app) -> str:
    parts = [str(app.screen.query_one(f"#{x}").render()) for x in ("box-title", "box-text", "box-keys")]
    return " ".join(" ".join(parts).split())


if __name__ == "__main__":
    unittest.main()
