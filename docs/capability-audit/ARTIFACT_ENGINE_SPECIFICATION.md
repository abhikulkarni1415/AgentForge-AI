# Artifact Engine Specification (Phase 5)

Design only. Builds on `artifact.py` from PR 6 (`42eb215`, unmerged): `FORMATS`, `check_path`, `validate`, `write`, `generate`, CLI `agentforge artifact write|generate|formats`, own branch + owner apply, secret scan, `MAX_BYTES = 2,000,000`.

## 1. Principles
1. Provider-independent: a provider (or a template) writes a **structured content plan** (JSON); Nexora renders the file deterministically. The model never writes binary formats directly.
2. Stdlib core; each heavy format lives in an optional adapter that is detected, never auto-installed.
3. A file is reported as created only after it exists, passes validation, and is registered.
4. Same isolation as today: artifacts land on a task branch/worktree and reach the owner's folder only through `apply`.

## 2. Format support plan
| Format | Generator | Dependency | Validation | Preview | Tier |
|---|---|---|---|---|---|
| TXT, MD | text | stdlib | UTF-8, size, secret scan; MD heading/link sanity | text | core (PR 6) |
| JSON | `json` | stdlib | parse; optional JSON Schema subset (stdlib checker) | pretty text | core (PR 6) |
| CSV | `csv` | stdlib | parse, column count, **formula-injection guard** | first 20 rows | core (PR 6 + guard) |
| HTML | text | stdlib | `html.parser` well-formedness; flag `<script>`, `on*=` handlers, `javascript:` URLs, remote resources (policy: strip or refuse) | text/opened locally | core |
| XML | `xml.etree` writer | stdlib (+ `defusedxml` 0.7.1, PSFL, optional for parsing untrusted XML) | parse with entity expansion disabled | text | core |
| YAML | restricted emitter (scalars, lists, maps) | stdlib; PyYAML 6.0.5 (MIT) optional for round-trip validation with `safe_load` | re-parse when PyYAML present, else structural check | text | core |
| SVG | XML writer | stdlib | XML parse; refuse `<script>`, `foreignObject`, external `href` | image in panel/Studio | core |
| ZIP | `zipfile` | stdlib | entry count/size limits, no absolute or `..` names, no symlinks, compression-ratio limit | file listing | core |
| Mermaid / flowchart source | text | stdlib | syntax smoke check (diagram keyword, balanced blocks) | Studio/VS Code renders | core |
| PDF | ReportLab 5.1.3 (BSD, py ≥3.10, released 2026-12-01) | optional `[pdf]` | magic `%PDF-`, page count ≥1, text extraction of headings when possible | page 1 PNG if Pillow present | optional |
| DOCX | python-docx 1.2.0 (MIT) | optional `[docx]` | open with python-docx; zip integrity; **no macros** (`.docx` only, never `.docm`) | heading outline | optional |
| XLSX | openpyxl 3.1.5 (MIT) | optional `[xlsx]` | open; formulas only from an allow-list of functions; formula-injection guard on data cells; no external links; never `.xlsm` | sheet/row summary | optional |
| PPTX | python-pptx 1.0.2 (MIT) | optional `[pptx]` | open; slide count; no macros (`.pptx` only) | slide titles | optional |
| Data analysis for reports | pandas 3.1.2 (BSD-3, py ≥3.11) | optional `[data]` | — | — | optional (heavy; only for Scenario 4) |
| Diagram render (SVG/PNG) | graphviz 0.21 (MIT, needs Graphviz binary) or `@mermaid-js/mermaid-cli` 12.2.0 (MIT, needs Node + headless Chromium) | optional | output exists, size > 0 | image | optional |
| Image ops (thumbnails, previews) | Pillow 13.0.0 (MIT-CMU, py ≥3.11) | optional `[image]` | `Image.verify()` | image | optional |

Versions and licences read from PyPI/npm on 2026-12-16. openpyxl (2024-06) and python-pptx (2024-08) have no release in over a year: acceptable but tracked as maintenance risk.

## 3. Advanced artifacts (optional connector adapters, off by default)
| Type | Candidate | Status / evidence | Constraints |
|---|---|---|---|
| Speech, audio, transcription, image, video generation | ElevenLabs (an MCP connector is attached to this owner's Claude account) | Paid credits per generation | Owner budget per generation; data-sharing third-party; results downloaded into the artifact store, never auto-published |
| Video assembly / transcoding | FFmpeg (system binary) | LGPL/GPL depending on build | Invoked through the tool layer with timeouts; no network |
| Programmatic video | Remotion 4.0.550 | Licence: free only for individuals, companies ≤3 employees, non-profits; **"not allowed to copy or modify Remotion code for the purpose of selling ... your own derivative"** | Do not bundle into Nexora; owner decides licence before any use |
| 3D assets | Blender (GPL, CLI `blender -b`) | Not evaluated live | Separate process, sandboxed; Future |
| Interactive reports | Self-contained HTML | stdlib | Same HTML safety rules; no remote scripts |
Nothing here is implemented with assumed APIs: each adapter must cite the provider's official API docs at build time.

## 4. Artifact contract (metadata record)
```json
{"artifact_id": "art_<ulid>", "task_id": "...", "project_id": "...",
 "type": "pdf", "filename": "report.pdf", "mime": "application/pdf",
 "location": "<worktree>/<relative path>",          // authorized root only
 "created_at": "2026-12-16T19:00:00Z", "version": 1, "parent_version": null,
 "generator": {"engine": "artifact/pdf@1", "adapter": "reportlab 5.1.3", "provider": "claude", "model": "..."},
 "sha256": "...", "size_bytes": 12345,
 "validation": {"status": "passed|failed", "checks": [{"name": "magic", "ok": true}], "validator_version": "1"},
 "sources": [{"kind": "file|url|graph|connector", "ref": "...", "hash": "..."}],
 "preview": {"available": true, "ref": "previews/art_x_p1.png"},
 "export": {"available": true, "formats": ["pdf"]},
 "sensitivity": "public|internal|confidential",   // from sensitivity.classify
 "owner": "project owner", "access": {"read": ["owner"], "write": ["owner"]}}
```
Stored as a ledger table `artifacts` (+ `artifact_versions`); the file itself stays in git (task branch) so version history = git history plus the metadata rows.

## 5. Lifecycle
1. Understand request → `artifact.<format>.create` capability ID.
2. Select generator (format table; refuse if optional adapter missing, with install hint, no auto-install).
3. Content plan: provider returns JSON matching the format's plan schema (headings, paragraphs, tables, charts, slides). Validated before rendering. Claude `--json-schema` used when available, else parse + validate.
4. Render deterministically in the worktree (child process with timeout and output size limit).
5. Validate format (table §2).
6. Verify completeness: every planned section present; tables row counts; no placeholder text (`TODO`, `lorem`).
7. Preview where supported.
8. Save: secret scan, sensitivity classification, path checks.
9. Register metadata.
10. Return the artifact reference (id, path, validation result).
11. Edit/regenerate: new version with `parent_version`; previous version kept.
12. History: `agentforge artifact history <id>`.
13. Export (copy to owner-chosen path inside the project via `apply`) and delete (owner, `--yes`, removes file on branch and marks record deleted).

## 6. Security controls
| Threat | Control |
|---|---|
| Path traversal, absolute paths, `.git` writes | `check_path` (exists in PR 6), plus resolved-path check against worktree root |
| Unauthorized overwrite | create-only by default; overwrite requires new version + owner apply |
| Cross-project leakage | artifact root is the task worktree of that project; sources restricted to the same project unless cross-repo is approved |
| Unsafe archive extraction | ZIP reader: reject absolute, `..`, symlink entries; cap entries (10,000), total size (200 MB) and ratio (100:1) |
| Macros | only `.docx/.xlsx/.pptx`; refuse `.docm/.xlsm/.pptm`; scan `[Content_Types].xml` for `vbaProject` |
| Spreadsheet formula injection | cells starting with `= + - @ \t \r` from data are prefixed with `'`; real formulas only from the plan's formula field and an allow-list |
| Untrusted executable content | HTML/SVG active content refused or stripped; no `.exe/.bat/.ps1/.sh` artifacts unless the request is a source project and the owner applies it |
| External uploads | engine never uploads; connector adapters need per-call owner approval and data-sharing check |
| Secret inclusion | `gates.secret_scan` on content and on the content plan |
| Unbounded generation | per-format limits (bytes, pages, rows, slides), per-task artifact count, render timeout |

## 7. CLI and MCP surface (proposed)
`agentforge artifact formats | plan | create | validate | preview | history | export | delete`; MCP tool `agentforge_artifact` (create/validate, never export/delete). Extension: Auto mode already routes simple text formats; add preview pane and "Open file" after apply.

## 8. Acceptance tests (to write in M5)
Per format: create → validate → registry row → re-validate after apply; negative tests for each threat in §6; missing optional adapter returns a clear refusal; content-plan schema violations rejected; no file reported when validation fails.
