"""Provider adapter interface. Adapters wrap official CLIs or APIs; they never hold credentials."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..usage import Usage
from . import contract as _contract
from .contract import (
    FIELDS,
    SUPPORTED,
    UNSUPPORTED,
    UNVERIFIED,
    Capability,
    ModelInfo,
    ProviderContract,
    configured_models,
    merge_models,
)

QUOTA = re.compile(r"rate.?limit|usage limit|quota|too many requests|\b429\b|limit reached", re.I)
AUTH = re.compile(
    r"not (logged|signed) in|authentication required|unauthori[sz]ed|\b401\b|please (log|sign) in"
    r"|invalid (api )?key|incorrect api key",
    re.I,
)


@dataclass
class RunRequest:
    prompt: str
    workdir: Path
    read_only: bool = False
    max_turns: int | None = None
    timeout_s: int = 1800
    resume_session: str | None = None
    model: str | None = None
    # Chat speed options. Adapters ignore what their CLI does not support.
    effort: str | None = None  # low | medium | high
    fast_start: bool = False  # skip loading MCP servers etc. where the CLI allows it
    tools: str | None = None  # built-in tools: None = the CLI's default set; "" = none; "A,B" = only these
    # Project permission rules (permissions.py). Routing only picks adapters whose permission_support covers them.
    deny_web: bool = False
    deny_mcp: bool = False
    # Provider features (M5 Batch 6). Callers check feature_support first; an adapter never drops one silently.
    images: tuple = ()  # image file paths attached to the prompt
    json_schema: str | None = None  # JSON Schema text for a validated final answer
    fork_session: bool = False  # with resume_session: continue the conversation under a new session id
    max_budget_usd: float | None = None  # stop the run at this estimated spend
    web_search: bool = False  # live web search for this run
    # When set, the adapter streams: it calls on_event({"type": "text"|"tool", ...}) while the provider works.
    on_event: Callable[[dict], None] | None = field(default=None, repr=False, compare=False)


@dataclass
class RunResult:
    ok: bool
    text: str = ""
    usage: Usage = field(default_factory=Usage)
    session_id: str | None = None
    model: str | None = None
    error: str | None = None
    error_kind: str | None = None  # quota | auth | timeout | failed
    raw: str = ""
    usage_raw: dict | None = None  # the provider's usage object, verbatim
    # Seconds from the start of run(): "connected" (HTTP headers or first CLI output), "first_token", "total".
    timings: dict = field(default_factory=dict)
    # M2 (ledger v4): provider-reported context facts. None = not reported (unknown), never zero.
    context_window: int | None = None
    num_turns: int | None = None
    compactions: int | None = None  # native compaction events seen in the output
    compact_pre_tokens: int | None = None  # context size the provider reported before its last compaction
    # Context size of the provider's last model call (input + cache read + cache write). Only stream output
    # reports it per call; the final usage sums every call of an agent loop, so it is not a context size.
    context_tokens: int | None = None


def classify(text: str) -> str:
    if QUOTA.search(text or ""):
        return "quota"
    if AUTH.search(text or ""):
        return "auth"
    return "failed"


class Adapter:
    name = "base"
    binary: str | None = None
    paid = False
    can_edit = True
    # Whether RunRequest.read_only is enforced by the provider (a sandbox or permission mode), not only requested.
    enforces_read_only = False
    capabilities: dict = {}
    # How calls are authenticated, when the adapter itself decides it (an HTTP adapter sending an API key).
    # A CLI picks its own login, so CLI adapters leave it None: unknown stays unknown.
    auth_mode: str | None = None

    def __init__(self, config=None):
        self.config = config

    def accounting(self) -> dict:
        """auth_mode and billing_mode for the ledger row of a call.

        The owner may declare either in the provider config (extra.auth_mode, extra.billing_mode). A provider
        marked paid is always recorded as billing_mode "paid_api". Anything not declared stays None (unknown).
        """
        extra = getattr(self.config, "extra", None) or {}
        auth = extra.get("auth_mode") or self.auth_mode
        billing = extra.get("billing_mode")
        if self.paid or getattr(self.config, "paid", False):
            billing = "paid_api"
        return {
            "auth_mode": auth if isinstance(auth, str) else None,
            "billing_mode": billing if isinstance(billing, str) else None,
        }

    def available(self) -> bool:
        return self.binary is None or shutil.which(self.binary) is not None

    def stdin_text(self, req: RunRequest) -> str | None:
        """Text the CLI reads on stdin (a long prompt), or None. Windows caps a command line at 32,767 characters,
        so a prompt that carries a whole diff cannot go in argv: CreateProcess then fails with WinError 206, which
        Python reports as FileNotFoundError ("codex.EXE not found"), as seen on the owner's machine."""
        return None

    def build_command(self, req: RunRequest) -> list[str]:
        raise NotImplementedError

    def parse(self, stdout: str, stderr: str, returncode: int) -> RunResult:
        raise NotImplementedError

    def env(self) -> dict:
        return dict(os.environ)

    def stream_events(self, line: str) -> list[dict]:
        """Turn one stdout line of a streaming run into panel events. Adapters that stream override this."""
        return []

    # --- capability contract (see contract.py) ---

    def feature_support(self) -> dict[str, Capability]:
        """Optional provider features (capabilities.FEATURE_IDS) this adapter passes to its CLI. Unknown stays
        unverified."""
        return {}

    def permission_support(self) -> dict[str, Capability]:
        """Which project permission rules this adapter can enforce, by capability ID. Unknown stays unverified."""
        return {}

    def declared(self) -> dict[str, Capability]:
        """What this adapter can do. Anything an adapter does not declare stays unverified."""
        caps = {f: Capability(UNVERIFIED) for f in FIELDS}
        caps["persistent"] = Capability(UNSUPPORTED, "one process per run; persistent workers are planned for M2")
        if self.binary:
            caps["cancellation"] = Capability(
                SUPPORTED,
                "timeout kills the run: streaming runs kill the whole process tree, "
                "non-streaming runs kill the direct child process",
            )
        return caps

    def discover_models(self) -> list[ModelInfo]:
        """Ask the provider which models it offers. Raises NotImplementedError when it cannot be asked."""
        raise NotImplementedError

    def health(self) -> dict:
        """Whether the provider can be called now. Never contains a credential."""
        ok = self.available()
        detail = "ready" if ok else (f"{self.binary} is not on PATH" if self.binary else "not configured")
        return {"available": ok, "detail": detail}

    def contract(self, probe: bool = False, discover: bool = False) -> ProviderContract:
        """The declared contract; `probe` adds the CLI version, `discover` asks the provider for its models."""
        extra = getattr(self.config, "extra", None) or {}
        warnings: list[str] = []
        discovered: list[ModelInfo] = []
        if discover:
            try:
                discovered = self.discover_models()
            except NotImplementedError:
                warnings.append("model discovery is not supported for this provider")
            except Exception as exc:  # noqa: BLE001 - discovery is best effort; it becomes a warning
                warnings.append(f"model discovery failed: {str(exc)[:200]}")
        models, merge_warnings = merge_models(discovered, configured_models(self.config))
        return ProviderContract(
            name=getattr(self.config, "name", None) or self.name,
            type=extra.get("type") or self.name,
            binary=self.binary,
            version=_contract.probe_version(self.binary) if probe else None,
            capabilities=self.declared(),
            models=models,
            health=self.health(),
            warnings=warnings + merge_warnings,
        )

    def run(self, req: RunRequest) -> RunResult:
        cmd = self.build_command(req)
        # On Windows the CLIs are .cmd shims that CreateProcess cannot find by bare name.
        cmd[0] = shutil.which(cmd[0]) or cmd[0]
        if req.on_event is not None:
            return self._run_streaming(cmd, req)
        feed = self.stdin_text(req)
        try:
            proc = subprocess.run(
                cmd,
                cwd=req.workdir,
                env=self.env(),
                capture_output=True,
                text=True,
                # Provider CLIs print UTF-8; Windows would otherwise decode with its ANSI code page and fail.
                encoding="utf-8",
                errors="replace",
                timeout=req.timeout_s,
                **({"input": feed} if feed is not None else {"stdin": subprocess.DEVNULL}),
            )
        except (FileNotFoundError, OSError) as exc:
            return RunResult(False, error=_start_error(cmd, exc), error_kind="failed")
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout if isinstance(exc.stdout, str) else ""
            return RunResult(False, error=f"timed out after {req.timeout_s}s", error_kind="timeout", raw=out)
        result = self.parse(proc.stdout, proc.stderr, proc.returncode)
        if not result.ok and result.error_kind is None:
            result.error_kind = classify(f"{result.error}\n{proc.stderr}\n{proc.stdout[-2000:]}")
        return result

    def _run_streaming(self, cmd: list[str], req: RunRequest) -> RunResult:
        """Same as run(), but reads stdout line by line and reports progress through req.on_event."""
        feed = self.stdin_text(req)
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=req.workdir,
                env=self.env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.PIPE if feed is not None else subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                start_new_session=os.name != "nt",
            )
        except (FileNotFoundError, OSError) as exc:
            return RunResult(False, error=_start_error(cmd, exc), error_kind="failed")
        if feed is not None:

            def _feed():
                try:
                    proc.stdin.write(feed)
                    proc.stdin.close()
                except (OSError, ValueError):  # the CLI exited early; its own error says why
                    pass

            threading.Thread(target=_feed, daemon=True).start()
        err_chunks: list[str] = []
        reader = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read()), daemon=True)
        reader.start()
        timed_out = threading.Event()

        def _kill():
            timed_out.set()
            _kill_tree(proc)

        timer = threading.Timer(req.timeout_s, _kill)
        timer.start()
        out: list[str] = []
        t0 = time.monotonic()
        timings: dict = {}
        try:
            for line in proc.stdout:
                out.append(line)
                timings.setdefault("connected", round(time.monotonic() - t0, 2))
                for ev in self.stream_events(line):
                    if ev.get("type") == "text":
                        timings.setdefault("first_token", round(time.monotonic() - t0, 2))
                    try:
                        req.on_event(ev)
                    except Exception:  # a broken listener must not break the run
                        pass
            proc.wait()
        except BaseException:  # stopped from the panel (SIGTERM/Ctrl+C): do not leave the CLI running
            _kill_tree(proc)
            raise
        finally:
            timer.cancel()
        reader.join(timeout=5)
        stdout, stderr = "".join(out), "".join(err_chunks)
        if timed_out.is_set():
            return RunResult(False, error=f"timed out after {req.timeout_s}s", error_kind="timeout", raw=stdout)
        result = self.parse(stdout, stderr, proc.returncode)
        if not result.ok and result.error_kind is None:
            result.error_kind = classify(f"{result.error}\n{stderr}\n{stdout[-2000:]}")
        result.timings = {**timings, "total": round(time.monotonic() - t0, 2)}
        return result


# A prompt longer than this goes on stdin, far below the 32,767-character Windows command-line limit.
LONG_PROMPT = 8000


def _start_error(cmd: list[str], exc: OSError) -> str:
    """Why a CLI could not start, without blaming PATH when the binary exists."""
    if getattr(exc, "winerror", None) == 206 or sum(len(a) + 3 for a in cmd) > 32000:
        return f"could not start {cmd[0]}: the command line is too long for Windows ({exc})"
    if shutil.which(cmd[0]) is None and not Path(cmd[0]).exists():
        return f"{cmd[0]} not found on PATH"
    return f"could not start {cmd[0]}: {exc}"


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop a CLI and the processes it started (a .cmd shim starts node, a shell script starts children)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            os.killpg(proc.pid, 9)
    except (OSError, ProcessLookupError):
        proc.kill()
