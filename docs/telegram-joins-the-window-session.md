# Telegram joins the window's session: research note (card C, stage 1, 2026-12-04)

A plain-English note. Nothing live was changed to write it: no handoff, no Telegram message, no session
touched. It was read from the installed Hermes (`~/.hermes/hermes-agent`, last commit 2026-11-24, the
version the agents' windows run) and its own docs. Ids below are made up.

## The short answer

**On the Hermes the windows run today, `/handoff telegram` typed into an agent's window does nothing but
print a refusal.** The windows are "classic CLI" chats attached to the shared gateway (their sessions are
gateway sessions, ids like `local-0a1b…`). For such a window Hermes refuses the command on purpose:

    /handoff is not available on the shared gateway yet. Parity table: …/gateway-command-parity

The window keeps its session and does not close. Hermes' own test says exactly this
(`tests/hermes_cli/test_gateway_cli_commands.py::test_handoff_is_refused_with_a_message_on_the_gateway`;
run on this Mac 2026-12-04: 1 passed). The user-guide page that describes `/handoff` (sessions.md,
"Cross-Platform Handoff") is older than this and no longer matches what a window does.

So the plan in the brief (the desk types `/handoff telegram`, the window closes, the desk reopens it with the
stuck-microphone machinery) cannot work on this version of Hermes. Stage 2 needs a decision first; three
ways are listed at the end.

## The brief's four questions

### 1. What exactly is rebound: the private chat, a thread or a topic?

When `/handoff` does run (a chat NOT attached to the shared gateway), the gateway rebinds the profile's
**Telegram home channel**, the chat set with `/sethome` (`gateway/run_startup.py`, `_process_handoff`):

- It first asks Telegram for a fresh **topic** in that chat. In a private chat that only works when the bot
  has Telegram's "Threaded Mode" turned on; otherwise there is no topic and the plain chat is used.
- Home is a private chat (the usual case): the route rebound is the private chat's own,
  `agent:<profile>:telegram:dm:<chat>`, or, with a topic, `agent:<profile>:telegram:dm:<chat>:<topic>`,
  a separate route, so the plain private chat would stay where it was.
- Home is a group: the route is the group topic's, `…:telegram:group:<chat>:<topic>`.
- Then the gateway runs one real agent turn on the conversation ("confirm you're working here and summarise")
  and **sends that reply to Telegram**. That is a real message in the chat, and a full model turn that replays
  the whole conversation.

On 2026-12-04 Kylie, Jarvis and Wanna Buffet had a Telegram home channel set (each a private chat). The other
agents had none, so Hermes would refuse a handoff for them ("No home channel configured for telegram").

### 2. Can the private chat be bound to a session a window already has open, without the window's program closing?

- **Through `/handoff` from the window: no.** The window refuses it (above). And where `/handoff` does run, a
  successful handoff always ends the chat program afterwards ("Handoff complete ... Resume it on this CLI
  later with: /resume <title>"), the same way /quit does (`cli_commands_mixin.py`, `_handoff_wait`).
- **Through `/resume` typed in Telegram: refused by default.** Telegram's `/resume <title>` only accepts a
  session that belongs to that same chat. A window's session does not, so Hermes answers "/resume blocked:
  '<title>' belongs to a different user or chat" (`gateway/slash_commands_session.py`,
  `_resume_target_allowed`). Only a Telegram user named as an admin in the profile's settings
  (`allow_admin_from`) may use `/resume --all <title>` to cross over. Kylie's and Jarvis's settings name no
  admin. Typing that in Telegram would also be a Telegram message, which this card must not send.
- **The other way round looks possible: the window joins Telegram's session.** Typing
  `/resume <Telegram chat's session>` into the window switches the window in place; its program does not
  close. Hermes' own code attaches a local window to a messaging session (`gateway/session_controls.py`,
  `resume`: "a messaging ... continuation attaches to its lineage root, the session its lane's turns stream
  to"), and the sessions page says one conversation can be open in a window and a Telegram chat at the same
  time. **Not proven live.** It is read from the code only.

### 3. A window reopened afterwards (`hermes -c "<title>"`): refused, or does it share?

By the code, it shares:

- "This chat is open in another Hermes window/terminal" (SESSION_NOT_OWNED, the refusal card B saw) comes
  from Hermes' list of chats holding a session. A window registers under the session's own id. A Telegram
  turn registers under its chat route (`agent:<profile>:telegram:dm:<chat>`), a different name, so a
  Telegram chat on the same conversation does not lock a window out.
- A second WINDOW on the same session is still refused, as card B proved.
- While a Telegram turn is running, the window cannot run a turn in the same conversation at the same time:
  Hermes runs one turn per conversation at a time.

**Not proven live.** The first live proof (Claude Code and Kylie, a named test session, Peter's OK) should
check this.

### 4. How is a bad result undone?

- Telegram's chat moved to the wrong conversation: in that Telegram chat, `/resume <its old title>` puts it
  back (its own session, so it is allowed), or `/new` starts it fresh. `/new` moves only the chat that typed
  it; the window stays where it is (sessions.md, "/new moves only the view that ran it"). Both are typed in
  Telegram by Peter. The desk never sends Telegram.
- The window moved to the wrong conversation: `/resume <its old title>` typed into the window puts it back.
  The desk can do that itself (the same typing the stuck-microphone repair uses).
- The window closed and did not come back: the reopen line Hermes printed (`hermes -c "<title>" -p
  <profile>`), as the stuck-microphone repair types it.
- Nothing here deletes a conversation. A conversation that is left is marked ended and can be resumed by
  title.

## What this means for stage 2 (a decision is needed)

The brief's design depends on `/handoff`, which today's windows refuse. Three ways forward:

1. **The window joins Telegram's conversation** (recommended). The desk key types
   `/resume <Telegram chat's session>` into the window. The window's program does not close, no Telegram
   message is sent, and the desk can undo it itself (`/resume <the window's old title>`). The cost: the
   shared conversation is Telegram's, not the one the window was on. The window's old conversation is kept
   and can be resumed by title. Same safety rules as the brief: dry run unless armed, refuse while a turn
   runs or something is typed and unsent, then read the picture again and show green only if both are on
   ONE session.
2. **Build the brief's `/handoff` key as written.** Today it would only ever end in "refused", so it would
   be a key that does nothing until a later Hermes carries `/handoff` on the shared gateway.
3. **Telegram joins the window's conversation**, by Peter typing `/resume --all <window's title>` in
   Telegram. This needs an admin entry in that agent's Telegram settings first (a settings change Peter
   approves). The desk could only show the exact line and read the result afterwards.
