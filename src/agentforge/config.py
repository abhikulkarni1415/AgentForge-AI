"""Per-project Kernel configuration stored in .agentforge/config.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

STATE_DIR = ".agentforge"

DEFAULT_TOML = """# AgentForge Kernel project config
# Paid API fallback is never allowed unless a task sets allow_paid = true.

[providers.claude]
enabled = true
role = "coding"
max_turns = 30
timeout_minutes = 30

[providers.codex]
enabled = true
role = "review"
max_turns = 20
timeout_minutes = 20

[providers.agy]
enabled = true
role = "research"
max_turns = 20
timeout_minutes = 20

[providers.freellmapi]
enabled = false
role = "summaries"
base_url = "http://localhost:3001/v1"
api_key_env = "FREELLMAPI_KEY"
model = "auto"
timeout_minutes = 5

[routing]
coding = ["claude"]
review = ["codex", "claude"]
research = ["agy", "claude"]
summaries = ["freellmapi", "agy"]
plan = ["claude", "codex"]

[gates]
# Commands every task runs after each attempt, in addition to its own acceptance commands.
always = []
secret_scan = true

[apply]
# "uncommitted": `agentforge apply` writes a task's changes into your folder as uncommitted changes, so you review
# them in your editor's Source Control and commit them yourself. "commit": the old merge commit.
mode = "uncommitted"
"""


@dataclass
class ProviderConfig:
    name: str
    enabled: bool = True
    role: str = "coding"
    max_turns: int | None = None
    timeout_minutes: int = 30
    paid: bool = False
    extra: dict = field(default_factory=dict)


@dataclass
class Config:
    root: Path
    providers: dict[str, ProviderConfig]
    routing: dict[str, list[str]]
    always_gates: list[str]
    secret_scan: bool
    repos: dict[str, Path] = field(default_factory=dict)
    state_root: Path | None = None
    raw: dict = field(default_factory=dict)  # the whole parsed TOML, for M2 tables such as [data_sharing]

    def table(self, name: str) -> dict:
        val = self.raw.get(name)
        return dict(val) if isinstance(val, dict) else {}

    @property
    def data_sharing(self) -> dict:
        return self.table("data_sharing")

    @property
    def state_dir(self) -> Path:
        return self.state_root or self.root / STATE_DIR

    def for_repo(self, repo_root: Path) -> "Config":
        """Same providers and ledger, but worktrees are created from another repository."""
        return replace(self, root=Path(repo_root), state_root=self.state_dir)

    @property
    def db_path(self) -> Path:
        return self.state_dir / "ledger.sqlite3"

    @classmethod
    def parse(cls, root: Path, text: str) -> "Config":
        data = tomllib.loads(text)
        providers = {}
        for name, raw in data.get("providers", {}).items():
            raw = dict(raw)
            providers[name] = ProviderConfig(
                name=name,
                enabled=bool(raw.pop("enabled", True)),
                role=raw.pop("role", "coding"),
                max_turns=raw.pop("max_turns", None),
                timeout_minutes=int(raw.pop("timeout_minutes", 30)),
                paid=bool(raw.pop("paid", False)),
                extra=raw,
            )
        gates = data.get("gates", {})
        return cls(
            root=root,
            providers=providers,
            routing={k: list(v) for k, v in data.get("routing", {}).items()},
            always_gates=list(gates.get("always", [])),
            secret_scan=bool(gates.get("secret_scan", True)),
            repos={name: (root / r["path"]).resolve() for name, r in data.get("repos", {}).items()},
            raw=data,
        )

    @classmethod
    def load(cls, root: str | Path) -> "Config":
        root = Path(root).resolve()
        path = root / STATE_DIR / "config.toml"
        text = path.read_text() if path.exists() else DEFAULT_TOML
        return cls.parse(root, text)
