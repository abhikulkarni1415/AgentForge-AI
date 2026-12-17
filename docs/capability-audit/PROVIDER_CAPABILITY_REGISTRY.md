# Provider Capability Registry (Phase 4, detail)

Design of the registry that capability-based routing reads. It extends what already exists in `adapters/contract.py:ProviderContract` (11 capability fields per adapter today: auth, model_discovery, model_selection, reasoning, resume, streaming, tools, usage, quota, context_limit, unattended, plus cancellation for HTTP). Nothing is implemented yet.

## 1. Entry schema
```toml
[[capability]]
provider = "codex"                 # adapter name in config
id = "exec.command.sandboxed"      # capability ID (UNIFIED_CAPABILITY_ARCHITECTURE.md §3)
status = "supported"               # supported | unverified | experimental | unsupported | blocked
mechanism = "--sandbox workspace-write"   # documented flag, command or endpoint; never invented
min_version = ""                   # empty when unknown
verified_version = "0.177.4"
verified_at = "2026-12-16"
evidence = "https://learn.chatgpt.com/docs/agent-approvals-security.md"  # doc URL or test id
verified_by = "doc"                # doc | local-probe | test | live-run
platforms = ["windows", "linux", "macos"]
auth = "cli-login"                 # cli-login | api-key-env | none
billing = "subscription or API"    # as documented; "unknown" when not documented
permissions = "writes limited to workspace; network off by default"
resources = ""                     # e.g. "WSL2 required"
notes = ""
```
Storage: one TOML file per provider under the user config directory, generated from the adapter's `ProviderContract` plus overrides; `capability_lifecycle.py` stores history and diffs. Native capabilities (artifacts, graph, workflows) are registered by provider `native`.

## 2. Initial registry (status recorded today, plus documented-but-unused items)
`now` = what the adapter's contract says at `42eb215`. `doc` = official documentation (see `AI_TOOLS_FEATURE_RESEARCH.md`). Items marked **add** are documented but not wired; they stay `unverified` until a local `--help` probe on the owner's PC confirms the flag.

### claude (Claude Code CLI, LOCAL 2.1.348)
| Capability ID | now | Mechanism | Action |
|---|---|---|---|
| chat.read_only / plan.read_only | supported | `--permission-mode plan` | keep |
| edit.workspace | supported | `--permission-mode acceptEdits` in worktree | keep |
| chat.stream | supported | `--output-format stream-json` | keep |
| session.resume | supported | `--resume <id>` | keep |
| session.fork | — | `--fork-session` (doc) | add |
| model.select / reasoning.effort | supported | `--model`, `--effort` | keep |
| model.fallback | — | `--fallback-model` (doc) | add (P2) |
| tools.permission_rules | partial | `--allowedTools`, `--disallowedTools` (doc) | add (P0, I02) |
| exec.command.sandboxed | — | `/sandbox` settings, macOS/Linux/WSL2 only (doc) | add as `unverified` on Windows-native = unsupported |
| limit.turns / limit.budget_usd | — | `--max-turns`, `--max-budget-usd` (print mode, doc) | add (P1, I09) |
| output.json_schema | — | `--json-schema` (print mode, doc) | add (P1: structured plans/verdicts) |
| web.search / web.fetch | — | built-in web tools (doc, features overview) | add, gated by policy |
| browser.chrome | — | `--chrome` (doc) | register as `blocked` until owner opts in |
| usage.report / usage.cache | supported | stream-json result | keep |
| context.window_report | supported | `contextWindow` in modelUsage | keep |
| model.discovery | unsupported | — | keep |
| background.session | — | `--bg`, `claude agents`, `claude daemon` (doc) | evaluate for J02 |
| unattended | supported | `-p` | keep; never `--bare` (owner rule) |

### codex (Codex CLI, LOCAL 0.177.4)
| Capability ID | now | Mechanism | Action |
|---|---|---|---|
| chat.read_only | supported | `--sandbox read-only` | keep |
| edit.workspace + exec.command.sandboxed | supported | `--sandbox workspace-write` (Seatbelt / bwrap+seccomp / Windows MXC; network off) | record OS mechanism; P0 I01 |
| chat.stream | supported | `exec --json` JSON Lines | keep |
| session.resume | supported | `exec ... resume <id>` | keep |
| model.select / reasoning.effort | supported | `--model`, `-c model_reasoning_effort=` | keep |
| model.discovery | experimental | `codex debug models` | keep |
| tools.permission_rules | — | approval policy `on-request/never/granular` (doc) | add (P0 I02) |
| input.image | — | `--image` (doc) | add (P2 A15) |
| web.search | — | `--search` (doc) | add, gated (P1 G01) |
| review.diff | — | `/review` interactive (doc); exec equivalent UNKNOWN | probe |
| usage.report | supported (no cost) | exec JSON | keep |
| context.window_report | unverified | — | keep |

### agy (Antigravity CLI, LOCAL 1.5.32)
| Capability ID | now | Note |
|---|---|---|
| unattended | **blocked** | terms unclear for automated use; official Python SDK now exists (`google-antigravity`), owner to read SDK/CLI terms |
| session.resume | supported | `--conversation <id>` |
| model.discovery / model.select | supported | `agy models`, `--model` |
| chat.stream | unsupported | one JSON reply |
| reasoning.effort | unsupported | level is part of model id |
| exec.command.sandboxed | unverified | IDE terminal sandbox documented; CLI flag UNKNOWN |
| tools.permission_rules | unverified | Deny/Ask/Allow rules documented for the product; CLI mapping UNKNOWN |

### openai_compat (FreeLLMAPI and similar)
Text only: `chat.read_only`, `chat.stream` (SSE), `usage.report` when returned. `edit.workspace`, `session.resume`, `reasoning.effort`: unsupported. Never selected for operations that require edits; data-sharing rule applies (third-party).

### Candidate adapters (not built; each needs owner approval)
| Provider | Documented headless interface | Why consider | Blockers |
|---|---|---|---|
| Gemini CLI | headless mode (doc) | open source; Windows native sandbox | not installed; billing per Google account |
| GitHub Copilot CLI | `copilot -p`, `--allow-tool/--deny-tool` (doc) | permission rules and BYOK | needs plan; org policy |
| Antigravity SDK | Python SDK (doc) | official programmatic path | terms; compiled runtime wheel (heavy dependency → optional adapter only) |

## 3. Detection (no paid calls)
1. `probe_version` (`<cli> --version`) on start and daily; version change → mark provider capabilities `unverified` (except those verified by doc for that version range).
2. `--help` text probes confirm flags exist (`--fork-session`, `--json-schema`, `--max-budget-usd`, `--image`, `--search`); store hash of help output as evidence.
3. Live verification only inside an approved budget; a successful run upgrades `verified_by` to `live-run`.
4. `agentforge providers capabilities` (exists) prints the registry; add `--json` for the panel and Studio.

## 4. Rules
- Never record a capability without a documented mechanism or a local probe.
- `unsupported` and `blocked` are never routed to.
- Provider-native features that move code off the machine (cloud sessions, remote agents, `--cloud`) are `blocked` by default per project.
