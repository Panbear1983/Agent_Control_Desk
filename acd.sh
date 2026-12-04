#!/bin/bash
# Agent Control Desk. It shows every agent's language model, voice, where it shows up and who it talks to, and
# (version two) lets you change the model, the backups and the voice from small pop-ups.
#   ./acd.sh            every change is a DRY RUN: shown in full, nothing is written
#   ./acd.sh --armed    changes are written, but only if the desk's own armed switch is also on:
#                         .venv/bin/python acd_edit.py arm | disarm | status
# It never restarts anything itself; R only leaves a request for the existing restart helper.
#   grid: up/down, Enter open the tree, A the voices of Claude, Gemini and Codex
#   tree: up/down, Enter change, left/right other agent, Esc back
#   U undo   R restart review   P pause / resume the watcher   C read again   Q close
# Version four: each service's sign-in and allowance, anything changed behind the desk's back (put it back or
# accept it), and the Voice Desk's own voice switches, place by place. The watcher alone:
#   .venv/bin/python acd_watch.py --once | status | pause | resume | auto on | auto off
# ACD_USAGE=off ./acd.sh   leaves out the allowance check (Hermes' own `hermes usage`, at most every 10 minutes).
# The project's Python lives in the main Voice Desk folder (.venv); a worktree borrows it.
#   ./acd.sh --setup          first run on a Mac (acd_firstrun.py): checks the Mac, says what to install, makes a
#                             blank desk (agents.toml) and the state folders, offers to add the first agent
#   ./acd.sh --setup --check  the same checks only; nothing is written
cd "$(dirname "$0")" || exit 1
if [ "$1" = "--setup" ]; then
  shift
  # setup runs before the desk's own Python exists: any Python 3.11 or newer will do (standard library only)
  SPY=""
  for c in .venv/bin/python "$HOME/GitHub/Agent_Control_Desk/.venv/bin/python" python3.13 python3.12 python3.11 python3; do
    p="$(command -v "$c" 2>/dev/null)" || continue
    "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null && { SPY="$p"; break; }
  done
  [ -n "$SPY" ] || { echo "Setup needs Python 3.11 or newer (python.org, or uv: https://docs.astral.sh/uv/). None was found."; exit 1; }
  "$SPY" acd_firstrun.py "$@"
  rc=$?
  [ "$rc" = 3 ] || exit "$rc"
  exec "$0" --armed               # the person asked to open the desk now (it writes only if its armed switch is on)
fi
PY=".venv/bin/python"
[ -x "$PY" ] || PY="$HOME/GitHub/Agent_Control_Desk/.venv/bin/python"
[ -x "$PY" ] || { echo "No Python environment for the desk yet: run ./acd.sh --setup first."; exit 1; }
[ -f "${VOICE_DESK_AGENTS:-agents.toml}" ] || { echo "No desk yet (agents.toml is missing): run ./acd.sh --setup first."; exit 1; }
exec "$PY" acd.py "$@"
