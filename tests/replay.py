#!/usr/bin/env python3
"""Replays switches between the real `claude`, `codex`, `grok` and `agy` programs.

They run against a local stand-in for their model APIs and against empty home folders, so this needs
no account and never touches your own sessions. Every check looks at what the program actually sent
to the model.

usage: tests/replay.py [path/to/ferry]
"""
import fcntl
import hashlib
import http.server
import json
import os
import plistlib
import pty
import re
import select
import shutil
import signal
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

FERRY = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "build/ferry")


def sse(events):
    return b"".join(f"event: {e['type']}\ndata: {json.dumps({**e, 'sequence_number': i})}\n\n".encode() for i, e in enumerate(events))


def anthropic(model, block):
    start = {**block, **({"text": ""} if block["type"] == "text" else {"input": {}})}
    delta = ({"type": "text_delta", "text": block["text"]} if block["type"] == "text"
             else {"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
    stop = "end_turn" if block["type"] == "text" else "tool_use"
    head = {"id": "msg_" + os.urandom(6).hex(), "type": "message", "role": "assistant", "model": model, "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 5, "output_tokens": 1}}
    return head, stop, sse([
        {"type": "message_start", "message": head},
        {"type": "content_block_start", "index": 0, "content_block": start},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 3}},
        {"type": "message_stop"},
    ])


def openai(model, item):
    done = {"id": "resp_1", "object": "response", "created_at": 0, "status": "completed", "model": model, "output": [item],
            "usage": {"input_tokens": 5, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 3,
                      "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 8}}
    return sse([
        {"type": "response.created", "response": {**done, "status": "in_progress", "output": []}},
        {"type": "response.output_item.added", "output_index": 0, "item": item},
        {"type": "response.output_item.done", "output_index": 0, "item": item},
        {"type": "response.completed", "response": done},
    ])


def gemini(part):
    return b"data: " + json.dumps({"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP", "index": 0}],
                                   "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 3, "totalTokenCount": 8}}).encode() + b"\r\n\r\n"


def last_said(items):
    """The newest input that is not injected context, to decide what to answer."""
    return next((json.dumps(i) for i in reversed(items) if i.get("role") not in ("system", "developer") and "<SYSTEM_MESSAGE>" not in json.dumps(i)), "")


class Api(http.server.BaseHTTPRequestHandler):
    """Answers `reply to <last word>`, or asks for a tool when the prompt says USE-TOOL."""

    def log_message(self, *_):
        pass

    def send(self, body, kind="application/json"):
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.send(b'{"data":[],"models":[]}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        path = self.path.split("?")[0]
        if path.endswith("/count_tokens"):
            return self.send(b'{"input_tokens":10}')
        self.server.seen.append(body)
        items = body.get("messages") or body.get("input") or body.get("contents") or []
        last = last_said(items)
        words = re.findall(r"SAY-\w+", last)
        text = f"reply to {words[-1] if words else 'nothing'}"
        tool = "USE-TOOL" in last and "tool_result" not in last and "call_output" not in last and "functionResponse" not in last
        if path.endswith(":streamGenerateContent"):
            args = {"CommandLine": "echo tool-says-hi", "WaitMsBeforeAsync": 5000, "toolSummary": "greet"}
            return self.send(gemini({"functionCall": {"name": "run_command", "args": args}} if tool else {"text": text}), "text/event-stream")
        if path.endswith("/messages"):
            block = ({"type": "tool_use", "id": "toolu_" + os.urandom(6).hex(), "name": "Bash",
                      "input": {"command": "echo tool-says-hi", "description": "greet"}} if tool else {"type": "text", "text": text})
            head, stop, stream = anthropic(body.get("model"), block)
            if body.get("stream"):
                return self.send(stream, "text/event-stream")
            return self.send(json.dumps({**head, "content": [block], "stop_reason": stop}).encode())
        if path.endswith("/responses"):
            # Codex names its tools differently from release to release, so it gets one that does not exist.
            call = ("run_terminal_command", '{"command":"echo tool-says-hi","description":"greet"}') if "You are Grok" in json.dumps(items[:1]) else ("made_up_tool", '{"q":1}')
            item = ({"type": "function_call", "id": "fc_1", "call_id": "call_" + os.urandom(6).hex(), "name": call[0], "arguments": call[1]} if tool
                    else {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                          "content": [{"type": "output_text", "text": text, "annotations": []}]})
            return self.send(openai(body.get("model"), item), "text/event-stream")
        self.send(b"{}")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


class World:
    """One folder, an empty home for each agent and one stand-in API."""

    made = []

    def __init__(self, name):
        self.name = name
        self.dir = os.path.realpath(tempfile.mkdtemp(prefix="ferry-replay-"))
        World.made.append(self.dir)
        self.work = f"{self.dir}/work folder.v1"
        os.makedirs(self.work)
        os.makedirs(f"{self.dir}/codex")
        os.makedirs(f"{self.dir}/grok")
        self.api = Server(("127.0.0.1", 0), Api)
        self.api.seen = []
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{self.api.server_address[1]}"
        with open(f"{self.dir}/codex/config.toml", "w") as f:
            f.write(f'model = "gpt-5"\nmodel_provider = "stand-in"\n[model_providers.stand-in]\nname = "stand-in"\n'
                    f'base_url = "{url}/v1"\nwire_api = "responses"\n')
        with open(f"{self.dir}/grok/config.toml", "w") as f:
            f.write(f'[cli]\nauto_update = false\n[models]\ndefault = "stand-in"\n[model.stand-in]\nmodel = "stand-in"\n'
                    f'base_url = "{url}/v1"\napi_key = "none"\napi_backend = "responses"\n')
        agy = f"{self.dir}/.gemini/antigravity-cli"
        os.makedirs(f"{agy}/cache")
        with open(f"{agy}/settings.json", "w") as f:
            json.dump({"modelProvider": "gemini", "trustedWorkspaces": [self.work]}, f)
        with open(f"{agy}/cache/onboarding.json", "w") as f:
            json.dump({"consumerOnboardingComplete": True, "onboardingComplete": True}, f)
        keep = {k: os.environ[k] for k in ("PATH", "TMPDIR", "LANG", "USER") if k in os.environ}
        self.env = {**keep, "HOME": self.dir, "CLAUDE_CONFIG_DIR": f"{self.dir}/claude", "CODEX_HOME": f"{self.dir}/codex",
                    "GROK_HOME": f"{self.dir}/grok", "FERRY_HOME": f"{self.dir}/ferry", "ANTHROPIC_BASE_URL": url, "ANTHROPIC_API_KEY": "none",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_AUTOUPDATER": "1", "GROK_TELEMETRY_ENABLED": "false", "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
                    "GEMINI_API_KEY": "none", "GOOGLE_GEMINI_BASE_URL": url,
                    # Grok and Antigravity look up their own servers at start; nothing listens here, so they go without.
                    "HTTPS_PROXY": "http://127.0.0.1:9", "NO_PROXY": "127.0.0.1"}
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "first commit")

    def launchd(self):
        """Puts a stand-in for launchctl first on the path: the real one would reach the login item of this Mac."""
        os.makedirs(f"{self.dir}/bin")
        with open(f"{self.dir}/bin/launchctl", "w") as f:
            f.write(LAUNCHCTL)
        os.chmod(f"{self.dir}/bin/launchctl", 0o755)
        self.env["PATH"] = f"{self.dir}/bin:{self.env['PATH']}"

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=self.work, env=self.env, check=True)

    def sh(self, *args):
        r = subprocess.run(args, cwd=self.work, env=self.env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout, r.stderr

    def claude(self, prompt, resume=None):
        code, out, err = self.sh("claude", "-p", "--allowedTools", "Bash(echo:*)", *(["--resume", resume] if resume else []), "--", prompt)
        assert code == 0, f"claude failed: {out[-400:]} {err[-400:]}"
        return self.sent("messages")

    def codex(self, prompt, resume=None):
        args = ["resume", resume] if resume else []
        code, out, err = self.sh("codex", "exec", "--skip-git-repo-check", *args, prompt)
        assert code == 0, f"codex failed: {out[-400:]} {err[-900:]}"
        return self.sent("input")

    def grok(self, prompt, resume=None):
        code, out, err = self.sh("grok", "-p", prompt, "--output-format", "json", "--always-approve", *(["--resume", resume] if resume else []))
        assert code == 0, f"grok failed: {out[-400:]} {err[-400:]}"
        # It also asks for titles and summaries.
        return self.sent("input", "You are Grok")

    def agy(self, prompt, resume=None):
        code, out, err = self.sh("agy", "--dangerously-skip-permissions", *(["--conversation", resume] if resume else []), "-p", prompt)
        assert code == 0, f"agy failed: {out[-400:]} {err[-400:]}"
        return self.sent("contents")

    def talk(self, agent, prompt, resume=None):
        return getattr(self, agent)(prompt, resume)

    def sent(self, key, mark=""):
        """The conversation in the newest request that holds one."""
        return next(t for t in (json.dumps(b.get(key) or []) for b in reversed(self.api.seen)) if "SAY-" in t and mark in t)

    def ferry(self, *args, ok=True):
        code, out, err = self.sh(FERRY, *args)
        assert (code == 0) == ok, f"ferry {args} exited {code}: {out} {err}"
        found = re.search(r"Open it with: (?:codex resume|claude --resume|grok --resume|agy --conversation) (\S+)", out)
        return (found.group(1) if found else None), out + err

    def logs(self, agent):
        if agent == "agy":
            root = f"{self.dir}/.gemini/antigravity-cli/conversations"
            return sorted(f"{root}/{f}" for f in (os.listdir(root) if os.path.exists(root) else []) if f.endswith(".db") and f[0] != ".")
        root = f"{self.dir}/{ {'claude': 'claude/projects', 'codex': 'codex/sessions', 'grok': 'grok/sessions'}[agent]}"
        files = [os.path.join(d, f) for d, _, fs in os.walk(root) for f in fs if f.endswith(".jsonl")]
        # Sub-agent logs live one level further down in Claude Code's folders.
        return sorted(f for f in files if (f.endswith("/updates.jsonl") if agent == "grok" else "/subagents/" not in f))


def sid(path):
    """The session id a log belongs to."""
    if path.endswith(".db"):
        return os.path.basename(path)[:-3]
    return os.path.basename(os.path.dirname(path)) if path.endswith("/updates.jsonl") else path[:-6][-36:]


def content(path):
    if not path.endswith(".db"):
        return open(path, "rb").read()
    # The file itself also changes when SQLite tidies up.
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return b"".join(b"|%d %s" % row for row in db.execute("SELECT idx, step_payload FROM steps ORDER BY idx"))
    finally:
        db.close()


def digest(path):
    return hashlib.sha256(content(path)).hexdigest()


def once(text, *words):
    for w in words:
        n = len(re.findall(rf"(?<!reply to ){w}\b", text))
        assert n == 1, f"{w} reached the model {n} times"


def in_order(text, *words):
    at = [text.index(w) for w in words]
    assert at == sorted(at), f"out of order: {words} at {at}"


def round_trip(first, second):
    """first -> second -> first -> second, adding a turn at every stop."""
    w = World(f"{first} -> {second} -> {first}")
    w.talk(first, "SAY-one USE-TOOL")
    [original] = w.logs(first)
    before = digest(original)

    b, said = w.ferry(second, "--no-open")
    assert "first commit" not in said and "Git: on" in said, said
    text = w.talk(second, "SAY-two", b)
    once(text, "SAY-one", "SAY-two")
    assert ("made_up_tool" if first == "codex" else "tool-says-hi") in text, "the tool call was lost"
    assert "[ferry] The turns above" in text, "the note did not reach the model"

    w.git("commit", "-q", "--allow-empty", "-m", "commit made meanwhile")
    a, said = w.ferry(first, "--no-open")
    assert "commit made meanwhile" in said, said
    text = w.talk(first, "SAY-three", a)
    once(text, "SAY-one", "SAY-two", "SAY-three")
    in_order(text, "SAY-one", "SAY-two", "reply to SAY-two", "SAY-three")
    assert "commit made meanwhile" in text, "the Git note did not reach the model"
    assert digest(original) == before, "the original session was changed"

    b2, _ = w.ferry(second, "--no-open")
    assert b2 == b, "the second switch opened another session"
    text = w.talk(second, "SAY-four", b2)
    once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four")
    in_order(text, "SAY-two", "SAY-three", "reply to SAY-three", "SAY-four")

    a2, _ = w.ferry(first, "--no-open")
    assert a2 == a, "the return switch opened another session"
    text = w.talk(first, "SAY-five", a2)
    once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five")
    assert len(w.logs(first)) == 2 and len(w.logs(second)) == 1, "extra sessions were left behind"

    w.ferry(second, "--no-open")
    for agent in (first, second):
        # Without --no-open ferry becomes the agent; a version request proves it without a terminal.
        code, out, err = w.sh(FERRY, agent, "--", "--version")
        assert code == 0 and re.search(r"\d+\.\d+\.\d+", out.splitlines()[-1]), f"{agent} did not open: {out} {err}"
    size = [digest(p) for p in w.logs(first) + w.logs(second)]
    b3, said = w.ferry(second, "--no-open")
    assert b3 == b and "Nothing new" in said, said
    assert size == [digest(p) for p in w.logs(first) + w.logs(second)], "an idle switch wrote something"
    return w.name


def both_moved():
    """New turns on both sides: nothing is merged and nothing is lost."""
    w = World("both sides moved")
    w.claude("SAY-one")
    b, _ = w.ferry("codex", "--no-open")
    w.codex("SAY-codex", b)
    [source] = w.logs("claude")
    w.claude("SAY-claude", os.path.basename(source)[:-6])
    left = {p: digest(p) for p in w.logs("codex")}
    c, said = w.ferry("codex", "--no-open")
    assert c != b and "Both sides" in said, said
    assert all(digest(p) == d for p, d in left.items()), "the other branch was changed"
    text = w.codex("SAY-last", c)
    once(text, "SAY-one", "SAY-claude", "SAY-last")
    assert "SAY-codex" not in text, "the branches were mixed"
    return w.name


def compact_codex(w, thread):
    """Asks Codex to compact a session through its app server, as /compact does."""
    p = subprocess.Popen(["codex", "app-server"], cwd=w.work, env=w.env, text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    guard = threading.Timer(30, p.kill)
    guard.start()

    def send(**message):
        p.stdin.write(json.dumps(message) + "\n")
        p.stdin.flush()

    def wait(done):
        for line in p.stdout:
            if done(json.loads(line)):
                return
        raise AssertionError("codex app-server stopped early")

    send(id=1, method="initialize", params={"clientInfo": {"name": "replay", "version": "0"}})
    wait(lambda m: m.get("id") == 1)
    send(method="initialized")
    send(id=2, method="thread/resume", params={"threadId": thread})
    wait(lambda m: m.get("id") == 2)
    send(id=3, method="thread/compact/start", params={"threadId": thread})
    wait(lambda m: m.get("method") == "turn/completed")
    p.stdin.close()
    p.wait(10)
    guard.cancel()


def compacted(first, second):
    """A session compacted before the first switch, then adopted on the way back."""
    w = World(f"{first} compacted, then {second} and back")
    w.talk(first, "SAY-one")
    [original] = w.logs(first)
    old = sid(original)
    w.talk(first, "SAY-two", old)
    if first == "claude":
        code, out, err = w.sh("claude", "-p", "--resume", old, "/compact")
        assert code == 0, out + err
    else:
        compact_codex(w, old)
    marker = "compact_boundary" if first == "claude" else '"type":"compacted"'
    assert marker in open(original).read(), "the session was not compacted"
    w.talk(first, "SAY-three", old)
    before = digest(original)
    _, said = w.ferry("status")
    assert "older ones compacted" in said, said
    b, said = w.ferry(second, "--no-open")
    assert "Carried the summary and" in said or first == "codex", said
    text = w.talk(second, "SAY-four", b)
    once(text, "SAY-three", "SAY-four")
    assert "SAY-two" in text, "the compacted part left no trace"
    a, _ = w.ferry(first, "--no-open")
    text = w.talk(first, "SAY-five", a)
    once(text, "SAY-three", "SAY-four", "SAY-five")
    in_order(text, "SAY-three", "SAY-four", "reply to SAY-four", "SAY-five")
    assert digest(original) == before, "the original session was changed"
    return w.name


def still_open():
    """A session that is open in its agent is left alone."""
    w = World("target still open")
    w.claude("SAY-one")
    b, _ = w.ferry("codex", "--no-open")
    w.codex("SAY-two", b)
    a, _ = w.ferry("claude", "--no-open")
    w.claude("SAY-three", a)
    os.makedirs(f"{w.dir}/codex/thread-writer-locks", exist_ok=True)
    with open(f"{w.dir}/codex/thread-writer-locks/{b}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        _, said = w.ferry("codex", "--no-open", ok=False)
        assert '"SAY-one" is open in Codex; close it there first' in said, said
        # The question already says so.
        code, out = asked(w, [(b"enter open", b"\x1b")])
        assert code == 130 and "open there, close it first" in out, out
        # In a terminal ferry waits until it is closed and goes on.
        threading.Timer(3, lambda: fcntl.flock(f, fcntl.LOCK_UN)).start()
        code, out = asked(w, [], "codex", "--no-open")
        assert code == 0 and "and ferry goes on" in out and "Added 1 turn from Claude Code" in out, out
    code, out = asked(w, [(b"enter open", b"\x1b")])
    assert "all there already" in out, out
    b2, _ = w.ferry("codex", "--no-open")
    assert b2 == b
    w.codex("SAY-four", b)
    os.makedirs(f"{w.dir}/claude/sessions", exist_ok=True)
    with open(f"{w.dir}/claude/sessions/{os.getpid()}.json", "w") as f:
        json.dump({"pid": os.getpid(), "sessionId": a}, f)
    _, said = w.ferry("claude", "--no-open", ok=False)
    assert "close it there first" in said, said
    return w.name


def picked(w, keys, *args):
    """Runs ferry in a terminal, sends `keys` once the list is up and returns its status and output."""
    return asked(w, [(b"enter continue", keys)], *args)


def asked(w, steps, *args, program=None):
    """Runs ferry in a terminal and sends the keys of each step once its text has appeared."""
    steps = list(steps)
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(w.work)
        os.execve(program or FERRY, ["ferry", *args], {**w.env, "TERM": "xterm-256color"})
    out, seen, end = b"", 0, time.time() + 20
    while time.time() < end:
        if select.select([fd], [], [], 0.1)[0]:
            try:
                got = os.read(fd, 65536)
            except OSError:
                break
            if not got:
                break
            out += got
        if steps and steps[0][0] in out[seen:]:
            seen = len(out)
            os.write(fd, steps.pop(0)[1])
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), out.decode(errors="replace")


def choosing():
    """With several conversations in the folder, the user picks; without a terminal the newest is taken."""
    w = World("choosing from the list")
    w.claude("SAY-older")
    code, out = picked(w, b"", "codex", "--no-open")
    assert code == 0 and "enter continue" not in out, "a single conversation needs no list"
    w.claude("SAY-newer")
    for keys, word in ((b"\r", "SAY-newer"), (b"\x1b[B\r", "SAY-older"), (b"old\r", "SAY-older")):
        code, out = picked(w, keys, "codex", "--no-open")
        assert code == 0, out
        found = re.search(r"codex resume (\S+)", out).group(1)
        [log] = [p for p in w.logs("codex") if found in p]
        assert word in open(log).read(), f"{keys} opened the wrong conversation"
    code, _ = picked(w, b"\x03", "codex", "--no-open")
    assert code == 130, f"cancelling exited {code}"
    b, _ = w.ferry("codex", "--no-open")
    assert "SAY-newer" in open([p for p in w.logs("codex") if b in p][0]).read()
    # Once a conversation went on in a copy, the original is no longer offered.
    w.codex("SAY-more", b)
    w.ferry("claude", "--no-open", "--session", b)
    _, out = w.sh(FERRY, "status")[0:2]
    assert "continued in a newer copy" in out and out.count("SAY-newer") == 3, out
    _, out = picked(w, b"\x1b", "codex", "--no-open")
    assert "2 conversations here" in out, out
    return w.name


def asking():
    """Plain ferry asks for the conversation and the agent, and opens it there."""
    w = World("plain ferry asks for everything")
    code, out, _ = w.sh(FERRY)
    assert code == 0 and "usage:" in out, "without a terminal there is nobody to ask"
    code, out = asked(w, [])
    assert code == 0 and "No conversations in this folder yet" in out, out
    # Stand-ins for the agents show how they were opened.
    bin = f"{w.dir}/bin"
    os.makedirs(bin)
    for name in ("claude", "codex", "grok", "agy"):
        with open(f"{bin}/{name}", "w") as f:
            f.write(f'#!/bin/sh\necho "opened {name} $*"\necho "in $(pwd) $PWD."\n')
        os.chmod(f"{bin}/{name}", 0o755)
    real = w.env["PATH"]

    def plain(*steps):
        w.env["PATH"] = f"{bin}:{real}"
        try:
            return asked(w, steps)
        finally:
            w.env["PATH"] = real

    lst, where = b"enter continue", b"enter open"
    w.claude("SAY-older")
    code, out = plain((where, b"\r"))
    assert code == 0 and "enter continue" not in out and "esc cancel" in out and "opened codex resume" in out, out
    w.codex("SAY-newer")
    code, out = plain((lst, b"\r"), (where, b"\x1b[B\r"))
    assert code == 0 and "opened grok --resume" in out, out
    # It is in Grok now, and the agent it was in before comes first. Escape leads back to the list.
    code, out = plain((lst, b"\r"), (where, b"\x1b"), (lst, b"\r"), (where, b"\r"))
    assert code == 0 and "all there already" in out and "opened codex resume" in out, out
    before = [digest(p) for p in w.logs("codex")]
    code, out = plain((lst, b"\r"), (where, b"\x1b[A" + b"\r"))
    assert code == 0 and "where it is now" in out and before == [digest(p) for p in w.logs("codex")], out
    assert "SAY-newer" in open(w.logs("grok")[0]).read()
    # From a folder further down, the project's conversations are meant, and the agent starts there.
    top, w.work = w.work, f"{w.work}/src/it's deep"
    os.makedirs(w.work)
    code, out = plain((lst, b"\r"), (where, b"\r"))
    assert code == 0 and "No conversations in " in out and f"in {top} {top}." in out, out
    _, said = w.ferry("codex", "--no-open")
    assert f"Open it with: cd '{top}' && codex resume" in said, said
    _, said = w.ferry("status")
    assert "using " in said and "SAY-newer" in said, said
    # Inside another agent there is no terminal to open the next one in.
    _, said = w.ferry("codex")
    assert "It is ready. Open it in a new terminal" in said and f"cd '{top}' && codex resume" in said, said
    subprocess.run(["git", "init", "-q"], cwd=w.work, env=w.env, check=True)
    _, said = w.ferry("codex", "--no-open", ok=False)
    assert "session with a conversation in" in said, "a repository of its own is another project"
    w.work = top
    assert plain((lst, b"\x03"))[0] == 130 and plain((lst, b"\r"), (where, b"\x03"))[0] == 130
    return w.name


LAUNCHCTL = """#!%s
import os, plistlib, signal, subprocess, sys
state = os.path.dirname(os.path.abspath(__file__)) + "/launchd.pid"
if sys.argv[1] == "bootstrap":
    with open(sys.argv[3], "rb") as f:
        job = plistlib.load(f)
    log = open(job["StandardOutPath"], "ab")
    p = subprocess.Popen(job["ProgramArguments"], env=job["EnvironmentVariables"], cwd="/", stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    open(state, "w").write(str(p.pid))
elif sys.argv[1] == "bootout":
    if not os.path.exists(state):
        sys.exit(3)
    os.kill(int(open(state).read()), signal.SIGTERM)
    os.remove(state)
""" % sys.executable


def in_the_background():
    """`ferry on` keeps agents in line without a terminal, and `ferry off` leaves nothing behind."""
    w = World("on and off")
    w.launchd()
    item = f"{w.dir}/Library/LaunchAgents/com.neethanwu.ferry.plist"
    assert "off" in w.ferry("status")[1] and "It was not on" in w.ferry("off")[1]
    with Serving(w, "claude", "codex") as s:
        s.p.stdout.readline()
        _, said = w.ferry("on", ok=False)
        assert "running in a terminal" in said and not os.path.exists(item), said
        assert "running in a terminal" in w.ferry("status")[1]
    try:
        _, said = w.ferry("on", "--scripts", "claude", "codex")
        assert "On, also after a restart: Claude Code and Codex, in every folder" in said, said
        subprocess.run(["plutil", "-lint", "-s", item], check=True)
        assert "The background is on: Claude Code and Codex, in every folder." in w.ferry("status")[1]
        w.claude("SAY-one")
        end = time.time() + 20
        while time.time() < end and not any(b"SAY-one" in content(p) for p in w.logs("codex")):
            time.sleep(0.2)
        log = open(f"{w.dir}/ferry/serve.log").read()
        assert w.logs("codex"), log
        # A change counts without a restart: Grok gets the conversation that is there already.
        before = open(f"{w.dir}/bin/launchd.pid").read()
        assert "Claude Code, Codex and Grok Build" in w.ferry("on", "grok")[1]
        end = time.time() + 20
        while time.time() < end and not w.logs("grok"):
            time.sleep(0.2)
        assert w.logs("grok") and before == open(f"{w.dir}/bin/launchd.pid").read(), log
        # An agent that is off, and one that is not there, are no dead ends.
        w.ferry("off", "grok")
        w.ferry("off", "agy")
        _, said = w.ferry("agy", "--no-open")
        assert "keeps this conversation in line from now on. For all of them: ferry on agy" in said, said
        _, said = w.ferry("agy", "--no-open")
        assert "from now on" not in said, said
        # The stand-in for launchctl stays first: the real one would reach the login item of this Mac.
        path, w.env["PATH"] = w.env["PATH"], f"{w.dir}/bin:/usr/bin:/bin"
        code, said = asked(w, [], "grok")
        w.env["PATH"] = path
        assert code != 0 and "Grok Build is not installed" in said and "https://x.ai/cli" in said, said
        os.kill(int(open(f"{w.dir}/bin/launchd.pid").read()), 9)
        time.sleep(0.3)
        assert "not running" in w.ferry("status")[1]
    finally:
        _, said = w.ferry("off")
    assert said.startswith("Off.") and not os.path.exists(item), said
    assert "The background is off" in w.ferry("status")[1]
    return w.name


def chosen():
    """The background goes by the settings: agents, how far back, and what the user takes across by hand."""
    w = World("settings")
    os.makedirs(f"{w.dir}/ferry")

    def settings(folders=(), **since):
        agents = [{"agent": a, "since": t} for a, t in since.items()]
        with open(f"{w.dir}/ferry/new", "w") as f:
            json.dump({"agents": agents, "folders": list(folders), "scripts": True, "updates": "Never"}, f)
        os.rename(f"{w.dir}/ferry/new", f"{w.dir}/ferry/settings.json")

    w.claude("SAY-old")
    later = time.time_ns() + 10**9
    settings(Claude=later, Codex=later)
    with Serving(w) as s:
        time.sleep(1.5)
        w.claude("SAY-new")
        s.until("codex", "SAY-new")
        assert len(w.logs("codex")) == 1 and not w.logs("grok"), "more was brought than asked for"
        # Further back.
        settings(Claude=later, Codex=0)
        old = s.until("codex", "SAY-old")
        # Taken to Grok by hand, that conversation alone stays in line there, both ways.
        c, _ = w.ferry("grok", "--no-open", "--session", old)
        w.codex("SAY-more", old)
        s.until("grok", "SAY-more")
        w.grok("SAY-back", c)
        s.until("codex", "SAY-back")
        s.until("claude", "SAY-back")
        assert len(w.logs("grok")) == 1, "Grok got more than was taken there"
        # Outside the chosen folders nothing new is brought, but that one conversation goes on.
        settings(["/somewhere/else"], Claude=0, Codex=0)
        time.sleep(3)
        w.claude("SAY-private")
        w.grok("SAY-still", c)
        s.until("codex", "SAY-still")
        time.sleep(4)
        assert not any(b"SAY-private" in content(p) for p in w.logs("codex")), "a folder that was not chosen was carried"
        # On for the first time, Antigravity gets what is new, not copies of what is old.
        settings(Claude=0, Codex=0, Antigravity=time.time_ns() + 10**9)
        s.until("codex", "SAY-private")
        time.sleep(4)
        assert not w.logs("agy"), "a fresh copy passed for a new conversation"
    return w.name


def screen():
    """`ferry settings` in a terminal saves what was chosen."""
    w = World("settings screen")
    w.claude("SAY-one")
    code, out = asked(w, [(b"esc cancel", b"\x1b")], "settings")
    assert code == 0 and "Nothing changed" in out and not os.path.exists(f"{w.dir}/ferry/settings.json"), out
    # Background off, then Codex and its row's window, then save.
    code, out = asked(w, [(b"esc cancel", b"\x1b[B\x1b[B \x1b[C\r")], "settings")
    assert code == 0 and "Saved. The background is off" in out, out
    with open(f"{w.dir}/ferry/settings.json") as f:
        got = json.load(f)
    assert "Codex" in [k["agent"] for k in got["agents"]] and got["updates"] == "Tell", got
    code, said = w.ferry("settings")
    assert "The background is off" in said, said
    _, said = w.ferry("off", "codex")
    assert "Left out: Codex" in said and "Codex" not in open(f"{w.dir}/ferry/settings.json").read(), said
    return w.name


class GitHub(http.server.BaseHTTPRequestHandler):
    """The two addresses of a release that ferry and its installer use."""

    def log_message(self, *_):
        pass

    def do_HEAD(self):
        self.server.asked += 1
        self.send_response(302)
        self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/releases/tag/v{self.server.version}")
        self.end_headers()

    def do_GET(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        name = self.path.rsplit("/", 1)[1]
        path = f"{root}/install.sh" if name == "install.sh" else f"{self.server.dir}/{name}"
        self.send_response(200)
        self.end_headers()
        with open(path, "rb") as f:
            self.wfile.write(f.read())


def updating():
    """A newer version is mentioned, installed on request or by itself, and never looked for if not wanted."""
    w = World("updates")
    hub = Server(("127.0.0.1", 0), GitHub)
    hub.asked, hub.version, hub.dir = 0, "0.0.1", f"{w.dir}/release"
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    w.env["FERRY_SITE"] = f"http://127.0.0.1:{hub.server_address[1]}"
    mine = f"{w.dir}/my bin/ferry"
    os.makedirs(os.path.dirname(mine))
    shutil.copy(FERRY, mine)
    os.makedirs(hub.dir)
    with open(f"{hub.dir}/ferry", "w") as f:
        f.write("#!/bin/sh\necho ferry 99.0.0\n")
    os.chmod(f"{hub.dir}/ferry", 0o755)
    name = "ferry-macos-arm64.tar.gz"
    subprocess.run(f"tar -czf {name} ferry && shasum -a 256 {name} > {name}.sha256", shell=True, cwd=hub.dir, check=True)

    def terminal():
        return asked(w, [], "status", program=mine)[1]

    def look(n):
        end = time.time() + 10
        while time.time() < end and hub.asked < n:
            time.sleep(0.1)
        time.sleep(0.5)
        assert hub.asked == n, f"asked {hub.asked} times, not {n}"

    assert "is the latest" in w.sh(mine, "update")[1]
    look(1)
    hub.version = "99.0.0"
    assert "is out" not in terminal()
    look(2)
    assert "ferry 99.0.0 is out" in terminal()
    look(2)
    with open(f"{w.dir}/ferry/settings.json", "w") as f:
        json.dump({"agents": [], "folders": [], "scripts": False, "updates": "Never"}, f)
    os.remove(f"{w.dir}/ferry/latest.json")
    assert "is out" not in terminal()
    look(2)
    code, out, err = w.sh(mine, "update")
    assert code == 0 and "ferry 99.0.0 is installed" in out and "99.0.0" in w.sh(mine)[1], out + err
    look(3)
    shutil.copy(FERRY, mine)
    with open(f"{w.dir}/ferry/settings.json", "w") as f:
        json.dump({"agents": [], "folders": [], "scripts": False, "updates": "Install"}, f)
    # As short as the background may have it.
    w.env["PATH"] = "/usr/bin:/bin"
    terminal()
    end = time.time() + 10
    while time.time() < end and "99.0.0" not in w.sh(mine, "--version")[1]:
        time.sleep(0.2)
    assert "99.0.0" in w.sh(mine, "--version")[1], "the update was not installed by itself"
    assert not os.path.exists(f"{w.dir}/.zshrc"), "an update changed the shell's files"
    hub.shutdown()
    return w.name


def removed():
    """Uninstalling leaves the home as it was before, but for the conversations."""
    w = World("uninstalled")
    del w.env["FERRY_HOME"]
    w.env["HOME"] = home = f"{w.dir}/user"
    rc = "alias a=b\n"
    os.makedirs(f"{home}/dotfiles")
    with open(f"{home}/dotfiles/zshrc", "w") as f:
        f.write(rc)
    os.chmod(f"{home}/dotfiles/zshrc", 0o640)
    os.symlink("dotfiles/zshrc", f"{home}/.zshrc")
    w.launchd()

    def files():
        return {os.path.relpath(os.path.join(d, n), home) for d, _, names in os.walk(home) for n in names}

    release = f"{w.dir}/release"
    os.makedirs(release)
    shutil.copy(FERRY, f"{release}/ferry")
    name = "ferry-macos-arm64.tar.gz"
    subprocess.run(f"tar -czf {name} ferry && shasum -a 256 {name} > {name}.sha256", shell=True, cwd=release, check=True)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    mine = f"{home}/.local/bin/ferry"

    def install():
        # Named through a link, while ferry sees where it really is.
        os.symlink(home, f"{w.dir}/link")
        env = {**w.env, "SHELL": "/bin/zsh", "FERRY_RELEASES": f"file://{release}", "FERRY_BIN_DIR": f"{w.dir}/link/.local/bin"}
        subprocess.run(["/bin/sh", f"{root}/install.sh"], env=env, check=True, capture_output=True)

    w.claude("SAY-one")
    before = files()
    # Files that only the option for open conversations touches.
    theirs = [f"{w.dir}/claude/settings.json", f"{w.dir}/codex/config.toml"]
    with open(theirs[0], "w") as f:
        f.write('{"theme": "dark"}')
    were = [open(p).read() for p in theirs]
    os.makedirs(f"{home}/.ferry")
    with open(f"{home}/.ferry/settings.json", "w") as f:
        json.dump({"agents": [{"agent": a, "since": 0} for a in ("Claude", "Codex", "Antigravity")], "folders": [], "scripts": True, "updates": "Never", "open": True}, f)
    install()
    assert "# ferry" in open(f"{home}/.zshrc").read()
    try:
        code, out, err = w.sh(mine, "on", "--scripts", "claude", "codex")
        assert code == 0, err
        end = time.time() + 20
        while time.time() < end and not w.logs("codex"):
            time.sleep(0.2)
        trust(w)
        assert were[0] != open(theirs[0]).read() and were[1] != open(theirs[1]).read()
        assert os.path.exists(f"{home}/.gemini/config/hooks.json") and os.path.exists(f"{w.dir}/codex/hooks.json")
        # A program someone else put there needs the PATH line.
        open(f"{home}/.local/bin/other", "w").close()
        code, out = asked(w, [(b"[y/N]", b"n\n")], "uninstall", program=mine)
        assert code == 1 and "Nothing was removed" in out and "other programs in it" in out and "ferry's hook in " in out and os.path.exists(mine), out
        os.remove(f"{home}/.local/bin/other")
        assert w.sh(mine, "uninstall")[0] != 0 and os.path.exists(mine), "removed without asking"
    finally:
        code, out = asked(w, [(b"[y/N]", b"y\n")], "uninstall", program=mine)
    assert code == 0 and "ferry is removed" in out, out
    # Only what belongs to the agents may be new.
    left = {f for f in files() - before if not f.startswith((".claude", ".codex", ".grok", ".gemini"))}
    assert not left and not os.path.exists(f"{home}/.ferry") and not os.path.exists(f"{w.dir}/bin/launchd.pid"), left
    assert os.path.islink(f"{home}/.zshrc") and open(f"{home}/.zshrc").read() == rc
    assert os.stat(f"{home}/.zshrc").st_mode & 0o777 == 0o640
    assert w.logs("codex") and w.logs("claude"), "a conversation was removed"
    assert were == [open(p).read() for p in theirs], "the agents' settings are not what they were"
    assert not os.path.exists(f"{home}/.gemini/config") and not os.path.exists(f"{w.dir}/codex/hooks.json"), "a hook was left behind"
    return w.name


def killed_halfway():
    """Ferry stopped between its two writes: the next run finishes the job without a trace."""
    w = World("killed halfway")
    w.claude("SAY-one")
    [source] = w.logs("claude")
    b, _ = w.ferry("codex", "--no-open")
    ledger = f"{w.dir}/ferry/links.json"
    # A new session is in the ledger but was not written.
    os.remove(w.logs("codex")[0])
    b, _ = w.ferry("codex", "--no-open")
    once(w.codex("SAY-two", b), "SAY-one", "SAY-two")
    a, _ = w.ferry("claude", "--no-open")
    w.claude("SAY-three", a)
    # Turns were added but the ledger does not know.
    old = open(ledger).read()
    w.ferry("codex", "--no-open")
    with open(ledger, "w") as f:
        f.write(old)
    w.claude("SAY-four", a)
    b2, said = w.ferry("codex", "--no-open")
    assert b2 == b and "Added 1 turn " in said, said
    once(w.codex("SAY-five", b), "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five")
    # The same, with new turns in the session that was added to.
    w.ferry("claude", "--no-open")
    w.claude("SAY-six", a)
    old = open(ledger).read()
    w.ferry("codex", "--no-open")
    with open(ledger, "w") as f:
        f.write(old)
    w.codex("SAY-seven", b)
    _, said = w.ferry("codex", "--no-open")
    assert "Nothing new" in said, said
    a2, said = w.ferry("claude", "--no-open")
    assert a2 == a and "Added 1 turn " in said, said
    once(w.claude("SAY-eight", a), *(f"SAY-{n}" for n in ("one", "two", "three", "four", "five", "six", "seven", "eight")))
    assert len(w.logs("codex")) == 1 and len(w.logs("claude")) == 2 and os.path.exists(source), "extra sessions were left behind"
    return w.name


class Serving:
    """`ferry serve` running in the background."""

    def __init__(self, w, *args):
        self.w = w
        self.p = subprocess.Popen([FERRY, "serve", *args], env=w.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def until(self, agent, word, count=1):
        """Waits for `word` in `count` logs of `agent` and returns the newest one's session id."""
        end = time.time() + 20
        while time.time() < end:
            found = [p for p in self.w.logs(agent) if word.encode() in content(p)]
            if len(found) == count:
                return sid(max(found, key=os.path.getmtime))
            time.sleep(0.2)
        self.p.kill()
        raise AssertionError(f"{word} did not reach {agent}: {self.p.stdout.read()}")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.p.kill()
        self.p.wait()


def serving(first, second):
    """With `ferry serve` running, both agents have every turn without being asked."""
    w = World(f"serve, {first} first")
    with Serving(w, "--scripts", first, second) as s:
        w.talk(first, "SAY-one USE-TOOL")
        [original] = w.logs(first)
        before = digest(original)
        b = s.until(second, "SAY-one")
        text = w.talk(second, "SAY-two", b)
        once(text, "SAY-one", "SAY-two")
        assert "kept in line" in text, "the note did not reach the model"
        a = s.until(first, "SAY-two")
        s.p.kill()
        w.talk(first, "SAY-three", a)
    with Serving(w, "--scripts", first, second) as s:
        s.until(second, "SAY-three")
        text = w.talk(second, "SAY-four", b)
        once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four")
        in_order(text, "SAY-two", "SAY-three", "reply to SAY-three", "SAY-four")
        s.until(first, "SAY-four")
        size = [(p, digest(p)) for p in w.logs(first) + w.logs(second)]
        time.sleep(7)
        assert size == [(p, digest(p)) for p in w.logs(first) + w.logs(second)], "the server chases its own writes"
        code, _, err = w.sh(FERRY, "serve")
        assert code == 1 and "already running" in err, err
        w.git("commit", "-q", "--allow-empty", "-m", "commit made meanwhile")
        a2, said = w.ferry(first, "--no-open")
        assert a2 == a and "commit made meanwhile" in said, said
        text = w.talk(first, "SAY-five", a)
        once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five")
        assert "commit made meanwhile" in text, "the Git note did not reach the model"
        s.until(second, "SAY-five")
    assert digest(original) == before, "the original session was changed"
    assert len(w.logs(first)) == 2 and len(w.logs(second)) == 1, "extra sessions were left behind"
    return w.name


def serving_politely():
    """The server leaves scripts alone, waits for open sessions, and is not mistaken for the user."""
    w = World("serve leaves scripts and open sessions alone")
    w.claude("SAY-script")
    with Serving(w, "claude", "codex") as s:
        time.sleep(6)
        assert not w.logs("codex"), "a script's session was carried"
    with Serving(w, "--scripts", "claude", "codex") as s:
        b = s.until("codex", "SAY-script")
        a = sid(w.logs("claude")[0])
        os.makedirs(f"{w.dir}/codex/thread-writer-locks", exist_ok=True)
        with open(f"{w.dir}/codex/thread-writer-locks/{b}.lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            w.claude("SAY-two", a)
            before = digest(w.logs("codex")[0])
            time.sleep(6)
            assert digest(w.logs("codex")[0]) == before, "an open session was written to"
        s.until("codex", "SAY-two")
        w.claude("SAY-mine")
        s.until("codex", "SAY-mine")
        w.codex("SAY-other", b)
        s.until("claude", "SAY-other")
        # The newest Claude Code log is now the server's; the user's last conversation there is not.
        c, _ = w.ferry("codex", "--no-open")
        once(w.codex("SAY-last", c), "SAY-mine", "SAY-last")
    return w.name


def all_three():
    """One conversation through three agents, each seeing every turn once and none getting a spare session."""
    w = World("three agents, by hand")
    w.claude("SAY-one USE-TOOL")
    [original] = w.logs("claude")
    before = digest(original)
    b, _ = w.ferry("codex", "--no-open")
    w.codex("SAY-two", b)
    # The conversation is in two agents now, and the list holds it once: without a terminal it is taken.
    code, out = picked(w, b"", "grok", "--no-open")
    assert code == 0 and "enter continue" not in out, out
    c = re.search(r"grok --resume (\S+)", out).group(1)
    text = w.grok("SAY-three", c)
    once(text, "SAY-one", "SAY-two", "SAY-three")
    in_order(text, "SAY-one", "SAY-two", "reply to SAY-two", "SAY-three")
    a, said = w.ferry("claude", "--no-open")
    assert "Added 2 turns from Grok Build to a copy" in said, said
    text = w.claude("SAY-four", a)
    once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four")
    in_order(text, "SAY-two", "SAY-three", "reply to SAY-three", "SAY-four")
    b2, said = w.ferry("codex", "--no-open")
    assert b2 == b and "Added 2 turns from Claude Code to the" in said, said
    text = w.codex("SAY-five", b)
    once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five")
    c2, said = w.ferry("grok", "--no-open")
    assert c2 == c and "Added 2 turns from Codex to the" in said, said
    text = w.grok("SAY-six", c)
    once(text, *(f"SAY-{n}" for n in ("one", "two", "three", "four", "five", "six")))
    in_order(text, "SAY-three", "SAY-four", "SAY-five", "SAY-six")
    assert digest(original) == before, "the original session was changed"
    assert [len(w.logs(x)) for x in ("claude", "codex", "grok")] == [2, 1, 1], "extra sessions were left behind"
    return w.name


def serving_all():
    """With every agent kept in line, a turn said in any of them reaches the others, once."""
    w = World("serve, every agent")
    with Serving(w, "--scripts") as s:
        w.claude("SAY-one")
        ids = {x: s.until(x, "SAY-one") for x in ("codex", "grok", "agy")}
        words = ["SAY-one"]
        for agent, word in (("grok", "SAY-two"), ("agy", "SAY-three"), ("claude", "SAY-four"), ("codex", "SAY-five"), ("agy", "SAY-six")):
            words.append(word)
            text = w.talk(agent, word, ids[agent])
            once(text, *words)
            in_order(text, *words)
            for other in ("claude", "codex", "grok", "agy"):
                if other != agent:
                    ids[other] = s.until(other, word)
        size = [(p, digest(p)) for x in ids for p in w.logs(x)]
        time.sleep(7)
        assert size == [(p, digest(p)) for x in ids for p in w.logs(x)], "the server chases its own writes"
    assert [len(w.logs(x)) for x in ("claude", "codex", "grok", "agy")] == [2, 1, 1, 1], "extra sessions were left behind"
    return w.name


def all_four():
    """Antigravity after the other three, and back to the first."""
    w = World("four agents, by hand")
    ids, words = {}, []
    for agent, word in (("claude", "SAY-one"), ("codex", "SAY-two"), ("grok", "SAY-three"), ("agy", "SAY-four"), ("claude", "SAY-five"), ("agy", "SAY-six"), ("codex", "SAY-seven")):
        words.append(word)
        if len(words) > 1:
            now, _ = w.ferry(agent, "--no-open")
            assert ids.get(agent, now) == now, f"{agent} opened another session"
            ids[agent] = now
        text = w.talk(agent, word, ids.get(agent))
        once(text, *words)
        in_order(text, *words)
    assert [len(w.logs(x)) for x in ("claude", "codex", "grok", "agy")] == [2, 1, 1, 1], "extra sessions were left behind"
    return w.name


def open_in_antigravity():
    """Ferry waits for as long as any process has the conversation's database open, shown or not."""
    w = World("conversation open in Antigravity")
    w.claude("SAY-one")
    b, _ = w.ferry("agy", "--no-open")
    w.agy("SAY-two", b)
    a, _ = w.ferry("claude", "--no-open")
    w.claude("SAY-three", a)
    [log] = w.logs("agy")
    db = sqlite3.connect(log)
    db.execute("SELECT count(*) FROM steps").fetchall()
    before = digest(log)
    _, said = w.ferry("agy", "--no-open", ok=False)
    assert "close it there first" in said and digest(log) == before, said
    db.close()
    os.makedirs(f"{w.dir}/.gemini/antigravity-cli/presence", exist_ok=True)
    with open(f"{w.dir}/.gemini/antigravity-cli/presence/{b}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        _, said = w.ferry("agy", "--no-open", ok=False)
        assert "close it there first" in said and digest(log) == before, said
    b2, _ = w.ferry("agy", "--no-open")
    assert b2 == b
    once(w.agy("SAY-four", b), "SAY-one", "SAY-two", "SAY-three", "SAY-four")
    db = sqlite3.connect(log)
    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    # The user goes back to before SAY-three, which Ferry had carried here.
    [(at,)] = db.execute("SELECT idx FROM steps WHERE step_type = 14 AND instr(step_payload, 'SAY-three')").fetchall()
    db.execute("DELETE FROM steps WHERE idx >= ?", (at,))
    db.commit()
    db.close()
    w.agy("SAY-instead", b)
    c, said = w.ferry("claude", "--no-open", "--session", b)
    assert c != a, said
    text = w.claude("SAY-last", c)
    once(text, "SAY-one", "SAY-two", "SAY-instead", "SAY-last")
    assert "SAY-three" not in text, "a turn the user took back was carried"
    return w.name


def trust(w):
    """Agrees to every hook Codex has, the way its /hooks screen does."""
    p = subprocess.Popen(["codex", "app-server"], cwd=w.work, env=w.env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def ask(n, method, **params):
        p.stdin.write(json.dumps({"id": n, "method": method, "params": params}) + "\n")
        p.stdin.flush()
        return next(m["result"] for m in map(json.loads, p.stdout) if m.get("id") == n)

    try:
        ask(1, "initialize", clientInfo={"name": "replay", "version": "0"})
        p.stdin.write('{"method":"initialized"}\n')
        hooks = ask(2, "hooks/list", cwds=[w.work])["data"][0]["hooks"]
        state = {h["key"]: {"trusted_hash": h["currentHash"]} for h in hooks}
        ask(3, "config/batchWrite", edits=[{"keyPath": "hooks.state", "value": state, "mergeStrategy": "upsert"}])
    finally:
        p.kill()
        p.wait()


def held(w, agent, session):
    """Makes the session look open in its agent; returns what closes it."""
    if agent == "claude":
        path = f"{w.dir}/claude/sessions/{os.getpid()}.json"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"pid": os.getpid(), "sessionId": session, "status": "idle"}, f)
        return lambda: os.remove(path)
    path = f"{w.dir}/codex/thread-writer-locks/{session}.lock" if agent == "codex" else f"{w.dir}/.gemini/antigravity-cli/presence/{session}.lock"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "w")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f.close


def left_open(first, second):
    """With the option on, a conversation that stays open in `first` takes in what is said in `second`."""
    w = World(f"open in {first}, talking in {second}")
    w.launchd()
    os.makedirs(f"{w.dir}/ferry")
    with open(f"{w.dir}/ferry/settings.json", "w") as f:
        names = {"claude": "Claude", "codex": "Codex", "agy": "Antigravity"}
        json.dump({"agents": [{"agent": names[a], "since": 0} for a in (first, second)], "folders": [], "scripts": True, "updates": "Never", "open": True}, f)
    # The user has hooks of their own in some of the files; Antigravity's is not there at all.
    config = {"claude": f"{w.dir}/claude/settings.json", "codex": f"{w.dir}/codex/hooks.json", "agy": f"{w.dir}/.gemini/config/hooks.json"}
    os.makedirs(f"{w.dir}/claude", exist_ok=True)
    with open(config["claude"], "w") as f:
        f.write('{\n  "env": {"A": "}"},\n  "hooks": {\n    "UserPromptSubmit": [\n      {"hooks": [{"type": "command", "command": "true"}]}\n    ]\n  }\n}\n')
    os.chmod(config["claude"], 0o600)
    with open(config["codex"], "w") as f:
        f.write('{"hooks": {}}')
    kept = [config["claude"], config["codex"], f"{w.dir}/codex/config.toml"]
    before = [open(p).read() for p in kept]

    w.talk(first, "SAY-one")
    [log] = w.logs(first)
    a = sid(log)

    def server(what):
        os.kill(int(open(f"{w.dir}/bin/launchd.pid").read()), what)

    def until(agent, word):
        end = time.time() + 20
        while not any(word.encode() in content(p) for p in w.logs(agent)):
            assert time.time() < end, f"{word} did not reach {agent}: " + open(f"{w.dir}/ferry/serve.log").read()
            time.sleep(0.2)

    def say(word):
        """The user's next message in the session they left open. Only one process can hold it."""
        nonlocal close
        server(signal.SIGSTOP)
        close()
        text = w.talk(first, word, a)
        close = held(w, first, a)
        server(signal.SIGCONT)
        return text

    try:
        _, said = w.ferry("on")
        assert ("/hooks there" in said) == ("codex" in (first, second)), said
        assert "ferry' hook" in open(config[first]).read() and "ferry' hook" in open(config[second]).read()
        if "codex" in (first, second):
            trust(w)
        until(second, "reply to SAY-one")
        [other] = w.logs(second)
        b = sid(other)
        close = held(w, first, a)
        w.talk(second, "SAY-two USE-TOOL", b)
        time.sleep(5)
        assert len(w.logs(first)) == 1, "a copy was made of a session that is open"
        once(say("SAY-three"), "SAY-one", "SAY-two", "SAY-three")
        until(second, "reply to SAY-three")
        text = w.talk(second, "SAY-four", b)
        once(text, "SAY-one", "SAY-two", "SAY-three", "SAY-four")
        in_order(text, "SAY-one", "SAY-two", "SAY-three", "reply to SAY-three", "SAY-four")
        time.sleep(3)
        # What was given before is still there, and is not given twice.
        once(say("SAY-five"), "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five")
        until(second, "reply to SAY-five")
        assert len(re.findall("SAY-four", say("SAY-six"))) == 2, "turns were given again"
        until(second, "reply to SAY-six")
        time.sleep(3)
        server(signal.SIGSTOP)
        close()
        # A third agent gets the turns where they belong.
        c, _ = w.ferry("grok", "--no-open", "--session", a)
        text = w.grok("SAY-seven", c)
        words = ["one", "two", "three", "four", "five", "six", "seven"]
        once(text, *[f"SAY-{x}" for x in words])
        in_order(text, *[y for x in words[:-1] for y in ([f"SAY-{x}"] if x == "two" else [f"SAY-{x}", f"reply to SAY-{x}"])], "SAY-seven")
        assert len(w.logs(first)) == 1 and len(w.logs(second)) == 1, "extra sessions were left behind"

        def hook(session):
            what = {"session_id": session, "conversationId": session, "invocationNum": 0, "prompt": "SAY-x"}
            r = subprocess.run([FERRY, "hook", first], env=w.env, input=json.dumps(what), capture_output=True, text=True)
            assert r.returncode == 0 and not r.stderr, r.stderr
            return json.loads(r.stdout)

        # The third agent's turn would be next. Once both sides moved on, it does not follow on what is here.
        assert "SAY-seven" in json.dumps(hook(a)) and hook("nobody") == {}
        with open(f"{w.dir}/ferry/settings.json") as f:
            kept_settings = f.read()
        with open(f"{w.dir}/ferry/settings.json", "w") as f:
            f.write(kept_settings.replace('"open": true', '"open": false'))
        assert "SAY-seven" not in w.talk(first, "SAY-here", a), "the hook ran although it was off"
        with open(f"{w.dir}/ferry/settings.json", "w") as f:
            f.write(kept_settings)
        assert hook(a) == {}, "turns were given that do not fit"
        # Leaving one agent out takes its hook away, and only that one.
        w.ferry("off", second)
        assert "ferry' hook" in open(config[first]).read()
        assert not os.path.exists(config[second]) or "ferry' hook" not in open(config[second]).read(), "the hook of an agent that is off stayed"
    finally:
        server(signal.SIGCONT)
        w.ferry("off")
    assert before == [open(p).read() for p in kept], "the agents' settings are not what they were"
    assert os.stat(config["claude"]).st_mode & 0o777 == 0o600 and not os.path.exists(config["agy"]) and not os.path.exists(f"{w.dir}/ferry/hooks.json")
    return w.name


class Engine:
    """Codex's app server, the part of its desktop app that lists and opens sessions."""

    def __init__(self, w):
        self.p = subprocess.Popen(["codex", "app-server"], cwd=w.work, env=w.env, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.guard = threading.Timer(50, self.p.kill)
        self.guard.start()
        self.n = 0
        self.ask("initialize", clientInfo={"name": "replay", "version": "0"}, capabilities={"experimentalApi": True})
        self.p.stdin.write('{"method":"initialized"}\n')

    def ask(self, method, **params):
        self.n += 1
        self.p.stdin.write(json.dumps({"id": self.n, "method": method, "params": params}) + "\n")
        self.p.stdin.flush()
        return next(m["result"] for m in map(json.loads, self.p.stdout) if m.get("id") == self.n)

    def listed(self):
        """What the app shows: it asks for the sessions Codex knows of, not for those on disk."""
        return [t["id"] for t in self.ask("thread/list", limit=100, modelProviders=[], sourceKinds=["cli", "vscode", "exec", "appServer"], useStateDbOnly=True)["data"]]

    def say(self, session, text):
        self.ask("thread/resume", threadId=session)
        self.ask("turn/start", threadId=session, input=[{"type": "text", "text": text}])
        next(m for m in map(json.loads, self.p.stdout) if m.get("method") == "turn/completed")

    def close(self):
        self.p.stdin.close()
        self.p.wait(10)
        self.guard.cancel()


def with_apps(w):
    """Puts both apps in the home and a stand-in for `open` on the path; returns what tells the last thing opened."""
    os.makedirs(f"{w.dir}/bin", exist_ok=True)
    for app in ("ChatGPT", "Claude"):
        os.makedirs(f"{w.dir}/Applications/{app}.app")
    with open(f"{w.dir}/bin/open", "w") as f:
        # The app makes a project of a folder it is to start a conversation in.
        f.write(f"""#!{sys.executable}
import json, subprocess, sys, urllib.parse
link = urllib.parse.urlparse(sys.argv[1])
if link.path == "/new":
    path = urllib.parse.parse_qs(link.query, strict_parsing=True)["path"][0]
    p = subprocess.Popen(["codex", "app-server"], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    for m in (dict(id=0, method="initialize", params=dict(clientInfo=dict(name="app", version="0"), capabilities=dict(experimentalApi=True))), dict(method="initialized"),
              dict(id=1, method="project/create", params=dict(idempotencyKey=path + str(p.pid), name=path.split("/")[-1], roots=[dict(path=path)]))):
        p.stdin.write(json.dumps(m) + chr(10))
    p.stdin.flush()
    assert "result" in next(m for m in map(json.loads, p.stdout) if m.get("id") == 1)
    p.stdin.close()
    p.wait()
with open({w.dir + "/opened"!r}, "a") as f:
    print(*sys.argv[1:], file=f)
""")
    os.chmod(f"{w.dir}/bin/open", 0o755)
    if not w.env["PATH"].startswith(f"{w.dir}/bin:"):
        w.env["PATH"] = f"{w.dir}/bin:{w.env['PATH']}"
    return lambda: open(f"{w.dir}/opened").read().splitlines()[-1]


def places():
    """The app or the terminal: by key, by setting, by option, and from within an app."""
    w = World("app or terminal")
    last = with_apps(w)
    w.claude("SAY-one")
    code, out = asked(w, [(b"a in the app", b"a")])
    assert code == 0 and "Opening it in the ChatGPT app" in out, out
    link = last()
    assert link == f"codex://threads/{sid(w.logs('codex')[0])}"
    # The app shows a session under the project of its folder, so there has to be one. Once is enough.
    folder = os.path.basename(w.work)
    assert f"Added {folder} to the projects" in out, out
    engine = Engine(w)

    def projects():
        return [(p["name"], [r["path"] for r in p["roots"]]) for p in engine.ask("project/list")["data"]]

    assert projects() == [(folder, [w.work])]
    assert "Added" not in w.ferry("codex", "--app")[1] and len(projects()) == 1
    # One the user removes is not brought back, and a folder inside a project needs none.
    engine.ask("project/delete", projectId=engine.ask("project/list")["data"][0]["id"])
    assert "Added" not in w.ferry("codex", "--app")[1] and projects() == []
    engine.ask("project/create", idempotencyKey="x", name="above", roots=[{"path": w.dir}])
    top, w.work = w.work, f"{w.dir}/inner"
    os.makedirs(w.work)
    w.claude("SAY-inner")
    assert "Added" not in w.ferry("codex", "--app")[1] and len(projects()) == 1
    w.work = top
    engine.close()
    # What it is in now can be opened in its app as well.
    code, out = asked(w, [(b"a in the app", b"\x1b[Aa")])
    assert code == 0 and "where it is now" in out and "Opening it in the ChatGPT app" in out and last() == link, out
    # From a folder further down, it is still the session of the project's folder.
    top, w.work = w.work, f"{w.work}/src"
    os.makedirs(w.work)
    _, said = w.ferry("codex", "--app", "--no-open")
    assert f"Open it with: open '{link}'" in said, said
    w.work = top
    with open(w.logs("codex")[0]) as f:
        assert json.loads(f.readline())["payload"]["cwd"] == top
    # Without a terminal the user gets a command, unless they are in an app.
    assert "It is ready. Open it in a new terminal" in w.ferry("codex")[1]
    w.env["CLAUDE_CODE_ENTRYPOINT"] = "claude-desktop"
    assert "Opening it in the ChatGPT app" in w.ferry("codex")[1]
    assert "It is ready. Open it in a new terminal" in w.ferry("codex", "--terminal")[1]
    assert "It is ready. Open it in a new terminal" in w.ferry("grok")[1]
    del w.env["CLAUDE_CODE_ENTRYPOINT"]
    with open(f"{w.dir}/ferry/settings.json", "w") as f:
        json.dump({"agents": [], "folders": [], "scripts": False, "updates": "Never", "apps": ["Codex"]}, f)
    os.remove(f"{w.dir}/opened")
    code, out = asked(w, [(b"t in the terminal", b"\r")])
    assert code == 0 and last() == link, out
    # The Claude app would go on with a model named on carried messages.
    w.codex("SAY-two")
    w.ferry("claude", "--no-open", "--session", sid(max(w.logs("codex"), key=os.path.getmtime)))
    with open(max(w.logs("claude"), key=os.path.getmtime)) as f:
        said = [json.loads(l) for l in f]
    assert {m["message"]["model"] for m in said if m["type"] == "assistant"} == {""}
    return w.name


class ClaudeApp:
    """Claude Code the way its desktop app runs it: one process for as long as the session is open."""

    def __init__(self, w, session):
        self.w = w
        self.p = subprocess.Popen(["claude", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--resume", session], cwd=w.work,
                                  env={**w.env, "CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}, text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def say(self, text):
        self.p.stdin.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
        self.p.stdin.flush()
        next(m for m in map(json.loads, self.p.stdout) if m.get("type") == "result")
        return self.w.sent("messages")


def open_in_apps():
    """Both apps keep the conversation open, and each is told what was said in the other."""
    w = World("open in both apps")
    w.launchd()
    last = with_apps(w)
    os.makedirs(f"{w.dir}/ferry")
    with open(f"{w.dir}/ferry/settings.json", "w") as f:
        json.dump({"agents": [{"agent": a, "since": 0} for a in ("Claude", "Codex")], "folders": [], "scripts": True, "updates": "Never", "open": True}, f)

    def until(agent, word):
        end = time.time() + 20
        while True:
            found = [p for p in w.logs(agent) if word.encode() in content(p)]
            if found:
                return sid(max(found, key=os.path.getmtime))
            assert time.time() < end, f"{word} did not reach {agent}"
            time.sleep(0.2)

    engine = claude = None
    try:
        w.ferry("on")
        trust(w)
        w.claude("SAY-one")
        b = until("codex", "reply to SAY-one")
        engine = Engine(w)
        engine.say(b, "SAY-two")
        c = until("claude", "reply to SAY-two")
        claude = ClaudeApp(w, c)
        once(claude.say("SAY-three"), "SAY-one", "SAY-two", "SAY-three")
        engine.say(b, "SAY-four")
        once(w.sent("input"), "SAY-one", "SAY-two", "SAY-three", "SAY-four")
        once(claude.say("SAY-five"), "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five")
        # Going there by hand brings the app to the front; nothing has to be closed.
        said = w.ferry("codex", "--app", "--session", c)[1]
        assert "gets the new turns with your next message there" in said and last() == f"codex://threads/{b}", said
        engine.say(b, "SAY-six")
        once(w.sent("input"), "SAY-one", "SAY-two", "SAY-three", "SAY-four", "SAY-five", "SAY-six")
        said = w.ferry("claude", "--app", "--session", b)[1]
        assert "gets the new turns with your next message there" in said and last() == f"claude://resume?session={c}", said
        assert len(w.logs("claude")) == 2 and len(w.logs("codex")) == 1, "extra sessions were left behind"
    finally:
        for p in (engine, claude):
            if p:
                p.p.kill()
        w.ferry("off")
    return w.name


def apps():
    """Sessions are opened in the desktop apps, and Codex's lists what ferry brings."""
    w = World("desktop apps")
    last = with_apps(w)
    os.makedirs(f"{w.dir}/broken")
    with open(f"{w.dir}/broken/codex", "w") as f:
        f.write("#!/bin/sh\nexit 1\n")
    os.chmod(f"{w.dir}/broken/codex", 0o755)
    # Codex looks through the folder once, at its very first start. Later sessions have to be shown to it.
    w.codex("SAY-before")
    [native] = w.logs("codex")
    engine = Engine(w)
    try:
        w.claude("SAY-one")
        a = sid(w.logs("claude")[0])
        w.ferry("codex", "--app", "--session", a)
        [b] = [sid(p) for p in w.logs("codex") if p != native]
        assert last() == f"codex://threads/{b}", last()
        assert b in engine.listed(), "the app does not list the session"
        engine.say(b, "SAY-two")
        once(w.sent("input"), "SAY-one", "SAY-two")
        # It stays open there after the turn, and is left alone.
        c, _ = w.ferry("claude", "--no-open", "--session", b)
        w.claude("SAY-three", c)
        said = w.ferry("codex", "--no-open", "--session", c, ok=False)[1]
        assert "close it there first" in said and "quit the app" in said, said
        engine.close()
        assert w.ferry("codex", "--no-open", "--session", c)[0] == b
        engine = Engine(w)
        engine.say(b, "SAY-four")
        once(w.sent("input"), "SAY-one", "SAY-two", "SAY-three", "SAY-four")
        engine.close()

        os.makedirs(f"{w.dir}/ferry", exist_ok=True)
        with open(f"{w.dir}/ferry/settings.json", "w") as f:
            json.dump({"agents": [{"agent": x, "since": 0} for x in ("Claude", "Codex")], "folders": [], "scripts": True, "updates": "Never", "apps": ["Claude"]}, f)
        code, said = asked(w, [], "claude", "--session", b)
        assert code == 0 and last() == f"claude://resume?session={c}" and "Opening it in the Claude app" in said, said
        assert f"Open it with: claude --resume {c}" in w.ferry("claude", "--terminal", "--no-open", "--session", b)[1]
        assert "not Grok Build" in w.ferry("grok", "--app", ok=False)[1]
        assert "leave out --app" in w.ferry("codex", "--app", "--", "--version", ok=False)[1]

        # Killed before Codex was shown the session: the background makes up for it.
        path = w.env["PATH"]
        w.env["PATH"] = f"{w.dir}/broken:{path}"
        w.claude("SAY-lost")
        e, _ = w.ferry("codex", "--no-open", "--session", sid(max(w.logs("claude"), key=os.path.getmtime)))
        w.env["PATH"] = path
        engine = Engine(w)
        assert e not in engine.listed()
        with Serving(w) as s:
            w.claude("SAY-five")
            d = s.until("codex", "SAY-five")
            end = time.time() + 10
            while not {d, e} <= set(engine.listed()):
                assert time.time() < end, "what the background brings is not listed"
                time.sleep(0.2)
    finally:
        engine.p.kill()
        engine.guard.cancel()
    return w.name


def nothing_there():
    w = World("empty folder and empty session")
    _, said = w.ferry("codex", "--no-open", ok=False)
    assert "no Claude Code, Grok Build or Antigravity session" in said, said
    w.claude("SAY-one")
    [real] = w.logs("claude")
    with open(os.path.join(os.path.dirname(real), "00000000-0000-4000-8000-000000000000.jsonl"), "w") as f:
        f.write('{"type":"mode","mode":"normal"}\n')
    b, _ = w.ferry("codex", "--no-open")
    once(w.codex("SAY-two", b), "SAY-one")
    _, said = w.ferry("claude", "--no-open", "--session", "nope", ok=False)
    assert "no Codex, Grok Build or Antigravity session nope" in said, said
    return w.name


def main():
    cases = [lambda: round_trip("claude", "codex"), lambda: round_trip("codex", "claude"), lambda: round_trip("claude", "grok"),
             lambda: round_trip("grok", "codex"), lambda: round_trip("claude", "agy"), lambda: round_trip("agy", "codex"), lambda: round_trip("agy", "grok"),
             apps, places, open_in_apps, all_four, open_in_antigravity, all_three, serving_all, both_moved,
             lambda: compacted("claude", "codex"), lambda: compacted("codex", "claude"), still_open, nothing_there, killed_halfway, choosing, asking, in_the_background, chosen, screen, updating, removed,
             lambda: serving("claude", "codex"), lambda: serving("codex", "claude"), lambda: serving("grok", "claude"),
             lambda: left_open("claude", "codex"), lambda: left_open("codex", "agy"), lambda: left_open("agy", "claude"),
             lambda: serving("agy", "claude"), lambda: serving("codex", "agy"), serving_politely]
    failed = 0
    with ThreadPoolExecutor(6) as pool:
        for job in [pool.submit(c) for c in cases]:
            try:
                print("ok  ", job.result())
            except Exception as e:
                failed += 1
                print("FAIL", type(e).__name__, str(e)[:1500])
    # After a failure they stay, to look into.
    if not failed:
        for d in World.made:
            shutil.rmtree(d, ignore_errors=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
