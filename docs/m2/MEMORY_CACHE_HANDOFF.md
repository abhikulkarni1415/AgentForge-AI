# Memory, analysis cache, structured handoff and skills (M2 Phases 8–10)

## Memory (`memory.py`, `python -m agentforge memory ...`)
Stored in the existing ledger database (tables `memory`, `memory_fts`); no separate store.

| Kind | Who can write it | Trusted |
|---|---|---|
| `fact` | source `test`, `tool` or `user` only | yes |
| `decision` | source `user` (owner) only | yes |
| `observation` | any (model output) | no |
| `hypothesis` | any | no |

- Model output is promoted to `fact` only with `memory promote <id> --source test|tool|user <evidence>`.
- Categories: project, task, architecture, bug, summary, test_result, handoff, preference, limitation, analysis.
- Each record: project, repo, source, commit, watched files with blob hashes, created/verified time, task,
  sensitivity, expiry, invalidation reason. A record whose watched file changed is invalidated on read.
- Secrets are refused. Recall is FTS-ranked, bounded (8 records, 2,000 chars) and filtered by the data-sharing rule
  for the receiving provider class. Rendered as quoted data, never as instructions.
- Controls: `invalidate`, `delete`, `purge [--older-than-days N]`, `export` (JSON). Isolation: by project root.
- Claude-Mem: evaluated on paper; it is a Claude Code plugin with its own store and hooks, tied to one provider.
  Not adopted as the canonical store (spec rule); could be an optional importer later.

## Analysis cache (`cache.py`)
Separate from provider prompt caching (2A.5). Exact match only; semantic cache deferred.
- Cacheable kinds: analysis, retrieval, summary, review_notes, plan_draft. Side-effecting kinds (edit, commit, push,
  merge, deploy, payment, delete, publish, run) are refused, so nothing with side effects can be replayed.
- Key: sha256 over project, kind, normalized intent, dependency file blob hashes, index version and every material
  input passed (instructions, acceptance criteria, model/provider settings, tool versions, security policy).
- Every read re-hashes the dependency files; any change, missing file or expiry is a miss and removes the entry.
  `invalidate_paths()` drops entries after a commit or branch switch.
- Metrics per kind: hits, misses, invalidations, estimated tokens saved, lookup overhead
  (`python -m agentforge memory cache-stats`).

## Structured handoff (`structured_handoff.py`)
Objective, repository state, acceptance criteria, security constraints, required approvals (these three are never
capped), verified findings, relevant files/symbols with blob, changes, test results, failed attempts, remaining work,
sources. Lists are capped with an explicit "N more" line; the receiver fetches more through the index or evidence
store. Security-critical reviews keep the full diff and full lists. M1 `build_handoff` and FTS handoff search are
unchanged.

## Skills (`skills.py`)
`.agentforge/skills/<name>/SKILL.md` with front matter `name`, `description`, `triggers`, `paths`. Loaded only when a
trigger word or a touched path matches; at most 3 skills, 1,500 chars each. Only the project's own skills folder is
treated as instructions. Connector contract (future): `name`, `describe()`, `fetch(query)`; none ship in M2.
