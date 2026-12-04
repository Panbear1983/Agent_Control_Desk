# The agents' speaking scripts, copied into the desk

Copied 2026-12-04 (portability brief 2026-11-25, JOB 1). The originals stay where they were and are still the ones in
use: the agents speak with them on Telegram and in their own windows. Nothing here was switched on.

Two kinds of copy live here.

**Copies the desk can switch to, one agent at a time** (`python -m voice_copies on <agent>`, only while Peter's voice
lock is open, and only after the silent test passes; the switch is OFF for everyone):

| agent | the desk runs today | the repo copy |
|---|---|---|
| Jarvis | his profile's `tts_jarvis_local.sh` | `jarvis/tts_jarvis_local.sh` (uses `kokoro/kokoro_say.py` and the repo's `speak_any.py`) |
| Esther | her profile's `esther_tts.py` on the tax project's Python | `esther/esther_tts.py` + `esther_voice.py` + `esther_voice_server.py` on the desk's own voice Python |
| Simba | `simba_tts.py` on the tax project's Python, with the tax project's model files | `simba/simba_voice.py` (runs the same `simba_tts.py`) on the desk's own voice Python |
| Wanna Buffet, Claude | Claude's hook `~/.claude/hooks/kokoro_say.py` | `kokoro/kokoro_say.py` (unchanged) |

Only *where* things are changed in these copies (paths, the Python, the model folder); what they say and how they
sound did not. `python -m voice_copies test <agent>` proves it on this Mac without playing anything.

**Reference copies, byte for byte** (the desk never runs them; they are here so a new Mac can get them back, see
`docs/restore.md`):

| file | where the original lives | who runs it |
|---|---|---|
| `kylie/tts_ava.sh` | Kylie's Hermes profile (the path in her `config.yaml`) | Hermes, for Kylie's Telegram and window voice |
| `wanna_buffet/tts_wanna_buffet_local.sh` | `~/.hermes/profiles/wanna-buffet/scripts/` | Hermes, for Wanna Buffet |
| `simba/tts_simba.sh` | `~/.hermes/profiles/simba/scripts/` | Hermes, for Simba (this copy points at the repo and the desk's voice Python) |
| `claude/speak-response.sh`, `speak-natural.py`, `kokoro_speak.py`, `voice-defaults.sh` | `~/.claude/hooks/` | Claude Code's Stop hook |
| `gemini/speak-response.py` | `~/.gemini/config/hooks/` | Gemini's hook |
| `shared/edge_tts_newhost.py` | `~/.local/bin/` | the desk and the scripts above, for every Microsoft voice |
| `shared/tts_natural.sh` | `~/.hermes/scripts/` | Hermes' shared voice chain |

`make_env.sh` makes the desk's own voice Python (`~/.voice_desk/voice-env`) from `requirements-voice.txt`.
