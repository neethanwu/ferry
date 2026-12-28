<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/readme/wordmark-dark.svg">
    <img src=".github/readme/wordmark.svg" alt="ferry" width="220">
  </picture>
</p>

<p align="center">
  <b>Switch agents, keep the conversation.</b><br>
  Continue one coding-agent conversation in another agent, in the same folder.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-00B83D"></a>
  <img alt="macOS 15 or later" src="https://img.shields.io/badge/macOS-15%2B-0C0E0D?logo=apple&logoColor=white">
  <img alt="Apple silicon" src="https://img.shields.io/badge/Apple-silicon-0C0E0D">
  <img alt="Built with Blood" src="https://img.shields.io/badge/built%20with-Blood-0C0E0D">
  <img alt="No account, no analytics" src="https://img.shields.io/badge/no%20account-no%20analytics-0C0E0D">
</p>

<p align="center">
  <img src=".github/readme/hero.webp" width="600" alt="A conversation in Claude Code is carried to Codex with ferry codex. Codex adds a turn, and ferry claude brings only that turn back.">
</p>

<p align="center">
  <a href="https://neethanwu.com/ferry">Website</a> · <a href="#install">Install</a> · <a href="#get-started">Get started</a> · <a href="#use">Use</a> · <a href="#what-ferry-does-to-your-files">Your files</a> · <a href="CONTRIBUTING.md">Contributing</a>
</p>

Talk to Claude Code, run `ferry codex`, and Codex opens with the conversation already there. Work in
Codex, run `ferry claude`, and you are back in Claude Code with what happened in between. `ferry grok`
and `ferry agy` do the same for Grok Build and Antigravity CLI. Each trip adds only the new turns, and a
conversation can go through all four in any order.

```
$ ferry codex
Carried 12 turns from Claude Code to a new Codex session.

$ ferry claude
Added 3 turns from Codex to the Claude Code session.
```

ferry is early software. It is tested with Claude Code 2.1.358, Codex 0.180.0, Grok Build 1.0.116 and
Antigravity CLI 1.6.4 on macOS. All four store sessions in private formats that can change in any release.

## Install

You need a Mac with Apple silicon and macOS 15 or later. Paste this to your agent, and it installs ferry:

```text
Install ferry on this Mac so I can carry our conversations between coding agents. Run this outside your sandbox, if you have one:
curl -fsSL https://github.com/neethanwu/ferry/raw/main/install.sh | sh
Then show me what ferry status says in this folder, and tell me how to continue in another agent. Don't start its background mode, I'll decide on that myself. Source: https://github.com/neethanwu/ferry
```

Or run it in a terminal:

```sh
curl -fsSL https://github.com/neethanwu/ferry/raw/main/install.sh | sh
```

This puts one program, `ferry`, in `/usr/local/bin` or `~/.local/bin` and changes nothing in your agents.
To remove it, run `ferry uninstall`: the background, the hooks, the settings, the PATH line and the program all
go, and your conversations stay.

Releases are built from their tag by [GitHub Actions](.github/workflows/ci.yml) and are not notarized by
Apple. To build ferry yourself, see [CONTRIBUTING.md](CONTRIBUTING.md#build-and-test).

## Get started

1. Work in any of your agents as you always do. There is nothing to set up.
2. To switch, open a terminal in the same folder and run `ferry codex`, or `ferry claude`, `ferry grok` or
   `ferry agy`. That agent opens with the conversation in it.
3. To go back, run `ferry claude`. It brings only what is new.

Not sure which conversation or which agent? Run `ferry` and choose. `ferry status` shows what is where.

Nothing moves by itself: ferry carries a conversation only when you run it. If you would rather have every
conversation in every agent all the time, turn on the [background](#in-the-background) with `ferry on`.

## Use

In the folder you are working in, run `ferry`. Choose the conversation, then the agent to go on in:

```
 Continue in  Fix the login redirect bug

 ▌ Codex                                                       3 turns to add
   Grok Build                                                       new there
   Antigravity                                                      new there
   Claude Code                                                where it is now

   ↑↓ choose   enter open   esc back
```

Or name the agent, and ferry takes you there directly:

```
ferry claude [--session ID] [--app] [--no-open] [-- ARGS]
ferry codex  [--session ID] [--app] [--no-open] [-- ARGS]
ferry grok   [--session ID] [--no-open] [-- ARGS]
ferry agy    [--session ID] [--no-open] [-- ARGS]
```

It then only asks if the folder has several conversations:

```
 Continue in Codex                                               3 conversations here
 / type to search

 ▌ Fix the login redirect bug                                                  2m ago
   Add dark mode to settings                                                   1h ago
   Why is the build so slow                                                 yesterday

   You           now also handle the logout case
   Claude Code   Done. Both keep the query string, and I added two tests.
   2 turns, new to Codex

   ↑↓ choose   enter continue   esc cancel
```

Conversations of all the other agents are listed together, and one that went through several is listed
once. The newest is selected, so Enter alone is usually enough. `--session ID` skips the list, and `ferry
status` shows the IDs.

- Close the conversation in the agent you are switching to; the one you are leaving can stay open. The
  lists say when it is still open there.
- In a folder without conversations of its own, ferry uses the closest one above that has some, within the
  same repository, and opens the agent there.
- You can also run it inside an agent, such as `! ferry codex` in Claude Code. ferry then takes the newest
  conversation and prints the command that opens it, for you to run in a new terminal.

If you carry a conversation to an agent where it is still open, ferry asks you to close it there and goes on
by itself once you have.

### In the desktop apps

Claude Code in the Claude app and Codex in the ChatGPT app keep their sessions where the programs do. So
conversations you have there are in ferry's lists like any other, and `ferry claude --app` or `ferry codex --app`
opens the conversation in the app. In the list of agents, `a` does the same. To have that every time, choose the
app under "When you run ferry" in `ferry settings`; `--terminal`, or `t` in the list, is then the way back for one
time. You still need `claude` and `codex` themselves.

If you ask the agent in one app to run `ferry codex` or `ferry claude`, the other app opens.

- The [background](#in-the-background) keeps both in line, the program and the app. A conversation it carries
  turns up in the Claude app within seconds, and in the ChatGPT app when you switch to it.
- The ChatGPT app lists only sessions Codex has come across. When ferry writes one and the app is installed, it
  has your `codex` read it once, so it is in the app's list too.
- The conversation keeps its folder. The ChatGPT app shows it under a project if that is exactly the project's
  folder, and only under Recents otherwise. When ferry opens a conversation there and its folder is in no project yet,
  it adds one, once: a project you remove stays away.
- An app holds on to a conversation after you leave it. If ferry says it is still open there, quit the app, or
  turn on [open conversations](#open-conversations).
- Grok Build and Antigravity open in the terminal. The Antigravity app keeps its conversations apart from the
  CLI's, and ferry does not see those.

### In the background

```
ferry settings
ferry on     [AGENT...] [--since none|day|week|month|all] [--scripts]
ferry off    [AGENT...]
ferry status
```

`ferry on` carries every finished turn to the other agents, so a conversation is in each agent's own list and
`claude --resume`, `codex resume`, `grok --resume` or `/resume` in `agy` picks it up without ferry. It is a
login item, so it is back after a restart. `ferry off` stops it.

The first `ferry on` opens the settings, and `ferry settings` does at any time. Changes count at once:

```
 ferry settings

   Background             ‹ on ›
     [x] Claude Code      every conversation, CLI and app
     [x] Codex            every conversation, CLI and app
 ▌   [x] Grok Build       ‹ from the last week ›                  14 to bring
     [ ] Antigravity      only conversations you take there
   Folders                ‹ all ›
   Sessions of scripts    ‹ left out ›
   Open conversations     ‹ left alone ›
   New versions           ‹ tell me ›
   When you run ferry
     Claude Code opens    ‹ where you are ›
     Codex opens          ‹ always in the ChatGPT app ›
```

- An agent that is on gets every new conversation, and earlier ones as far back as you choose. `ferry on grok
  --since week` does the same without the screen.
- An agent that is off gets nothing by itself. Take a conversation there with `ferry grok`, and that one stays
  in line from then on.
- You can keep it to some folders.

`ferry serve` does the same in a terminal, until you press Ctrl-C.

- A session you have open is not written to. Its new turns arrive after you close it, unless you turn on
  [open conversations](#open-conversations).
- Sessions started by `claude -p`, `codex exec`, `grok -p` and `agy -p` are left out unless you include them.
- Only text is copied, at most about 600 KB of it per conversation and agent.
- It writes what it did to `~/.ferry/serve.log`: folders and numbers of turns, no conversation text.
- macOS may ask whether ferry may look into Documents or Desktop. It asks Git there for the current commit;
  if you refuse, everything else still works.
- It can be killed at any time. The next run finishes what was left.
- The note about branch and commits is added when you switch with a command like `ferry codex`,
  not in the background.

### Open conversations

Set "Open conversations" to "get new turns too" in `ferry settings`, and you no longer have to close a
conversation to go on with it elsewhere. Leave it open in Claude Code, talk on in Codex, come back: with your
next message in Claude Code its model is told what was said in Codex. It is off unless you turn it on.

- It works in Claude Code, Codex and Antigravity, while the background is on. Grok Build ignores what a hook
  adds, so there turns still arrive once you close the conversation.
- The model gets the new turns, but the screen does not show them. Up to about 9,000 characters are passed on,
  the newest first and without the output of tools, along with the path of the full log.
- If both sides moved on, nothing is passed on and the usual rule applies.
- For this ferry adds one hook to each agent's settings: `~/.claude/settings.json`, `~/.codex/hooks.json` and
  `~/.gemini/config/hooks.json`. Codex runs it only after you agree to it in `/hooks`.
- The hooks go again when you turn the option, the agent or the background off, and with `ferry uninstall`.
  Everything else in those files stays as it is. If you only delete the program, the hooks do nothing.

### New versions

Once a day, when you use ferry or while it runs in the background, it asks GitHub for the number of the latest
release and tells you if there is a newer one. `ferry update` installs it. In `ferry settings` you can have new
versions installed by themselves, or turn this off; then ferry makes no request at all unless you run `ferry
update`.

The request is a plain one for a public page, made with `curl`. GitHub sees your IP address, as with any
visit, and nothing else about you. The code is in [`src/update.blood`](src/update.blood). Downloads are checked
against the checksum published with the release.

## What is carried

- Your messages and the agent's, in full. If a conversation is over about 600 KB, the oldest turns are
  left out and the agent is told so.
- Tool calls and their results, as native records. The latest 40 keep up to 16 KB each, older ones 1 KB.
- After a compaction, what the agent itself still had: Claude Code's summary and the messages it kept,
  or the messages Codex retained. Codex's own summary is encrypted and cannot be read. Grok Build and
  Antigravity keep the whole conversation on disk, so all of it is carried.
- A short note for the model, hidden in the transcript view: where the turns came from, the path of the
  full log, the branch, commits since the last switch and uncommitted files.

Not carried: images and attached files, reasoning, and sub-agent transcripts.

## What ferry does to your files

- Sessions you started are only read. The first time a conversation comes back to its original agent,
  ferry continues it in a copy. Everywhere but in Codex the copy is titled "Continued: ...".
- ferry adds to sessions it created, and only at the end.
- Your agents' settings are not touched, except for one hook in each if you turn on
  [open conversations](#open-conversations).
- If both sides got new turns since the last switch, nothing is merged. The one you are leaving
  continues in a new session and the other stays as it was.
- ferry holds Codex's own lock while it adds to a Codex session. Claude Code has no such lock. If you
  open a session in the same instant, it may miss the turns being added; ferry notices and continues
  in a new session. Grok Build has none either, and there ferry cannot tell: for a fraction of a second
  while the background adds to a session you are opening, Grok may show turns its model has not seen.
- Antigravity keeps each conversation in a SQLite database. ferry locks it while it adds turns, and
  Antigravity waits for that. It holds on to a conversation until you quit, even after you moved to
  another one, so quit `agy` rather than only leaving the conversation.
- Links between sessions are kept in `~/.ferry/links.json`: ids, paths, offsets and a commit id, no
  conversation text.
- ferry sends nothing about you or your conversations anywhere. Its only request is the one for
  [new versions](#new-versions). The agent you open sends the carried conversation to its own provider, as it
  does with any session.

## Why Blood

Blood came out in December 2026. It suits ferry because a function's signature says whether it touches
files, the clock or other programs, so the tests can hand it a disk that exists only in memory; and
because a failure nobody handles does not compile. The result is one 6 MB program.

It is also early pre-alpha, and its makers say not to use it in production. ferry pins one exact version
in `package.blood`, uses none of Blood's own cryptography, and is replayed against the real agents, not
only tested in Blood. ferry is not affiliated with Blood, or with the makers of the agents it works with.

## Test

```
blood test
python3 tests/replay.py
```

`tests/replay.py` drives the real `claude`, `codex`, `grok` and `agy` programs through round trips
against a local stand-in for their APIs. It uses empty temporary homes, so it needs no account and does
not touch your sessions. Run it whenever one of them updates.

`spec/Sync.tla` is a TLA+ model of how ferry keeps sessions in line while the user, the agents and
ferry itself act in any order. It checks that originals are never written to, that every turn
follows the conversation it was said in, and that no turn is left behind. Run it when you change
`src/carry.blood` or `src/given.blood`, with [tla2tools.jar](https://github.com/tlaplus/tlaplus/releases) 1.8.0:

```
cd spec
java -cp tla2tools.jar tlc2.TLC -config Sync.cfg Sync.tla
java -cp tla2tools.jar tlc2.TLC -config Three.cfg Sync.tla
java -cp tla2tools.jar tlc2.TLC -config Rest.cfg Sync.tla
java -cp tla2tools.jar tlc2.TLC -config Hooks.cfg Sync.tla
java -cp tla2tools.jar tlc2.TLC -config HooksRest.cfg Sync.tla
```

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) says how to build, what
ferry promises and how to add an agent.

## License

[MIT](LICENSE)
