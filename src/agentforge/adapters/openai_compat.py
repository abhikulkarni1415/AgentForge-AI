"""OpenAI-compatible chat endpoint (e.g. a local FreeLLMAPI proxy). Text only: it cannot edit files."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

from ..usage import Usage, from_openai_style
from . import contract as _contract
from .base import Adapter, RunRequest, RunResult, classify
from .contract import SUPPORTED, UNSUPPORTED, UNVERIFIED, Capability, ModelInfo


class OpenAICompatAdapter(Adapter):
    enforces_read_only = True
    name = "freellmapi"
    binary = None
    can_edit = False
    capabilities = {"edit": False, "resume": False, "usage": True, "cost": False}
    auth_mode = "api_key"  # it sends the key from the configured environment variable

    def _cfg(self, key, default=None):
        extra = getattr(self.config, "extra", {}) if self.config else {}
        return extra.get(key, default)

    def available(self) -> bool:
        return bool(os.environ.get(self._cfg("api_key_env", "FREELLMAPI_KEY")))

    def health(self) -> dict:
        # Only the variable's NAME is reported, never its value.
        name = self._cfg("api_key_env", "FREELLMAPI_KEY")
        ok = self.available()
        return {"available": ok, "detail": f"{name} is set" if ok else f"{name} is not set"}

    def declared(self) -> dict[str, Capability]:
        caps = super().declared()
        caps.update(
            auth=Capability(SUPPORTED, "API key from the environment variable named by api_key_env"),
            model_discovery=Capability(UNVERIFIED, "GET {base_url}/models, if the server offers it"),
            model_selection=Capability(
                SUPPORTED,
                "the model field; with model 'auto' the server routes, the reported model is X-Routed-Via when present",
            ),
            reasoning=Capability(UNSUPPORTED),
            resume=Capability(UNSUPPORTED, "stateless chat completions"),
            streaming=Capability(SUPPORTED, "server-sent events"),
            tools=Capability(UNSUPPORTED, "text only; it cannot edit files"),
            usage=Capability(SUPPORTED, "only when the server returns usage; otherwise it stays None"),
            quota=Capability(UNSUPPORTED, "HTTP 429 shows up only as an error"),
            context_limit=Capability(UNVERIFIED),
            cancellation=Capability(SUPPORTED, "the request timeout abandons the call; the server may still finish"),
            unattended=Capability(SUPPORTED, "plain HTTP API"),
        )
        return caps

    def discover_models(self) -> list[ModelInfo]:
        base = self._cfg("base_url", "http://localhost:3001/v1").rstrip("/")
        key = os.environ.get(self._cfg("api_key_env", "FREELLMAPI_KEY"), "")
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        return _contract.parse_openai_models(_contract.http_get_json(f"{base}/models", headers=headers))

    def run(self, req: RunRequest) -> RunResult:
        base = self._cfg("base_url", "http://localhost:3001/v1").rstrip("/")
        key = os.environ.get(self._cfg("api_key_env", "FREELLMAPI_KEY"), "")
        payload = {
            "model": req.model or self._cfg("model", "auto"),
            "messages": [{"role": "user", "content": req.prompt}],
            "stream": req.on_event is not None,
        }
        if req.on_event is not None:
            payload["stream_options"] = {"include_usage": True}
        body = json.dumps(payload).encode()
        http = urllib.request.Request(
            f"{base}/chat/completions",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        )
        t0 = time.monotonic()
        timings: dict = {}
        try:
            with urllib.request.urlopen(http, timeout=req.timeout_s) as resp:
                # urlopen returns once the response headers arrived: everything before is connection + provider queue.
                timings["connected"] = round(time.monotonic() - t0, 2)
                routed = resp.headers.get("X-Routed-Via")
                if req.on_event is None:
                    raw = resp.read().decode()
                else:
                    lines = []
                    for chunk in resp:
                        line = chunk.decode("utf-8", errors="replace")
                        lines.append(line)
                        for ev in _sse_events(line):
                            timings.setdefault("first_token", round(time.monotonic() - t0, 2))
                            try:
                                req.on_event(ev)
                            except Exception:  # a broken listener must not break the run
                                pass
                    raw = "".join(lines)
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
        result = self.parse_body(raw, routed)
        if req.on_event is None and result.ok:
            timings["first_token"] = round(time.monotonic() - t0, 2)  # the whole reply arrives at once
        result.timings = {**timings, "total": round(time.monotonic() - t0, 2)}
        return result

    def parse_body(self, raw: str, routed: str | None = None) -> RunResult:
        body = (raw or "").strip()
        if body.startswith("data:"):
            return self._parse_stream(body, routed)
        if body[:200].lower().lstrip().startswith(("<!doctype", "<html")):
            return RunResult(
                False,
                error="the URL returned a web page, not the API. The base URL usually has to end with /v1 "
                "(for example http://192.168.1.50:3001/v1).",
                raw=body[:2000],
                error_kind="failed",
            )
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return RunResult(
                False, error=f"the reply is not JSON: {body[:200]!r}", raw=body[:2000], error_kind="failed"
            )
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            return RunResult(False, error=f"provider error: {msg}", raw=body[:2000], error_kind=classify(str(msg)))
        try:
            text = _content(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            keys = list(data)[:8] if isinstance(data, dict) else type(data).__name__
            return RunResult(
                False,
                error=f"unexpected response shape (no choices[0].message.content; top-level keys: {keys}). "
                "Check that the base URL points at an OpenAI-compatible /v1 endpoint.",
                raw=body[:2000],
                error_kind="failed",
            )
        u = data.get("usage") or {}
        return RunResult(
            True,
            text=text,
            usage=from_openai_style(u),
            model=routed or data.get("model"),
            raw=body[:4000],
            usage_raw=u or None,
        )

    def _parse_stream(self, body: str, routed: str | None) -> RunResult:
        """Some proxies stream even when asked not to. Join the deltas of a server-sent-events reply."""
        parts, usage, model, raw_usage = [], Usage(), None, None
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            try:
                chunk = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue
            model = chunk.get("model") or model
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or choice.get("message") or {}
                parts.append(_content(delta.get("content")))
            if chunk.get("usage"):
                raw_usage = chunk["usage"]
                usage = from_openai_style(raw_usage)
        if not parts:
            return RunResult(False, error="empty streamed reply", raw=body[:2000], error_kind="failed")
        return RunResult(
            True, text="".join(parts), usage=usage, model=routed or model, raw=body[:4000], usage_raw=raw_usage
        )


def _content(value) -> str:
    """Message content can be a string or a list of parts ({"type": "text", "text": ...})."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in value)
    return str(value)


def _sse_events(line: str) -> list[dict]:
    line = line.strip()
    if not line.startswith("data:") or line == "data: [DONE]":
        return []
    try:
        chunk = json.loads(line[5:].strip())
    except json.JSONDecodeError:
        return []
    out = []
    for choice in chunk.get("choices") or [] if isinstance(chunk, dict) else []:
        text = _content((choice.get("delta") or {}).get("content"))
        if text:
            out.append({"type": "text", "text": text})
    return out
