# Clone-ready: someone else clones the desk and uses it (portability brief 2026-11-25, JOB 2)

Written 2026-12-04 by Builder (card t_0a608a56).

## In plain words

Until now the repository carried Peter's own list of agents (`agents.toml`: his agents, their voices and wake
words), so anyone who cloned it got Peter's desk. Now the repository carries a made-up example instead
(`agents.example.toml`: Nova, Pip, Claude, Gemini, Codex), and each person's own `agents.toml` stays on their own Mac,
outside git. A new person runs `./acd.sh --setup` once: it checks the Mac (macOS, Python, Hermes, herdr, the desk's
Python environment, a microphone), says plainly what to install, makes a blank desk and the desk's state folders,
offers to make the Python environment and to put in the Hermes voice patches, then offers to arm the desk and open it
so the n key adds their first Hermes agent. It never changes a file that is already there.

Peter's desk on this Mac does not change: his `agents.toml` stays exactly where it is, with the same bytes. Only git
stops tracking it.

## What changed

| file | change |
|---|---|
| `agents.example.toml` | new: every setting, made-up agents; the part above `# ---- the agents` is the blank desk |
| `.gitignore` | `/agents.toml` (and `.venv` without the slash, so a worktree's link to the main `.venv` is ignored too) |
| `agents.toml` | no longer tracked by git (`git rm --cached`); the file itself is kept |
| `acd_firstrun.py` | new: the first-run setup (standard library only, so it runs before `.venv` exists) |
| `acd.sh` | `--setup` / `--setup --check`; a plain "run ./acd.sh --setup first" when `.venv` or `agents.toml` is missing |
| `agents.py` | no `agents.toml` -> a plain message pointing at setup (still a `FileNotFoundError` for every caller) |
| `acd_data.py` | the desk reads this folder's own `agents.toml` and Siri shortcuts (was `~/GitHub/Agent_Control_Desk/...`) |
| `tests/__init__.py` | no `agents.toml` in the folder -> the tests read `agents.example.toml` and say so |
| `tests/test_firstrun.py`, `tests/firstrun_desk_driver.py` | new: setup with fakes, and a fresh clone end to end |
| `README.md`, `docs/restore.md` | quick start with setup, known limits, where your list lives |

## The one-time move on Peter's Mac (for whoever merges)

Merging a commit that stops tracking a file makes git DELETE that file from the folder being merged into, even though
it is now ignored. So `agents.toml` in `~/GitHub/Agent_Control_Desk` must be put back right after the merge. A copy
was taken before the change (same SHA-256 as the committed file at main 42b20ae):

    ~/.voice_desk/backups/agents.toml.before-clone-ready-20261204

Steps (in `~/GitHub/Agent_Control_Desk`):

    cp -p agents.toml ~/.voice_desk/backups/agents.toml.at-merge          # the file as it is at that moment
    git merge builder/t_0a608a56
    cp -p ~/.voice_desk/backups/agents.toml.at-merge agents.toml          # put it back
    cmp agents.toml ~/.voice_desk/backups/agents.toml.at-merge && git status --short agents.toml   # same bytes; nothing listed

While `agents.toml` is gone (between the merge and the copy back) the listener and the desk cannot read the agents,
so do the three lines together. Other open branches that still change `agents.toml` (for example
`jarvis/j-20261127-4`) will meet a "modified here, deleted there" conflict when merged after this one: keep the
deletion in git and copy their change into the local file by hand.
