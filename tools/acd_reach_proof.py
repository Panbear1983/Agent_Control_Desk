"""Proof for card B of the 2026-11-25 red boxes brief ("voice reaches a closed window"): the REAL desk, driven headless
and UNARMED (a dry run), on a COPY of ~/.voice_desk, plus one real look at the home-session record.

    .venv/bin/python tools/acd_reach_proof.py --out <folder>

What it does:
  1. copies ~/.voice_desk into <out> (leaving out the phone token, the Telegram chat number, the transcript, logs and the
     desk's own record) and points the desk and the voice line's state there (VOICE_DESK_STATE, ACD_STATE ...). The
     Hermes profiles are only read;
  2. herdr is reached through a GUARD script in <out>: `herdr pane list` and `herdr pane process-info` (both read-only)
     are passed to the real herdr; ANY other herdr call is refused and written to <out>/herdr-refused.log. The proof
     fails if that file exists;
  3. the home record: the voice check's own look (acd_voicewatch.window_homes over the desk's read-only session
     picture) is run once and written to the COPY's voice_homes.json, so the desk can show it;
  4. the desk is drawn headless and NOT armed: w opens the wiring view, v picks Kylie, "background when the window is
     closed" is chosen, the confirm line is read, Enter: the result must be a dry run. Pictures (SVG) of each step;
  5. fingerprints: the copy's voice_reach.json must be unchanged by the dry run; the live ~/.voice_desk/voice_reach.json
     and voice_homes.json must not change at all.

Nothing is typed into any window, nothing is played, no session is opened, the listener is never asked.
Report: <out>/proof.json (session ids appear only there, in <out>, never in the repo).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME = Path.home()
LIVE_STATE = HOME / ".voice_desk"
PRIVATE = ("receiver_token", "tg_dm_chat", "transcript.log", "*.log", "acd", "saved_drafts", "*.bundle", "sounds",
           "speech", "*.lock", "*.bak*", "voice_history*")

GUARD = r'''#!/bin/sh
# Only "herdr pane list" and "herdr pane process-info --pane <id>" (both read-only) reach the real herdr.
if [ "$1 $2" = "pane list" ] && [ $# -eq 2 ]; then
  exec {herdr} pane list
fi
if [ "$1 $2 $3" = "pane process-info --pane" ] && [ $# -eq 4 ]; then
  exec {herdr} pane process-info --pane "$4"
fi
echo "$@" >> {log}
exit 3
'''


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest() if Path(p).exists() else "absent"


def prepare(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    copy = out / "voice_desk_copy"
    if copy.exists():
        shutil.rmtree(copy)
    shutil.copytree(LIVE_STATE, copy, ignore=shutil.ignore_patterns(*PRIVATE))
    acd_state = out / "acd-state"
    if acd_state.exists():
        shutil.rmtree(acd_state)
    real = os.environ.get("VOICE_DESK_HERDR_BIN", "/opt/homebrew/bin/herdr")
    guard = out / "herdr-guard.sh"
    refused = out / "herdr-refused.log"
    refused.unlink(missing_ok=True)
    guard.write_text(GUARD.format(herdr=real, log=refused))
    guard.chmod(0o755)
    os.environ.update(VOICE_DESK_STATE=str(copy), ACD_STATE=str(acd_state), ACD_CONFIG_BACKUPS=str(out / "backups"),
                      ACD_RESTART_REQUEST=str(out / "restart.request"), ACD_USAGE="off", VOICE_DESK_HERDR_BIN=str(guard),
                      ACD_PINS=str(copy), ACD_VOICEWATCH_FILE=str(copy / "voicewatch.json"))
    return {"copy": copy, "refused": refused}


async def drive(out: Path, report: dict) -> None:
    sys.path.insert(0, str(REPO))
    import acd
    import acd_data as D
    import acd_edit as E
    import acd_sessions as HS
    import acd_voicewatch as VW
    import settings as S
    import voice_reach as VR
    from textual.widgets import OptionList, Static

    copy = Path(os.environ["VOICE_DESK_STATE"])
    assert S.STATE_DIR == copy, "not the copy"
    root = HOME / ".hermes"
    names = dict(S.HERMES_DISPLAY_NAMES)
    homes = VW.window_homes(HS.views(root, list(names), names, panes=HS.herdr_reader(S.HERDR_BIN),
                                     pane_procs=HS.herdr_proc_reader(S.HERDR_BIN)))
    VR.remember_homes(copy / VR.HOMES_FILE, homes)
    report["home_record_written_to_copy"] = homes
    edit = E.EditPaths.default(launcher_armed=False)    # NOT armed: every change is a dry run
    assert str(edit.reach).startswith(str(out)), "the setting is not the copy's"
    report["setting_before"] = sha(edit.reach)
    paths = D.Paths.default()
    reader = D.LogReader(paths.profiles)

    def collector():
        return D.collect(paths, reader, desk=E.record(edit), watch=None)

    app = acd.Desk(collector=collector, autostart=False, edit=edit, loader=None, tester=None, watching=False)
    shots = out / "shots"
    shots.mkdir(exist_ok=True)

    def shot(name: str, title: str) -> None:
        (shots / f"{name}.svg").write_text(app.export_screenshot(title=title), encoding="utf-8")

    def words(*ids: str) -> str:
        return " ".join(" ".join(str(w.render()) for i in ids for w in app.screen.query(f"#{i}")).split())

    async with app.run_test(size=(200, 64)) as pilot:
        await pilot.pause()
        app.apply_snapshot(await asyncio.to_thread(collector))
        await pilot.pause()
        report["armed"] = app.is_armed
        await pilot.press("w")
        await pilot.pause()
        report["wiring"] = words("box-text")
        report["wiring_keys"] = words("box-keys")
        shot("1-wiring", "w: session wiring, with v")
        await pilot.press("v")
        await pilot.pause()
        rows = [tok for tok, _ in app.screen.rows]
        report["pick"] = [label for _, label in app.screen.rows]
        shot("2-pick", "v: which agent")
        for _ in range(rows.index("assistant")):
            await pilot.press("down")
        await pilot.press("enter")
        await pilot.pause()
        lst = app.screen.query_one("#menu-list", OptionList)
        report["menu"] = [str(lst.get_option_at_index(i).prompt) for i in range(lst.option_count)]
        report["menu_note"] = words("menu-note")
        shot("3-menu", "Kylie: where voice reaches when the window is closed")
        tokens = [o.token for o in app.screen.spec.options]
        lst.highlighted = tokens.index(VR.BACKGROUND)
        await pilot.press("enter")
        await pilot.pause()
        report["confirm"] = " ".join(str(app.screen.query_one("#menu-confirm", Static).render()).split())
        shot("4-confirm", "the yes line (dry run)")
        await pilot.press("enter")
        for _ in range(3):
            await app.workers.wait_for_complete()
            await pilot.pause()
        report["result"] = words("box-title", "box-text")
        shot("5-result", "the result (dry run)")
    report["setting_after"] = sha(edit.reach)
    report["history"] = [e.get("what") for e in E.read_history(edit)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    out = Path(ap.parse_args(argv).out).expanduser().resolve()
    live = {n: LIVE_STATE / n for n in ("voice_reach.json", "voice_homes.json")}
    report: dict = {f"live_{n}_before": sha(p) for n, p in live.items()}
    files = prepare(out)
    try:
        asyncio.run(drive(out, report))
    finally:
        report.update({f"live_{n}_after": sha(p) for n, p in live.items()})
        report["herdr_refused"] = files["refused"].read_text() if files["refused"].exists() else ""
        checks = {
            "the desk was not armed": report.get("armed") is False,
            "the result is a dry run": "Dry run: nothing was written" in report.get("result", ""),
            "the copy's setting did not change": report.get("setting_after") == report.get("setting_before"),
            "nothing went into the desk's history": report.get("history") == [],
            "the live setting did not change": all(report[f"live_{n}_after"] == report[f"live_{n}_before"]
                                                   for n in live),
            "herdr was only asked, never typed into": not report["herdr_refused"],
        }
        report["checks"] = checks
        (out / "proof.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        for k, ok in checks.items():
            print(("PASS " if ok else "FAIL ") + k)
    return 0 if all(report["checks"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
