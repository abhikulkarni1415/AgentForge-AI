import importlib.util
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parents[1] / "vscode-extension"
SRC = str(Path(__file__).resolve().parents[1] / "src")


def test_vsix_package_is_well_formed(tmp_path):
    spec = importlib.util.spec_from_file_location("build_vsix", EXT / "build_vsix.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = mod.build(tmp_path)
    pkg = json.loads((EXT / "package.json").read_text())
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        assert {"[Content_Types].xml", "extension.vsixmanifest", "extension/package.json"} <= names
        assert "extension/" + pkg["main"].removeprefix("./") in names
        root = ET.fromstring(z.read("extension.vsixmanifest"))
        ns = {"v": "http://schemas.microsoft.com/developer/vsx-schema/2011"}
        ident = root.find("v:Metadata/v:Identity", ns)
        assert ident.get("Id") == pkg["name"] and ident.get("Version") == pkg["version"]
        ET.fromstring(z.read("[Content_Types].xml"))


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_extension_unit_tests_with_mock_vscode():
    tests = sorted(str(p) for p in (EXT / "test").glob("*.test.js"))
    env = {**os.environ, "AGENTFORGE_PYTHON": sys.executable, "PYTHONPATH": SRC}
    proc = subprocess.run(
        ["node", "--test", "--test-reporter=tap", *tests], cwd=EXT, capture_output=True, text=True, env=env, timeout=120
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
    assert "# fail 0" in proc.stdout and "# skipped 0" in proc.stdout


def test_claude_speed_presets_set_chat_tools():
    # Fast and Balanced give Claude chat read-only tools; Thorough restores the full default set.
    src = (EXT / "chatView.js").read_text(encoding="utf-8")
    assert src.count('"--tools", "Read,Grep,Glob"') == 2
    assert src.count('"--tools", "default"') == 1
