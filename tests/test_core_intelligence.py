import json
import sys
from contextlib import closing
from pathlib import Path

import pytest
from conftest import make_config, sh
from test_runner import APPROVE, FIX, spec

from agentforge import __file__ as package_file
from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.cli import main
from agentforge.graph_extract import update_graph
from agentforge.ledger import Ledger
from agentforge.memory import Memory
from agentforge.runner import Runner
from agentforge.skill_engine import SkillEngine


def _event(ledger, task, name):
    row = ledger.db.execute(
        "SELECT data FROM events WHERE task_id=? AND type=? ORDER BY id DESC LIMIT 1", (task, name)
    ).fetchone()
    return json.loads(row[0])


def test_external_plugin_manifest_runs_after_activation_and_restores_version(repo, capsys):
    from agentforge.plugins import active_plugins

    cfg, ledger = make_config(repo)
    ledger.close()
    source = repo / "orbit.json"
    manifest = {
        "id": "orbit",
        "version": "1.0.0",
        "name": "Orbit",
        "core": ">=0.4.0,<2.0.0",
        "skills": [{"name": "orbit-symbol", "description": "Check a symbol", "instructions": "Verify its definition."}],
        "agents": [
            {
                "id": "orbit-reader",
                "role": "Symbol Reader",
                "objective": "Inspect a symbol.",
                "capabilities": ["symbol-reading"],
            }
        ],
        "workflows": [
            {
                "name": "orbit-check",
                "domain": "orbit",
                "steps": [
                    {"id": "lookup", "type": "tool", "tool": "impact", "params": {"target": "src/calc.py"}},
                ],
            }
        ],
    }

    def write():
        source.write_text(json.dumps(manifest), encoding="utf-8")

    def call(*args, status=0):
        assert main(["-C", str(repo), *args]) == status
        return capsys.readouterr().out

    write()
    call("plugins", "register", "--manifest", source.name, "--yes")
    assert not any(p.id == "orbit" for p in active_plugins(cfg))
    call("plugins", "enable", "orbit", "--yes")
    assert "orbit-reader" in call("agents", "list")
    assert "orbit-symbol" in call("skills", "list")
    result = json.loads(
        call("workflow", "run", "orbit-check", "--run-id", "orbit-check-local", "--inputs", '{"target":"src/calc.py"}')
    )
    assert result["status"] == "done"
    assert "skipped" not in result["results"]["lookup"]["output"]
    manifest["version"] = "2.0.0"
    write()
    call("plugins", "install", "--manifest", source.name, "--yes")
    manifest["name"] = "Replaced in place"
    write()
    with pytest.raises(SystemExit, match="changed manifest requires a new version"):
        call("plugins", "install", "--manifest", source.name, "--yes")
    assert next(p for p in active_plugins(cfg) if p.id == "orbit").version == "2.0.0"
    call("plugins", "rollback", "orbit", "--yes")
    source.unlink()
    assert next(p for p in active_plugins(cfg) if p.id == "orbit").version == "1.0.0"
    call("plugins", "disable", "orbit", "--yes")
    assert "orbit-check" not in call("workflow", "list")
    manifest["skills"][0]["tools"] = ["edit"]
    write()
    with pytest.raises(SystemExit, match="external skills must be bounded and read-only"):
        call("plugins", "install", "--manifest", source.name, "--yes")


def test_connected_project_reuses_graph_and_invalidates_verified_memory(repo, capsys):
    assert main(["-C", str(repo), "enable"]) == 0
    (repo / "src/report.py").write_text("from calc import add\n\ndef total():\n    return add(2, 3)\n")
    sh(repo, "git", "add", "src/report.py")
    sh(repo, "git", "commit", "-qm", "Add a caller")
    cfg, ledger = make_config(repo, "\n[m2]\nenabled=true\n\n[m3]\nenabled=true\n")
    skill = repo / "arithmetic.md"
    skill.write_text(
        "---\nname: arithmetic\ndescription: Check a caller\ntriggers: arithmetic\ntools: edit\n---\n"
        "Check the return value at the caller boundary.\n"
    )
    assert main(["-C", str(repo), "/skills", "import", skill.name]) == 0
    imported = SkillEngine(cfg.state_dir).skills["arithmetic"]
    assert imported.status == "disabled" and imported.tools == ["read"]
    assert main(["-C", str(repo), "/skills", "enable", imported.name]) == 0
    skill.unlink()
    first = spec(id="cold", objective="Fix arithmetic in calc.py add and check report.py total")
    author = FakeAdapter(script=[FakeStep(writes=FIX)])
    assert Runner(cfg, ledger, {"author": author, "reviewer": FakeAdapter(script=[APPROVE])}).run(first).status == (
        "awaiting_approval"
    )
    cold = _event(ledger, "cold", "task.context")
    assert cold["graph"]["changed"] >= 3
    assert {"src/calc.py", "src/report.py"} <= set(cold["dependencies"])
    assert "arithmetic" in cold["skills"]
    assert "Check the return value at the caller boundary." in author.calls[0].prompt
    assert "CALLS" in author.calls[0].prompt or "IMPORTS" in author.calls[0].prompt
    assert len(author.calls) == 1
    assert _event(ledger, "cold", "agent.decision")["agent"] == "developer"
    assert _event(ledger, "cold", "route.decision")["explanation"]

    with closing(Ledger(cfg.db_path)) as reopened:
        second = spec(id="warm", objective="Follow up on arithmetic in calc.py add and report.py total")
        followup = FakeAdapter(script=[FakeStep(writes=FIX)])
        status = Runner(cfg, reopened, {"author": followup, "reviewer": FakeAdapter(script=[APPROVE])}).run(second)
        assert status.status == "awaiting_approval", status.detail
        warm = _event(reopened, "warm", "task.context")
        assert warm["index"]["added"] == warm["index"]["modified"] == 0
        assert warm["graph"]["changed"] == warm["graph"]["commits"] == 0
        assert "acceptance gates passed" in followup.calls[0].prompt
        assert len(followup.calls) == 1
        memory = Memory(reopened, repo)
        assert memory.recall("arithmetic")
        path = repo / "src/report.py"
        path.write_text(path.read_text() + "\n# refresh this dependency\n")
        assert update_graph(cfg)["graph"]["changed"] == 1
        assert memory.recall("arithmetic") == []
    assert "a - b" in (repo / "src/calc.py").read_text()
    capsys.readouterr()


def test_local_slash_mcp_and_plugin_execute_without_a_model(repo, capsys, monkeypatch):
    def forbid_provider(*args, **kwargs):
        pytest.fail("a local command attempted to invoke a provider")

    monkeypatch.setattr(FakeAdapter, "run", forbid_provider)
    _, ledger = make_config(repo, '\n[connectors.local-docs]\nroot = "notes"\n')
    notes = repo / "notes"
    notes.mkdir()
    (notes / "market.md").write_text("Revenue grew 12% in 2025.\n")

    def call(*args, expected=0):
        assert main(["-C", str(repo), *args]) == expected
        return capsys.readouterr().out

    entry = {
        "command": [sys.executable, "-m", "agentforge", "-C", str(repo), "mcp", "serve"],
        "env": ["PYTHONPATH"],
        "allow_tools": ["agentforge_repos"],
        "timeout_s": 10,
    }
    monkeypatch.setenv("PYTHONPATH", str(Path(package_file).resolve().parents[1]))
    call("/mcp", "register", "local", "--yes", "--args", json.dumps(entry))
    assert json.loads(call("/mcp", "health", "local", "--json"))["ok"]
    assert any(
        t["name"] == "agentforge_repos" and t["allowed"] for t in json.loads(call("/mcp", "tools", "local", "--json"))
    )
    assert "Single repository" in call("/mcp", "call", "local", "agentforge_repos")
    missing = {**entry, "command": [str(repo / "missing-executable")]}
    call("/mcp", "register", "local", "--yes", "--args", json.dumps(missing), expected=1)
    guarded = {
        **entry,
        "command": [
            sys.executable,
            "-c",
            "import os, runpy; assert os.environ.get('NEXORA_TEST_MCP_AUTH') == 'fixture-marker'; "
            "runpy.run_module('agentforge', run_name='__main__')",
            "-C",
            str(repo),
            "mcp",
            "serve",
        ],
    }
    monkeypatch.setenv("NEXORA_TEST_MCP_AUTH", "fixture-marker")
    call("/mcp", "register", "local", "--yes", "--args", json.dumps(guarded), expected=1)
    assert "Single repository" in call("/mcp", "call", "local", "agentforge_repos")
    guarded["env"] = [*entry["env"], "NEXORA_TEST_MCP_AUTH"]
    call("/mcp", "register", "local", "--yes", "--args", json.dumps(guarded))
    assert "Single repository" in call("/mcp", "call", "local", "agentforge_repos")
    monkeypatch.delenv("NEXORA_TEST_MCP_AUTH")
    call("/mcp", "health", "local", expected=1)
    call("/mcp", "rollback", "local", "--yes")
    assert "Single repository" in call("/mcp", "call", "local", "agentforge_repos")
    call("/mcp", "disable", "local", "--yes")
    call("/mcp", "health", "local", expected=1)
    call("/mcp", "rollback", "local", "--yes")
    workflow = repo / "probe.json"
    workflow.write_text(
        json.dumps(
            {
                "name": "probe",
                "version": "1.0.0",
                "steps": [
                    {
                        "id": "probe",
                        "type": "tool",
                        "tool": "mcp.call",
                        "params": {"server": "local", "tool": "agentforge_repos"},
                    }
                ],
            }
        )
    )
    assert "Single repository" in call("workflow", "run", workflow.name, "--run-id", "probe")

    call("/plugins", "register", "research", "--yes")
    assert json.loads(call("/plugins", "health", "research"))[0]["ok"]
    assert "Revenue grew 12% in 2025. [market.md:1]" in call("workflow", "run", "research-brief", "--run-id", "brief")
    call("/plugins", "disable", "research", "--yes")
    with pytest.raises(SystemExit, match="unknown workflow"):
        call("workflow", "run", "research-brief", "--run-id", "disabled")
    call("/plugins", "rollback", "research", "--yes")
    assert "Revenue grew 12% in 2025. [market.md:1]" in call("workflow", "run", "research-brief", "--run-id", "again")

    for command in (
        "/mcp",
        "/plugins",
        "/skills",
        "/agents",
        "/models",
        "/context",
        "/memory",
        "/knowledge",
        "/usage",
        "/diagnostics",
    ):
        assert call(command)
    assert call("/compact", "--key", "audit", "--objective", "Verify project state")
    assert "Verify project state" in call("/resume", "--key", "audit")
    assert ledger.db.execute("SELECT COUNT(*) FROM usage").fetchone()[0] == 0
