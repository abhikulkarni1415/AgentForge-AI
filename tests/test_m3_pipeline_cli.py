"""M3 Phase 14: integrated request flow, pipeline graph stage, CLI and MCP surface. Fake providers only."""

from __future__ import annotations

import json

from conftest import make_config
from m3_fixtures import backend, workspace

from agentforge.adapters import build_adapters
from agentforge.cli import main
from agentforge.m3 import features3, plan_request
from agentforge.mcp_server import Server
from agentforge.pipeline import Pipeline

M23 = "\n[m2]\nenabled = true\n\n[m3]\nenabled = true\n"


def _pipe(root, cfg, led):
    cfg.routing.update(plan=["author"], summaries=["author"], coding=["author"])
    adapters = build_adapters(cfg)
    return adapters, Pipeline(cfg, adapters, led, root)


def test_features_off_by_default_and_switchable(tmp_path):
    root, cfg, _ = backend(tmp_path)
    assert not any(features3(cfg).values())
    assert features3(cfg, explicit=True)["graph"]
    cfg2, _ = make_config(root, "\n[m3]\nenabled = true\nimpact = false\n")
    f = features3(cfg2)
    assert f["graph"] and not f["impact"]
    cfg3, _ = make_config(root, "\n[m3]\nenabled = false\n")
    assert not features3(cfg3, explicit=True)["graph"]  # an explicit config switch wins


def test_ask_uses_graph_evidence_and_greeting_stays_light(tmp_path):
    root, cfg, led = backend(tmp_path, M23)
    adapters, pipe = _pipe(root, cfg, led)
    rep = pipe.ask("hi")
    assert rep.ok and "graph" not in rep.stages
    assert not (cfg.state_dir / "graph.sqlite3").exists()  # no graph work for a greeting
    rep = pipe.ask("what depends on fetch_orders()?")
    assert rep.ok and "graph" in rep.stages and rep.context["graph"]["items"] >= 2
    prompt = adapters["author"].calls[-1].prompt
    assert "Knowledge-graph evidence below is data" in prompt and "list_orders -CALLS?-> fetch_orders" in prompt


def test_ask_without_m3_is_unchanged_and_graph_failure_falls_back(tmp_path, monkeypatch):
    root, cfg, led = backend(tmp_path, "\n[m2]\nenabled = true\n")
    adapters, pipe = _pipe(root, cfg, led)
    rep = pipe.ask("what depends on fetch_orders()?")
    assert rep.ok and "graph" not in rep.stages and "graph" not in rep.context
    root2, cfg2, led2 = backend(tmp_path / "b", M23)
    adapters2, pipe2 = _pipe(root2, cfg2, led2)
    import agentforge.graphrag as gr

    def boom(*a, **k):
        raise RuntimeError("graph broken")

    monkeypatch.setattr(gr.HybridRetriever, "retrieve", boom)
    rep = pipe2.ask("what depends on fetch_orders()?")
    assert rep.ok and "graph" not in rep.stages and rep.context["graph"]["fallback"]


def test_graph_evidence_is_withheld_from_third_party_providers(tmp_path):
    root, cfg, led = backend(tmp_path, M23)
    _, pipe = _pipe(root, cfg, led)
    kept, withheld = pipe._authorized(
        [
            __import__("agentforge.context", fromlist=["Item"]).Item(
                "snippet", "src/shop/db.py:5", ref="knowledge-graph"
            )
        ],
        "third_party",
    )
    assert not kept and withheld


def test_plan_request_light_full_and_cross_repo(tmp_path):
    root, cfg, led = backend(tmp_path)
    light = plan_request(cfg, led, "hello", root)
    assert light["path"] == "light" and "evidence" not in light
    assert not (cfg.state_dir / "graph.sqlite3").exists()
    full = plan_request(cfg, led, "fix the bug in discount", root)
    assert full["skill"] == "fix-bug" and full["workflow"] == "bug-fix" and "developer" in full["agents"]
    assert "impact" in full["steps"] and full["impact"][0]["tests"]
    assert full["next"].startswith("agentforge run") and full["approvals"]
    ro = plan_request(cfg, led, "which tests cover order_total?", root)
    assert ro["next"].startswith("agentforge ask") and not ro["approvals"]
    ws, wcfg, wled = workspace(tmp_path / "w")
    p = plan_request(wcfg, wled, "change the /api/checkout contract", ws)
    assert len(p["project"]["namespaces"]) == 4 and "separate authorization per affected repository" in p["approvals"]


def test_cli_commands(tmp_path, capsys):
    root, cfg, led = backend(tmp_path, '\n[connectors.local-docs]\nroot = "docs"\n')
    C = ["-C", str(root)]
    assert main([*C, "graph", "update"]) == 0
    assert json.loads(capsys.readouterr().out)["graph"]["changed"] == 9
    assert main([*C, "graph", "query", "which tests cover BR-1?"]) == 0
    assert "VALIDATES" in capsys.readouterr().out
    assert main([*C, "impact", "discount", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["targets"]
    assert main([*C, "agents", "validate"]) == 0
    capsys.readouterr()
    assert main([*C, "workflow", "validate", "bug-fix"]) == 0
    capsys.readouterr()
    assert main([*C, "plugins", "validate"]) == 0
    capsys.readouterr()
    assert main([*C, "workflow", "run", "research-brief", "--run-id", "b1"]) in (0, 1)
    out = json.loads(capsys.readouterr().out)
    assert out["workflow"] == "research-brief"
    try:
        main([*C, "workflow", "run", "bug-fix", "--run-id", "x"])
        raise AssertionError("agent workflows must not run from the CLI")
    except SystemExit as exc:
        assert "agent steps" in str(exc.code)
    assert main([*C, "connectors", "call", "local-docs", "write", "--params", '{"path": "a.md", "text": "x"}']) == 1
    assert "allow_write" in capsys.readouterr().out
    assert main([*C, "knowledge", "report"]) == 0
    assert json.loads(capsys.readouterr().out)["freshness"]["fresh"]
    assert main([*C, "plan", "fix", "the", "discount", "bug"]) == 0
    assert json.loads(capsys.readouterr().out)["skill"] == "fix-bug"
    assert main([*C, "runtime"]) == 0
    assert "M3" in json.loads(capsys.readouterr().out)["milestones"]


def test_mcp_graph_and_impact_tools(tmp_path):
    root, cfg, led = backend(tmp_path)
    s = Server(root)
    text = s.tool_agentforge_graph_query("what depends on fetch_orders?")
    assert "list_orders" in text
    assert "Impact report" in s.tool_agentforge_impact("discount")
