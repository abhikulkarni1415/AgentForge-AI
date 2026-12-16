"""M5 Batch 5: workflow agent steps run through the Kernel (authored steps as Tasks, read-only steps as one routed
provider call, reviewer independent of the author)."""

import json

import pytest
from conftest import make_config, sh

from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.agents import AgentRegistry
from agentforge.cli import main
from agentforge.workflow import Workflow, WorkflowEngine, builtin
from agentforge.workflow_exec import AgentExecutor, kernel_tools

FIX = {"src/calc.py": "def add(a, b):\n    return a + b\n"}
TEST = "python -c \"import sys; sys.path.insert(0, 'src'); import calc; assert calc.add(2, 3) == 5\""
APPROVE = FakeStep(text='Fine.\n{"verdict": "approve"}')
INPUTS = {"request": "make add() return the sum", "acceptance": [TEST]}


def engine(cfg, led, ads, run_id="r1", **kw):
    agents = AgentRegistry.load(cfg.state_dir)
    ex = AgentExecutor(cfg, led, ads, agents, run_id, **kw)
    return WorkflowEngine(cfg.state_dir, tools=kernel_tools(cfg, led), executor=ex, agents=agents)


def test_bug_fix_workflow_runs_to_the_owner_approval(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(name="author", script=[FakeStep(writes=FIX)])
    reviewer = FakeAdapter(name="reviewer", script=[APPROVE])
    run = engine(cfg, led, {"author": author, "reviewer": reviewer}).start(builtin("bug-fix"), "r1", INPUTS)
    assert run.status == "awaiting_approval" and run.waiting_for == "approve"
    fix = run.results["fix"]["output"]
    assert fix["ok"] and fix["task_id"] == "wf-r1-fix" and fix["provider"] == "author"
    assert run.results["gates"]["ok"]
    review = run.results["review"]["output"]
    assert review["provider"] == "reviewer" and review["verdict"] == "approve"
    assert "+    return a + b" in reviewer.calls[0].prompt  # the reviewer saw the diff
    assert reviewer.calls[0].read_only and reviewer.calls[0].tools == ""
    assert led.task("wf-r1-fix")["status"] == "awaiting_approval"  # nothing merged
    assert "return a - b" in (repo / "src" / "calc.py").read_text()


def test_later_authored_steps_build_on_earlier_ones(repo):
    cfg, led = make_config(repo)
    wf = Workflow.from_dict(
        {
            "name": "two-step",
            "version": "1.0.0",
            "steps": [
                {"id": "build", "type": "agent", "agent": "developer"},
                {"id": "tests", "type": "agent", "agent": "qa", "needs": ["build"]},
                {"id": "review", "type": "agent", "agent": "reviewer", "needs": ["tests"]},
            ],
        }
    )
    author = FakeAdapter(
        name="author",
        script=[FakeStep(writes=FIX), FakeStep(writes={"tests/test_calc.py": "def test_x():\n    pass\n"})],
    )
    reviewer = FakeAdapter(name="reviewer", script=[APPROVE])
    run = engine(cfg, led, {"author": author, "reviewer": reviewer}, "r2").start(wf, "r2", INPUTS)
    assert run.status == "done", run.results
    build, tests = run.results["build"]["output"], run.results["tests"]["output"]
    assert led.task("wf-r2-tests")["base_commit"] == build["commit"]
    files = sh(repo, "git", "diff", "--name-only", build["base"], tests["commit"]).split()
    assert files == ["src/calc.py", "tests/test_calc.py"]
    diff = reviewer.calls[0].prompt
    assert "src/calc.py" in diff and "tests/test_calc.py" in diff


def test_reviewer_is_never_the_author(repo):
    cfg, led = make_config(repo)
    cfg.routing["review"] = ["author"]  # the only reviewer candidate is the author
    author = FakeAdapter(name="author", script=[FakeStep(writes=FIX)])
    run = engine(cfg, led, {"author": author}).start(builtin("code-review"), "r3", {"request": "x"})
    assert run.status == "failed" and "nothing to review" in run.results["review"]["error"] + json.dumps(
        run.results["review"]
    )
    run2 = engine(cfg, led, {"author": author}, "r4").start(builtin("bug-fix"), "r4", INPUTS)
    assert run2.results["review"]["output"].get("error") or run2.results["review"]["error"]
    assert len(author.calls) == 1  # authored once, never asked to review its own work


def test_agent_steps_need_a_request_and_respect_the_step_limit(repo):
    cfg, led = make_config(repo)
    author = FakeAdapter(name="author", script=[FakeStep(writes=FIX)])
    run = engine(cfg, led, {"author": author}).start(builtin("bug-fix"), "r5", {})
    assert "request" in json.dumps(run.results["fix"])
    run = engine(cfg, led, {"author": author}, "r6", max_steps=0).start(builtin("bug-fix"), "r6", INPUTS)
    assert "limit" in json.dumps(run.results["fix"]) and author.calls == []


def test_cli_refuses_agent_steps_without_the_flag(repo):
    make_config(repo)
    with pytest.raises(SystemExit, match="--agents"):
        main(["-C", str(repo), "workflow", "run", "bug-fix", "--inputs", json.dumps(INPUTS)])
