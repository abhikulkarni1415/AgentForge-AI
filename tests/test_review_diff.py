from conftest import make_config, sh

from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.reviewdiff import budget_diff, is_sensitive, skip_reason, split_diff
from agentforge.runner import Runner
from agentforge.spec import TaskSpec
from agentforge.workspace import Workspace

OK = 'python -c "pass"'
APPROVE = FakeStep(text='Looks right.\n{"verdict": "approve"}')


def section(path: str, lines: int, body: str = "x = 1") -> str:
    plus = "\n".join(f"+{body}  # {n}" for n in range(lines))
    return (
        f"diff --git a/{path} b/{path}\nnew file mode 100644\nindex 0000000..1111111\n"
        f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{lines} @@\n{plus}"
    )


def joined(*sections: str) -> str:
    return "\n".join(sections)


def test_small_diff_is_returned_whole():
    diff = section("src/a.py", 3)
    out = budget_diff(diff, "stat ignored")
    assert out == f"```diff\n{diff}\n```"
    assert "Not inlined" not in out and "stat ignored" not in out


def test_large_diff_has_note_stat_and_omission_list():
    diff = joined(
        section("src/a.py", 50),
        section("package-lock.json", 400),
        section("poetry.lock", 400),
        section("dist/app.min.js", 400),
        section("vendor/x.py", 400),
        section("src/huge.py", 2000),
    )
    out = budget_diff(diff, " 6 files changed", budget=5_000)
    assert out.startswith(f"This diff is {len(diff):,} characters")
    assert "Summary (git diff --stat):\n```\n 6 files changed\n```" in out
    assert "+++ b/src/a.py" in out
    assert "- package-lock.json (lock file; +400 -0 lines)" in out
    assert "- poetry.lock (lock file; +400 -0 lines)" in out
    assert "- dist/app.min.js (generated or vendored; +400 -0 lines)" in out
    assert "- vendor/x.py (generated or vendored; +400 -0 lines)" in out
    assert "- src/huge.py (over the review budget; +2000 -0 lines)" in out
    assert "full hunks of 1 of 6 files" in out
    for skipped in ("package-lock.json", "poetry.lock", "dist/app.min.js", "vendor/x.py", "src/huge.py"):
        assert f"+++ b/{skipped}" not in out


def test_sensitive_files_are_inlined_past_the_budget():
    diff = joined(
        section("src/big.py", 500),
        section(".github/workflows/ci.yml", 300),
        section("src/auth.py", 300),
        section("pyproject.toml", 300),
        section("secrets/package-lock.json", 300),
    )
    out = budget_diff(diff, budget=100)
    for path in (".github/workflows/ci.yml", "src/auth.py", "pyproject.toml", "secrets/package-lock.json"):
        assert f"+++ b/{path}" in out
    assert "- src/big.py (over the review budget" in out


def test_sensitive_files_past_the_hard_max_are_listed():
    diff = joined(section("src/auth.py", 6000, body="y" * 40), section("src/token.py", 3))
    out = budget_diff(diff)
    assert "- src/auth.py (security-relevant but too large to inline: review it in full;" in out
    assert "+++ b/src/token.py" in out


def test_classification():
    assert is_sensitive("Dockerfile") and is_sensitive("deploy/.env.prod") and is_sensitive("keys/server.pem")
    assert not is_sensitive("src/calc.py")
    assert skip_reason("web/yarn.lock") == "lock file"
    assert skip_reason("pkg/__pycache__/m.cpython-311.pyc") == "generated or vendored"
    assert skip_reason("api/v1_pb2.py") == "generated or vendored"
    assert skip_reason("src/calc.py") is None
    assert skip_reason("build/oauth_client.py") is None  # sensitive wins over generated


def test_split_diff_paths():
    quoted = (
        'diff --git "a/my dir/f\\"q.py" "b/my dir/f\\"q.py"\nindex 1..2 100644\n'
        '--- "a/my dir/f\\"q.py"\n+++ "b/my dir/f\\"q.py"\n@@ -1 +1 @@\n-a\n+b'
    )
    rename = "diff --git a/old.py b/new.py\nsimilarity index 100%\nrename from old.py\nrename to new.py"
    delete = "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n--- a/gone.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x"
    binary = "diff --git a/img.png b/img.png\nBinary files differ"
    malformed = 'diff --git "a/broken b/broken'
    files = split_diff(joined("warning: preamble", quoted, rename, delete, binary, malformed))
    assert [f.path for f in files] == [
        "(preamble)",
        'my dir/f"q.py',
        "new.py",
        "gone.py",
        "img.png",
        files[-1].path,
    ]
    assert isinstance(files[-1].path, str)
    assert (files[1].added, files[1].removed) == (1, 1)
    assert (files[3].added, files[3].removed) == (0, 1)


def test_hunk_lines_that_look_like_headers_are_counted_not_parsed():
    diff = "diff --git a/n.txt b/n.txt\n--- a/n.txt\n+++ b/n.txt\n@@ -1,2 +1,2 @@\n--- old\n+++ new"
    (f,) = split_diff(diff)
    assert f.path == "n.txt" and (f.added, f.removed) == (1, 1)


def test_workspace_review_diff_on_real_repo(repo, tmp_path):
    ws = Workspace(repo, "rd", tmp_path / "state")
    base = ws.create()
    (ws.path / "src" / "space dir").mkdir()
    (ws.path / "src" / "space dir" / "m.py").write_text("v = 1\n")
    (ws.path / "package-lock.json").write_text('{"x": 1}\n' * 2000)
    ws.checkpoint("work")
    out = ws.review_diff(base)
    assert "Not inlined:\n- package-lock.json (lock file; +2000 -0 lines)" in out
    assert "+++ b/src/space dir/m.py" in out
    assert "Summary (git diff --stat):" in out and "2 files changed" in out
    assert str(ws.path) in out
    small = ws.review_diff(base, small=1_000_000)
    assert small.startswith("```diff\n") and "Not inlined" not in small


def run_task(repo, writes):
    cfg, led = make_config(repo)
    reviewer = FakeAdapter(script=[APPROVE])
    author = FakeAdapter(script=[FakeStep(writes=writes)])
    spec = TaskSpec(id="rd", objective="Change things", scope=["src/**", "package-lock.json"], acceptance=[OK])
    out = Runner(cfg, led, {"author": author, "reviewer": reviewer}).run(spec)
    return out, reviewer.calls[0].prompt


def test_reviewer_prompt_small_diff_has_one_fence(repo):
    out, prompt = run_task(repo, {"src/calc.py": "def add(a, b):\n    return a + b\n"})
    assert out.status == "awaiting_approval"
    assert prompt.count("```diff") == 1 and "```\n```" not in prompt
    assert "+    return a + b" in prompt


def test_reviewer_prompt_large_diff_is_budgeted(repo):
    big = "".join(f"value_{n} = {n}\n" for n in range(9000))
    out, prompt = run_task(repo, {"src/big.py": big, "package-lock.json": '{"a": 1}\n' * 3000})
    assert out.status == "awaiting_approval"
    assert "Not inlined:" in prompt
    assert "- package-lock.json (lock file; +3000 -0 lines)" in prompt
    assert "- src/big.py (over the review budget; +9000 -0 lines)" in prompt
    assert sh(repo, "git", "show", "agentforge/rd:src/big.py").startswith("value_0 = 0")
