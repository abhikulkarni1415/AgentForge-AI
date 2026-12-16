import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import make_config
from test_multirepo import _git_repo

from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.mcp_server import TOOLS, Server
from agentforge.multirepo import MultiSpec
from agentforge.planner import PlanError, make_plan, parse_plan, to_toml

SRC = str(Path(__file__).resolve().parents[1] / "src")
PLAN = {
    "id": "Add OTP login",
    "objective": "Add OTP to login.",
    "integration": [],
    "repos": [
        {"name": "api", "objective": "Add POST /otp.", "scope": ["src/**"], "acceptance": ["pytest -q"]},
        {"name": "web", "objective": "Add the OTP screen.", "acceptance": ["npm test"]},
    ],
}


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    api = _git_repo(root / "api", {"src/api.py": "VERSION = 1\n", "README.md": "# API service\n"})
    web = _git_repo(root / "web", {"package.json": '{"name": "web", "scripts": {"test": "jest"}}'})
    extra = f"\n[repos.api]\npath = '{api.as_posix()}'\n\n[repos.web]\npath = '{web.as_posix()}'\n"
    cfg, led = make_config(root, extra)
    cfg.routing["plan"] = ["author"]
    return root, cfg, led


# ---------------------------------------------------------------- planner
def test_plan_is_written_but_not_run(ws):
    root, cfg, led = ws
    planner = FakeAdapter(script=[FakeStep(text="Here is the plan:\n```json\n" + json.dumps(PLAN) + "\n```")])
    spec, path = make_plan(cfg, led, {"author": planner}, "add OTP login")
    assert [r.name for r in spec.repos] == ["api", "web"]
    assert planner.calls[0].read_only
    prompt = planner.calls[0].prompt
    assert "# API service" in prompt and '"test": "jest"' in prompt  # repo summaries reach the planner
    assert MultiSpec.load(path).repos[1].objective == "Add the OTP screen."  # the TOML round-trips
    assert spec.id.startswith("add-otp-login-")
    statuses = {r["id"]: r["status"] for r in led.tasks()}
    assert list(statuses.values()) == ["completed"]  # only the planning record; no coding task started
    assert led.task_usage(next(iter(statuses))).input_tokens == 100  # planning usage is measured


def test_plan_uses_small_turn_limit_and_summaries_first(ws):
    root, cfg, led = ws
    cfg.providers["author"].max_turns = 30  # the coding limit must not leak into planning
    planner = FakeAdapter(script=[FakeStep(text=json.dumps(PLAN))])
    make_plan(cfg, led, {"author": planner}, "add OTP login")
    call = planner.calls[0]
    assert call.max_turns == 6 and call.read_only
    assert "Rely on these summaries" in call.prompt
    assert call.prompt.index("## repository: api") < call.prompt.index("Rely on these summaries")


def test_plan_turn_limit_override_and_validation(ws):
    root, cfg, led = ws
    cfg.providers["author"].extra["plan_max_turns"] = 3
    planner = FakeAdapter(script=[FakeStep(text=json.dumps(PLAN))])
    make_plan(cfg, led, {"author": planner}, "add OTP login")
    assert planner.calls[0].max_turns == 3
    for bad in (0, 101, "6", True):
        cfg.providers["author"].extra["plan_max_turns"] = bad
        quiet = FakeAdapter(script=[FakeStep(text=json.dumps(PLAN))])
        with pytest.raises(PlanError, match="plan_max_turns"):
            make_plan(cfg, led, {"author": quiet}, f"add OTP login {bad!r}")
        assert quiet.calls == []  # rejected before any provider call


def test_plan_rejects_unknown_repo_and_garbage(ws):
    root, cfg, led = ws
    bad = dict(PLAN, repos=[{"name": "mobile", "objective": "x", "acceptance": ["true"]}])
    with pytest.raises(PlanError):
        parse_plan(json.dumps(bad), "x", cfg.repos)
    with pytest.raises(PlanError):
        parse_plan("I think you should change the api.", "x", cfg.repos)
    with pytest.raises(PlanError):
        make_plan(cfg, led, {"author": FakeAdapter(script=[FakeStep(text="no plan")])}, "do it")


def test_toml_writer_escapes_quotes_and_backslashes(ws):
    root, cfg, led = ws
    tricky = dict(PLAN, objective='Say "hi" in C:\\path\nand more')
    spec = parse_plan(json.dumps(tricky), "r", cfg.repos)
    p = root / "p.toml"
    p.write_text(to_toml(spec, 'line one\nline "two"'), encoding="utf-8")
    assert MultiSpec.load(p).objective == 'Say "hi" in C:\\path\nand more'


# ---------------------------------------------------------------- MCP protocol
def rpc(server, method, params=None, mid=1, modern=True):
    params = dict(params or {})
    if modern:
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
    return server.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})


def test_legacy_initialize_and_tools_list(ws):
    root, *_ = ws
    s = Server(root)
    init = s.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert init["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = rpc(s, "tools/list", modern=False)["result"]
    names = [t["name"] for t in tools["tools"]]
    assert names == sorted(names) and "resultType" not in tools


def test_modern_discover_version_check_and_call(ws):
    root, *_ = ws
    s = Server(root)
    d = rpc(s, "server/discover")["result"]
    assert d["resultType"] == "complete" and "2026-07-28" in d["supportedVersions"]
    assert d["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "agentforge"
    bad = s.handle(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}},
        }
    )
    assert bad["error"]["code"] == -32022 and "2026-07-28" in bad["error"]["data"]["supported"]
    listed = rpc(s, "tools/list")["result"]
    assert listed["ttlMs"] > 0 and listed["cacheScope"] == "public"
    res = rpc(s, "tools/call", {"name": "agentforge_repos", "arguments": {}})["result"]
    assert res["isError"] is False and "api" in res["content"][0]["text"] and "web" in res["content"][0]["text"]
    assert rpc(s, "tools/call", {"name": "nope", "arguments": {}})["result"]["isError"] is True
    assert rpc(s, "tools/call", {"name": "agentforge_status", "arguments": {"x": 1}})["result"]["isError"]
    assert rpc(s, "no/such")["error"]["code"] == -32601


def test_plan_tool_refuses_outside_workspace(repo):
    make_config(repo)
    res = rpc(Server(repo), "tools/call", {"name": "agentforge_plan", "arguments": {"request": "x"}})["result"]
    assert res["isError"] and "workspace" in res["content"][0]["text"]


def test_run_tool_starts_in_background_and_refuses_duplicates(repo, monkeypatch):
    make_config(repo)
    monkeypatch.setenv("PYTHONPATH", SRC + os.pathsep + os.environ.get("PYTHONPATH", ""))
    task = repo / "task.toml"
    task.write_text(
        '[task]\nid = "bg"\nobjective = "noop"\nacceptance = ["python -c \\"exit(0)\\""]\nmax_attempts = 1\n'
    )
    s = Server(repo)
    started = time.monotonic()
    res = rpc(s, "tools/call", {"name": "agentforge_run", "arguments": {"task_file": "task.toml"}})["result"]
    assert res["isError"] is False, res
    assert time.monotonic() - started < 5  # returns at once
    again = rpc(s, "tools/call", {"name": "agentforge_run", "arguments": {"task_file": "task.toml"}})["result"]
    log = repo / ".agentforge" / "logs" / "bg.log"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and "bg:" not in (log.read_text() if log.exists() else ""):
        time.sleep(0.5)
    assert "bg:" in log.read_text()
    assert again["isError"] or "Started" in again["content"][0]["text"]  # refused while alive, or it had finished
    status = rpc(s, "tools/call", {"name": "agentforge_status", "arguments": {}})["result"]["content"][0]["text"]
    assert "bg" in status
    tail = rpc(s, "tools/call", {"name": "agentforge_log", "arguments": {"task_id": "bg"}})["result"]
    assert "bg:" in tail["content"][0]["text"]


def test_tools_have_schemas():
    for t in TOOLS:
        assert t["inputSchema"]["type"] == "object" and t["description"]


def test_stdio_server_keeps_stdout_clean(ws):
    root, *_ = ws
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "agentforge_status", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "agentforge", "-C", str(root), "mcp", "serve"],
        input="\n".join(json.dumps(m) for m in lines) + "\nnot json\n",
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": SRC},
        timeout=60,
    )
    out = [json.loads(line) for line in proc.stdout.splitlines()]  # every stdout line is JSON-RPC
    assert [m.get("id") for m in out] == [1, 2, None]
    assert out[2]["error"]["code"] == -32700


def test_status_json(repo, capsys):
    from agentforge.cli import main

    make_config(repo)
    assert main(["-C", str(repo), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_new_ledger_opened_by_several_processes_at_once(tmp_path):
    code = "import sys; from agentforge.ledger import Ledger; Ledger(sys.argv[1]).close(); print('ok')"
    env = {**os.environ, "PYTHONPATH": SRC}
    for round_no in range(3):
        db = tmp_path / f"l{round_no}" / "ledger.sqlite3"
        procs = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(db)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env
            )
            for _ in range(6)
        ]
        outs = [p.communicate(timeout=60)[0].decode() for p in procs]
        assert all(o.strip() == "ok" for o in outs), outs


def test_run_tool_refuses_task_files_outside_the_project(repo, tmp_path):
    make_config(repo)
    outside = tmp_path / "outside.toml"
    outside.write_text('[task]\nid = "out"\nobjective = "noop"\nacceptance = ["true"]\n')
    s = Server(repo)
    for task_file in (str(outside), "../outside.toml"):
        res = rpc(s, "tools/call", {"name": "agentforge_run", "arguments": {"task_file": task_file}})["result"]
        assert res["isError"] and "inside the project" in res["content"][0]["text"], task_file
    assert not (repo / ".agentforge" / "logs" / "out.log").exists()


@pytest.mark.parametrize("bad", ["../../secret", "a/b", "a\\b", "-x", ".hidden", "a..b", ""])
def test_task_id_tools_refuse_path_like_ids(repo, bad):
    make_config(repo)
    s = Server(repo)
    for name in ("agentforge_log", "agentforge_resume", "agentforge_status"):
        res = rpc(s, "tools/call", {"name": name, "arguments": {"task_id": bad}})["result"]
        if name == "agentforge_status" and bad == "":
            continue  # an empty id means "all tasks"
        assert res["isError"] and "invalid task_id" in res["content"][0]["text"], (name, bad)
