"""Drives the REAL desk headless in a fresh clone, for tests/test_firstrun.py (not a test module itself).

    HOME=<throw-away> <clone>/.venv/bin/python tests/firstrun_desk_driver.py

Run from the clone's folder after `./acd.sh --setup` made the blank desk and armed it. It opens the desk the way
./acd.sh --armed does (Desk with no test collector: the default paths, read from the fake HOME), checks the blank
desk, then walks the n key for the one fake Hermes profile and prints what happened as one JSON line. The watcher is
left off and the allowance check is off (ACD_USAGE=off), so nothing outside the fake HOME is acted on.
"""
import asyncio
import json
import os
import pwd
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
if Path.home().resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve():
    print(json.dumps({"error": f"refused: HOME is the real home folder ({Path.home()}), not a throw-away one"}))
    sys.exit(2)

import acd  # noqa: E402
from textual.widgets import Input, OptionList  # noqa: E402


async def main() -> dict:
    out: dict = {}
    app = acd.Desk(launcher_armed=True, watching=False, tester=None)
    async with app.run_test(size=(220, 60)) as pilot:
        for _ in range(100):                      # the first read runs in the background
            await pilot.pause(0.05)
            if app.snapshot is not None:
                break
        snap = app.snapshot
        out["armed"] = app.is_armed
        out["columns_before"] = [v.profile or v.name for v in snap.agents] if snap else None
        out["listed_before"] = sorted(tomllib.loads((HERE / "agents.toml").read_text()).get("agents", {}))
        await pilot.press("n")
        await pilot.pause()
        rows = [tok for tok, _ in app.screen.rows]
        out["offered"] = rows
        app.screen.query_one("#box-list", OptionList).highlighted = rows.index("owl")
        await pilot.press("enter")
        await pilot.pause()
        app.screen.query_one("#box-input", Input).value = "Owl"
        await pilot.press("enter")
        await pilot.pause()
        app.screen.query_one("#box-input", Input).value = "owl, the owl"
        await pilot.press("enter")
        await pilot.pause()
        voices = [tok for tok, _ in app.screen.rows]
        app.screen.query_one("#box-list", OptionList).highlighted = voices.index(acd.SILENT)
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("y")
        await app.workers.wait_for_complete()
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        out["results"] = [{"ok": r.ok, "dry": r.dry, "message": r.message[:300]} for r in app.last_results]
    cfg = tomllib.loads((HERE / "agents.toml").read_text())
    out["listed_after"] = {k: {"profile": v.get("profile"), "kind": v.get("kind"), "display": v.get("display"),
                               "names": v.get("names"), "voice": v.get("voice")}
                           for k, v in cfg.get("agents", {}).items()}
    return out


if __name__ == "__main__":
    print(json.dumps(asyncio.run(main())))
