"""M5 Batch 2: project permission rules ([permissions]) enforced through provider flags and routing, and task
cancellation (`agentforge cancel`, runner checkpoints, MCP tool)."""

import os
import subprocess
import sys
import time

import pytest
from conftest import make_config

from agentforge import cancel as C
from agentforge import permissions as P
from agentforge import router
from agentforge.adapters import FakeAdapter, FakeStep, RunRequest
from agentforge.adapters.claude import ClaudeAdapter
from agentforge.adapters.codex import CodexAdapter
from agentforge.adapters.contract import UNSUPPORTED, Capability
from agentforge.cli import main
from agentforge.console import ConsoleError, chat
from agentforge.mcp_server import TOOLS, Server
from agentforge.runner import DONE_STATES, Runner
from agentforge.spec import TaskSpec

FIX = {"src/calc.py": "def add(a, b):\n    return a + b\n"}
TEST = "python -c \"import sys; sys.path.insert(0, 'src'); import calc; assert calc.add(2, 3) == 5\""
APPROVE = FakeStep(text='Looks right.\n{"verdict": "approve"}')


def spec(**kw):
    base = dict(id="fix-add", objective="Make add() return the sum", scope=["src/**"], acceptance=[TEST])
    base.update(kw)
    return TaskSpec(**base)


class NoWebControl(FakeAdapter):
    """A provider that cannot switch its web tools off."""

    def permission_support(self):
        caps = super().permission_support()
        caps["tools.deny_web"] = Capability(UNSUPPORTED, "no switch")
        return caps


# ------------------------------------------------------------------ policy


def test_policy_defaults_keep_todays_behaviour(repo):
    cfg, _ = make_config(repo)
    assert P.policy(cfg) == P.DEFAULTS
    assert P.requires(P.policy(cfg)) == ()


def test_policy_rejects_unknown_rules_and_values(repo):
    cfg, _ = make_config(repo, '\n[permissions]\nweb = "maybe"\n')
    with pytest.raises(P.PermissionError_, match="web must be one of"):
        P.policy(cfg)
    cfg, _ = make_config(repo, '\n[permissions]\nshell = "deny"\n')
    with pytest.raises(P.PermissionError_, match="not a known rule"):
        P.policy(cfg)


def test_requires_maps_rules_to_capabilities():
    rules = {"web": "deny", "mcp": "deny", "sandbox": "required"}
    assert P.requires(rules) == (P.DENY_WEB, P.DENY_MCP, P.SANDBOXED)
    assert P.requires(rules, read_only=True) == (P.DENY_WEB, P.DENY_MCP)  # a read-only run executes nothing


# ------------------------------------------------------------------ provider flags


def test_claude_turns_rules_into_documented_flags():
    req = RunRequest("hi", ".", read_only=True)
    P.apply(req, {"web": "deny", "mcp": "deny", "sandbox": "provider"})
    cmd = ClaudeAdapter().build_command(req)
    i = cmd.index("--disallowedTools")
    assert cmd[i + 1 : i + 3] == ["WebFetch", "WebSearch"]
    assert "--strict-mcp-config" in cmd
    assert "--bare" not in cmd


def test_codex_disables_web_search_by_config_override():
    req = RunRequest("hi", ".", read_only=False)
    P.apply(req, {"web": "deny", "mcp": "allow", "sandbox": "required"})
    cmd = CodexAdapter().build_command(req)
    assert ["-c", 'web_search="disabled"'] == cmd[
        cmd.index('web_search="disabled"') - 1 : cmd.index('web_search="disabled"') + 1
    ]
    assert cmd[cmd.index("--sandbox") + 1] == "workspace-write"
    assert cmd[-1] == "hi"


def test_default_rules_add_no_flags():
    req = RunRequest("hi", ".", read_only=True)
    P.apply(req, dict(P.DEFAULTS))
    assert "--disallowedTools" not in ClaudeAdapter().build_command(req)
    assert 'web_search="disabled"' not in CodexAdapter().build_command(req)


# ------------------------------------------------------------------ routing and runs


def test_routing_skips_a_provider_that_cannot_honour_the_rules(repo):
    cfg, _ = make_config(repo, '\n[permissions]\nweb = "deny"\n')
    ads = {"author": NoWebControl(name="author"), "reviewer": FakeAdapter(name="reviewer")}
    with pytest.raises(router.NoProvider, match="tools.deny_web"):
        router.pick("coding", spec(), ads, cfg, need_edit=True)


def test_legacy_router_also_honours_the_rules(repo):
    cfg, _ = make_config(repo, '\n[permissions]\nweb = "deny"\n[routing_policy]\nrun_router = "legacy"\n')
    ads = {"author": NoWebControl(name="author"), "reviewer": FakeAdapter(name="reviewer")}
    with pytest.raises(router.NoProvider):
        router.pick("coding", spec(), ads, cfg, need_edit=True)


def test_task_run_passes_the_rules_to_every_provider_call(repo):
    cfg, led = make_config(repo, '\n[permissions]\nweb = "deny"\nmcp = "deny"\n')
    author = FakeAdapter(script=[FakeStep(writes=FIX)], name="author")
    reviewer = FakeAdapter(script=[APPROVE], name="reviewer")
    out = Runner(cfg, led, {"author": author, "reviewer": reviewer}).run(spec())
    assert out.status == "awaiting_approval"
    calls = author.calls + reviewer.calls
    assert calls and all(r.deny_web and r.deny_mcp for r in calls)


def test_chat_with_an_explicit_provider_refuses_instead_of_ignoring_a_rule(repo):
    cfg, led = make_config(repo, '\n[permissions]\nweb = "deny"\n')
    with pytest.raises(ConsoleError, match="cannot honour"):
        chat(cfg, led, {"author": NoWebControl(name="author")}, "hi", provider="author")
    fake = FakeAdapter(name="author")
    chat(cfg, led, {"author": fake}, "hi", provider="author")
    assert fake.calls[-1].deny_web


def test_permissions_command_lists_support(repo, capsys):
    make_config(repo, '\n[permissions]\nweb = "deny"\n')
    assert main(["-C", str(repo), "permissions"]) == 0
    out = capsys.readouterr().out
    assert "web deny" in out and "author" in out


# ------------------------------------------------------------------ cancel


def test_cancel_marker_stops_a_run_before_the_next_attempt(repo):
    cfg, led = make_config(repo)
    ads = {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": FakeAdapter(script=[APPROVE])}
    led.create_task(spec())
    C.marker(cfg.state_dir, "fix-add").parent.mkdir(parents=True, exist_ok=True)
    C.marker(cfg.state_dir, "fix-add").write_text("x")
    out = Runner(cfg, led, ads)._drive(spec())
    assert out.status == "cancelled"
    assert led.task("fix-add")["status"] == "cancelled"
    assert ads["author"].calls == []  # no provider call after the cancel


def test_cancel_before_review_and_resume_continues(repo):
    cfg, led = make_config(repo)

    class CancelAfterAuthor(FakeAdapter):
        def run(self, req):
            res = super().run(req)
            C.marker(cfg.state_dir, "fix-add").parent.mkdir(parents=True, exist_ok=True)
            C.marker(cfg.state_dir, "fix-add").write_text("x")
            return res

    author = CancelAfterAuthor(script=[FakeStep(writes=FIX)], name="author")
    reviewer = FakeAdapter(script=[APPROVE], name="reviewer")
    ads = {"author": author, "reviewer": reviewer}
    out = Runner(cfg, led, ads).run(spec())
    assert out.status == "cancelled" and reviewer.calls == []
    # resume clears the marker and finishes from the verified checkpoint (no new author attempt needed)
    out = Runner(cfg, led, {"author": FakeAdapter(script=[FakeStep(writes=FIX)]), "reviewer": reviewer}).resume(
        "fix-add"
    )
    assert out.status == "awaiting_approval"
    assert not C.requested(cfg.state_dir, "fix-add")


def test_cancel_command_on_a_paused_task_and_on_a_finished_one(repo, capsys):
    cfg, led = make_config(repo)
    led.create_task(spec(id="t-paused"))
    led.update_task("t-paused", status="paused")
    assert main(["-C", str(repo), "cancel", "t-paused"]) == 0
    assert "cancelled t-paused" in capsys.readouterr().out
    assert led.task("t-paused")["status"] == "cancelled"
    led.create_task(spec(id="t-done"))
    led.update_task("t-done", status="awaiting_approval")
    with pytest.raises(SystemExit, match="already awaiting_approval"):
        main(["-C", str(repo), "cancel", "t-done"])
    with pytest.raises(SystemExit, match="invalid task id"):
        main(["-C", str(repo), "cancel", "../x"])


def test_cancel_of_a_running_foreground_task_only_sets_the_marker(repo):
    cfg, led = make_config(repo)
    led.create_task(spec(id="t-run"))
    led.update_task("t-run", status="running")
    msg = C.request(cfg, led, "t-run", DONE_STATES)
    assert "next step" in msg
    assert C.requested(cfg.state_dir, "t-run")
    assert led.task("t-run")["status"] == "running"  # the run itself records the stop


def _alive(pid: int, wait_s: float = 5.0) -> bool:
    """True while the process runs (a zombie waiting for its reaper counts as ended)."""
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            with open(f"/proc/{pid}/stat") as fh:
                if fh.read().split(")")[-1].split()[0] == "Z":
                    return False
        except FileNotFoundError:
            return False
        except OSError:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
        time.sleep(0.05)
    return True


@pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
def test_cancel_ends_a_background_run_and_its_children(repo):
    cfg, led = make_config(repo)
    led.create_task(spec(id="t-bg"))
    led.update_task("t-bg", status="running")
    child_pid = repo / "child.pid"
    code = (
        "import subprocess, sys, time; "
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"open({str(child_pid)!r}, 'w').write(str(c.pid)); time.sleep(60)"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    logs = cfg.state_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "t-bg.pid").write_text(str(proc.pid))
    time.sleep(0.3)
    msg = C.request(cfg, led, "t-bg", DONE_STATES)
    assert "stopped background run" in msg
    assert proc.wait(timeout=10) != 0
    assert not _alive(int(child_pid.read_text()))  # the provider child in the same group ended too
    assert led.task("t-bg")["status"] == "cancelled"


def test_mcp_exposes_cancel(repo):
    make_config(repo)
    assert "agentforge_cancel" in {t["name"] for t in TOOLS}
    names = [t["name"] for t in TOOLS]
    assert names == sorted(names)
    with pytest.raises(Exception, match="invalid task_id"):
        Server(repo).tool_agentforge_cancel("../etc")
