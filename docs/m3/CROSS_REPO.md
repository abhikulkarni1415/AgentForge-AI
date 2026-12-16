# Cross-repository architecture

Module: `crossrepo.py`. CLI: `agentforge xrepo status|update|plan <target> --origin <repo> [--repo X ...]`.

A workspace lists its repositories under `[repos.<name>]` (the M1 multi-repo format). Optional keys are
`owner = "..."` and `write = true|false`. For each repository:
- **Identity**: name, path, branch, commit, owner. It is stored on the repository node.
- **Index and graph**: independent index rows (keyed by worktree) and an independent graph namespace
  `<project>/<repo>`.
- **Project-level links**: stored in the `<project>` namespace. The project CONTAINS each repository. Client HTTP
  calls DEPENDS_ON endpoints that another repository EXPOSES (path and verb matched). Python imports of a module
  defined only in another repository also count. These links are recomputed on every `xrepo update`.

**Change plan.** A plan uses impact analysis across the authorized repositories and groups the affected entities by
repository. For each repository it gives the evidence, files and tests, a proposed change and the approval needed.
Repositories with no evidence are listed as not affected. A plan never writes anything (`applied` is always
false). Running the change uses the M1 `workspace run`, which needs the owner's approval of the plan and a
separate authorization for each repository it writes. `--repo` limits the plan to the repositories you authorize
for it.

**Validation scenario** (`m3_eval` and `tests/test_m3_graph.py`): changing the backend endpoint
`GET /api/orders/{user_id}` affects the mobile app (`app/orders.ts` and its test). The admin app (which uses
`POST /api/checkout`) and ops (no HTTP use) are reported as not affected.
