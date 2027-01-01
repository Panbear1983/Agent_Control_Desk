# Peter's local patches to Hermes, kept in this repository

A copy of `~/.hermes/backups/local-patches` (the manifest and one `git diff` per patch), made 2026-12-04
(portability brief 2026-11-25, JOB 1 addition). The patches change Hermes' own program files
(`~/.hermes/hermes-agent`). A fresh clone of this repository, or a Hermes update, loses them unless they are
put back; this folder is the recipe that travels with the desk.

    python3 hermes_patches.py check     which patches are in Hermes right now
    python3 hermes_patches.py apply     put back the missing ones that fit cleanly (backup first, never forced)

`hermes_patches.py` reads the backup folder when it has a `manifest.json`, and this folder only when the
backup folder is empty or missing. Backups made by `apply` always go to `~/.hermes/backups/local-patches/`,
never into this repository.

What is here (in the order they are applied, as in `manifest.json`):

| patch | what it does | voice? |
|---|---|---|
| cli-voice-fixes | Hermes windows stay quiet while the desk answers; voice turns on at start; unstreamed replies are still read | yes |
| afplay-ogg-to-wav | the Mac player no longer cuts an Ogg voice reply short | yes |
| gateway-live-voice-mode | Telegram chat voice modes switch live | yes |
| gateway-telegram-voice-note | an auto voice reply always goes out as a voice note | yes |
| vault-frozen-tab, vault-iframe, agent-vault, contact-vault | password and contact vaults | no |
| voice-rearm-after-stop | a spoken stop phrase re-arms voice instead of switching it off | yes, critical |
| terminal-voice-switch | Hermes windows follow the desk's voice switch | yes, critical |
| voice-mic-recovery | Ctrl+B no longer hangs when the Mac's audio driver is stuck | yes, critical |
| voice-onair-deaf | a Hermes window's mic is deaf while any voice plays on the Mac (and 1 s after), so another session's spoken reply never becomes Peter's turn (2027-01-01) | yes, critical |

Differences from the backup folder: none, except that one test file inside `gateway-live-voice-mode` used a
real Telegram chat number; here it is the made-up `1000000001` (the patch still applies the same way, it only
changes a test's example number). The vault diffs contain only made-up test numbers and addresses.

Known on 2026-12-04: on a clean copy of the current upstream Hermes, `gateway-live-voice-mode` no longer fits
(`gateway/run_voice.py` changed upstream); the other ten apply in order. Peter's own Hermes already has all of
them. If an update drops it, it needs a person (the diff is the recipe), exactly as `check` says.

Keeping this copy current: when a patch is added to or changed in the backup folder, copy the manifest and the
diff here by hand and replace any real chat number, id or name with a made-up one before committing (the
repository is public; the pre-commit secret scan runs on every commit). `acd_doctor.py` says when the two
lists of patch names differ.
