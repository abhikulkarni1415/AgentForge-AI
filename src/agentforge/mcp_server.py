"""MCP server over stdio, standard library only.

It lets Claude Code, Codex or any MCP client use the Kernel from its own chat. Long runs start in the background
and are polled with the status and log tools, so no tool call blocks for the length of a coding task.

Dual-era: it serves modern clients (protocol 2026-07-28, per-request `_meta`, `server/discover`) and legacy
clients that open with `initialize` (2025-11-25 and earlier).
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import __version__

MODERN = ["2026-07-28"]
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
SUPPORTED = MODERN + LEGACY
META = "io.modelcontextprotocol/"
SERVER_INFO = {"name": "agentforge", "version": __version__}
INSTRUCTIONS = (
    "AgentForge Kernel runs coding tasks in isolated git worktrees with gates and an independent review, and "
    "never merges. In a multi-repo workspace, call agentforge_plan with the developer's request, show the plan "
    "to the developer, and call agentforge_run only after they approve it. Runs continue in the background: "
    "poll agentforge_status and agentforge_log. Search earlier work with agentforge_handoff_search first."
)


def _schema(props: dict, required=()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


TOOLS = [
    {
        "name": "agentforge_cancel",
        "description": (
            "Stop a task: a background run ends at once (with its provider processes), a run elsewhere stops "
            "before its next step. Nothing is deleted; agentforge_resume continues it."
        ),
        "inputSchema": _schema({"task_id": {"type": "string"}}, ["task_id"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "agentforge_graph_query",
        "description": (
            "Ask the local knowledge graph (M3): which tests cover X, what depends on Y, what changed. Returns cited "
            "evidence with verified/inferred labels. Never changes the repository; refreshes the local derived "
            "index and graph first. No model call."
        ),
        "inputSchema": _schema(
            {"question": {"type": "string"}, "max_chars": {"type": "integer", "minimum": 500, "maximum": 20000}},
            ["question"],
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "agentforge_handoff_search",
        "description": "Search handoffs from earlier verified tasks. Use before re-analysing an area.",
        "inputSchema": _schema(
            {"query": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, ["query"]
        ),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "agentforge_impact",
        "description": (
            "Impact analysis (M3) for a symbol, file, endpoint or table: affected entities with evidence paths, "
            "tests to run first, risks, unknowns and approvals. Never changes the repository; refreshes the local "
            "derived index and graph first. No model call."
        ),
        "inputSchema": _schema({"target": {"type": "string"}}, ["target"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
    },
    {
        "name": "agentforge_log",
        "description": "Show the last lines of a background run's log.",
        "inputSchema": _schema(
            {"task_id": {"type": "string"}, "lines": {"type": "integer", "minimum": 1, "maximum": 400}}, ["task_id"]
        ),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "agentforge_plan",
        "description": (
            "Multi-repo workspace only. Turn a plain-language request into a plan: which repositories change, "
            "what each part is, and which commands prove it. Read-only; writes a plan file and returns it. "
            "Show the plan to the developer before running it. Takes one model call (can take minutes)."
        ),
        "inputSchema": _schema({"request": {"type": "string"}}, ["request"]),
    },
    {
        "name": "agentforge_repos",
        "description": "Describe this project: single repository or multi-repo workspace, and its repositories.",
        "inputSchema": _schema({}),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "agentforge_resume",
        "description": "Resume a paused or interrupted task in the background.",
        "inputSchema": _schema({"task_id": {"type": "string"}}, ["task_id"]),
    },
    {
        "name": "agentforge_run",
        "description": (
            "Start a task file (TOML) in the background: a single-repo task, or a multi-repo plan from "
            "agentforge_plan. Returns at once with the task id. Run only what the developer approved."
        ),
        "inputSchema": _schema({"task_file": {"type": "string"}}, ["task_file"]),
    },
    {
        "name": "agentforge_status",
        "description": "List tasks with status, branch and token use, or show one task and its steps.",
        "inputSchema": _schema({"task_id": {"type": "string"}}),
        "annotations": {"readOnlyHint": True},
    },
]  # sorted by name for deterministic tools/list


class ToolError(Exception):
    pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Server:
    def __init__(self, root: Path, python: str | None = None):
        self.root = Path(root).resolve()
        self.python = python or sys.executable
        self.legacy_version: str | None = None

    # ---------------------------------------------------------------- kernel access
    def _config(self):
        from .config import Config

        return Config.load(self.root)

    def _is_workspace(self) -> bool:
        return bool(self._config().repos)

    def _cli(self, *argv: str) -> str:
        """Run a CLI command in-process with stdout captured (stdout belongs to the protocol)."""
        from .cli import main

        buf = io.StringIO()
        code = 0
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            try:
                code = main(["-C", str(self.root), *argv]) or 0
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
                if exc.code and not isinstance(exc.code, int):
                    buf.write(str(exc.code))
        text = buf.getvalue().strip() or "(no output)"
        if code not in (0, 2):
            raise ToolError(text)
        return text

    def _logs(self) -> Path:
        return self._config().state_dir / "logs"

    def _background(self, task_id: str, argv: list[str]) -> str:
        logs = self._logs()
        logs.mkdir(parents=True, exist_ok=True)
        pid_file = logs / f"{task_id}.pid"
        if pid_file.exists() and pid_alive(int(pid_file.read_text() or 0)):
            raise ToolError(f"task {task_id} is already running (pid {pid_file.read_text()}).")
        log_path = logs / f"{task_id}.log"
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # detached, new group, no window
        else:
            kwargs["start_new_session"] = True
        with open(log_path, "ab") as log:
            proc = subprocess.Popen(
                [self.python, "-m", "agentforge", "-C", str(self.root), *argv],
                cwd=self.root,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                **kwargs,
            )
        pid_file.write_text(str(proc.pid))
        return (
            f"Started {task_id} in the background (pid {proc.pid}). Log: {log_path}\n"
            "Poll agentforge_status and agentforge_log. Nothing will be merged; branches stop at awaiting_approval."
        )

    # ---------------------------------------------------------------- tools
    def tool_agentforge_status(self, task_id: str | None = None) -> str:
        argv = ["workspace", "status"] if self._is_workspace() else ["status"]
        return self._cli(*argv, *([self._check_id(task_id)] if task_id else []))

    def tool_agentforge_repos(self) -> str:
        cfg = self._config()
        if cfg.repos:
            return "Multi-repo workspace at " + str(self.root) + "\n" + self._cli("workspace", "list")
        return f"Single repository at {self.root}"

    def tool_agentforge_graph_query(self, question: str, max_chars: int = 4000) -> str:
        self._cli("graph", "update")
        return self._cli("graph", "query", _positional(question), "--max-chars", str(int(max_chars)))

    def tool_agentforge_impact(self, target: str) -> str:
        self._cli("graph", "update")
        return self._cli("impact", _positional(target))

    def tool_agentforge_handoff_search(self, query: str, limit: int = 5) -> str:
        return self._cli("handoff", "search", query, "--limit", str(limit))

    @staticmethod
    def _check_id(task_id: str) -> str:
        # Task ids become file names under the state directory: no separators, no leading "-" or ".".
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,200}", task_id or "") or ".." in task_id:
            raise ToolError(f"invalid task_id: {task_id!r}")
        return task_id

    def tool_agentforge_log(self, task_id: str, lines: int = 60) -> str:
        path = self._logs() / f"{self._check_id(task_id)}.log"
        if not path.exists():
            raise ToolError(f"no log for {task_id}")
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:]) or "(empty log)"

    def tool_agentforge_plan(self, request: str) -> str:
        if not self._is_workspace():
            raise ToolError("agentforge_plan needs a multi-repo workspace (agentforge workspace init).")
        return self._cli("workspace", "ask", request)

    def _resolve(self, task_file: str) -> Path:
        path = Path(task_file)
        path = path if path.is_absolute() else self.root / path
        if not path.is_file():
            raise ToolError(f"task file not found: {path}")
        path = path.resolve()
        if not path.is_relative_to(self.root):
            raise ToolError(f"task file must be inside the project: {self.root}")
        return path

    def tool_agentforge_run(self, task_file: str) -> str:
        import tomllib

        from .multirepo import MultiSpec
        from .spec import SpecError, TaskSpec

        path = self._resolve(task_file)
        try:
            with open(path, "rb") as fh:
                data = tomllib.load(fh)
            task = data.get("task", data)
            multi = "repos" in task
            spec = MultiSpec.from_dict(task) if multi else TaskSpec.from_dict(task)
        except (SpecError, ValueError, OSError) as exc:
            raise ToolError(f"invalid task file: {exc}") from exc
        if multi and not self._is_workspace():
            raise ToolError("this is a multi-repo task but the project is not a workspace")
        argv = ["workspace", "run", str(path)] if multi else ["run", str(path)]
        return self._background(spec.id, argv)

    def tool_agentforge_cancel(self, task_id: str) -> str:
        return self._cli("cancel", self._check_id(task_id))

    def tool_agentforge_resume(self, task_id: str) -> str:
        self._check_id(task_id)
        argv = ["workspace", "resume", task_id] if self._is_workspace() else ["resume", task_id]
        return self._background(task_id, argv)

    # ---------------------------------------------------------------- protocol
    def _result(self, body: dict, modern: bool) -> dict:
        if modern:
            body = {"resultType": "complete", **body}
            body.setdefault("_meta", {})[META + "serverInfo"] = SERVER_INFO
        return body

    def handle(self, msg: dict) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _error(None, -32600, "invalid request")
        method, mid = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        is_request = "id" in msg
        if method is None:
            return None  # a response from the client; we never send requests
        if not is_request:
            return None  # notifications: initialized, cancelled, ...
        meta = params.get("_meta") or {}
        version = meta.get(META + "protocolVersion")
        if method == "initialize":
            requested = params.get("protocolVersion")
            self.legacy_version = requested if requested in LEGACY else LEGACY[0]
            return _ok(
                mid,
                {
                    "protocolVersion": self.legacy_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                    "instructions": INSTRUCTIONS,
                },
            )
        modern = version is not None
        if modern and version not in MODERN:
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "error": {
                    "code": -32022,
                    "message": "Unsupported protocol version",
                    "data": {"supported": SUPPORTED, "requested": version},
                },
            }
        if method == "server/discover":
            body = {"supportedVersions": SUPPORTED, "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS}
            return _ok(mid, self._result({**body, "ttlMs": 3_600_000, "cacheScope": "public"}, True))
        if method == "ping":
            return _ok(mid, {})
        if method == "tools/list":
            body = {"tools": TOOLS}
            if modern:
                body.update(ttlMs=3_600_000, cacheScope="public")
            return _ok(mid, self._result(body, modern))
        if method == "tools/call":
            return _ok(mid, self._result(self._call(params), modern))
        if method in ("resources/list", "prompts/list"):
            key = method.split("/")[0]
            return _ok(mid, self._result({key: []}, modern))
        return _error(mid, -32601, f"method not found: {method}")

    def _call(self, params: dict) -> dict:
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = getattr(self, f"tool_{name}", None)
        if fn is None or name not in {t["name"] for t in TOOLS}:
            return {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True}
        try:
            text = fn(**args)
            return {"content": [{"type": "text", "text": text}], "isError": False}
        except TypeError as exc:
            return {"content": [{"type": "text", "text": f"bad arguments: {exc}"}], "isError": True}
        except ToolError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        except Exception as exc:  # report, never crash the server
            return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}

    def serve(self, stdin=None, stdout=None) -> int:
        stdin = stdin or sys.stdin
        stdout = stdout or sys.stdout
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                reply = _error(None, -32700, "parse error")
            else:
                if isinstance(msg, list):
                    replies = [r for r in (self.handle(m) for m in msg) if r is not None]
                    reply = replies or None
                else:
                    reply = self.handle(msg)
            if reply is not None:
                stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
                stdout.flush()
        return 0


def _positional(text: str) -> str:
    """Free text as one positional argument: a leading '-' must not be parsed as an option (no '--' needed)."""
    return " " + text if text.startswith("-") else text


def _ok(mid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def client_config(root: Path, python: str | None = None) -> dict:
    python = python or sys.executable
    return {"command": python, "args": ["-m", "agentforge", "-C", str(root), "mcp", "serve"]}
