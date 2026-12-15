"""Provider adapters and the registry that builds them from project config."""

from __future__ import annotations

from .agy import AntigravityAdapter
from .base import Adapter, RunRequest, RunResult
from .claude import ClaudeAdapter
from .codex import CodexAdapter
from .fake import FakeAdapter, FakeStep
from .openai_compat import OpenAICompatAdapter

BUILTIN = {
    "claude": ClaudeAdapter,
    "codex": CodexAdapter,
    "agy": AntigravityAdapter,
    "freellmapi": OpenAICompatAdapter,
    "openai": OpenAICompatAdapter,
    "fake": FakeAdapter,
}


def build_adapters(config) -> dict[str, Adapter]:
    out = {}
    for name, pc in config.providers.items():
        cls = BUILTIN.get(pc.extra.get("type", name))
        if cls is not None:
            out[name] = cls(pc)
    return out


__all__ = ["Adapter", "RunRequest", "RunResult", "FakeAdapter", "FakeStep", "build_adapters", "BUILTIN"]
