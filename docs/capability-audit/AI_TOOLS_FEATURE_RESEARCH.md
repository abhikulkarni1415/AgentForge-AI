# AI Developer Tools: Capability Research (Phase 1)

Prepared 2026-12-16. Sources are official documentation pages fetched on 2026-12-16 (some served from a cached copy dated 2026-10-05 to 2026-12-16, noted below). No tool was installed and no CLI was executed for this research. Installed versions come from Nexora's own record of the owner's PC (`docs/PROVIDERS.md:37`).

Verification labels used here:
- **DOC**: stated in official documentation (link given).
- **DOC-PARTIAL**: official page names the feature but gives no detail.
- **UNKNOWN**: not found in official sources checked; not assumed.
- **LOCAL**: confirmed on the owner's machine by Nexora's earlier runs.

## 0. Market changes that affect this audit (verified)
| Change | Evidence | Effect on Nexora |
|---|---|---|
| **Cursor is now "Grok Build"** (SpaceX acquisition; renamed Dec 2026). `cursor.com/docs/agent/overview` redirects to `docs.grok.com/build/...` | HTTP 302 observed 2026-12-16; [Cursor blog: joining SpaceX](https://cursor.com/blog/joining-spacex); [The New Stack](https://thenewstack.io/spacex-cursor-grok-build/) | Treat "Cursor" column as Grok Build. Still a closed IDE: comparison only, no integration |
| **Windsurf is now "Devin Desktop"** (Cognition). `docs.windsurf.com` redirects to `docs.devin.ai`; Cascade is legacy ("no longer starts new conversations"), replaced by Devin Local | [docs.devin.ai/desktop/cascade](https://docs.devin.ai/desktop/cascade) | Comparison only |
| **Antigravity now has an App, IDE, CLI and a Python SDK** (`pip install google-antigravity`) | [antigravity.google/llms.txt](https://antigravity.google/llms.txt), [SDK page](https://antigravity.google/product/antigravity-sdk/) | Nexora's agy adapter is BLOCKED on terms for unattended use. An official SDK is a documented programmatic interface: **re-evaluate the block** after the owner reads the SDK terms (not done here) |
| Codex docs moved to `learn.chatgpt.com/docs/codex/...` (302 from developers.openai.com) | observed 2026-12-16 | Update links in `docs/PROVIDERS.md` |

## 1. Claude Code CLI
Version: owner LOCAL 2.1.348. Docs reference features up to v2.1.339. Sources: [features overview](https://code.claude.com/docs/en/features-overview), [CLI reference](https://code.claude.com/docs/en/cli), [checkpointing](https://code.claude.com/docs/en/checkpointing), [sandboxing](https://code.claude.com/docs/en/sandboxing).
Auth: claude.ai paid plan (Pro/Max/Ultra/Team/Enterprise) or Console API key, or Bedrock / Google Cloud / Foundry / gateway. Billing: plan limits or API usage. Platforms: macOS, Linux, Windows (sandbox needs WSL2).

| Capability | Interface | Evidence | Notes for Nexora |
|---|---|---|---|
| Non-interactive run `-p`, `--output-format text/json/stream-json`, `--input-format stream-json`, `--include-partial-messages` | CLI | DOC (CLI ref) | Nexora already uses stream-json |
| Resume / continue / fork session (`-r`, `-c`, `--fork-session`, `--session-id`, `--name`) | CLI | DOC | Nexora uses `--resume`; fork not used |
| Permission modes `default, acceptEdits, plan, auto, dontAsk, bypassPermissions`; `--allowedTools`, `--disallowedTools` | CLI | DOC | Nexora uses `plan`/`acceptEdits` only |
| `--worktree`/`-w` isolated git worktree, `--tmux` | CLI | DOC | Overlaps Nexora worktrees |
| `--effort`, `--model`, `--fallback-model`, `--max-turns`, `--max-budget-usd`, `--json-schema` structured output | CLI (print mode for budget/turns/schema) | DOC | `--max-budget-usd`, `--json-schema`, `--max-turns` are unused by Nexora and directly useful |
| Background sessions and agent view (`--bg`, `claude agents`, `claude daemon`, `claude stop/rm/respawn`) | CLI | DOC | Possible persistent-worker substitute (needs test) |
| Subagents, dynamic workflows, cross-session messaging | CLI, extension | DOC | Provider-native; Nexora's own collab is cross-provider |
| Skills, plugins, marketplaces, hooks (shell/HTTP/MCP/prompt/subagent at lifecycle events) | CLI, extension | DOC | `--bare` skips auto-discovery (owner rule: never use `--bare`) |
| MCP client (`--mcp-config`, `claude mcp add`), tool search | CLI, extension | DOC | Nexora MCP server is already usable from Claude |
| Checkpoints and `/rewind` (code and/or conversation, summarize from/up to here; 100 checkpoints; Bash-only changes not tracked) | CLI, extension | DOC | Session-level, not a VCS |
| Bash sandboxing (`/sandbox`): writes limited to start folder, network asks; macOS, Linux, WSL2; **"isn't a security boundary"** | CLI | DOC | Confirms: Nexora must not treat provider sandbox or worktree as security boundary |
| Chrome browser integration (`--chrome`) | CLI, extension | DOC | Provider-native browser |
| Code intelligence (LSP plugins) | CLI, extension | DOC | Nexora has no LSP |
| Remote Control, cloud sessions (`--teleport`), gateway | CLI | DOC | Not relevant for core |
| Artifacts (publish output as private web page) | CLI | DOC | Account-bound; not reusable by Nexora |
| Context usage display `/context`, `/usage`, auto compaction | CLI, extension | DOC | Nexora's chat_guard reads usage from stream |

## 2. Claude Code VS Code extension
Source: [vs-code.md](https://code.claude.com/docs/en/vs-code.md). Requires VS Code ≥ 1.94.0 and paid plan or Console. Ships its own copy of Claude Code.
Features (DOC): chat panel with open-file and selection context (can be excluded); @-attach files; reads terminal commands and open tabs (with ask/off controls); queue messages; model and effort switch; Mermaid diagrams in responses; context usage and prompt-cache indicators; permission modes (auto default from v2.1.283; Manual approves each edit); plan review before start; per-edit review; session changes review; rewind and fork from a message; commit and open PR; Jupyter notebooks; multiple sessions, groups, archive, resume past and cloud sessions; background tasks; MCP, plugins, Chrome; built-in IDE MCP server exposing diagnostics to the CLI. CLI-only items listed on a separate page (not fetched: UNKNOWN in detail).

## 3. Codex CLI
Version: owner LOCAL codex-cli 0.177.4; docs page shows v0.143.0 in screenshots. Sources: [Codex CLI](https://learn.chatgpt.com/docs/codex/cli), [approvals and security](https://learn.chatgpt.com/docs/agent-approvals-security.md).
Auth: ChatGPT sign-in or other methods (API key). Platforms: macOS, Linux, Windows (native MXC sandbox; WSL2 uses Linux implementation; WSL1 unsupported from 0.115).

| Capability | Evidence | Notes |
|---|---|---|
| Interactive terminal loop with steering, diff and command inspection | DOC | — |
| `codex exec` non-interactive for scripts/CI | DOC | Nexora uses it |
| Model, reasoning effort, permissions and allowed commands control | DOC | Nexora sets `--sandbox` only |
| Sandbox modes read-only / workspace-write (network off by default) / danger-full-access; approval policies on-request, never, granular (`untrusted` retired); OS: macOS Seatbelt, Linux bwrap+seccomp, Windows MXC | DOC | Protected paths `.git`, `.agents`, `.codex`, `.aws` stay read-only |
| `codex resume` (search older local chats) | DOC | Nexora uses `exec ... resume <id>` |
| `--image` attachment | DOC | Multimodal path for Nexora via adapter |
| `--search` live web search | DOC | Provider-native web search |
| `codex mcp` add local/remote servers, auth | DOC | — |
| Code review of uncommitted changes, commit, or base branch (`/review`) | DOC | Can back Nexora's independent review |
| Skills, plugins, subagents | DOC | Provider-native |
| `/init` creates AGENTS.md, `/status`, `/permissions`, `/model` | DOC | — |
| Git checkpoints (recommended practice, not a built-in rewind) | DOC | — |
| Hooks, cloud tasks from CLI | UNKNOWN on fetched page | — |

## 4. Codex IDE extension
Source: [Codex IDE](https://learn.chatgpt.com/docs/codex/ide.md) (cached 2026-12-06). Editors: VS Code, Cursor, Windsurf, VS Code Insiders, Xcode, JetBrains. Features (DOC): sidebar chat; open file / selection / recent chats as context; in-place diffs with keep-what-you-want; follow-ups in review; cloud delegation to Codex web; git checkpoints. Approval-mode names, model switch, images, MCP, Windows specifics: UNKNOWN on that page.

## 5. Antigravity IDE / App
Version: owner LOCAL agy 1.5.32. Sources: [llms.txt](https://antigravity.google/llms.txt), [permissions](https://antigravity.google/docs/permissions/).
Features (DOC-PARTIAL unless noted): Antigravity App (parallel agents command center); IDE; extensions for VS Code, JetBrains, Visual Studio, Zed, Xcode, Eclipse; artifacts (plans, walkthroughs, diffs, diagrams, screenshots); implementation plan; walkthrough; browser use (browser subagent); subagents, swarm, teamwork, dynamic workflows, remote agents; rules, skills, MCP, plugins, hooks; workflows (deprecated); model selection and thinking levels; review changes.
Permissions (DOC): `action(target)` rules in Deny > Ask > Allow for `read_file, write_file, read_url, execute_url, download_url, command, mcp`; presets Request Review (default, sandbox), Auto (needs sandbox; account-type dependent), Turbo (no sandbox). Terminal sandbox: workspace + temp only, no network. Every file upload needs one-time approval. Remote Agents default to Turbo.

## 6. Antigravity CLI
Source: [product page](https://antigravity.google/product/antigravity-cli/) (cached 2026-12-16). DOC: terminal agents, parallel subagents (`/agents`), `/config` permissions, slash commands for plugins, MCP, skills, hooks; first-launch workspace trust. Auth, platforms, headless/automation use, pricing: **UNKNOWN** on the page. Unattended use remains BLOCKED for Nexora until terms are confirmed.

## 7. Gemini CLI
Sources: [llms.txt](https://geminicli.com/llms.txt), [sandbox](https://geminicli.com/docs/cli/sandbox). Not installed on the owner's PC (no record). Open-source repository `google-gemini/gemini-cli`.
DOC features: extensions, agent skills, checkpointing, rewind, headless mode, hooks, IDE integration, MCP servers, model routing and selection, plan mode, subagents and remote subagents, settings, telemetry, token caching, custom commands, enterprise config, `.geminiignore`, GEMINI.md, trusted folders, session resume and management, web search and fetch, memory management, todos.
Sandbox (DOC): macOS Seatbelt profiles; Docker/Podman; **Windows native sandbox** via `icacls` Low integrity (persists after session); gVisor; LXC (experimental); per-tool sandboxing; sandbox expansion prompts.
Nexora status: no adapter. Candidate for a future adapter because it is open source and has a documented headless mode.

## 8. GitHub Copilot
Sources: [feature matrix](https://docs.github.com/en/copilot/reference/copilot-feature-matrix) (cached 2026-12-11; VS Code 1.108.0), [Copilot CLI](https://docs.github.com/en/copilot/concepts/agents/copilot-cli/about-copilot-cli) (cached 2026-10-05).
VS Code (DOC): completions, next edit suggestions, chat, agent mode, edit mode, MCP, code review, custom agents, custom instructions, prompt files, agent skills, checkpoints, code referencing, workspace indexing; vision and BYOK preview.
Copilot CLI (DOC): interactive and `-p`; plan mode; tool approvals (`--allow-tool`, `--deny-tool`, deny wins); MCP; custom agents; skills; hooks; `/model`, reasoning levels on some models; BYOK (OpenAI-compatible, Azure OpenAI, Anthropic); multiple sessions, resume, auto and `/compact`; delegation to cloud agent (`--cloud`); Linux/macOS/Windows; billing in AI credits by tokens; org policy must enable CLI.
Nexora status: no adapter; a Copilot CLI adapter is technically possible (documented `-p`), subject to the owner having a plan.

## 9. Cursor (now Grok Build)
Source: [docs.grok.com agent overview](https://docs.grok.com/build/agents-window/agent/overview) (reached via cursor.com redirect). DOC: agent side pane; tools (codebase search, web search, read files incl. images, edit, shell, browser control, image generation, clarifying questions); checkpoints (local, separate from git); rules; queued messages and steering; side chats; conversation search via local index; `/goal` long-running objectives; Projects (coordinator delegates to agents); TUI. MCP, hooks, CLI details: not on that page (UNKNOWN here).

## 10. Windsurf (now Devin Desktop)
Source: [docs.devin.ai/desktop/cascade](https://docs.devin.ai/desktop/cascade). DOC: Code and Chat modes; todo list and background planning agent; named checkpoints and revert (irreversible); workflows (`/name`, `.devin/workflows/`); worktrees with `post_setup_worktree` hook; linter auto-fix; 40 tool calls per prompt default; queued messages; voice input; Problems panel; `.devinignore`; @-mention past conversations. Memories, MCP details, previews: UNKNOWN on that page.

## 11. Cross-tool observations
1. Every leading tool now has: plan mode, subagents, skills, hooks, MCP client, checkpoints/rewind, resume, and permission rules. These are **provider-native**; Nexora should expose and govern them, not rebuild them.
2. No tool treats a git worktree as a security boundary. Claude says its Bash sandbox "isn't a security boundary"; Codex, Gemini and Antigravity use OS sandboxes (Seatbelt, bwrap/seccomp, Windows MXC / icacls). Nexora has no OS sandbox of its own.
3. What Nexora has that the single-vendor tools do not: cross-vendor independent review, honest cross-provider token accounting, data-sharing policy before routing, controlled self-improvement with owner approval, and provider-neutral handoffs.
4. Document/office artifact generation (PDF, DOCX, XLSX, PPTX) is not a documented core feature of any CLI above. Antigravity "artifacts" are plans, walkthroughs, diffs, diagrams and screenshots, not office files. This is a real differentiation space for Nexora.

## 12. Unknowns to verify later (owner's PC, read-only, no paid call)
`claude --help`, `codex --help`, `codex exec --help`, `agy --help` output on the owner's machine; Antigravity SDK and CLI terms for automated use; Copilot CLI plan availability; Gemini CLI install decision.
