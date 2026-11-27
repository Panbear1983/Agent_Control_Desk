# Validation, round 0: card t_3d66da85, commit cd6f76a (branch wt/t_3d66da85)

Validator: Claude Code (Agent Control Desk session), 2026-11-27, read-only. Nothing in the repo, in ~/.hermes or on the
running system was changed. Scratch copies live in the session scratchpad (git archive of cd6f76a and of main fabc36e,
one fresh venv built from requirements.txt).

## 1. Tests
- tests/test_modelcfg.py on cd6f76a, fresh venv: 36 tests, OK.
- Full suite on cd6f76a: 1078 run, 2 failures. Full suite on main fabc36e: 1042 run, the SAME 2 failures.
  1078 - 1042 = the 36 new tests, all passing.
  - tests.test_phone_switch ... test_hey_is_still_not_a_greeting
  - tests.test_simba_voice ... test_the_real_agents_toml_entry
  Both fail on the clean archive of main as well, so they are not caused by this card.
  (They are the two long-known failures; the first is about the greeting words "hey"/"hi" in agents.toml, the second
  is a path assertion that fails whenever the repo is not at its canonical path.)
- Branch base is main fabc36e: nothing to rebase yet. Re-check after the next merge (card B is in flight).

## 2. Cold read: effective() and the writer
Rerouting (`effective`, tried with the tool's own word normalisation `canon`, throttle words as the CLI stores them):
- A throttle word is only effective after `canon()`: "antigravity" is an alias of the full provider name. Anything that
  feeds `effective()` MUST go through `canon()` (the CLI does). A test that passes the raw word sees nothing throttled.
  Worth a test that `effective()` given an alias-less word is rejected or normalised, so a later caller cannot slip.
- Kylie (blueprint as it stands: main Gemini 4 Argon High on Antigravity), one flag at a time: antigravity -> main moves
  to GPT 5.4 mini, vision to GPT 5.4 mini, helpers stay Claude Sonnet, ONE backup left (NVIDIA); anthropic or claude ->
  helpers move to Gemini 3.8 Flash, main and vision stay; gemini -> main Claude Sonnet, vision GPT 5.4 mini;
  openai-codex or nvidia -> nothing important changes. All sensible.
- Combinations that are NOT safe:
  - antigravity + openai-codex: main moves to NVIDIA Nemotron with ZERO backups (vision moves to Claude Sonnet).
    A weak main with nothing behind it is applied silently. Should be a red warning at least.
  - antigravity + anthropic + openai-codex: vision stays on the throttled Antigravity model ("every spare is too, so it
    stays"): vision has no live provider. NVIDIA is deliberately not a vision spare, so this state is reachable. It is
    noted in words but is not a failing state; it should be red and should refuse `--apply`.
  - all four services flagged: main, helpers and vision all "stay" on throttled models and there are no backups. Should
    refuse `--apply` (or demand an explicit force flag), and the Desk should say plainly "everything is flagged".
- Answer to "can vision or helpers end up with no live provider": yes, in the two combinations above. Not with any
  single flag.

Writer (`apply`, `_new_text`, `_read_back`): good on the points asked.
- Backup: dated copy (copy2) into ~/.hermes/profile-backups/<date>-modelcfg/ BEFORE any write, name collision handled.
- Atomic: voicecfg._atomic_write. Read-back: Hermes' own YAML loader plus a line read; on any doubt the old text is
  written back at once. Hermes must be able to read the file as it stands first (E.readable) or the file is left alone.
- model_locked: skipped in collect() before anything is planned (Simba is never in the report, even if listed).
- Only managed keys change; comments and every other setting stay; a custom model.base_url blocks a service change.
Weak spots (small): (a) the restore after a failed read-back (`_atomic_write(path, old)`) has no error handling, so a
failing disk leaves a half state without a message; (b) the "changed while syncing" check happens before the backup,
not between backup and write (a tiny window); (c) no check that Hermes is mid-turn; fine because nothing restarts, but
the Desk text must say open terminal chats keep the old model until a fresh chat.

## 3. `modelcfg check` against the live profiles (read-only, today)
- Exit code 1 (drift). Two differences, both Kylie (assistant): model.provider is 'anthropic' (blueprint
  'antigravity-subscription-directsdk') and model.default is 'claude-opus-5-5' (blueprint 'gemini-4-argon-high').
  The live file carries Peter's comment "2026-11-27 Peter: Claude token refreshed, restored from Antigravity".
- Every other agent matches: Jarvis, Builder, Esther, Wanna Buffet (lines, backups, helpers and vision included).
- `sync --dry-run` would write exactly those two lines back to the OLD values.
- DANGER: `modelcfg sync --apply` run today would undo Peter's own change and put Kylie's main back on Gemini. The
  blueprint must be updated first (this is already in the rework list). Until then nobody should run `--apply`.
- `status` prints correctly (mode, main, backups, helpers, vision, throttled-now: nothing).

## 4. The rework list (card t_615ce12d), against cd6f76a
- Rename ladder -> linear, dynamic -> split: NOT done (models.toml and the code still say "ladder" and "dynamic").
  Check that old words are either rejected with a plain message or still accepted, and that README/help match.
- Kylie main = anthropic claude-opus-5-5: NOT done (that is the drift above). After the change the split logic must be
  re-tried: with Claude the main model, a flag on "anthropic" or "claude" now moves the MAIN, which today it never does
  for Kylie. Re-run section 2's table for the new blueprint.
- Kylie vision gets a non-Antigravity spare: partly there (spares are Gemini 3.8 Flash on Antigravity, then GPT 5.4 mini,
  then Claude Sonnet via Anthropic), but the primary vision model is still Antigravity's Gemini 4 Argon High and the first
  spare is also Antigravity. The non-Antigravity spares work only after a flag. Confirm that is what was asked.
- Desk shows each agent's fallback type and throttle flags with a dry-run-then-apply control: NOT done. The diff touches
  only README.md, modelcfg.py, models.toml and tests/test_modelcfg.py; acd.py and acd_data.py are untouched. There is
  no Desk row, no key, no confirm box.
- Rebase on main: already on main fabc36e (re-check after card B merges).

## Verdict for round 0
The engine is sound and safe to build on: tests pass, nothing new fails, the writer backs up, writes atomically, reads
back with Hermes' own parser and restores on doubt. It is NOT ready to use: the blueprint is stale (a real apply would
undo Peter's change to Kylie), the rework list is untouched, and nothing is wired to the Desk yet. Add before round 1
closes: refuse `--apply` (and show red) when vision or main has no live provider or there are no backups; a loud warning
for a main that falls to NVIDIA with no backups; a test that throttle words are normalised before `effective()`.

---

# Round 1: Builder's rework, card t_2eb99c5a, commit 1cffa14 (parent cd6f76a, main fabc36e)

Validator: Claude Code (Agent Control Desk session), 2026-11-27, read-only. Same method as round 0: git archive of the branch and of
main into a scratch folder, the fresh venv from round 0. All writing was tried on a COPY of the profiles in the scratch folder, never
on the live ones. Live files were hashed before and after (Kylie's config.yaml: unchanged).

## 1. Every round-0 item
- canon() before effective(): FIXED. effective() now normalises the words itself (line ~312). "Antigravity" and "codex" give the same
  result as "antigravity-subscription-directsdk" and "openai-codex" (checked in the table below).
- Refusal + red for no-live-provider states: FIXED. `Want.dangers` lists them; `apply` refuses and writes nothing. Tried on the copy:
  antigravity + anthropic + openai-codex -> "REFUSED, nothing written: Kylie (assistant): no live model for picture reading: it and every
  spare are marked out" and "the main model falls to NVIDIA Nemotron 3.5 Lightning via NVIDIA with NO backup behind it"; files unchanged
  (hashes equal). All four flagged -> four reasons (no live main, helpers, picture reading, no backup). anthropic + antigravity + nvidia ->
  "no backup at all". A `--force` flag exists for the CLI.
- Loud warning for a main on NVIDIA with no backups: FIXED (it is one of the refusal reasons above).
- Restore after a failed read-back: FIXED. The restore is in its own try/except and says "did NOT read back right ... could NOT be put
  back ... Copy the backup over it by hand: <backup path>". The "changed while syncing" check now also runs between the backup and the write.
- "an open terminal chat keeps the old model until a fresh chat is started": PRESENT in the dry-run box (seen on screen, below).
- "dynamic" gone as a mode name: DONE. Modes are linear and split (words on screen: "Linear", "Split"). The only "ladder" left is the
  [ladder] section of models.toml (the standard rungs), which is a different thing.

Table, Kylie (new blueprint: main Claude Opus 5.5, helpers and vision Claude Sonnet 5.5), throttle words as the tool takes them:
- antigravity: main stays Opus, 2 backups. anthropic: main Sonnet via Antigravity, helpers Gemini Flash, vision GPT 5.4 mini. claude: main
  Gemini 3.8 Flash. gemini: nothing important. openai-codex or nvidia: nothing important. antigravity + openai-codex: main stays Opus.
- anthropic + antigravity: main GPT 5.4 mini, helpers and vision GPT 5.4 mini, ONE backup (NVIDIA): allowed, no warning. Worth knowing.
- three services (antigravity, anthropic, openai-codex) and all four: REFUSED as above.

## 2. `modelcfg check` read-only against the live profiles
- Exit 1, TWO differences, both Kylie, both vision: auxiliary.vision is 'antigravity-subscription-directsdk' / 'gemini-4-argon-high' live;
  the new blueprint says 'anthropic' / 'claude-sonnet-5-5'. So "no drift expected" is not quite true. Her main matches (Claude Opus 5.5).
- `sync --dry-run` writes ONLY those two vision lines. It does NOT undo Peter's change to Claude Opus (round 0's danger is gone).
- On the temp copy a normal `apply` changed one file (assistant), made one backup, nothing else.
- This is a decision, not a bug: Builder moved Kylie's picture reading from Antigravity to the Claude subscription (Sonnet) because the
  rework list asked for a non-Antigravity vision model. It costs Claude allowance instead of Antigravity's. And note: ANY armed `o` apply
  also writes that vision change (the dry-run box says so under "Already different from models.toml before this mark").

## 3. Desk wiring (UNARMED desk, headless, real data, isolated state folder)
- Armed? False. Snapshot loaded with the new row. "Fallback type" row: Kylie "Split" (green), Jarvis, Builder, Esther, Wanna Buffet "Linear"
  (green), each with a plain sentence ("A service marked out changes nothing for Jarvis; Hermes itself steps past a rung that fails").
- Top strip now includes: "marked out: nothing (o marks a service out)".
- `o`: a list of the four services ("the Claude subscription: in use -> mark it out", Antigravity, the ChatGPT subscription, NVIDIA) and the
  note "Only Kylie (Split fallback) moves; Linear agents keep their fixed order. Enter shows the dry run first."
- Dry run for the Claude subscription: a box titled "Mark the Claude subscription out? (dry run)", "DRY RUN (the desk was not started with
  --armed and the desk's armed switch is off): the desk only shows what would happen", the moves (Kylie main Claude Opus 5.5 -> Claude
  Sonnet 5.5 via Antigravity; helpers -> Gemini 3.8 Flash; picture reading -> GPT 5.4 mini; "Jarvis, Builder, Esther, Wanna Buffet: Linear
  fallback, nothing moves"), the vision drift note, the exact line changes, the backup and read-back sentence, and "Enter or Esc closes".
  No "Y =" is offered. Pressing y did nothing (still the same notice box). An unarmed desk cannot apply: the live config hash is unchanged
  and the isolated state folder is empty.
- Not exercised: the ARMED path (it would write live profiles); covered only by Builder's tests on a throw-away world.

## 4. Clean-copy tests
- Full suite on 1cffa14: 1109 run, 2 failures, 4 skipped. Full suite on main fabc36e: 1042 run, the SAME 2 failures (test_hey_is_still_not_a_greeting,
  test_the_real_agents_toml_entry). Difference 67 new tests, all passing; tests.test_modelcfg + tests.test_acd_fallback alone: 67 tests OK.
- Builder's own numbers (branch 1129 passed, main 1062 passed) are 26 higher than my counts on both, so the 67-test difference agrees; the
  26 comes from how the two runs count (not investigated further).

## 5. Scope
- Changed: README.md, acd.py, acd_data.py, acd_edit.py (two new EditPaths fields), modelcfg.py, models.toml, tests/test_acd_fallback.py,
  tests/test_acd_table.py, tests/test_modelcfg.py. voicecfg.py, agents.toml, acd_rules.toml: NOT touched.
- Simba: when she is listed in a blueprint, collect() reports her as locked and plans nothing for her (tried against the live acd_rules.toml:
  locked ['simba'], no items). She is not in models.toml at all, so she is doubly safe.

## Verdict for round 1
Ready to merge. Every round-0 fix is in and was proved by running it; the unarmed desk cannot write; scope is clean; nothing new fails.
One decision for Peter before anything is applied on an armed desk: the blueprint moves Kylie's picture reading to Claude Sonnet 5.5
(live today: Antigravity Gemini 4 Argon High). Either accept it (then the one `sync --apply` makes the live file match), or keep Antigravity
as her vision and put the Claude model in as the first spare. Small notes, not blockers: anthropic + antigravity marked out leaves Kylie on GPT 5.4 mini
with one backup and no warning; a "claude" mark moves her main to Gemini 3.8 Flash.
