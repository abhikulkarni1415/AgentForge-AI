"""M2 Phase 10: structured handoff and minimal skill loading."""

from __future__ import annotations

from agentforge.skills import discover, parse_skill, render, select
from agentforge.structured_handoff import Handoff


def test_handoff_roundtrip_caps_and_protected_lists():
    h = Handoff(
        objective="Fix add()",
        repo_state={"branch": "b", "head": "abc", "worktree": "/w", "dirty": True},
        acceptance=[f"criterion {i}" for i in range(20)],
        security=["never push without approval"],
        relevant=[f"src/f{i}.py:1-10" for i in range(20)],
        failed_attempts=["changed the sign"],
    )
    text = h.render(max_items=5)
    assert "criterion 19" in text  # acceptance criteria are never capped
    assert "src/f4.py" in text and "src/f5.py" not in text and "15 more" in text
    assert "uncommitted changes present" in text and "never push" in text
    assert Handoff.from_json(h.to_json()) == h


def test_security_critical_review_keeps_full_diff_and_lists():
    diff = "\n".join(f"+line {i}" for i in range(500))
    h = Handoff(objective="Review auth", relevant=[f"a{i}" for i in range(30)], security_critical=True, diff=diff)
    text = h.render(max_items=5)
    assert "+line 499" in text and "a29" in text and "not compressed" in text


def test_skill_selection_and_bounds(tmp_path):
    for name, meta in (
        ("tests", "triggers: test, pytest\npaths: tests/*"),
        ("docs", "triggers: readme, docs"),
        ("ps", "triggers: powershell"),
    ):
        d = tmp_path / "skills" / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: about {name}\n{meta}\n---\n" + "x" * 3000)
    skills = discover(tmp_path)
    assert [s.name for s in select(skills, "fix the failing pytest")] == ["tests"]
    assert [s.name for s in select(skills, "update something", paths=["tests/test_a.py"])] == ["tests"]
    assert select(skills, "hello") == []
    out = render(select(skills, "pytest docs"), max_chars=100)
    assert out.count("[skill truncated]") == 2
    assert parse_skill("no front matter", "fallback").name == "fallback"
