"""Claude Code via the official headless mode: claude -p --output-format json."""

from __future__ import annotations

import json

from ..usage import Usage, as_int
from .base import LONG_PROMPT, Adapter, RunRequest, RunResult
from .contract import SUPPORTED, UNSUPPORTED, UNVERIFIED, Capability

# The argument when the real prompt is piped on stdin (a long review prompt with its diff).
STDIN_INSTRUCTION = "Follow the instructions given on standard input."

EFFORTS = ("low", "medium", "high", "xhigh", "max")


class ClaudeAdapter(Adapter):
    enforces_read_only = True
    name = "claude"
    binary = "claude"
    # On a resumed run Claude Code reports the whole conversation's cost, earlier runs included (documented).
    capabilities = {"edit": True, "resume": True, "usage": True, "cost": True, "cumulative_cost_on_resume": True}

    def declared(self) -> dict[str, Capability]:
        caps = super().declared()
        caps.update(
            auth=Capability(SUPPORTED, "the CLI's own login; the kernel never reads it"),
            model_discovery=Capability(UNSUPPORTED, "the CLI has no command that lists models"),
            model_selection=Capability(SUPPORTED, "--model; the answering model is read from modelUsage"),
            reasoning=Capability(SUPPORTED, "--effort", EFFORTS),
            resume=Capability(SUPPORTED, "--resume <session id>"),
            streaming=Capability(SUPPORTED, "--output-format stream-json"),
            tools=Capability(SUPPORTED, "--tools and --permission-mode plan for read-only runs"),
            usage=Capability(SUPPORTED, "tokens and cost; cost is cumulative on a resumed session"),
            quota=Capability(UNSUPPORTED, "no remaining-quota report; limits show up only as errors"),
            context_limit=Capability(SUPPORTED, "contextWindow in modelUsage, after a run"),
            unattended=Capability(SUPPORTED, "headless mode, -p"),
        )
        return caps

    def feature_support(self):
        return {
            "output.json_schema": Capability(SUPPORTED, "--json-schema (print mode)"),
            "session.fork": Capability(SUPPORTED, "--fork-session with --resume"),
            "budget.max_usd": Capability(SUPPORTED, "--max-budget-usd (client-side estimate, print mode)"),
            "tools.web_search": Capability(SUPPORTED, "WebSearch/WebFetch tools in the default tool set"),
            "input.image": Capability(UNSUPPORTED, "no image flag in print mode"),
        }

    def permission_support(self):
        return {
            "tools.deny_web": Capability(SUPPORTED, "--disallowedTools WebFetch WebSearch"),
            "tools.deny_mcp": Capability(SUPPORTED, "--strict-mcp-config without --mcp-config loads no MCP server"),
            "exec.command.sandboxed": Capability(
                UNVERIFIED, "Bash sandboxing is a settings choice (macOS, Linux, WSL2), not a per-run flag"
            ),
        }

    def stdin_text(self, req: RunRequest) -> str | None:
        return req.prompt if len(req.prompt) > LONG_PROMPT else None

    def build_command(self, req: RunRequest) -> list[str]:
        # A long prompt (a review with its diff) goes on stdin; `claude -p` reads piped stdin with the prompt
        # argument as the instruction (documented in the headless guide). Windows caps argv at 32,767 characters.
        cmd = [self.binary, "-p", req.prompt if len(req.prompt) <= LONG_PROMPT else STDIN_INSTRUCTION]
        if req.on_event is not None:
            # Documented streaming mode: newline-delimited events, with token deltas.
            cmd += ["--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        else:
            cmd += ["--output-format", "json"]
        cmd += ["--permission-mode", "plan" if req.read_only else "acceptEdits"]
        if req.max_turns:
            cmd += ["--max-turns", str(req.max_turns)]
        if req.model:
            cmd += ["--model", req.model]
        if req.effort:
            cmd += ["--effort", req.effort]
        if getattr(req, "deny_web", False):
            cmd += ["--disallowedTools", "WebFetch", "WebSearch"]
        if req.fast_start or getattr(req, "deny_mcp", False):
            # Load no MCP servers for this run (there is no --mcp-config). Not --bare: bare mode ignores the
            # subscription login and needs an API key.
            cmd.append("--strict-mcp-config")
        tools = req.tools
        if req.web_search and tools not in (None, "default"):
            # A trimmed tool list must still carry the web tools the caller asked for.
            tools = ",".join(t for t in [*tools.split(","), "WebSearch", "WebFetch"] if t)
        if tools is not None:
            # Documented `--tools`: "" for none, "default" for the default set, or a comma list of tool names.
            # Fewer tools means fewer tool definitions in every prompt.
            cmd += ["--tools", tools]
        if req.json_schema:
            cmd += ["--json-schema", req.json_schema]
        if req.max_budget_usd is not None:
            cmd += ["--max-budget-usd", f"{float(req.max_budget_usd):g}"]
        if req.resume_session:
            cmd += ["--resume", req.resume_session]
            if req.fork_session:
                cmd.append("--fork-session")
        return cmd

    def stream_events(self, line: str) -> list[dict]:
        ev = _json_line(line)
        if not ev or ev.get("parent_tool_use_id"):
            return []  # subagent traffic stays out of the chat
        if ev.get("type") == "stream_event":
            inner = ev.get("event") or {}
            if inner.get("type") == "message_start":
                return [{"type": "turn"}]
            delta = inner.get("delta") or {}
            if delta.get("type") == "text_delta" and delta.get("text"):
                return [{"type": "text", "text": delta["text"]}]
            return []
        if ev.get("type") == "assistant":
            out = []
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    out.append({"type": "tool", "name": block.get("name") or "tool", "detail": _detail(block)})
            return out
        if ev.get("type") == "system" and ev.get("subtype") == "api_retry":
            return [{"type": "status", "text": f"retrying ({ev.get('error') or 'API error'})"}]
        return []

    def parse(self, stdout: str, stderr: str, returncode: int) -> RunResult:
        # json mode prints one object; stream-json prints many lines and the "result" event carries the answer.
        data = None
        for line in reversed(stdout.strip().splitlines()):
            obj = _json_line(line)
            if obj is not None and (obj.get("type") == "result" or data is None):
                data = obj
                if obj.get("type") == "result":
                    break
        if not isinstance(data, dict):
            return RunResult(False, error=(stderr or stdout or "no JSON output").strip()[:500], raw=stdout)
        u = data.get("usage") or {}
        output_details = u.get("output_tokens_details")
        usage = Usage(
            input_tokens=as_int(u.get("input_tokens")),
            output_tokens=as_int(u.get("output_tokens")),
            cache_read_tokens=as_int(u.get("cache_read_input_tokens")),
            cache_write_tokens=as_int(u.get("cache_creation_input_tokens")),
            reasoning_tokens=as_int(output_details.get("thinking_tokens"))
            if isinstance(output_details, dict)
            else None,
            cost_usd=data.get("total_cost_usd") if isinstance(data.get("total_cost_usd"), (int, float)) else None,
        )
        ok = not data.get("is_error") and returncode == 0
        main = _main_model(data.get("modelUsage"))
        mu = (data.get("modelUsage") or {}).get(main) if main else None
        compactions, pre_tokens = _compactions(stdout)
        context_tokens = _last_context(stdout)
        return RunResult(
            ok=ok,
            # With --json-schema the validated answer is in `structured_output` (documented headless output).
            text=(
                json.dumps(data["structured_output"], ensure_ascii=False)
                if data.get("structured_output") is not None
                else str(data.get("result") or "")
            ),
            usage=usage,
            session_id=data.get("session_id"),
            model=main,
            context_window=as_int(mu.get("contextWindow")) if isinstance(mu, dict) else None,
            num_turns=as_int(data.get("num_turns")),
            compactions=compactions,
            compact_pre_tokens=pre_tokens,
            context_tokens=context_tokens,
            usage_raw={**u, "total_cost_usd": data.get("total_cost_usd")} if u or data.get("total_cost_usd") else None,
            error=None if ok else str(data.get("result") or data.get("subtype") or stderr)[:500],
            raw=stdout,
        )


def _compactions(stdout: str) -> tuple[int | None, int | None]:
    """Native compaction events in stream-json output: `{"type": "system", "subtype": "compact_boundary",
    "compact_metadata": {"trigger": ..., "pre_tokens": N}}` (Claude Agent SDK message type).

    Status `unverified` for the installed CLI until seen live. None when no event is seen: plain JSON output does
    not carry them, so absence is unknown, not zero."""
    count, pre = 0, None
    for line in (stdout or "").splitlines():
        if "compact_boundary" not in line:
            continue
        obj = _json_line(line)
        if obj and obj.get("type") == "system" and obj.get("subtype") == "compact_boundary":
            count += 1
            meta = obj.get("compact_metadata") or {}
            pre = as_int(meta.get("pre_tokens")) if isinstance(meta, dict) else pre
    return (count, pre) if count else (None, None)


def _last_context(stdout: str) -> int | None:
    """Context size of the last main-thread model call: the usage of the last `assistant` event in stream-json
    output (input + cache read + cache creation). None in plain JSON mode, where only the summed usage exists."""
    last = None
    for line in (stdout or "").splitlines():
        if '"assistant"' not in line:
            continue
        obj = _json_line(line)
        if not obj or obj.get("type") != "assistant" or obj.get("parent_tool_use_id"):
            continue
        u = (obj.get("message") or {}).get("usage")
        if isinstance(u, dict) and as_int(u.get("input_tokens")) is not None:
            last = sum(
                as_int(u.get(k)) or 0
                for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
            )
    return last


def _main_model(model_usage) -> str | None:
    """The model that did the work. modelUsage also lists helper models (Haiku is always there), so pick the
    entry with the largest cost and break ties by output tokens."""
    if not isinstance(model_usage, dict) or not model_usage:
        return None

    def weight(item):
        u = item[1] if isinstance(item[1], dict) else {}
        cost = u.get("costUSD")
        return (cost if isinstance(cost, (int, float)) else 0, as_int(u.get("outputTokens")) or 0)

    return max(model_usage.items(), key=weight)[0]


def _json_line(line: str) -> dict | None:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _detail(block: dict) -> str:
    """A short, safe description of a tool call: the path or pattern it touches, never file contents."""
    inp = block.get("input") or {}
    for key in ("file_path", "path", "pattern", "command", "url", "query", "description"):
        val = inp.get(key)
        if isinstance(val, str) and val:
            return val if len(val) <= 120 else val[:117] + "..."
    return ""
