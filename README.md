# Ferry

Continue one coding-agent conversation in another agent, in the same folder.

Talk to Claude Code, run `ferry codex`, and Codex opens with the conversation already there. Work in
Codex, run `ferry claude`, and you are back in Claude Code with what happened in between. Each trip
adds only the new turns.

```
$ ferry codex
Carried 12 turns from Claude Code to a new Codex session.

$ ferry claude
Added 3 turns from Codex to the Claude Code session.
```

Ferry is early software. It is tested with Claude Code 2.1.358 and Codex 0.177.3 on macOS. Both store
sessions in private formats that can change in any release.

## Use

```
ferry codex  [--session ID] [--no-open] [-- ARGS]
ferry claude [--session ID] [--no-open] [-- ARGS]
ferry status
```

Ferry takes the newest conversation in the current folder unless you name one. Close the session in
the agent you are switching to; the one you are leaving can stay open.

## What is carried

- Your messages and the agent's, in full. If a conversation is over about 600 KB, the oldest turns are
  left out and the agent is told so.
- Tool calls and their results, as native records. The latest 40 keep up to 16 KB each, older ones 1 KB.
- After a compaction, what the agent itself still had: Claude Code's summary and the messages it kept,
  or the messages Codex retained. Codex's own summary is encrypted and cannot be read.
- A short note for the model, hidden in the transcript view: where the turns came from, the path of the
  full log, the branch, commits since the last switch and uncommitted files.

Not carried: images and attached files, reasoning, and sub-agent transcripts.

## What Ferry does to your files

- Sessions you started are only read. The first time a conversation comes back to its original agent,
  Ferry continues it in a copy.
- Ferry adds to sessions it created, and only at the end.
- If both sides got new turns since the last switch, nothing is merged. The one you are leaving
  continues in a new session and the other stays as it was.
- Links between sessions are kept in `~/.ferry/links.json`: ids, paths, offsets and a commit id, no
  conversation text.
- Ferry makes no network requests. The agent you open sends the carried conversation to its own
  provider, as it does with any session.

## Build

Ferry is written in [Blood](https://blood-lang.org) 0.0.24 and needs Clang 16 or newer.

```
blood build ferry.main -o build/ferry
```

## Test

```
blood test
python3 tests/replay.py
```

`tests/replay.py` drives the real `claude` and `codex` programs through round trips against a local
stand-in for their APIs. It uses empty temporary homes, so it needs no account and does not touch your
sessions. Run it whenever either program updates.

## License

[MIT](LICENSE)
