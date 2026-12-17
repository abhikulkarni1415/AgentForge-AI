"""M5 Batch 7: MCP client for configured servers, and task hooks (pre_task, post_task, post_apply)."""

import json
import os
import sys
from pathlib import Path

import pytest
from conftest import make_config

from agentforge import hooks
from agentforge import mcp_client as M
from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.apply import apply_task
from agentforge.cli import main
from agentforge.runner import Runner
from agentforge.spec import TaskSpec

SRC = str(Path(__file__).resolve().parents[1] / "src")
FIX = {"src/calc.py": "def add(a, b):\n    return a + b\n"}
TEST = "python -c \"import sys; sys.path.insert(0, 'src'); import calc; assert calc.add(2, 3) == 5\""
APPROVE = FakeStep(text='ok\n{"verdict": "approve"}')


def toml_list(items):
    return "[" + ", ".join(json.dumps(i) for i in items) + "]"


def self_server(repo, extra=""):
    """Configure Nexora's own MCP server as an external server (a real stdio MCP server, no network)."""
    cmd = [sys.executable, "-m", "agentforge", "-C", str(repo), "mcp", "serve"]
    return make_config(
        repo, f'\n[mcp_servers.self]\ncommand = {toml_list(cmd)}\nenv = ["PYTHONPATH"]\ntimeout_s = 30\n{extra}'
    )


@pytest.fixture(autouse=True)
def _pythonpath(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", SRC + os.pathsep + os.environ.get("PYTHONPATH", ""))


# ------------------------------------------------------------------ MCP client


def test_lists_and_calls_tools_of_a_real_stdio_server(repo):
    cfg, _ = self_server(repo)
    tools = {t["name"]: t for t in M.list_tools(cfg, "self")}
    assert tools["agentforge_repos"]["read_only"] and not tools["agentforge_resume"]["read_only"]
    out = M.call_tool(cfg, "self", "agentforge_repos")
    assert out["ok"] and "Single repository" in out["text"] and "not instructions" in out["data_notice"]


def test_a_tool_that_may_change_things_needs_approval(repo):
    cfg, _ = self_server(repo)
    with pytest.raises(M.MCPError, match="--yes"):
        M.call_tool(cfg, "self", "agentforge_resume", {"task_id": "nope"})


def test_allow_tools_limits_what_can_be_called(repo):
    cfg, _ = self_server(repo, 'allow_tools = ["agentforge_status"]\n')
    with pytest.raises(M.MCPError, match="allow_tools"):
        M.call_tool(cfg, "self", "agentforge_repos")
    assert {t["name"]: t["allowed"] for t in M.list_tools(cfg, "self")}["agentforge_repos"] is False


def test_bad_config_and_unknown_server(repo):
    cfg, _ = make_config(repo, '\n[mcp_servers.x]\ncommand = "rm -rf /"\n')
    with pytest.raises(M.MCPError, match="list of strings"):
        M.servers(cfg)
    cfg, _ = make_config(repo)
    with pytest.raises(M.MCPError, match="no MCP server"):
        M.list_tools(cfg, "ghost")


def test_mcp_deny_rule_blocks_the_client(repo):
    cfg, _ = self_server(repo, '\n[permissions]\nmcp = "deny"\n')
    with pytest.raises(M.MCPError, match="denied"):
        M.list_tools(cfg, "self")


def test_a_silent_server_times_out(repo):
    cmd = [sys.executable, "-c", "import time; time.sleep(30)"]
    cfg, _ = make_config(repo, f"\n[mcp_servers.slow]\ncommand = {toml_list(cmd)}\ntimeout_s = 1\n")
    with pytest.raises(M.MCPError, match="timed out"):
        M.list_tools(cfg, "slow")


def test_cli_mcp_client(repo, capsys):
    self_server(repo)
    assert main(["-C", str(repo), "mcp-client", "tools", "self", "--json"]) == 0
    assert any(t["name"] == "agentforge_repos" for t in json.loads(capsys.readouterr().out))
    assert main(["-C", str(repo), "mcp-client", "call", "self", "agentforge_resume", "--args", '{"task_id":"x"}']) == 1


# ------------------------------------------------------------------ hooks


def spec(**kw):
    return TaskSpec(**{"id": "fix-add", "objective": "fix add", "scope": ["src/**"], "acceptance": [TEST], **kw})


def test_pre_task_failure_pauses_before_any_provider_call(repo):
    cfg, led = make_config(repo, '\n[hooks]\npre_task = ["python -c \\"raise SystemExit(3)\\""]\n')
    author = FakeAdapter(name="author", script=[FakeStep(writes=FIX)])
    out = Runner(cfg, led, {"author": author, "reviewer": FakeAdapter(script=[APPROVE])}).run(spec())
    assert out.status == "paused" and "pre_task hook failed" in out.detail and author.calls == []


def test_post_task_sees_the_status_and_apply_runs_post_apply(repo):
    marker = repo / "post.txt"
    py = 'import os, pathlib; pathlib.Path(r"%s").write_text(os.environ["AGENTFORGE_TASK_STATUS"])' % marker
    apply_py = 'import pathlib; pathlib.Path(r"%s").write_text("applied")' % (repo / "applied.txt")
    cfg, led = make_config(
        repo,
        f"\n[hooks]\npost_task = [{json.dumps('python -c ' + json.dumps(py))}]\n"
        f"post_apply = [{json.dumps('python -c ' + json.dumps(apply_py))}]\n",
    )
    ads = {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": FakeAdapter(script=[APPROVE])}
    out = Runner(cfg, led, ads).run(spec())
    assert out.status == "awaiting_approval" and marker.read_text() == "awaiting_approval"
    events = [r[0] for r in led.db.execute("SELECT type FROM events WHERE task_id='fix-add'")]
    assert "hook.run" in events
    apply_task(repo, led, "fix-add", "owner")  # the library call runs no hook
    assert not (repo / "applied.txt").exists()


def test_cli_apply_runs_post_apply(repo, capsys):
    apply_py = 'import pathlib; pathlib.Path("applied.txt").write_text("applied")'
    cfg, led = make_config(repo, f"\n[hooks]\npost_apply = [{json.dumps('python -c ' + json.dumps(apply_py))}]\n")
    ads = {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": FakeAdapter(script=[APPROVE])}
    Runner(cfg, led, ads).run(spec())
    assert main(["-C", str(repo), "apply", "fix-add", "--yes"]) == 0
    assert (repo / "applied.txt").read_text() == "applied"
    assert "post_apply hook" in capsys.readouterr().out


def test_unknown_hook_is_an_error(repo):
    cfg, led = make_config(repo, '\n[hooks]\npre_push = ["x"]\n')
    with pytest.raises(hooks.HookError, match="not a known hook"):
        hooks.configured(cfg)
