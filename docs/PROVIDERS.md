# Provider capabilities

Each provider adapter publishes a capability contract. Every capability has one of four statuses:

| Status | Meaning |
| --- | --- |
| `supported` | The kernel uses it and it was checked against the installed CLI or API. |
| `unsupported` | The provider does not offer it, or the kernel does not use it. |
| `unverified` | It may work, but nobody has confirmed it yet. Do not rely on it. |
| `experimental` | It works today through an interface the vendor marks as unstable. |

## Show the contract

```bash
python -m agentforge providers capabilities              # every configured provider
python -m agentforge providers capabilities codex        # one provider
python -m agentforge providers capabilities --json       # machine-readable output
python -m agentforge providers capabilities --discover   # also list the provider's models
```

From a source checkout without an installed package, set `PYTHONPATH=src` first. In PowerShell:

```powershell
$env:PYTHONPATH = "src"
python -m agentforge providers capabilities codex
```

Without `--discover` the command runs only `<cli> --version`. With `--discover` it runs the provider's model-list
command (`codex debug models`, `agy models`) or calls `GET {base_url}/models` for FreeLLMAPI. None of these start a
model turn.

Credentials are never read or printed. The contract reports only whether the environment variable named by
`api_key_env` is set.

## Status table

Checked on 2026-12-16 with claude 2.1.348, codex-cli 0.177.4 and agy 1.5.32.

| Capability | claude | codex | agy | freellmapi |
| --- | --- | --- | --- | --- |
| auth | supported | supported | supported | supported |
| model_discovery | unsupported | experimental | supported | unverified |
| model_selection | supported | supported | supported | supported |
| reasoning | supported | supported | unsupported | unsupported |
| resume | supported | supported | supported | unsupported |
| persistent | unsupported | unsupported | unsupported | unsupported |
| streaming | supported | supported | unsupported | supported |
| tools | supported | supported | unsupported | unsupported |
| usage | supported | supported | unverified | supported |
| quota | unsupported | unsupported | unverified | unsupported |
| context_limit | supported | unverified | unverified | unverified |
| cancellation | supported | supported | supported | supported |
| unattended | supported | supported | unverified | supported |

`persistent` (a long-lived CLI worker) is not implemented for any provider.

## Provider notes

### Claude

- The Claude CLI has no command that lists models, so model discovery is `unsupported`. The configured model is
  shown with source `configured`.
- The result's `modelUsage` always includes a Haiku entry. The kernel takes the main model to be the entry with
  the largest cost.

### Codex

- Model discovery uses `codex debug models`, a debug command. Its output format may change without notice, so
  discovery is `experimental`.
- When the configured model is missing from the discovered list, the contract adds a warning. The run still uses
  the configured model.

### Antigravity (agy)

- **`read_only` is not enforced by the kernel for agy.** Only agy's own `permissions.allow` setting limits what
  it may do, so `tools` is `unsupported`. Do not give agy a read-only role and expect the kernel to enforce it.
- **Unattended use is `unverified`.** It is unclear whether section 6 of the Antigravity terms
  (antigravity.google/terms) allows automated or orchestrated use. Read the terms before you use agy unattended.
  The owner must approve unattended use. Sources:
  - discuss.ai.google.dev threads 175462, 184785 and 179013
  - thenewstack.io/google-antigravity-orchestration-terms
- `agy models` prints one `<id>\t<name>` line per model. Reasoning level is part of the model id.

### FreeLLMAPI

- With model `auto`, the server picks the model. When the response has an `X-Routed-Via` header, the kernel
  records that value as the returned model. It may name a provider rather than a model.
- When you configure a specific model and the router answers with another one, the ledger records a
  `model_substituted` event. This is expected router behaviour, not an error.
- Model discovery calls `GET {base_url}/models`. It is `unverified` because no live server has been checked.
- HTTP 429 counts as a quota error. Cancellation is the request timeout.

## Model substitution events

After each model call, the kernel compares the requested model with the model the provider reports. When they
differ, it writes a `model_substituted` event to the ledger with `provider`, `requested` and `returned`.

These cases never count as a substitution:

- the request was `auto`, `default` or empty
- the provider reported no model (unknown stays unknown)
- the names differ only in case, a provider prefix (`openai/gpt-x`) or a context suffix (`[1m]`)
- one name contains the other, such as `sonnet` and `claude-sonnet-5-5`
