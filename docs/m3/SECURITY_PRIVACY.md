# M3 security and privacy report

## Controls
| Area | Control | Test |
|---|---|---|
| Graph namespace isolation | Edges are refused across repository namespaces and across projects. Every query and traversal filters by the authorized namespaces | `test_graph_identity_provenance_and_status_rules`, `test_cross_project_isolation` |
| Cross-repository authorization | Plans only propose; `--repo` limits scope; each repository needs a separate write authorization | `test_cross_repository_plan` |
| Memory and cache isolation | M2 rules unchanged; graph evidence passes `_authorized` (2A.3) | `test_graph_evidence_is_withheld_from_third_party_providers` |
| Freshness and invalidation | Blob-based re-extraction, dependency-aware relinking, stale items dropped | `test_incremental_updates_and_dependency_aware_invalidation`, review regressions |
| Secret exclusion | Only index-`ok` files whose blob matches are extracted; secret files and secret content are never in the graph; connector output and audit are redacted | `test_malicious_repository_text_is_data_and_secrets_never_reach_the_graph`, `test_hub_read_write_approval_audit_and_redaction` |
| Prompt injection | Graph, connector and research output are labelled as untrusted data; injection patterns are flagged; imported skills are disabled and never executed | `test_skill_imports_are_classified_and_never_enabled`, plugin test |
| Connector permissions | `allow_write` plus a one-time approval; scopes; rate limits; timeouts; audit; MCP descriptors never started | connector tests |
| Agent boundaries | Tool and write permissions; provider allow-lists; data sharing per provider class; no paid or third-party code | `test_paid_and_third_party_restrictions_apply_to_agents` |
| Workflow approvals | Protected steps need granted approvals; conditional approvals cannot guard them; deploy has no handler | workflow tests, `test_review_protected_step_never_runs_without_granted_approval` |
| Delegation and retry limits | Depth, agent count, call budget, recursion check, no retry after a timeout | collaboration tests |
| Poisoned relationships | Hypothesis edges are never followed; model claims cannot overwrite verified records | `test_poisoned_relationships_are_not_followed_or_trusted` |
| Corruption and recovery | Corrupted graph is moved aside and rebuilt; decision backup is restored; corrupted workflow checkpoint is reported, not reset | lifecycle and workflow tests |
| Interrupted work | Workflow resumes from its checkpoint without repeating completed steps | `test_interrupted_workflow_resumes_without_repeating_done_steps` |
| Missing optional dependencies | AST check: every M3 module imports only the standard library | `test_core_runtime_stays_standard_library_only` |
| Concurrent worktrees | Parallel graph updates of two worktrees stay in separate namespaces | `test_concurrent_worktrees_update_without_mixing` |

Compaction thrashing during long tasks is handled by the M2 10A controller (unchanged; `test_context_lifecycle`).
M3 adds bounded workflow checkpoints and handoffs, so long work can resume from a small state.

## Independent review
A separate Claude reviewer session, with no access to this session's reasoning, reviewed `8032a1f..69e71e9`. It
reported 13 findings: 1 high, 5 medium and 7 low. **All 13 were fixed in `7741cf2`**, each with a regression test:

1. (high) A deploy step could run through a skipped conditional approval. Fixed: protected steps check granted
   approvals, and `validate` refuses conditional approvals that guard them.
2. Incremental updates missed links into newly added files.
3. Commit MODIFIES edges were lost after a file changed.
4. RSS redirects could leave the host allow-list.
5. Timed-out steps were retried while still running.
6. `request_changes` did not block dependent tasks.
7. Parallel batches dropped sibling results when an approval paused the run.
8. Run ids were not validated in `cancel` and `history`.
9. Hidden directories broke `local-docs` search.
10. Imported `SKILL.md` names collided.
11. `import_records` accepted unknown columns.
12. Evaluation overrides could enable M3 while it was disabled.
13. The two MCP graph tools were marked read-only although they refresh derived state.

**Limitation.** The reviewer is the same model family as the author. A cross-vendor review (Codex) of M3 was not
run, because it needs a live provider call on the owner's PC. It is listed as an open item.
