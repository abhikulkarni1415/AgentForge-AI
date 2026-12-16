"""Failure intelligence (M4 Phase 4): classification, fingerprints, repeated-failure detection and recovery advice.

Classification is deterministic (ordered regular expressions over recorded error text plus structured evidence).
A fingerprint is the category plus the error text with volatile parts (numbers, hex ids, paths, quoted values)
removed, so the same failure on another run or file maps to the same fingerprint.

Recovery strategies never weaken a permission, a security policy, an approval gate or a data-sharing rule: those
actions are not in the strategy vocabulary at all (`FORBIDDEN_ACTIONS` is checked by a test). Permanent failures
are never retried automatically; a fingerprint seen `REPEAT_LIMIT` times suppresses retries and asks a human.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

CATEGORIES = (
    "incorrect_model_selection",
    "unsupported_model_capability",
    "insufficient_context",
    "excessive_context",
    "compaction_thrashing",
    "stale_memory",
    "stale_graph",
    "incorrect_retrieval",
    "tool_failure",
    "connector_failure",
    "provider_timeout",
    "rate_limit",
    "invalid_configuration",
    "test_failure",
    "incorrect_implementation",
    "security_policy_violation",
    "permission_denial",
    "workflow_failure",
    "repeated_agent_delegation",
    "resource_budget_exhaustion",
    "unknown",
)
PERMANENT = frozenset(
    {"unsupported_model_capability", "invalid_configuration", "security_policy_violation", "permission_denial"}
)
TRANSIENT = frozenset({"provider_timeout", "rate_limit", "connector_failure", "tool_failure"})
REPEAT_LIMIT = 3
ELIGIBLE = " AND provenance='ledger' AND verification='verified'"  # manual or unverified rows never count
FORBIDDEN_ACTIONS = frozenset(
    {"grant_permission", "disable_security", "skip_review", "skip_approval", "allow_paid", "share_data", "bypass"}
)

# Ordered: the first match wins. Structured evidence (below) is checked before text.
_RULES = [
    ("compaction_thrashing", r"compaction[_ ]thrash|thrash(ing)? detected|repeated compaction"),
    ("security_policy_violation", r"secret pattern|security (policy|violation)|data class .* not allowed|withheld"),
    ("permission_denial", r"permission denied|access denied|not permitted|forbidden|\b403\b|eacces|eperm"),
    ("rate_limit", r"rate.?limit|\b429\b|too many requests|quota"),
    ("provider_timeout", r"timed? ?out|timeout|deadline exceeded"),
    ("resource_budget_exhaustion", r"budget|max[_ ]calls|call cap|limit reached|out of memory|disk full"),
    ("invalid_configuration", r"not configured|config(uration)? error|invalid config|unknown provider|toml"),
    (
        "unsupported_model_capability",
        r"does not support|unsupported|cannot edit files|not supported by|missing capability|unknown model",
    ),
    ("excessive_context", r"context (length|window) exceeded|prompt is too long|too many tokens|context_exceeded"),
    ("insufficient_context", r"not enough context|missing context|could not find|no such (file|symbol)"),
    ("stale_graph", r"stale graph|graph (is )?stale|stale node"),
    ("stale_memory", r"stale memory|memory (is )?invalid|watch(ed)? file changed"),
    ("incorrect_retrieval", r"irrelevant (context|evidence)|wrong file retrieved|retrieval miss"),
    ("connector_failure", r"connector|rss|http error|urlopen|connection (refused|reset)"),
    ("repeated_agent_delegation", r"delegation (loop|depth)|cycle|re-?delegat"),
    ("workflow_failure", r"workflow|step .* failed|awaiting_approval"),
    ("test_failure", r"assert|tests? failed|pytest|\bfailed\b.*test|gate"),
    ("incorrect_implementation", r"request(ed)? changes|review(er)? (rejected|requested)|wrong result"),
    ("tool_failure", r"traceback|exit code|command not found|tool (error|failed)"),
]
_COMPILED = [(c, re.compile(p, re.I)) for c, p in _RULES]

STRATEGIES = {
    "incorrect_model_selection": (
        "escalate",
        "Try the next reasoning level or an approved route (bounded).",
    ),
    "unsupported_model_capability": ("reroute", "Choose a model whose registry record lists the capability."),
    "insufficient_context": ("add_context", "Widen retrieval (symbol or graph) for the named files and symbols."),
    "excessive_context": ("reduce_context", "Lower the context budget; keep protected items; use a handoff."),
    "compaction_thrashing": ("checkpoint_resume", "Stop summarizing; resume from the last verified checkpoint."),
    "stale_memory": ("refresh_memory", "Re-verify or invalidate memories whose watched files changed."),
    "stale_graph": ("refresh_graph", "Run an incremental graph update, then retry retrieval."),
    "incorrect_retrieval": ("change_retrieval", "Use the retrieval strategy with the best verified record."),
    "tool_failure": ("retry_backoff", "Retry once after checking the tool's own error output."),
    "connector_failure": ("retry_backoff", "Check connector health; retry with backoff; do not widen hosts."),
    "provider_timeout": ("retry_backoff", "Retry with backoff; resume the provider session if supported."),
    "rate_limit": ("wait", "Pause until the provider's limit resets; do not switch to a paid provider."),
    "invalid_configuration": ("human", "Fix the configuration (owner action); retrying won't help."),
    "test_failure": ("fix_and_retest", "Feed the failing test output back to the author and re-run the gates."),
    "incorrect_implementation": ("fix_and_review", "Address the review findings, then request a new review."),
    "security_policy_violation": ("human", "Stop. A security rule blocked the action; the owner decides."),
    "permission_denial": ("human", "Stop. Ask the owner; never widen permissions automatically."),
    "workflow_failure": ("checkpoint_resume", "Resume the workflow from its checkpoint after fixing the step."),
    "repeated_agent_delegation": ("stop_delegation", "Stop delegating; one agent finishes or a human decides."),
    "resource_budget_exhaustion": ("human", "Budget reached. The owner decides whether to raise it."),
    "unknown": ("human", "Unclassified failure: inspect the evidence before retrying."),
}


@dataclass
class Failure:
    category: str
    fingerprint: str
    evidence: list[str] = field(default_factory=list)
    permanent: bool = False


def normalize(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"(?:[a-z]:)?[\\/][\w./\\-]+", "<path>", t)
    t = re.sub(r"\b[\w.-]+(?:[\\/][\w.-]+)+", "<path>", t)
    t = re.sub(r"\b[\w-]+\.(?:py|js|ts|tsx|jsx|go|java|rs|rb|cs|cpp|c|h|md|toml|json|ya?ml|sql)\b", "<file>", t)
    t = re.sub(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{7,40}\b", "<hex>", t)
    t = re.sub(r"\d+(\.\d+)?", "<n>", t)
    t = re.sub(r"(['\"]).*?\1", "<str>", t)
    return re.sub(r"\s+", " ", t).strip()[:300]


def fingerprint(category: str, text: str) -> str:
    return category + ":" + hashlib.sha1(normalize(text).encode()).hexdigest()[:12]  # noqa: S324


def classify(text: str, evidence: dict | None = None) -> Failure:
    ev = evidence or {}
    hits = []
    if ev.get("security_ok") is False:
        cat = "security_policy_violation"
        hits.append("security validation failed")
    elif ev.get("thrashing"):
        cat = "compaction_thrashing"
        hits.append("lifecycle reported thrashing")
    elif ev.get("tests_failed"):
        cat = "test_failure"
        hits.append(f"{ev['tests_failed']} gate(s) failed")
    elif ev.get("review") == "request_changes":
        cat = "incorrect_implementation"
        hits.append("independent review requested changes")
    else:
        cat = "unknown"
        for c, pat in _COMPILED:
            m = pat.search(text or "")
            if m:
                cat = c
                hits.append(f"matched {m.group(0)!r}")
                break
    return Failure(cat, fingerprint(cat, text if text else cat), hits, cat in PERMANENT)


@dataclass
class Advice:
    category: str
    fingerprint: str
    occurrences: int
    retry_allowed: bool
    action: str
    recommendation: str
    escalate: bool
    human_needed: bool
    evidence: list[str]


def advise(failure: Failure, occurrences: int, attempts_so_far: int = 0, max_retries: int = 2) -> Advice:
    """Recovery advice for one failure, given how often its fingerprint has been seen in this project."""
    action, rec = STRATEGIES.get(failure.category, STRATEGIES["unknown"])
    assert action not in FORBIDDEN_ACTIONS
    repeated = occurrences >= REPEAT_LIMIT
    retry = not failure.permanent and not repeated and attempts_so_far < max_retries and action != "human"
    human = failure.permanent or repeated or action == "human"
    if repeated and not failure.permanent:
        rec = f"Seen {occurrences} times: retries are suppressed. " + rec
    return Advice(
        failure.category,
        failure.fingerprint,
        occurrences,
        retry,
        action,
        rec,
        escalate=action == "escalate" and not human,
        human_needed=human,
        evidence=failure.evidence,
    )


class FailureIntel:
    """Repeated-failure analysis over a project's experience store."""

    def __init__(self, store):
        self.store = store

    def occurrences(self, fp: str) -> int:
        return self.store.db.execute(
            "SELECT COUNT(*) FROM m4_experiences WHERE project=? AND failure_fingerprint=?" + ELIGIBLE,
            (self.store.project, fp),
        ).fetchone()[0]

    def advise(self, text: str, evidence: dict | None = None, attempts_so_far: int = 0) -> Advice:
        f = classify(text, evidence)
        return advise(f, self.occurrences(f.fingerprint) + 1, attempts_so_far)

    def report(self, min_count: int = 2) -> list[dict]:
        rows = self.store.db.execute(
            "SELECT failure_category c, failure_fingerprint fp, COUNT(*) n, GROUP_CONCAT(id) ids, MAX(created) last "
            "FROM m4_experiences WHERE project=? AND failure_fingerprint IS NOT NULL"
            + ELIGIBLE
            + " GROUP BY fp HAVING n>=? "
            "ORDER BY n DESC",
            (self.store.project, min_count),
        )
        out = []
        for r in rows:
            action, rec = STRATEGIES.get(r["c"], STRATEGIES["unknown"])
            out.append(
                {
                    "category": r["c"],
                    "fingerprint": r["fp"],
                    "count": r["n"],
                    "experiences": r["ids"].split(",")[:10],
                    "repeated": r["n"] >= REPEAT_LIMIT,
                    "action": action,
                    "recommendation": rec,
                    "retry_suppressed": r["c"] in PERMANENT or r["n"] >= REPEAT_LIMIT,
                }
            )
        return out
