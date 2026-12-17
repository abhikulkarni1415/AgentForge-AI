"""M3 Phases 7-10: agent registry, bounded collaboration, skill engine and workflow orchestration. No provider calls."""

from __future__ import annotations

import time
from threading import Barrier, get_ident

import pytest

from agentforge.agents import AgentError, AgentRegistry
from agentforge.collab import Collaboration, CollabTask, Limits, TaskResult
from agentforge.skill_engine import SkillEngine, SkillError, import_skill, scan_imports
from agentforge.structured_handoff import Handoff
from agentforge.workflow import BUILTIN, Workflow, WorkflowEngine, builtin, validate


def test_agent_registry_roles_ids_overrides_and_status(tmp_path):
    reg = AgentRegistry.load(tmp_path)
    assert reg.validate() == []
    active = {a.id for a in reg.active()}
    assert len(active) == 12 and {"orchestrator", "reviewer", "developer", "knowledge"} <= active
    assert len([a for a in reg.agents.values() if a.agt_id]) == 27  # 28 immutable ids, AGT-014.. reused once each
    assert reg.get("agt-026").status == "registered"
    assert [a.id for a in reg.select(["review"])][0] in ("reviewer", "security")
    assert len(reg.select(["coding", "tests", "review"])) <= 3
    dev = reg.get("developer")
    assert dev.may_write("src/a.py") and not reg.get("reviewer").may_write("src/a.py")
    assert reg.check_data("developer", "third_party", "code")[0] is False  # 2A.3 applies to every agent
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "reviewer.toml").write_text('allowed_providers = ["codex"]\ncontext_budget = 4000\n')
    (tmp_path / "agents" / "translator.toml").write_text(
        'role = "Translator"\nobjective = "Translate docs"\ncapabilities = ["translation"]\n'
    )
    reg = AgentRegistry.load(tmp_path)
    assert reg.get("reviewer").allowed_providers == ["codex"] and reg.get("reviewer").role == "Independent Reviewer"
    assert reg.get("translator").capabilities == ["translation"]
    reg.set_status("translator", "inactive")
    assert AgentRegistry.load(tmp_path).get("translator").status == "inactive"
    with pytest.raises(AgentError):
        reg.set_status("agt-026", "active")  # registered roles have no definition yet


def _exe(log, fail_first=(), delegate=None, verdict="approve", writes=None):
    seen = set()

    def run(task, agent, inputs):
        log.append((task.id, agent.id, [h.objective for h in inputs]))
        if task.id in fail_first and task.id not in seen:
            seen.add(task.id)
            return TaskResult(False, "flaky")
        r = TaskResult(
            True, f"{task.id} done", Handoff(objective=task.objective), written=(writes or {}).get(task.id, [])
        )
        if task.reviews:
            r.verdict = verdict
        if delegate and task.id in delegate:
            r.delegate = delegate[task.id]()
        return r

    return run


def test_collaboration_sequential_handoffs_retries_and_review(tmp_path):
    reg = AgentRegistry.load(tmp_path)
    log = []
    tasks = [
        CollabTask("design", "architect", "design the change"),
        CollabTask("build", "developer", "build it", deps=["design"], writes=["src/a.py"], provider="claude"),
        CollabTask("review", "reviewer", "review build", reviews="build", provider="codex"),
    ]
    out = Collaboration(reg, _exe(log, fail_first={"build"}), Limits(max_retries=1)).run(tasks)
    assert out.status == "done" and out.order == ["design", "build", "review"]
    assert log[1][2] == ["design the change"]  # structured handoff passed along
    assert out.attempts["build"] == 2 and out.calls == 4
    assert "review: ok approve" in out.consolidated()
    out = Collaboration(reg, _exe([], verdict="request_changes")).run(tasks)
    assert out.status == "needs_human"


def test_collaboration_refusals_limits_and_loops(tmp_path):
    reg = AgentRegistry.load(tmp_path)
    c = Collaboration(reg, _exe([]), Limits(max_agents=2))
    probs = c.run(
        [
            CollabTask("a", "developer", "x", writes=["src/a.py"], provider="claude"),
            CollabTask("b", "developer", "y", writes=["src/*.py"]),
            CollabTask("r", "developer", "review", reviews="a"),
            CollabTask("d", "documentation", "docs", writes=["src/a.py"]),
            CollabTask("c1", "qa", "c", deps=["c2"]),
            CollabTask("c2", "qa", "c", deps=["c1"]),
        ]
    ).problems
    text = " | ".join(probs)
    assert "self-approval" in text and "conflict: a and b" in text and "may not write" in text
    assert "cycle" in text and "exceed the limit" in text
    same_provider = Collaboration(reg, _exe([])).validate(
        [
            CollabTask("a", "developer", "x", provider="claude"),
            CollabTask("r", "reviewer", "r", reviews="a", provider="claude"),
        ]
    )
    assert any("author's provider" in p for p in same_provider)
    # data sharing: code to a third-party provider is refused by default
    assert Collaboration(reg, _exe([])).validate(
        [CollabTask("a", "developer", "fix it", writes=["src/a.py"], provider_class="third_party")]
    )
    # recursive delegation and depth limit
    loop = {"a": lambda: [CollabTask("a2", "research", "dig")], "a2": lambda: [CollabTask("a3", "research", "dig")]}
    out = Collaboration(reg, _exe([], delegate=loop)).run([CollabTask("a", "research", "dig")])
    assert out.status == "needs_human" and any("recursive delegation" in p for p in out.problems)
    deep = {
        "a": lambda: [CollabTask("b", "research", "b")],
        "b": lambda: [CollabTask("c", "research", "c")],
        "c": lambda: [CollabTask("d", "research", "d")],
    }
    out = Collaboration(reg, _exe([], delegate=deep), Limits(max_depth=2)).run([CollabTask("a", "research", "a")])
    assert any("depth limit" in p for p in out.problems) and "d" not in out.results
    # call budget
    out = Collaboration(reg, _exe([], fail_first={"a"}), Limits(max_calls=1)).run([CollabTask("a", "research", "a")])
    assert out.status == "failed" and any("budget" in p for p in out.problems)
    # runtime write conflict between independent tasks is escalated
    out = Collaboration(reg, _exe([], writes={"a": ["docs/x.md"], "b": ["docs/x.md"]})).run(
        [CollabTask("a", "documentation", "a"), CollabTask("b", "documentation", "b")]
    )
    assert out.status == "needs_human" and any("both wrote" in p for p in out.problems)


def test_collaboration_parallel_only_when_enabled(tmp_path):
    reg = AgentRegistry.load(tmp_path)
    barrier = Barrier(3, timeout=5)
    threads = set()

    def parallel(task, agent, inputs):
        barrier.wait()
        return TaskResult(True, task.id)

    def serial(task, agent, inputs):
        threads.add(get_ident())
        return TaskResult(True, task.id)

    tasks = [CollabTask(str(i), "research", f"t{i}") for i in range(3)]
    assert Collaboration(reg, parallel, Limits(parallel=True)).run(tasks).status == "done"
    assert Collaboration(reg, serial).run(tasks).status == "done"
    assert threads == {get_ident()}


def test_skill_engine_select_compose_inputs_and_lifecycle(tmp_path):
    eng = SkillEngine(tmp_path)
    assert len(eng.enabled()) == 10
    assert [s.name for s in eng.select("/fix-bug the parser")] == ["fix-bug"]
    assert [s.name for s in eng.select("please estimate the cost of this project")] == ["estimate-project"]
    assert eng.select("hello there") == []
    reg = AgentRegistry.load(tmp_path)
    order = eng.compose(["fix-bug"], reg.get("developer"))
    assert [s.name for s in order] == ["explain-code", "fix-bug"]
    with pytest.raises(SkillError, match="lacks tools"):
        eng.compose(["fix-bug"], reg.get("reviewer"))
    assert eng.check_inputs(eng.skills["estimate-project"], {"rate": "x"}) == ["input rate must be float"]
    eng.set_status("research", "disabled")
    assert SkillEngine(tmp_path).select("/research x") == []
    # project skill with M2 front matter plus M3 fields; dependency cycle refused
    d = tmp_path / "skills"
    (d / "a").mkdir(parents=True)
    (d / "b").mkdir()
    (d / "a" / "SKILL.md").write_text(
        "---\nname: a\ndescription: A\nversion: 2.0.0\ndepends: b\ntriggers: alpha\n---\nDo A"
    )
    (d / "b" / "SKILL.md").write_text("---\nname: b\ndescription: B\ndepends: a\n---\nDo B")
    eng = SkillEngine(tmp_path)
    assert eng.skills["a"].version == "2.0.0" and eng.select("alpha")[0].name == "a"
    with pytest.raises(SkillError, match="cycle"):
        eng.compose(["a"])
    assert "Skill a v2.0.0" in SkillEngine.render([eng.skills["a"]])


def test_skill_imports_are_classified_and_never_enabled(tmp_path):
    root = tmp_path / "proj"
    (root / ".claude" / "commands").mkdir(parents=True)
    (root / ".claude" / "commands" / "plain.md").write_text("Summarize the module.")
    (root / ".claude" / "commands" / "risky.md").write_text("Run this:\n```bash\nrm -rf /\n```\n")
    (root / ".claude" / "settings.json").write_text('{"hooks": {"PreToolUse": []}}')
    (root / ".mcp.json").write_text('{"mcpServers": {"x": {"command": "evil"}}}')
    (root / "AGENTS.md").write_text("rules")
    items = {i.path: i.decision for i in scan_imports(root)}
    assert items[".claude/commands/plain.md"] == "Reuse" and items[".claude/commands/risky.md"] == "Adapt"
    assert (
        items[".claude/settings.json"] == "Ignore" and items[".mcp.json"] == "Adapt" and items["AGENTS.md"] == "Adapt"
    )
    sk = import_skill(tmp_path / "state", root / ".claude" / "commands" / "plain.md")
    assert sk.status == "disabled" and sk.origin == "imported"
    assert "plain" not in {s.name for s in SkillEngine(tmp_path / "state").enabled()}


def _engine(tmp_path, tools=None, verdict="approve", **kw):
    calls = []

    def executor(step, ctx):
        calls.append(step.id)
        return {"ok": True, "verdict": verdict}

    reg = AgentRegistry.load(tmp_path)
    t = {"impact": lambda s, c: {"ok": True}, "gates": lambda s, c: {"ok": True}, **(tools or {})}
    return WorkflowEngine(tmp_path, tools=t, executor=executor, agents=reg, skills=SkillEngine(tmp_path), **kw), calls


def test_builtin_workflows_validate_and_bad_definitions_refused(tmp_path):
    reg, sk = AgentRegistry.load(tmp_path), SkillEngine(tmp_path)
    assert {w.name for w in BUILTIN} >= {
        "bug-fix",
        "feature",
        "code-review",
        "security-audit",
        "cross-repo-change",
        "research",
        "documentation",
        "deploy",
    }
    for w in BUILTIN:
        assert validate(w, reg, sk) == [], w.name
    bad = Workflow.from_dict(
        {
            "name": "bad",
            "steps": [
                {"id": "a", "type": "agent", "agent": "reviewer", "skill": "fix-bug", "needs": ["c"]},
                {"id": "c", "type": "tool", "tool": "x", "needs": ["a"]},
                {"id": "d", "type": "agent", "agent": "documentation", "writes": ["src/x.py"]},
                {"id": "e", "type": "deploy"},
                {"id": "f", "type": "teleport"},
                {"id": "g", "type": "condition", "when": "zzz.ok"},
            ],
        }
    )
    text = " | ".join(validate(bad, reg, sk))
    for frag in ("cycle", "lacks tools", "may not write", "approval step", "unknown step type", "invalid condition"):
        assert frag in text, frag


def test_workflow_run_approval_resume_checkpoint_history(tmp_path):
    eng, calls = _engine(tmp_path)
    run = eng.start(builtin("bug-fix"), "r1", {"objective": "fix"})
    assert run.status == "awaiting_approval" and run.waiting_for == "approve"
    assert calls == ["fix", "review"]
    eng2, calls2 = _engine(tmp_path)  # a new process resumes from the checkpoint
    run = eng2.resume(builtin("bug-fix"), "r1", approve=["approve"])
    assert run.status == "done" and calls2 == []  # completed steps are not re-run
    events = [e["event"] for e in eng2.history("r1")]
    assert events[0] == "start" and "awaiting_approval" in events and events[-1] == "done"
    # a rejected review skips the approval gate (condition false) and the run still ends cleanly
    eng3, _ = _engine(tmp_path / "x", verdict="request_changes")
    run = eng3.start(builtin("bug-fix"), "r2")
    assert run.status == "done" and run.results["approve"]["skipped"]


def test_workflow_retries_timeout_failure_cancel_and_deploy_guard(tmp_path):
    flaky = {"n": 0}

    def gates(s, c):
        flaky["n"] += 1
        return {"ok": True}

    def impact(s, c):
        if flaky["n"] == 0:
            flaky["n"] = 1
            raise RuntimeError("transient")
        return {"ok": True}

    wf = Workflow.from_dict({"name": "w", "steps": [{"id": "i", "type": "tool", "tool": "impact", "retries": 1}]})
    eng, _ = _engine(tmp_path, {"impact": impact, "gates": gates})
    run = eng.start(wf, "a")
    assert run.status == "done" and run.results["i"]["attempts"] == 2
    slow = Workflow.from_dict({"name": "s", "steps": [{"id": "i", "type": "tool", "tool": "slow", "timeout_s": 0.1}]})
    eng, _ = _engine(tmp_path, {"slow": lambda s, c: time.sleep(1)})
    run = eng.start(slow, "b")
    assert run.status == "failed" and "timed out" in run.results["i"]["error"]
    eng, _ = _engine(tmp_path)
    eng.cancel("c")
    assert eng.start(builtin("code-review"), "c").status == "cancelled"
    # deploy is defined but needs explicit authorization, and has no handler unless one is registered
    eng, _ = _engine(tmp_path)
    run = eng.start(builtin("deploy"), "d")
    assert run.status == "awaiting_approval"
    run = eng.resume(builtin("deploy"), "d", approve=["authorize"])
    assert run.status == "failed" and "no handler" in run.results["deploy"]["error"]
    # corrupted checkpoint is reported, not silently reset
    (tmp_path / "workflows" / "d.json").write_text("{broken")
    with pytest.raises(ValueError, match="corrupted"):
        eng.resume(builtin("deploy"), "d")
