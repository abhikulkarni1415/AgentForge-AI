# Adaptive routing, retrieval, workflow and skill learning (M4 Phases 5-8)

Common rules: verified ledger experience only; 95% Wilson intervals; at least 5 decided outcomes per option; an
option replaces the stable default only when its lower bound beats the default's rate. Otherwise the result says
`fallback: true` and M2/M3 behaviour stays. Every recommendation is explained and is a *shadow* recommendation until
an active, owner-approved policy of its type exists.

## Adaptive model intelligence (`adaptive_routing.py`)
- `profiles()`: one row per provider, model version, reasoning level, task class, domain and billing mode. Tokens
  come from the referenced ledger rows (`median_tokens`), unknown when not reported.
- `recommend_provider(task_class, candidates)`: starts from the configured M2 order and swaps two neighbours only
  when the later one is clearly better than the earlier one. So any provider that ends up ahead of another has
  beaten it directly, and the order stays valid after `route()` filters providers out.
- `history_for_route()`: turns that order into the `history` argument M2's `route()` already accepts.
- `recommend_effort()`: the lowest reasoning level that is not clearly worse than the best measured level.
- `escalation_hint()`: start one level higher when the current level is clearly less reliable.
- `expectations()`: reliability, interval, median duration and tokens for a choice (or unknown).

Where it is applied: `Pipeline.ask` calls `m4.adaptive_history()` only when `[m4] enabled = true`, learning is on, the
routing module is on, the request isn't trivial, no provider was named, and an **active** `model_routing` policy
has `use_experience = true`. A policy can raise `min_samples`, never lower it below 5. `route()` still applies the
data-sharing filter, the paid gate (`allow_paid`), unattended-use rules and explicit choices, so experience can't
route private data to an unapproved provider or turn on paid use. Any error falls back to the M2 order.

## Adaptive retrieval (`adaptive_retrieval.py`)
- `recommend_strategy()`: lexical, symbol, graph, memory, hybrid or none per task class. The default `hybrid` is
  kept unless another strategy is clearly better than *measured* hybrid outcomes.
- `recommend_budget()`: the 90th percentile of verified-success context sizes (optionally per strategy), clamped to
  1,500-12,000 characters. Protected items (security, constraints, acceptance criteria, errors, evidence,
  decisions, approvals) are always kept, whatever the budget.
- `context_signals()`: references marked irrelevant 3+ times are ranked lower (never deleted); references marked
  missing 3+ times are always included. `apply_signals()` drops stale items unless they are protected kinds.
- `template()`: task-specific source order and the protected kinds.
Deeper context and token work is M5.

## Workflow learning (`workflow_learning.py`)
- `analyze(state_dir)`: per workflow version: outcomes, failing steps, retry patterns, always-skipped steps, median
  approval wait, failures with no validation step.
- `recommendations()`: review a skipped step (never a required one), add context to retried steps, add validation,
  flag approval bottlenecks (the approval stays).
- `recommend_workflow(task_class)`: best verified workflow, else the template default (`feature` for code,
  `research` for text).
- `check_change(old, new)` refuses a new version that removes or changes an approval, validation, review or security
  step, changes its agent, tool or skill, makes it conditional, un-protects a step, drops its dependencies, makes a
  later step stop waiting for it, fails M3 validation, or doesn't raise the version.
  `propose_change()` wraps the result; activation is an owner decision through the policy registry.

## Skill learning (`skill_learning.py`)
- `effectiveness()` per skill and version; `compare_versions()`; `recurring_patterns()` (3+ verified successes with
  the same task class, workflow, retrieval strategy and skill).
- `SkillProposal` carries source experiences, intended benefit, changed instructions, required permissions,
  compatibility, validation plan and rollback. `check_proposal()` refuses unverified sources, shell commands,
  injection phrases, front-matter injection, new tools without a separate owner decision, and versions that don't
  increase.
- `apply_approved()` (owner only, after owner approval) writes the skill as **disabled** and keeps a backup; the owner
  enables it with `agentforge skills enable`. `rollback()` restores the backup.

## Commands
`agentforge recommend routing|profiles|retrieval|workflow|skills [--task-class code:normal] [--candidates a,b]`
and `agentforge adapt "<request>"` (full explained plan). None of them calls a model.
