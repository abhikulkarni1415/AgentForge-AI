"""OpenAI-compatible chat endpoint (e.g. a local FreeLLMAPI proxy). Text only: it cannot edit files."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from ..usage import Usage, as_int
from .base import Adapter, RunRequest, RunResult, classify


class OpenAICompatAdapter(Adapter):
    name = "freellmapi"
    binary = None
    can_edit = False
    capabilities = {"edit": False, "resume": False, "usage": True, "cost": False}

    def _cfg(self, key, default=None):
        extra = getattr(self.config, "extra", {}) if self.config else {}
        return extra.get(key, default)

    def available(self) -> bool:
        return bool(os.environ.get(self._cfg("api_key_env", "FREELLMAPI_KEY")))

    def run(self, req: RunRequest) -> RunResult:
        base = self._cfg("base_url", "http://localhost:3001/v1").rstrip("/")
        key = os.environ.get(self._cfg("api_key_env", "FREELLMAPI_KEY"), "")
        body = json.dumps(
            {
                "model": req.model or self._cfg("model", "auto"),
                "messages": [{"role": "user", "content": req.prompt}],
            }
        ).encode()
        http = urllib.request.Request(
            f"{base}/chat/completions",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        )
        try:
            with urllib.request.urlopen(http, timeout=req.timeout_s) as resp:
                raw = resp.read().decode()
                routed = resp.headers.get("X-Routed-Via")
        except urllib.error.HTTPError as exc:
            text = exc.read().decode(errors="replace")[:500]
            kind = "quota" if exc.code == 429 else "auth" if exc.code in (401, 403) else classify(text)
            return RunResult(False, error=f"HTTP {exc.code}: {text}", error_kind=kind)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return RunResult(
                False,
                error=f"endpoint unreachable at {base}: {exc}. Is the server running there? "
                "Change the address with `agentforge providers set <name> --base-url ...`.",
                error_kind="failed",
            )
        return self.parse_body(raw, routed)

    def parse_body(self, raw: str, routed: str | None = None) -> RunResult:
        try:
            data = json.loads(raw)
            text = data["choices"][0]["message"]["content"] or ""
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            return RunResult(False, error="unexpected response shape", raw=raw[:2000], error_kind="failed")
        u = data.get("usage") or {}
        usage = Usage(input_tokens=as_int(u.get("prompt_tokens")), output_tokens=as_int(u.get("completion_tokens")))
        return RunResult(True, text=text, usage=usage, model=routed or data.get("model"), raw=raw[:4000])
