"""Proof for card C stage 2 of the 2026-11-25 red boxes brief ("Telegram joins the window's session", decided form):
the REAL desk, driven headless and UNARMED (a dry run), on a COPY of ~/.voice_desk, reading the real session picture.

    .venv/bin/python tools/acd_tgjoin_proof.py --out <folder> [--agent assistant]

What it does:
  1. copies ~/.voice_desk into <out> (leaving out the phone token, the Telegram chat number, the transcript, logs and the
     desk's own record) and points the desk there (VOICE_DESK_STATE, ACD_STATE ...). The Hermes profiles are only read;
  2. herdr is reached through a GUARD script in <out>: only `pane list`, `pane get <pane>`, `pane read <pane> ...` and
     `pane process-info --pane <pane>` (all read-only) are passed to the real herdr; ANY other call (send-text,
     send-keys ...) is refused and written to <out>/herdr-refused.log. The proof fails if that file exists;
  3. the desk is drawn headless and NOT armed, with the real join hands (through the guard): the cursor goes to the
     agent's Home session cell, j opens the confirm box, y shows the dry run. Pictures (SVG) of each step;
  4. the read-only dry run (acd_tgjoin.Join, dry=True) for every Hermes agent;
  5. fingerprints: no tgjoin.json / tgjoin.log appears in the copy's desk folder, and the live
     ~/.voice_desk/acd/tgjoin.json and tgjoin.log do not change.

Nothing is typed into any window, nothing is sent to Telegram, no session is opened or moved.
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
# Only read-only herdr questions reach the real herdr: pane list, pane get, pane read, pane process-info.
if [ "$1 $2" = "pane list" ] && [ $# -eq 2 ]; then
  exec {herdr} pane list
fi
if [ "$1 $2" = "pane get" ] && [ $# -eq 3 ]; then
  exec {herdr} pane get "$3"
fi
if [ "$1 $2" = "pane read" ]; then
  exec {herdr} "$@"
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
    return {"copy": copy, "refused": refused, "acd_state": acd_state}


async def drive(out: Path, agent: str, report: dict) -> None:
    sys.path.insert(0, str(REPO))
    import acd
    import acd_data as D
    import acd_edit as E
    import acd_tgjoin as TJ
    import settings as S

    assert str(S.HERDR_BIN).startswith(str(out)), "herdr is not the guard"
    names = dict(S.HERMES_DISPLAY_NAMES)
    hands = TJ.real_hands()
    # 4. the read-only dry run for every Hermes agent
    report["dry_runs"] = {}
    for profile, name in names.items():
        got = TJ.Join(hands, record_path=TJ.record_path()).run(profile, name, dry=True)
        report["dry_runs"][profile] = got.steps[-1]
    edit = E.EditPaths.default(launcher_armed=False)    # NOT armed: every change is a dry run
    assert str(edit.state).startswith(str(out)), "the desk's folder is not the copy's"
    paths = D.Paths.default()
    reader = D.LogReader(paths.profiles)

    def collector():
        return D.collect(paths, reader, desk=E.record(edit), watch=None)

    app = acd.Desk(collector=collector, autostart=False, edit=edit, loader=None, tester=None, watching=False,
                   join_hands=hands)
    shots = out / "shots"
    shots.mkdir(exist_ok=True)

    def shot(name: str, title: str) -> None:
        (shots / f"{name}.svg").write_text(app.export_screenshot(title=title), encoding="utf-8")

    def words(*ids: str) -> str:
        return " ".join(" ".join(str(w.render()) for i in ids for w in app.screen.query(f"#{i}")).split())

    who = names.get(agent, agent)
    async with app.run_test(size=(200, 64)) as pilot:
        await pilot.pause()
        app.apply_snapshot(await asyncio.to_thread(collector))
        await pilot.pause()
        report["armed"] = app.is_armed
        screen = app.screen
        report["found_cell"] = screen.go("home", who)
        screen.show_strip()
        await pilot.pause()
        row, col, cell = screen.at()
        report["cell"] = {"row": row.key, "agent": getattr(col, "name", ""), "status": cell.status,
                          "words": cell.words, "fixed": cell.fixed}
        report["keys_line"] = words("keys")
        shot("1-home-cell", f"{who}: Home session cell")
        await pilot.press("j")
        await pilot.pause()
        report["box"] = words("box-title", "box-text", "box-keys")
        shot("2-confirm", "j: the confirm box (dry run)")
        await pilot.press("y")
        for _ in range(3):
            await app.workers.wait_for_complete()
            await pilot.pause()
        report["result"] = words("box-title", "box-text")
        shot("3-dry-run", "the dry run")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--agent", default="assistant")
    args = ap.parse_args(argv)
    out = Path(args.out).expanduser().resolve()
    live = {n: LIVE_STATE / "acd" / n for n in ("tgjoin.json", "tgjoin.log")}
    report: dict = {f"live_{n}_before": sha(p) for n, p in live.items()}
    files = prepare(out)
    try:
        asyncio.run(drive(out, args.agent, report))
    finally:
        report.update({f"live_{n}_after": sha(p) for n, p in live.items()})
        report["herdr_refused"] = files["refused"].read_text() if files["refused"].exists() else ""
        made = sorted(p.name for p in files["acd_state"].glob("tgjoin*")) if files["acd_state"].exists() else []
        result = report.get("result", "")
        checks = {
            "the desk was not armed": report.get("armed") is False,
            "the box was the join's (or said why there is nothing to join)": "Telegram" in report.get("box", ""),
            "the result is a dry run (or nothing to do)": ("Dry run: the desk only reads" in result
                                                           or "Nothing for j to do" in report.get("box", "")),
            "no note or log was written in the copy": made == [],
            "the live note and log did not change": all(report[f"live_{n}_after"] == report[f"live_{n}_before"]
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
