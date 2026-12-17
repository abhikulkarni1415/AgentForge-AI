# Integration and Compatibility Report (Phase 8)

Versions and licences read from the official npm and PyPI registries on 2026-12-16 (no install). "Owner PC" versions from `docs/PROVIDERS.md`. Nothing was installed.

## 1. Provider CLIs and SDKs
| Integration | Latest (registry) | Owner PC | Licence | Official interface | Auth | Windows | Restrictions / risk | Nexora status | Recommendation |
|---|---|---|---|---|---|---|---|---|---|
| Claude Code CLI | `@anthropic-ai/claude-code` 2.1.349 | 2.1.348 | proprietary ("see README") | `claude -p`, stream-json (doc) | CLI login (plan or Console) | yes; Bash sandbox needs WSL2 | never `--bare` (owner rule); plan limits | VERIFIED adapter | Keep; add documented flags (registry §2) |
| Codex CLI | `@openai/codex` 0.178.0 | 0.177.4 | Apache-2.0 | `codex exec --json` (doc) | ChatGPT login or key | yes, native MXC sandbox | cold start up to 3 s | VERIFIED adapter | Keep; add approval policy, `--image`, `--search` |
| Antigravity CLI | not on npm/PyPI as CLI | agy 1.5.32 | proprietary | CLI product page (doc, sparse) | Google account | UNKNOWN on page | unattended use **BLOCKED** (terms) | adapter exists, blocked | Keep blocked until owner reads terms |
| Antigravity SDK | `google-antigravity` 0.1.24 (Apache-2.0, py ≥3.10) | not installed | Apache-2.0 package; service terms separate | Python SDK (doc) | UNKNOWN | wheels per platform (compiled runtime) | early version (0.1.x); heavy binary | none | Optional adapter candidate only after terms check; never in core |
| Gemini CLI | `@google/gemini-cli` 0.74.0 | not installed | Apache-2.0 | headless mode (doc) | Google account / API key | yes (native icacls sandbox) | install needs approval | none | Candidate adapter, P2 |
| GitHub Copilot CLI | `@github/copilot` 1.0.128 | not installed | proprietary ("see LICENSE") | `copilot -p`, tool allow/deny (doc) | GitHub plan | yes (PowerShell/WSL) | AI credits; org policy | none | Candidate adapter, P3, only if owner has a plan |
| FreeLLMAPI (owner's OpenAI-compatible server) | — | `http://127.0.0.1:31415/v1` | — | OpenAI-compatible HTTP | API key env | yes | third-party data sharing; never live-verified | IMPLEMENTED BUT UNVERIFIED | One approved smoke test |
| Cursor (Grok Build), Devin Desktop | — | — | proprietary | IDEs, no documented headless API used by Nexora | — | — | — | — | Comparison only |

## 2. Artifact and analysis libraries (all optional extras, none in core)
| Library | Version | Licence | Python | Last release | Purpose | Risk |
|---|---|---|---|---|---|---|
| ReportLab | 5.1.3 | BSD | ≥3.10, <4 | 2026-12-01 | PDF | low |
| python-docx | 1.2.0 | MIT | ≥3.9 | 2025-06-16 | DOCX | low |
| openpyxl | 3.1.5 | MIT | ≥3.8 | 2024-06-28 | XLSX | maintenance cadence slow |
| python-pptx | 1.0.2 | MIT | ≥3.8 | 2024-08-07 | PPTX | maintenance cadence slow |
| pandas | 3.1.2 | BSD-3-Clause | ≥3.11 | 2026-11-30 | data analysis (Scenario 4) | heavy (numpy); only `[data]` extra |
| graphviz (Python) | 0.21 | MIT | ≥3.9 | 2025-06-15 | diagram render | needs Graphviz system binary |
| @mermaid-js/mermaid-cli | 12.2.0 | MIT | Node | — | Mermaid render | needs headless Chromium; heavy |
| Pillow | 13.0.0 | MIT-CMU | ≥3.11 | 2026-10-16 | previews | low |
| PyYAML | 6.0.5 | MIT | ≥3.10 | 2026-12-15 | YAML validation | use `safe_load` only |
| defusedxml | 0.7.1 | PSFL | any | 2021-03-08 | safe XML parsing | old but stable; stdlib `xml` with entities off is a fallback |

## 3. Media, browser and code-intelligence integrations
| Integration | Version / licence | Use | Windows | Security | Recommendation |
|---|---|---|---|---|---|
| ElevenLabs | Python SDK `elevenlabs` 2.84.0 (MIT); MCP connector already attached to the owner's Claude account | speech, audio, image, video generation, transcription | yes (HTTP) | paid credits; uploads content to a third party | Optional connector; per-call owner approval and budget |
| FFmpeg | system binary, LGPL/GPL by build | transcode, assemble | yes | run through tool layer, no network | Optional; detect, never bundle |
| Remotion | 4.0.550, custom licence (free ≤3 employees; derivative-resale clause) | programmatic video | Node | licence risk for a commercial product | Do not integrate without owner licence decision |
| Blender | GPL, `blender -b` | 3D | yes | heavy; sandbox | Future |
| Playwright | 1.66.0, Apache-2.0 (npm and PyPI) | browser automation, screenshots | yes | downloads browsers; untrusted pages | Optional connector (M7/Future) |
| tree-sitter (py) | 0.27.0, py ≥3.11 | non-Python symbols (E04) | wheels | native code | Optional `[symbols]` extra, P2 |

## 4. Smallest recommended set
- **M5 core:** no new runtime dependency. Stdlib covers TXT, MD, JSON, CSV, HTML, XML, YAML (restricted emitter), SVG, ZIP, Mermaid source, MCP stdio client, tool layer.
- **M5 optional extras (owner installs when needed):** `[office] = reportlab, python-docx, openpyxl, python-pptx`; `[image] = pillow`. Four of the five are MIT/BSD and pure Python or wheel-only.
- **Later:** `[data] = pandas`, `[diagram] = graphviz`, `[symbols] = tree-sitter`, browser and media connectors.

## 5. Failure behaviour and fallback
Missing optional library → refusal with the exact `pip install` line, never auto-install. Missing system binary (Graphviz, FFmpeg) → refusal, Mermaid source still produced. Provider CLI missing or older than `min_version` → capability `unsupported`, router skips it. Network refusal → `policy_denied` with host.
