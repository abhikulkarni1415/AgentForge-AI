"""M5 Batch 3: artifact engine core. XML, SVG, YAML, Mermaid and ZIP files, a registry of every artifact, and new
versions of existing files with --replace."""

import io
import json
import zipfile

import pytest
from conftest import make_config, sh

from agentforge import artifact as A
from agentforge.apply import apply_task
from agentforge.cli import main

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10"/></svg>\n'


def _show(repo, res, path):
    return sh(repo, "git", "show", f"{res.branch}:{path}")


@pytest.mark.parametrize(
    "rel, content",
    [
        ("data/feed.xml", '<?xml version="1.0"?>\n<feed><item id="1">a &amp; b</item></feed>\n'),
        ("img/logo.svg", SVG),
        ("conf/app.yaml", "name: demo\nitems:\n  - a\n  - b\n"),
        ("docs/flow.mmd", "%% overview\nflowchart TD\n  A[Start] --> B[End]\n"),
    ],
)
def test_new_text_formats_are_validated_and_committed(repo, rel, content):
    cfg, led = make_config(repo)
    res = A.write(cfg, led, rel, content)
    assert res.ok and res.version == 1
    assert _show(repo, res, rel) == content
    if rel.endswith(".mmd"):
        assert res.validation == "basic"


@pytest.mark.parametrize(
    "rel, content, why",
    [
        ("a.xml", "<a><b></a>", "not well-formed"),
        ("b.xml", '<!DOCTYPE x [<!ENTITY e "boom">]><x>&e;</x>', "DTD"),
        ("c.svg", "<html/>", "root element"),
        ("d.svg", SVG.replace("<rect", '<rect onclick="alert(1)"'), "active content"),
        ("e.svg", SVG.replace("<rect", "<script>alert(1)</script><rect"), "<script>"),
        ("f.svg", SVG.replace("<rect", '<a href="javascript:alert(1)"/><rect'), "active content"),
        ("g.yaml", "a:\n\t- b\n", "tab|not valid YAML"),
        ("h.yaml", "x: !!python/object/apply:os.system ['id']\n", "Python|not valid YAML"),
        ("i.mmd", "hello world\n", "diagram type"),
    ],
)
def test_invalid_or_unsafe_content_is_refused(repo, rel, content, why):
    cfg, led = make_config(repo)
    with pytest.raises(A.ArtifactError, match=why):
        A.write(cfg, led, rel, content)
    assert sh(repo, "git", "branch", "--list", "agentforge/*") == ""


def test_svg_scripts_need_the_project_opt_in(repo):
    cfg, led = make_config(repo, "\n[artifact]\nallow_html_scripts = true\n")
    assert A.write(cfg, led, "x.svg", SVG.replace("<rect", '<rect onclick="go()"')).ok


def test_zip_of_tracked_files_is_deterministic_and_read_back(repo):
    cfg, led = make_config(repo)
    (repo / "secret.env").write_text("TOKEN=untracked\n")  # untracked: never packed
    data1, members = A.build_zip(repo, ["src", "README.md", "secret.env"])
    data2, _ = A.build_zip(repo, ["README.md", "src"])
    assert members == ["README.md", "src/calc.py"] and data1 == data2
    res = A.write(cfg, led, "dist/source.zip", data1, "pack")
    assert res.ok and res.format == "zip"
    blob = sh(repo, "git", "cat-file", "-s", f"{res.branch}:dist/source.zip")
    assert int(blob) == len(data1)
    with zipfile.ZipFile(io.BytesIO(data1)) as zf:
        assert zf.read("src/calc.py").startswith(b"def add")


def test_zip_validation_refuses_unsafe_archives():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.txt", "x")
    assert "unsafe member path" in A.validate_bytes("zip", buf.getvalue())
    assert "not a valid zip" in A.validate_bytes("zip", b"PK\x03\x04broken")


def test_zip_paths_must_stay_in_the_project(repo):
    with pytest.raises(A.ArtifactError, match="relative"):
        A.build_zip(repo, ["../etc"])
    with pytest.raises(A.ArtifactError, match="tracked"):
        A.build_zip(repo, ["nothing-here"])


def test_generate_refuses_binary_formats(repo):
    cfg, led = make_config(repo)
    with pytest.raises(A.ArtifactError, match="not generated"):
        A.generate(cfg, led, {}, "x.zip", "anything")


def test_replace_makes_a_new_version_and_the_registry_keeps_both(repo):
    cfg, led = make_config(repo)
    first = A.write(cfg, led, "notes.md", "# v1\n")
    apply_task(repo, led, first.task_id, "owner")
    with pytest.raises(A.ArtifactError, match="--replace"):
        A.write(cfg, led, "notes.md", "# v2\n")
    second = A.write(cfg, led, "notes.md", "# v2\n", replace=True)
    assert second.version == 2 and _show(repo, second, "notes.md") == "# v2\n"
    rows = [r for r in A.registry(led) if r["path"] == "notes.md"]
    assert [r["version"] for r in rows] == [1, 2]
    with pytest.raises(A.ArtifactError, match="tracked regular file"):
        (repo / "loose.md").write_text("x\n")
        A.write(cfg, led, "loose.md", "y\n", replace=True)


def test_cli_zip_list_and_formats(repo, capsys):
    make_config(repo)
    assert main(["-C", str(repo), "artifact", "zip", "out/src.zip", "src", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["format"] == "zip"
    assert main(["-C", str(repo), "artifact", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[-1]["path"] == "out/src.zip" and rows[-1]["status"] == "awaiting_approval"
    assert main(["-C", str(repo), "artifact", "formats"]) == 0
    assert ".mmd (basic)" in capsys.readouterr().out


def test_yaml_without_pyyaml_gets_basic_checks(repo, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "yaml", None)  # as if PyYAML were not installed
    assert A.validation_level("yaml") == "basic"
    assert "tab" in A.validate("yaml", "a:\n\t- b\n")
    assert "Python object tag" in A.validate("yaml", "x: !!python/object:os.system\n")
    cfg, led = make_config(repo)
    res = A.write(cfg, led, "c.yml", "a: 1\n")
    assert res.validation == "basic"
    assert (
        "Validation is basic"
        in led.db.execute("SELECT body FROM handoffs WHERE task_id=?", (res.task_id,)).fetchone()[0]
    )


def test_secrets_inside_a_zip_are_caught(repo):
    cfg, led = make_config(repo)
    (repo / "conf.txt").write_text("aws AKIA" + "ABCDEFGHIJKLMNOP\n")
    sh(repo, "git", "add", "conf.txt")
    sh(repo, "git", "commit", "-qm", "conf")
    data, _ = A.build_zip(repo, ["conf.txt"])
    with pytest.raises(A.ArtifactError, match="secret"):
        A.write(cfg, led, "bundle.zip", data)
