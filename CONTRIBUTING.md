# Contributing to ferry

Thanks for wanting to help.

- **Small fixes:** open a pull request.
- **New agents and changes to what is carried:** open an issue first, so we can agree on the direction
  before you spend time on it.
- **Security problems:** [report them privately](https://github.com/neethanwu/ferry/security/advisories/new),
  not in an issue.

Never attach a session file to an issue. It holds your whole conversation, and often your code. The output
of `ferry status` and the versions of the agents are usually enough.

## Build and test

[Install Blood 0.0.24](README.md#install), then:

```sh
blood check
blood test
blood build ferry.main -o build/ferry
python3 tests/replay.py
```

`blood test` covers the formats and the rules, on a disk that exists only in memory. `tests/replay.py`
drives the real `claude`, `codex`, `grok` and `agy` programs through round trips, against a local
stand-in for their APIs and in empty temporary homes. It needs no account and does not touch your
sessions. It needs all four programs installed, so it does not run in CI: say in your pull request
whether you ran it, and with which versions.

To try your build by hand without touching your own sessions, give it another home:

```sh
HOME=$(mktemp -d) build/ferry status
```

If you change when ferry adds, copies or starts over (`src/carry.blood`), check the model in `spec/` too.
The [README](README.md#test) has the commands.

### The Blood version

`package.blood` pins one exact version, because Blood changes often and does not keep old code working. A
new version is its own pull request, with the replay run on it.

## What ferry promises

Changes need to keep these true:

- A session the user started is only ever read.
- ferry adds only to sessions it created, only at the end, and never to one that is open.
- If both sides moved on, nothing is merged and nothing is lost.
- It can be killed at any moment, and the next run finishes the job.
- An agent's own index or settings are never written.
- ferry makes no network requests, and keeps no conversation text of its own.

## Adding an agent

Each agent is one file in `src/`, such as `src/grok.blood`, that finds its sessions, reads turns from a
given offset, writes them, and says whether a session is open. `src/carry.blood` decides what to do and
knows nothing about formats. Before writing one, find out:

- where sessions are stored, and whether the file only grows;
- whether the agent resumes a session it did not write itself;
- how to tell that a session is open, and what the agent does if it changes meanwhile;
- what is on disk after a rewind and after a compaction.

A new agent needs tests for its format and round trips in `tests/replay.py`.

## Pull requests

- Keep each one to a single change, and add a test when you fix a bug or add behavior.
- Write code, comments and commit messages in English.
- Coding agents are welcome. Read and test what they wrote before you send it.

A maintainer reviews and merges. Your contribution is released under the [MIT License](LICENSE).

## Releases

The version is in `package.blood` and in `src/main.blood`, and CI checks that they agree. A release is the
tag `v` plus that version, on a commit where the replay passed.
