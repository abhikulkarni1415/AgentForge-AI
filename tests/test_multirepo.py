import pytest
from conftest import make_config, sh

from agentforge.adapters import FakeAdapter, FakeStep
from agentforge.cli import main
from agentforge.multirepo import MultiSpec, WorkspaceRunner
from agentforge.spec import SpecError

API_OK = {"src/api.py": "VERSION = 2\n"}
WEB_OK = {"src/client.py": "API_VERSION = 2\n"}
WEB_BAD = {"src/client.py": "API_VERSION = 3\n"}
APPROVE = FakeStep(text='{"verdict": "approve"}')
HAS = "python -c \"import pathlib; assert '{text}' in pathlib.Path('{file}').read_text()\""
INTEGRATION = (
    'python -c "import os, pathlib; '
    "a = pathlib.Path(os.environ['AGENTFORGE_API_DIR'], 'src/api.py').read_text().split()[-1]; "
    "w = pathlib.Path(os.environ['AGENTFORGE_WEB_DIR'], 'src/client.py').read_text().split()[-1]; "
    'assert a == w, (a, w)"'
)


def _git_repo(path, files):
    path.mkdir(parents=True)
    sh(path, "git", "init", "-q", "-b", "main")
    sh(path, "git", "config", "user.email", "t@example.com")
    sh(path, "git", "config", "user.name", "t")
    for rel, text in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(text)
    sh(path, "git", "add", "-A")
    sh(path, "git", "commit", "-q", "-m", "init")
    return path


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    api = _git_repo(root / "api", {"src/api.py": "VERSION = 1\n"})
    web = _git_repo(root / "web", {"src/client.py": "API_VERSION = 1\n"})
    extra = f"\n[repos.api]\npath = '{api.as_posix()}'\n\n[repos.web]\npath = '{web.as_posix()}'\n"
    cfg, led = make_config(root, extra)
    return root, cfg, led


def spec(**kw):
    base = dict(
        id="api-v2",
        objective="Move the API to version 2 and update the web client to match.",
        repos=[
            dict(name="api", objective="Set VERSION to 2.", acceptance=[HAS.format(text="VERSION", file="src/api.py")]),
            dict(
                name="web",
                objective="Set API_VERSION to the new API version.",
                acceptance=[HAS.format(text="API_VERSION", file="src/client.py")],
            ),
        ],
        integration=[INTEGRATION],
    )
    base.update(kw)
    return MultiSpec(**base)


def run(cfg, led, author_script, reviewer_script=None, s=None):
    author = FakeAdapter(script=author_script)
    reviewer = FakeAdapter(script=reviewer_script or [APPROVE])
    out = WorkspaceRunner(cfg, led, {"author": author, "reviewer": reviewer}).run(s or spec())
    return out, author, reviewer


def test_change_across_two_repos_on_one_branch(ws):
    root, cfg, led = ws
    out, author, reviewer = run(cfg, led, [FakeStep(writes=API_OK), FakeStep(writes=WEB_OK)])
    assert out.status == "awaiting_approval", out.detail
    for repo, f, want in (("api", "src/api.py", "VERSION = 2"), ("web", "src/client.py", "API_VERSION = 2")):
        assert want in sh(root / repo, "git", "show", f"agentforge/api-v2:{f}")
        assert sh(root / repo, "git", "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
        assert sh(root / repo, "git", "status", "--porcelain") == ""
    assert "VERSION = 1" in (root / "api/src/api.py").read_text()  # main checkouts untouched
    # the web part sees what the api part did
    assert "Task api-v2--api" in author.calls[1].prompt
    # one combined, read-only review of both repositories
    assert len(reviewer.calls) == 1 and reviewer.calls[0].read_only
    assert "repository: api" in reviewer.calls[0].prompt and "repository: web" in reviewer.calls[0].prompt
    statuses = {r["id"]: r["status"] for r in led.tasks()}
    assert statuses == {
        "api-v2": "awaiting_approval",
        "api-v2--api": "awaiting_approval",
        "api-v2--web": "awaiting_approval",
    }
    assert led.search_handoffs("verified across repositories")[0]["task_id"] == "api-v2"


def test_integration_failure_sends_feedback_and_revises(ws):
    root, cfg, led = ws
    script = [FakeStep(writes=API_OK), FakeStep(writes=WEB_BAD), FakeStep(), FakeStep(writes=WEB_OK)]
    out, author, _ = run(cfg, led, script)
    assert out.status == "awaiting_approval", out.detail
    assert len(author.calls) == 4
    assert "integration checks failed" in author.calls[3].prompt
    assert "API_VERSION = 2" in sh(root / "web", "git", "show", "agentforge/api-v2:src/client.py")


def test_review_changes_go_only_to_the_named_repo(ws):
    root, cfg, led = ws
    review = [
        FakeStep(text='{"verdict": "changes", "issues": ["web: add a comment naming the API version"]}'),
        APPROVE,
    ]
    script = [
        FakeStep(writes=API_OK),
        FakeStep(writes=WEB_OK),
        FakeStep(writes={"src/client.py": "# v2\nAPI_VERSION = 2\n"}),
    ]
    out, author, reviewer = run(cfg, led, script, review)
    assert out.status == "awaiting_approval", out.detail
    assert len(author.calls) == 3  # api was not asked again
    assert "web: add a comment" in author.calls[2].prompt
    assert len(reviewer.calls) == 2


def test_rounds_are_bounded(ws):
    root, cfg, led = ws
    script = [FakeStep(writes=API_OK), FakeStep(writes=WEB_BAD)]
    out, _, _ = run(cfg, led, script, s=spec(max_rounds=1))
    assert out.status == "failed"
    assert "integration" in out.detail


def test_pause_in_second_repo_then_resume_skips_finished_repo(ws):
    root, cfg, led = ws
    script = [FakeStep(writes=API_OK), FakeStep(ok=False, error_kind="quota", text="limit")]
    out, author, _ = run(cfg, led, script)
    assert out.status == "paused" and "web" in out.detail
    author2 = FakeAdapter(script=[FakeStep(writes=WEB_OK)])
    out2 = WorkspaceRunner(cfg, led, {"author": author2, "reviewer": FakeAdapter(script=[APPROVE])}).resume("api-v2")
    assert out2.status == "awaiting_approval", out2.detail
    assert len(author2.calls) == 1 and author2.calls[0].workdir.name == "api-v2--web"


def test_rerun_of_finished_task_is_not_repeated(ws):
    root, cfg, led = ws
    run(cfg, led, [FakeStep(writes=API_OK), FakeStep(writes=WEB_OK)])
    out, author, _ = run(cfg, led, [FakeStep()])
    assert out.detail == "already done; not repeated" and author.calls == []


def test_spec_validation(ws):
    root, cfg, led = ws
    with pytest.raises(SpecError):
        spec(repos=[])
    with pytest.raises(SpecError):
        spec(repos=[dict(name="api", objective="x", acceptance=["true"])] * 2)
    with pytest.raises(SpecError):
        MultiSpec.from_dict({"id": "x", "objective": "y", "repos": [], "bogus": 1})
    with pytest.raises(SpecError):
        run(cfg, led, [FakeStep()], s=spec(repos=[dict(name="mobile", objective="x", acceptance=["true"])]))


def test_cli_workspace_init_and_list(tmp_path, capsys):
    root = tmp_path / "ws"
    _git_repo(root / "Backend-API", {"a.txt": "a\n"})
    _git_repo(tmp_path / "elsewhere" / "web", {"b.txt": "b\n"})
    assert main(["-C", str(root), "workspace", "init", "Backend-API", str(tmp_path / "elsewhere" / "web")]) == 0
    assert main(["-C", str(root), "workspace", "list"]) == 0
    out = capsys.readouterr().out
    assert "backend-api" in out and "web" in out and "MISSING" not in out
    assert sh(root / "Backend-API", "git", "status", "--porcelain") == ""
    cfg_text = (root / ".agentforge" / "config.toml").read_text()
    assert main(["-C", str(root), "workspace", "init", "Backend-API"]) == 0  # running init again is harmless
    assert (root / ".agentforge" / "config.toml").read_text() == cfg_text
    _git_repo(tmp_path / "other" / "web", {"c.txt": "c\n"})
    with pytest.raises(SystemExit):
        main(["-C", str(root), "workspace", "add", str(tmp_path / "other" / "web")])  # same name, other repo
    _git_repo(root / "central-operations-web", {"d.txt": "d\n"})
    assert main(["-C", str(root), "workspace", "add", "central-operations-web"]) == 0
    assert "[repos.central-operations-web]" in (root / ".agentforge" / "config.toml").read_text()
    (tmp_path / "plain").mkdir()
    with pytest.raises(SystemExit):
        main(["-C", str(root), "workspace", "add", str(tmp_path / "plain")])


def test_cli_workspace_run_refuses_outside_workspace(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(SystemExit):
        main(["-C", str(tmp_path / "empty"), "workspace", "status"])
