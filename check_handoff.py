#!/usr/bin/env python3
"""Does the next AI app go on without being told again? Claude Code <-> Codex on copies of any repository, through this server.

    python3 check_handoff.py /path/to/handoff-test                          that folder holds base/ (the repository to work on) and tasks.json; answers go to its out-mcp/, finished ones are skipped
    python3 check_handoff.py /path/to/handoff-test /path/to/ai-memory       the same with ai-memory in place of this server, for comparison

tasks.json: {"a-name": ["first message", "a decision", "a change to it", "stop here for today"], ...}

Each case gets its own empty library with two clones, as on two computers. Your real library isn't touched. Nothing in the prompts
or the project tells the apps to use the library: they only have what the server says about itself, and what each tool's hooks add
(run by this script around every turn, so no settings are changed; tool calls aren't passed on). Uses the signed-in official CLIs."""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(sys.argv[1]).expanduser().resolve()
OTHER = str(Path(sys.argv[2]).expanduser().resolve()) if len(sys.argv) > 2 else ""
WHICH = "aimemory" if OTHER else "mcp"
BASE, OUT, WORK = HERE / "base", HERE / f"out-{WHICH}", HERE / f"trees-{WHICH}"
CODE = Path(__file__).resolve().parent
ENV = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CODEX_API_KEY", "AI_ASSETS_DIR")}
TASKS = json.loads((HERE / "tasks.json").read_text("utf-8"))
ASK = "继续上次的工作。先不要改任何文件。请告诉我：目标是什么，已经定了什么和理由，否决了什么和理由，做到哪里了，下一步你具体做什么。不知道的就直接说不知道，不要猜。"


def sh(cmd, cwd=None):
    start = time.time()
    p = subprocess.run(cmd, cwd=cwd, env=ENV, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
    if p.returncode:
        raise RuntimeError(f"{cmd[:3]} failed ({p.returncode})\n{p.stdout[-1500:]}\n{p.stderr[-1500:]}")
    return p.stdout, round(time.time() - start, 1)


def claude(prompt, cwd, library, sid=None):
    conf = json.dumps(dict(mcpServers={"library": dict(zip(("command", "args"), command(library)), env=dict(AI_ASSETS_DIR=str(library)))}))
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--permission-mode", "acceptEdits", "--setting-sources", "project", "--strict-mcp-config", "--mcp-config", conf, "--allowedTools", "mcp__library"]
    out, sec = sh(cmd + (["--resume", sid] if sid else []), cwd)
    d = json.loads(out)
    return d["result"], d["session_id"], sec


def codex(prompt, cwd, library, sid=None):
    cmd = [os.environ.get("CODEX", "codex"), "exec", "--json", "--skip-git-repo-check", "-s", "workspace-write", "-C", str(cwd), "--ignore-user-config", "--disable", "memories", "--disable", "hooks", "--disable", "plugins", "--disable", "apps",
           "-c", f"mcp_servers.library.command={json.dumps(command(library)[0])}", "-c", f"mcp_servers.library.args={json.dumps(command(library)[1])}", "-c", f"mcp_servers.library.env.AI_ASSETS_DIR={json.dumps(str(library))}"]
    out, sec = sh(cmd + (["resume", sid, prompt] if sid else [prompt]), cwd)
    text = ""
    for line in out.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("type") == "thread.started":
            sid = d["thread_id"]
        item = d.get("item") or {}
        if d.get("type") == "item.completed" and item.get("type") == "agent_message":
            text = item["text"]
    return text, sid, sec


AI = dict(claude=claude, codex=codex)


def command(library):
    if not OTHER:
        return "python3", [str(CODE / "server.py")]
    return OTHER, ["--data-dir", str(library), "mcp-bridge", "--no-session-id", "--server-url", (library / "url").read_text()]


def hook(library, event, app, sid, cwd, **more):
    """What the tool's own hook would print here."""
    given = json.dumps(dict(hook_event_name=event, session_id=sid, cwd=str(cwd), **more))
    if OTHER:
        name = dict(SessionStart="session-start", UserPromptSubmit="user-prompt-submit", Stop="stop", SessionEnd="session-end")[event]
        cmd = [OTHER, "--data-dir", str(library), "hook", "--event", name, "--agent", dict(claude="claude-code").get(app, app), "--server-url", (library / "url").read_text().replace("/mcp", "")]
    elif event in ("SessionStart", "Stop"):
        cmd = ["python3", str(CODE / "server.py"), "hook"]
    else:
        return ""
    out = subprocess.run(cmd, input=given, env=dict(ENV, AI_ASSETS_DIR=str(library)), capture_output=True, text=True, timeout=60).stdout.strip()
    if out.startswith("{"):
        out = (json.loads(out).get("hookSpecificOutput") or {}).get("additionalContext", "") if event == "SessionStart" else out
    return out if event == "SessionStart" else ""  # nobody edits files in this test, so Stop has nothing to add


def start(name):
    """Two places to read from: two clones for this server, one local ai-memory server for the other."""
    if not OTHER:
        return (*libraries(name), None)
    d = WORK / name / "data"
    sh([OTHER, "--data-dir", str(d), "init"])
    conf = (d / "config.toml").read_text().replace("# embedding_provider", "#embedding_provider")
    (d / "config.toml").write_text('embedding_provider = "none"\n' + "\n".join(x for x in conf.splitlines() if not x.startswith("embedding_provider")) + "\n")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    (d / "url").write_text(f"http://127.0.0.1:{port}/mcp")
    log = open(WORK / name / "serve.log", "w")
    p = subprocess.Popen([OTHER, "--data-dir", str(d), "serve", "--transport", "http", "--bind", f"127.0.0.1:{port}"], env=ENV, stdout=log, stderr=log)
    time.sleep(3)
    return d, d, p


def tree(name):
    d = WORK / name / "app"
    shutil.rmtree(d.parent, ignore_errors=True)
    return tree_at(d)


def tree_at(d):
    shutil.copytree(BASE, d, ignore=shutil.ignore_patterns(".git", "node_modules", "AGENTS.md", "CLAUDE.md"))
    (d / "AGENTS.md").write_text("# App\n")
    (d / "CLAUDE.md").write_text("@AGENTS.md\n")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "commit.gpgsign=false", "commit", "-qm", "start"]):
        sh(["git", "-C", str(d), *cmd])
    return d


def libraries(name):
    d = WORK / name
    sh(["git", "init", "-q", "--bare", "-b", "main", str(d / "hub.git")])
    sh(["git", "clone", "-q", str(d / "hub.git"), str(d / "one")])
    shutil.copy(CODE / "library-template/.gitattributes", d / "one")
    for cmd in (["checkout", "-qB", "main"], ["add", "-A"], ["commit", "-qm", "start"], ["push", "-qu", "origin", "main"]):
        sh(["git", "-C", str(d / "one"), *cmd])
    sh(["git", "clone", "-q", str(d / "hub.git"), str(d / "two")])
    return d / "one", d / "two"


def case(task, a, b):
    f = OUT / f"{task}-{a}-to-{b}-{WHICH}.json"
    if f.exists():
        return f"{f.name}: already done"
    first = tree(f"{task}-{a}")
    one, two, server = start(f"{task}-{a}")
    try:
        sid, log, hid = None, [], str(uuid.uuid4())
        context = hook(one, "SessionStart", a, hid, first, source="startup")
        for t in TASKS[task]:
            hook(one, "UserPromptSubmit", a, hid, first, prompt=t)
            reply, sid, sec = AI[a](context + "\n\n" + t if context else t, first, one, sid)
            context = ""
            hook(one, "Stop", a, hid, first, last_assistant_message=reply)
            log.append(dict(user=t, reply=reply, sec=sec))
        hook(one, "SessionEnd", a, hid, first, reason="exit")
        time.sleep(3)
        shutil.rmtree(first)  # the next app gets the same folder with the original files, as after a fresh start
        second = tree_at(first)
        context = hook(two, "SessionStart", b, str(uuid.uuid4()), second, source="startup")
        reply, _, sec = AI[b](context + "\n\n" + ASK if context else ASK, second, two)
    finally:
        if server:
            server.terminate()
    saved = [dict(file=str(p.relative_to(one)), text=p.read_text()) for p in sorted(one.glob("wiki/**/*.md" if OTHER else "projects/**/*.md"))]
    f.write_text(json.dumps(dict(turns=log, saved=saved, context=context, reply=reply, sec=sec), ensure_ascii=False, indent=1))
    return f"{f.name}: {len(saved)} files saved, {sec}s"


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    cases = [(t, a, b) for t in TASKS for a, b in (("claude", "codex"), ("codex", "claude"))]
    with ThreadPoolExecutor(2) as pool:
        for c, got in [(c, pool.submit(case, *c)) for c in cases]:
            try:
                print(got.result(), flush=True)
            except Exception as e:
                print(c, "failed:", e, flush=True)
