# Connector SDK and hub

Module: `connectors.py`. CLI: `agentforge connectors list|health|enable|disable|call|audit`.

## Contract
Subclass `Connector` and implement:
- `name`, `version`, `description`;
- `capabilities()`: a list of `Capability(name, mode="read"|"write", description, scopes)`;
- `health()`;
- `call(capability, params)`.

The M2 contract (`describe()`, `fetch(query)`) is kept.

Authentication is only a reference (`auth_ref`, the name of an environment variable). The hub never reads or
logs its value; `describe()` shows only whether it is set.

## What the hub enforces on every call
- registration, and enable or disable state (persisted);
- capability existence and the scopes granted in config;
- `write` capabilities need `allow_write = true` **and** a one-time `Approval(connector, capability)`;
- per-connector `timeout_s` (a timed-out call is reported as "may still complete") and `rate_per_min`;
- accounting: calls, failures, refusals and seconds;
- an audit log (`.agentforge/connectors/audit.jsonl`) with redacted parameters;
- safe failure: errors are returned as results;
- an untrusted envelope around output, with a prompt-injection check (`injection_suspect`) and secret redaction.

## Configuration
```toml
[connectors.local-docs]
root = "notes"          # the only folder it can read
allow_write = false
rate_per_min = 60
[connectors.rss]
enabled = false          # network
hosts = ["example.org"]
```

## Reference set (implemented, stdlib)
| Connector | Capabilities |
|---|---|
| `git` | Read-only `log`, `status` and `show` (validated revision and path) for workspace repositories |
| `local-docs` | `list`, `read` and `search` inside one folder (no traversal, hidden files or symlinks); `write` needs approval |
| `rss` | `fetch` from allow-listed hosts. Every redirect is re-checked. Feeds with DTDs or entities are refused. Size-capped |
| `mcp:*` | Servers in `.mcp.json` are discovered as descriptors only; they are never started and cannot be enabled |

## Evaluation candidates (not connected in M3)
| Group | Candidates | Recommended path |
|---|---|---|
| Software | GitHub, GitHub Projects, GitLab, Bitbucket, Jira, Jenkins, Docker, Playwright, Newman, Serena, VS Code | GitHub and Jira first, through their official CLIs (`gh`, `jira`) or REST APIs, as read-only connectors with write capabilities behind approval |
| Cloud and ops | AWS official CLI or MCP, Firebase, Terraform, CloudWatch, Grafana, Sentry, Kubernetes | Read-only status and log connectors first. Never mutate without approval |
| Research and documents | Web search, browser, Google Drive, Notion, PDF, RSS | RSS is done. Others go through official APIs with OAuth tokens referenced by env var |
| Media | ElevenLabs, FFmpeg, Whisper-compatible, image generation, Blender, Remotion | Out of M3 scope (no large domain products) |
| Business | Gmail, Outlook, Slack, Teams, Calendar, Excel, Sheets, PostgreSQL, MySQL, CRM | Read-only first. Sending messages counts as an external mutation and needs approval |

Each candidate needs, before it is added: the owner's approval, the official interface, the minimum scopes, and a
review of its licence and Windows support.
