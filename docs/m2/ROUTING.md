# Routing and reasoning policy (M2 Phase 3)

Modules: `src/agentforge/routing_policy.py`, `src/agentforge/sensitivity.py`. Command: `python -m agentforge route "<request>"`
prints the decision and its reasons without calling any provider. No classification model call is made.

## Rule order
1. M1 eligibility (enabled, installed, no paid provider without `allow_paid`).
2. **Data sharing (2A.3)** — sensitivity `public` / `code` / `secret` against the provider data class from the registry.
   Defaults: code and secrets never go to `third_party` (FreeLLMAPI) or `paid_api`; secrets never, even with opt-in.
   Opt-in per project: `[data_sharing] allow_third_party_code = true`, `allow_paid_code = true`.
3. Explicit provider/model wins if 1–2 allow it; otherwise the request is refused with the reason (no silent substitution).
   A registry model that is not enabled and active is refused.
4. Mode: `auto`, `eco`, `fast`, `balanced`, `deep`, `manual`. Auto uses the M1 T8 classifier plus deterministic
   complexity and risk signals: trivial → fast, complex or risky → deep, else balanced (not "smallest first").
5. Provider order: the project's role routing list. Reordered only when every candidate has at least 5 measured runs
   for the same task class (Phase 4 history); otherwise unknown performance keeps the configured order.
6. Effort: per-provider profile (`[routing_profiles.<provider>] eco = "low"` …). Defaults exist only for Claude
   (`--effort`) and Codex (`model_reasoning_effort`). If the model's registry entry does not list the level, no level
   is sent and the explanation says so. Labels are not assumed to mean the same thing across providers.

## Bounded escalation
Reasons: `acceptance_failed`, `tests_failed`, `missing_capability`, `context_exceeded`, `history`.
Step 1: a deeper mode on the same provider. Then another provider **only** if listed in
`[routing_policy] cross_provider = [...]` (owner-approved route); otherwise the result is "needs owner approval".
Limit: `max_escalations` (default 2). Paid and data-sharing rules apply to every step.

## Example (PowerShell)
```powershell
python -m agentforge route "fix the failing test in src\calc.py"
python -m agentforge route "summarize this" --role summaries --repo-content
```
