# Voice reaches a closed window (card B, 2026-11-25)

A plain-English note on what changed. Ids below are made up.

## What it does

Each agent that voice wakes by name ("hello Kylie") now has one setting, **voice reaches**:

- **window only** (the default, for every agent): exactly as before. With no window open, voice says
  "Kylie's window is not open." and nothing else happens.
- **background when the window is closed**: when "hello Kylie" finds no window, or a window it cannot read,
  the listener passes your words to Kylie's *home session* (the conversation her window was last on),
  without opening a window, and speaks her answer in her own voice. The line stays open, so your next
  sentence goes to the same conversation without saying her name again.

A window that can be read always wins. If her window opens again between two sentences, the next sentence
goes to the window instead. If Hermes refuses because a window it cannot see is holding that conversation,
voice says "Kylie's session is open in a window I cannot read." and tries nothing else.

If something else goes wrong (no answer, too slow, the conversation is gone), voice says so once in plain
words and the line closes. If her voice fails, there is silence: no other voice is used.

## Where the setting is changed

On the desk: **w** (session wiring), then **v**, pick the agent, pick "background when the window is
closed". Like every desk change: the box says exactly what will happen first; an unarmed desk only shows
a dry run; an armed desk keeps a backup, reads the file back, and **u** undoes it.

## What "home session" means here

The session the agent's window was last seen on. The voice check (the once-a-minute job that already watches
the windows) now writes it down while a window is open, and keeps it after the window closes. So a window
opened for the very first time needs about a minute before its conversation can be reached this way. Until
something is recorded, voice says it does not know the home session yet and runs nothing.

It is never the Telegram chat's conversation, unless the window was on that one too.

## Files (all in ~/.voice_desk, never in this repository)

- `voice_reach.json`: the setting, for example `{"assistant": "background"}`. No file means window only.
- `voice_homes.json`: the session each window was last seen on, for example
  `{"homes": {"assistant": {"session": "local-0000aaaa", "seen_at": ...}}}`. Session ids only, no titles.

## Logs

Every use is a line in the listener's log starting with `voice reaches:`, for example:

    switchboard: no open window for assistant; voice reaches background
    voice reaches: Kylie's window is not open; background turns on home session local-0000aaaa… (assistant)
    voice reaches: Kylie answered in the background on local-0000aaaa… in 6.2s

## Checked

- Offline tests with a fake `hermes` and a fake herdr (tests/test_acd_voice_reach.py): window gone uses the
  background; a readable window is used and `hermes` is never called; a refusal speaks the one line; the
  setting off behaves exactly as before; the desk's v key in dry run and armed, with undo.
- A live run on a throw-away Builder conversation made by the test (opt-in, `ACD_LIVE_REACH_PROOF=1`): two
  background turns, the second remembered the first; the conversation was archived by the test afterwards.
- The real desk, headless and unarmed (tools/acd_reach_proof.py): the v key shows the dry run and writes nothing.

## Not done here

- Nothing is switched on: every agent stays on "window only" until someone sets it on an armed desk.
- The live listener and the voice check pick this up only after the listener is restarted (the voice check
  runs fresh each minute). Claude Code does the restart and the first live voice proof, with Peter's OK.
