# Provider and model registry (M2 Phase 2)

Module: `src/agentforge/registry.py`. Command: `python -m agentforge models ...`. Storage: `.agentforge/models.json`
(atomic write, no credentials). It extends the M1 provider contracts (`adapters/contract.py`); it does not replace them.

## Record fields

`provider`, `model_id`, `display_name`, `family`, `resolved_version`, `auth_mode`, `billing_mode`, `availability`,
`reasoning_levels`, `default_reasoning`, `context_limit`, `output_limit`, `input_modalities`, `output_modalities`,
`tools`, `streaming`, `session`, `cache`, `usage_reporting`, `quota_reporting`, `data_class`, `source`,
`verified_at`, `lifecycle`, `enabled`, `notes`.

- Unknown values are `null`. Capability fields use the M1 statuses (`supported`, `unsupported`, `unverified`,
  `experimental`) copied from the provider contract.
- Nothing is inferred from a model name: `family`, `context_limit` and similar stay `null` until an official
  interface reports them (for Claude, `contextWindow` is reported after a run; Phase 7 records it).

## Sources and discovery

| Provider | Discovery | Status |
|---|---|---|
| Claude | none (no model-list command); `--model` aliases and ids are added from config or `models add` | `unsupported` |
| Codex | `codex debug models` (JSON, with reasoning levels) | `experimental` |
| Antigravity (agy) | `agy models`; **skipped unless named** (`models refresh agy`) because unattended use is unverified | `unverified` |
| FreeLLMAPI / OpenAI-compatible | `GET {base_url}/models` | `unverified` live |

User-reported Google display names (Gemini 4 Neon/Carbon/Hydrogen with effort levels) are **not** hardcoded. Add them
after checking `agy models` output, for example:

```powershell
python -m agentforge models refresh agy
python -m agentforge models add agy <exact-id-from-agy-models> --display "Gemini 4 Neon High"
```

## Lifecycle

| State | Meaning | Usable by routing |
|---|---|---|
| `candidate` | discovered or added manually, not yet approved | no |
| `active` | named in provider config, or enabled by the owner | only when `enabled` |
| `missing` | known, but a successful discovery no longer lists it | no |
| `deprecated` | set by the owner | no |

A failed discovery never marks models missing. Nothing becomes active automatically.

## Data-sharing class (spec 2A.3)

`subscription` (Claude, Codex, agy CLIs), `third_party` (FreeLLMAPI and OpenAI-compatible endpoints, which forward to
upstream providers), `paid_api` (provider marked `paid`), `local`, `unknown`. Override per provider with
`data_class = "..."` in `.agentforge/config.toml`. Routing (Phase 3) enforces it before cost or speed.

## Commands (PowerShell)

```powershell
python -m agentforge models
python -m agentforge models refresh
python -m agentforge models enable codex <model-id>
python -m agentforge models disable codex <model-id>
python -m agentforge models deprecate codex <model-id>
python -m agentforge models list --json
```
