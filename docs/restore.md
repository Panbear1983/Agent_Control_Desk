# Rebuilding the voice on a new Mac (or after something outside the desk was lost)

Written 2026-12-04 (portability brief 2026-11-25, JOB 1 step 4). First run the doctor; it lists, item by item, what
the voice needs outside this folder and what is missing on this Mac:

    .venv/bin/python acd_doctor.py

The desk shows the same answer as one light in its health strip ("voice needs: all N present", or red naming what
is missing).

## In plain words

The desk's own code was already all in this folder. What it leaned on outside the folder were: the agents' speaking
scripts (inside their Hermes profiles and Claude's hooks), the tax project's Python for Esther's and Simba's voices,
Peter's eleven local fixes inside Hermes' own program files, and a handful of programs and settings files. Copies of
the scripts and the fixes now travel with the desk, Esther's and Simba's voices can run on the desk's own Python, and
the doctor says what is still outside. Nothing was switched over: every agent still speaks exactly as before until
someone turns its copy on, one agent at a time, with the voice lock open.

## What is still outside, and how to get it back

| what | why the voice needs it | how to rebuild it |
|---|---|---|
| Hermes (`~/.local/bin/hermes`, `~/.hermes`) | every Hermes agent, Telegram | install Hermes; profiles come from Hermes' own backup (`hermes backup`), not from here |
| Peter's local Hermes patches | voice stop/re-arm, the desk's window voice switch, mic recovery, Telegram voice notes, the vaults | `python3 hermes_patches.py check`, then `apply`. When `~/.hermes/backups/local-patches` is empty the repository's copy in `docs/hermes-patches` is used; anything that "does not fit" needs a person (the diff is the recipe) |
| herdr (`/opt/homebrew/bin/herdr`) and its Hermes plugin | the agents' windows, live voice into a window | install herdr; link `~/.hermes/plugins/herdr-agent-state` into each profile's `plugins/` and `hermes plugins enable herdr-agent-state` |
| ffmpeg, whisper-server and `~/.local/share/whisper-models/ggml-small.bin` | audio conversion, speech to text | `brew install ffmpeg whisper-cpp`; download the small whisper model into that folder |
| the desk's Python (`.venv`) | the desk itself | `./acd.sh --setup` offers to make it (uv, else `python3 -m venv`), or by hand: `python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt` |
| the desk's voice Python (`~/.voice_desk/voice-env`) | Esther's and Simba's repo copies | `scripts/voices/make_env.sh` (add `--download-model` when no Kokoro model is on the Mac) |
| Kokoro model files (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) | every local voice (Jarvis, Esther, Simba, Wanna Buffet, Claude) | found in `~/.voice_desk/kokoro` or `~/.local/share/claude-voice`; `make_env.sh --download-model` fetches them |
| Claude's Kokoro environment (`~/.local/share/claude-voice/venv`) | Jarvis, Wanna Buffet and Claude today | `python3.11 -m venv ~/.local/share/claude-voice/venv` and install `requirements-voice.txt` into it |
| the Edge helper (`~/.local/bin/edge_tts_newhost.py`) and a Python with `edge-tts` | every Microsoft voice (Kylie, Gemini, Codex, Mandarin lines) | copy `scripts/voices/shared/edge_tts_newhost.py` there; `pip install edge-tts` into Python 3.11 |
| Claude's hooks (`~/.claude/hooks/`) and `~/.claude/voice-defaults.conf` | Claude Code speaking in its own window | copy the files in `scripts/voices/claude/` and `scripts/voices/kokoro/kokoro_say.py` into `~/.claude/hooks/`; register `speak-response.sh` as the Stop hook in `~/.claude/settings.json`; `voicecfg sync --apply` writes the conf values |
| Gemini's hook and its `voice-defaults.conf` | Gemini speaking in its own window | copy `scripts/voices/gemini/speak-response.py` into `~/.gemini/config/hooks/`, register it in `~/.gemini/config/hooks.json` |
| each agent's own Hermes voice script | the agent's Telegram and window voice | the profile's `config.yaml` names it (`tts.providers.<name>.command`); copies are in `scripts/voices/<agent>/` |
| each profile's `config.yaml` | the desk writes voice settings there on purpose | comes with the Hermes profile; `voicecfg sync --apply` puts the desk's values back |
| `~/.voice_desk` | the desk's state (sessions, phone token, switches) | created by the desk on first start; the phone token is made again by `install_receiver.sh` |
| scheduled jobs (`~/Library/LaunchAgents/com.peter.*`) | the listener, the phone door, the voice check, the watcher | `./install_listener.sh`, `./install_receiver.sh`, `./install_voicewatch.sh`, `./install_watcher.sh` |
| the speech queue's stand-in player `~/bin/afplay` | agents take turns speaking | `./install_speechq.sh` |
| Team Room (`~/GitHub/Team_Room`) and Simba's panbear-daily (`~/GitHub/panbear-daily/simba.yaml`) | read by the desk only | separate projects; when absent the doctor says "not installed" and the desk works without them |
| Peter's voice lock (`/Library/VoiceLock`) | stops voice settings changing without his fingerprint | installed by Peter as root; never by an agent |

## Using a repo copy instead of the original (one agent at a time)

    .venv/bin/python -m voice_copies status          who speaks through what; is each copy ready
    .venv/bin/python -m voice_copies test esther     silent test: original and copy each make one line, nothing plays
    voice-lock unlock                                Peter, Touch ID
    .venv/bin/python -m voice_copies on esther       runs the silent test again, then switches Esther only
    .venv/bin/python -m voice_copies off esther      back to the original (lock open too)

The switch is the file `~/.voice_desk/voice_copies.json`; agents.toml is not changed. The desk reads the switch
before every spoken line, but a listener that was started before this code arrived needs one restart to read it
(Claude Code restarts the listener; agents never do). The originals in the profiles are never moved or edited:
Hermes keeps using them for Telegram.

## Known limits

- Esther's repo copy and her original share the warm voice service's port (8795): whichever is running serves both,
  with the same voice. When the tax project is gone, the copy starts its own service.
- Kokoro does not make bit-identical files twice in a row, not even from the same script; the silent test therefore
  compares the file type (and shows both lengths), not the bytes.
- `gateway-live-voice-mode` no longer fits a clean copy of today's upstream Hermes. Peter's Hermes still has it; after
  an update that drops it, it needs a person.
- `./acd.sh --setup` (JOB 2, 2026-12-04) offers to apply the Hermes patches, only when Hermes' own program folder
  is a git checkout at `~/.hermes/hermes-agent` and at least one missing patch fits cleanly; the answer is no unless
  you type y.

## Your own list of agents (agents.toml) is not in git

Since JOB 2 (2026-12-04) `agents.toml` is each person's own file: `.gitignore` keeps it out, and the repository ships
`agents.example.toml` (made-up agents) instead. `./acd.sh --setup` makes a blank `agents.toml` from the example's
`[shared]` part when there is none, and never changes one that exists. A copy of this Mac's list taken before the
change is in `~/.voice_desk/backups/agents.toml.before-clone-ready-20261204`; the desk's own backups of every edit are
in `~/.voice_desk/voice_history_backups/`. On a new Mac, copy your saved `agents.toml` into this folder before
running setup, and setup leaves it as it is.

A git worktree has no `agents.toml` of its own either: copy the main folder's into it (or set `VOICE_DESK_AGENTS`)
before running the desk or the tests there.
