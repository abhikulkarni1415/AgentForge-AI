"""Pins the names that the Nexora rebranding plan (docs/REBRANDING.md) says must keep working.

A failure here means a name changed without the migration path that the plan requires.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

from agentforge import config, handoff, mcp_server
from agentforge.cli import main

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "vscode-extension"


def test_python_dash_m_agentforge_still_works():
    out = subprocess.run(
        [sys.executable, "-m", "agentforge", "--version"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        timeout=60,
    )
    assert out.returncode == 0 and out.stdout.strip()


def test_console_script_and_distribution_name():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "agentforge-kernel"
    assert project["scripts"]["agentforge"] == "agentforge.cli:main"


def test_state_dir_and_disable_switch(repo, tmp_path):
    assert config.STATE_DIR == ".agentforge"
    main(["-C", str(repo), "enable"])
    assert (repo / ".agentforge" / "ledger.sqlite3").exists()
    task = tmp_path / "t.toml"
    task.write_text('[task]\nid = "x"\nobjective = "y"\nacceptance = ["true"]\n')
    os.environ["AGENTFORGE_DISABLED"] = "1"
    try:
        main(["-C", str(repo), "run", str(task)])
        raise AssertionError("AGENTFORGE_DISABLED=1 did not switch the Kernel off")
    except SystemExit as exc:
        assert "AGENTFORGE_DISABLED" in str(exc)
    finally:
        del os.environ["AGENTFORGE_DISABLED"]


def test_handoff_markers():
    assert handoff.BEGIN.startswith("<!-- agentforge:begin ")
    assert handoff.END == "<!-- agentforge:end -->"


def test_mcp_server_and_tool_names():
    assert mcp_server.SERVER_INFO["name"] == "agentforge"
    # M1/M2 tool names stay exactly as they were; M3 only adds the two read-only knowledge tools and M5 the
    # cancel tool.
    assert sorted(t["name"] for t in mcp_server.TOOLS) == [
        "agentforge_cancel",
        "agentforge_graph_query",
        "agentforge_handoff_search",
        "agentforge_impact",
        "agentforge_log",
        "agentforge_plan",
        "agentforge_repos",
        "agentforge_resume",
        "agentforge_run",
        "agentforge_status",
    ]


def test_mcp_client_config_key(repo, capsys):
    main(["-C", str(repo), "mcp", "config"])
    out = capsys.readouterr().out
    assert '"agentforge": {' in out and "[mcp_servers.agentforge]" in out


def test_extension_identity_commands_and_settings():
    pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
    assert (pkg["name"], pkg["publisher"]) == ("agentforge-kernel", "agentforge")
    commands = {c["command"] for c in pkg["contributes"]["commands"]}
    for name in (
        "openChat",
        "addSelection",
        "addProvider",
        "showUsage",
        "toggle",
        "initWorkspace",
        "ask",
        "runTask",
        "resume",
        "refresh",
        "showTask",
        "openWorktree",
        "doctor",
        "setupMcp",
    ):
        assert f"agentforge.{name}" in commands
    configuration = pkg["contributes"]["configuration"]
    sections = configuration if isinstance(configuration, list) else [configuration]
    settings = {key for section in sections for key in section["properties"]}
    assert {"agentforge.pythonPath", "agentforge.refreshSeconds"} <= settings


def test_extension_stored_state_keys():
    chat = (EXT / "chatView.js").read_text(encoding="utf-8")
    assert '"agentforge.keyEnvs"' in chat
    assert "`agentforge.key.${" in chat
    assert '"agentforge.chat"' in chat


def test_plan_is_documented_and_not_implemented():
    doc = (ROOT / "docs" / "REBRANDING.md").read_text(encoding="utf-8")
    assert "Nothing is renamed yet" in doc
    assert "docs/REBRANDING.md" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert not (ROOT / "src" / "nexora").exists()


def test_benchmark_report_is_linked_and_states_the_rule():
    doc = (ROOT / "docs" / "BENCHMARK.md").read_text(encoding="utf-8")
    assert "under the 100 ms limit" in doc
    assert "## Not measured" in doc
    assert "docs/BENCHMARK.md" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_m1_acceptance_and_m2_handoff_are_linked():
    acceptance = (ROOT / "docs" / "M1_ACCEPTANCE.md").read_text(encoding="utf-8")
    handoff = (ROOT / "docs" / "M2_HANDOFF.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/M1_ACCEPTANCE.md" in readme
    assert "docs/M2_HANDOFF.md" in readme
    assert "FreeLLMAPI" in acceptance and "Open" in acceptance
    assert "M2_HANDOFF.md" in acceptance
    assert "## Known limitations" in handoff
