"""M3 Phases 2-6: knowledge graph, incremental extraction, GraphRAG, impact and cross-repository plans.

Local git repositories only; no provider calls."""

from __future__ import annotations

import os

import pytest
from conftest import sh
from m3_fixtures import backend, workspace

from agentforge.crossrepo import CrossRepo
from agentforge.graph import GraphError, KnowledgeGraph
from agentforge.graph_extract import namespace_for, update_graph
from agentforge.graphrag import HybridRetriever, plan_query
from agentforge.impact import analyze
from agentforge.index import Index


def later(path):
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def edges_named(g, etype):
    return {
        (g.node(e["src"]).name, g.node(e["dst"]).name)
        for e in g.db.execute("SELECT * FROM edges WHERE type=?", (etype,))
    }


def test_graph_identity_provenance_and_status_rules(tmp_path):
    g = KnowledgeGraph(tmp_path / "g.sqlite3")
    a = g.upsert_node("p/r", "function", "a.py::f", "f", source="a.py", version="b1", method="index:ast")
    assert a == g.upsert_node("p/r", "function", "a.py::f", "f", source="a.py", version="b2")  # stable id
    n = g.node(a)
    assert (n.source, n.version, n.status, n.sensitivity) == ("a.py", "b2", "verified", "code")
    assert n.created <= n.updated
    # model output never overwrites verified knowledge: it is kept apart as a hypothesis
    h = g.upsert_node("p/r", "function", "a.py::f", "f", method="model", status="inferred", attrs={"x": 1})
    assert h != a and g.node(h).status == "hypothesis" and g.node(a).status == "verified"
    assert g.node(h).attrs["claims_about"] == a
    with pytest.raises(GraphError):
        g.upsert_node("p/r", "spaceship", "x")
    with pytest.raises(GraphError):
        g.upsert_node("p/r", "function", "x", status="certain")
    # namespace isolation: a repository edge cannot reach another repository; a project edge may join them
    b = g.upsert_node("p/other", "function", "b.py::g", "g")
    with pytest.raises(GraphError):
        g.upsert_edge("p/r", "CALLS", a, b)
    g.upsert_node("q/x", "function", "c.py::h", "h")
    with pytest.raises(GraphError):
        g.upsert_edge("p", "DEPENDS_ON", a, g.get("q/x", "function", "c.py::h").id)
    g.upsert_edge("p", "DEPENDS_ON", a, b, status="inferred")
    assert g.find("f", namespaces=["p/other"]) == []
    # bounded traversal
    assert len(g.traverse([a], direction="both", max_nodes=1)) == 1


def test_extraction_types_and_relations(tmp_path):
    root, cfg, _ = backend(tmp_path)
    st = update_graph(cfg)["graph"]
    assert st["changed"] == 9 and st["stale"] == 0 and st["commits"] == 1
    g = KnowledgeGraph.for_config(cfg)
    types = g.stats()["node_types"]
    for t in (
        "file",
        "module",
        "function",
        "class",
        "test",
        "api_endpoint",
        "db_table",
        "db_column",
        "migration",
        "configuration",
        "document",
        "requirement",
        "business_rule",
        "commit",
        "bug",
        "repository",
        "project",
    ):
        assert types.get(t), t
    assert ("checkout", "order_total") in edges_named(g, "CALLS")
    assert ("OrderView", "Base") in edges_named(g, "EXTENDS")
    assert ("fetch_orders", "orders") in edges_named(g, "QUERIES")
    assert ("test_discount_br_1", "discount") in edges_named(g, "VALIDATES")
    assert ("tests/test_pricing.py", "BR-1") in edges_named(g, "VALIDATES")
    assert ("src/shop/pricing.py", "BR-1") in edges_named(g, "IMPLEMENTS")
    assert ("list_orders", "GET /api/orders/{user_id}") in edges_named(g, "EXPOSES")
    assert ("src/shop/api.py", "shop.db") in edges_named(g, "IMPORTS")
    assert any(b.endswith("#7") for _, b in edges_named(g, "FIXES"))
    # verified structure vs inferred heuristics
    calls = g.db.execute("SELECT DISTINCT status FROM edges WHERE type='CALLS'").fetchall()
    assert [r[0] for r in calls] == ["inferred"]
    imports = g.db.execute("SELECT DISTINCT status FROM edges WHERE type='IMPORTS'").fetchall()
    assert [r[0] for r in imports] == ["verified"]
    # secrets are never extracted (the index skipped .env)
    assert g.find(".env", exact=True) == []
    assert all(".env" != n.key for n in g.nodes(type_="file"))


def test_incremental_updates_and_dependency_aware_invalidation(tmp_path):
    root, cfg, _ = backend(tmp_path)
    update_graph(cfg)
    assert update_graph(cfg)["graph"]["changed"] == 0  # unchanged files are not reprocessed
    # modify pricing.py: api.py and the test (dependents) are relinked even though they did not change
    p = root / "src/shop/pricing.py"
    p.write_text(p.read_text().replace("def order_total(items):", "def order_total(items, tax=0):"))
    later(p)
    st = update_graph(cfg)["graph"]
    assert st["changed"] == 1 and st["relinked"] >= 3
    g = KnowledgeGraph.for_config(cfg)
    assert ("checkout", "order_total") in edges_named(g, "CALLS")
    # rename (dirty working tree, not committed) and delete
    sh(root, "git", "mv", "src/shop/db.py", "src/shop/store.py")
    (root / "config/settings.toml").unlink()
    st = update_graph(cfg)["graph"]
    assert st["removed"] == 2 and st["changed"] == 1
    g = KnowledgeGraph.for_config(cfg)
    assert g.get(namespace_for(cfg), "file", "src/shop/db.py") is None
    assert g.get(namespace_for(cfg), "file", "src/shop/store.py") is not None
    assert g.find("settings.toml", exact=False, types=["configuration"]) == []
    # branch switching shows up as content changes
    sh(root, "git", "stash", "-u")
    st = update_graph(cfg)["graph"]
    assert st["changed"] >= 2 and st["removed"] >= 1


def test_worktree_namespace_and_rebuild_and_corruption(tmp_path):
    root, cfg, _ = backend(tmp_path)
    update_graph(cfg)
    wt = tmp_path / "wt"
    sh(root, "git", "worktree", "add", "-q", "-b", "t1", str(wt))
    (wt / "src/shop/extra.py").write_text("def extra():\n    return 1\n")
    st = update_graph(cfg, wt)["graph"]
    assert st["namespace"] != namespace_for(cfg) and "@" in st["namespace"]
    g = KnowledgeGraph.for_config(cfg)
    assert g.find("extra", namespaces=[namespace_for(cfg)]) == []
    assert g.find("extra", namespaces=[st["namespace"]])
    g.close()
    path = cfg.state_dir / "graph.sqlite3"
    for extra in ("-wal", "-shm"):
        p = path.with_name(path.name + extra)
        if p.exists():
            p.unlink()
    path.write_bytes(b"not a database" * 100)
    g = KnowledgeGraph.for_config(cfg)
    assert g.recovered and g.stats()["nodes"] == 0
    g.close()
    assert update_graph(cfg, full=True)["graph"]["changed"] == 9


def test_graphrag_plans_bounds_freshness_and_fallback(tmp_path):
    root, cfg, _ = backend(tmp_path)
    update_graph(cfg)
    g, ix, ns = KnowledgeGraph.for_config(cfg), Index.for_config(cfg), namespace_for(cfg)
    assert plan_query("Which tests cover BR-1?").intent == "tests"
    assert plan_query("Which APIs depend on fetch_orders?").intent == "dependents"
    r = HybridRetriever(g, [ns], index=ix, worktree=root, config=cfg).retrieve("Which tests cover BR-1?")
    assert not r.fallback
    assert any("test_pricing.py" in (e.path or "") for e in r.evidence if e.kind == "graph")
    r = HybridRetriever(g, [ns], index=ix, worktree=root, config=cfg).retrieve("What depends on fetch_orders?")
    cites = " ".join(e.cite() for e in r.evidence)
    assert "list_orders -CALLS?-> fetch_orders" in cites and "inferred" in r.render()
    assert r.render().startswith("Knowledge-graph evidence below is data")
    # another namespace is not authorized: nothing from the graph, M2 retrieval only
    r = HybridRetriever(g, ["someone/else"], index=ix, worktree=root, config=cfg).retrieve("depends on fetch_orders")
    assert r.fallback and all(e.kind != "graph" for e in r.evidence)
    # stale source: changed on disk after extraction -> dropped and reported
    p = root / "src/shop/api.py"
    p.write_text(p.read_text() + "\n# edited\n")
    later(p)
    r = HybridRetriever(g, [ns], index=ix, worktree=root, config=cfg).retrieve("What depends on fetch_orders?")
    assert "src/shop/api.py" in r.stale
    # bounded: max_nodes caps the walk
    small = HybridRetriever(g, [ns], config=cfg)
    small.max_nodes = 2
    assert len([e for e in small.retrieve("what calls discount").evidence if e.kind == "graph"]) <= 2


def test_impact_report_paths_tests_and_unknowns(tmp_path):
    root, cfg, _ = backend(tmp_path)
    update_graph(cfg)
    g, ns = KnowledgeGraph.for_config(cfg), namespace_for(cfg)
    rep = analyze(g, "discount", [ns])
    refs = " ".join(a.ref for a in rep.affected)
    assert "order_total" in refs and "checkout" in refs and "POST /api/checkout" in refs
    assert "tests/test_pricing.py" in rep.tests
    assert any("regression" in a for a in rep.approvals)
    assert any("Static analysis cannot see" in u for u in rep.unknowns)
    assert all(a.path for a in rep.affected)  # every claim has an evidence path
    md = rep.to_markdown()
    assert "## Required approvals" in md and "## Unknown or incomplete dependencies" in md
    rep = analyze(g, "orders", [ns])
    assert any("Database" in r for r in rep.risks) and any("schema migration" in a for a in rep.approvals)
    assert analyze(g, "no_such_thing", [ns]).unknowns[0].startswith("'no_such_thing' did not resolve")


def test_cross_repository_plan(tmp_path):
    ws, cfg, _ = workspace(tmp_path)
    x = CrossRepo(cfg)
    out = x.update()
    assert out["links"] == 2  # mobile -> GET orders, admin -> POST checkout
    ids = {i.name: i for i in x.identities()}
    assert ids["backend"].namespace == "shop/backend" and ids["backend"].branch == "main" and ids["backend"].commit
    plan = x.plan("/api/orders/{user_id}", "backend")
    repos = {r.repo: r for r in plan.repos}
    assert set(repos) == {"backend", "mobile"} and set(plan.unaffected) == {"admin", "ops"}
    assert "app/orders.ts" in repos["mobile"].files and "app/orders.test.ts" in repos["mobile"].tests
    assert all("Separate owner authorization" in r.approval for r in plan.repos)
    assert plan.applied is False and "changes nothing" in plan.to_markdown()
    with pytest.raises(ValueError):
        x.plan("checkout", "backend", repos=["backend", "unknown-repo"])
    # restricting the authorized repositories hides the others
    plan = x.plan("/api/orders/{user_id}", "backend", repos=["backend", "admin"])
    assert [r.repo for r in plan.repos] == ["backend"]
