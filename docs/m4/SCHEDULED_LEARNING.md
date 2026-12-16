# Scheduled learning and capability lifecycle (M4 Phases 12-13)

## Scheduled learning (`scheduler.py`)
Off by default. It runs only when all of these are true: `[m4] enabled = true`, `[m4.schedule] enabled = true`,
learning is on (`agentforge learn status`), and the `schedule` module is on.

```toml
[m4]
enabled = true

[m4.schedule]
enabled = true
jobs = ["review-experiences", "failure-scan", "model-profiles", "knowledge-freshness"]
interval_hours = 24       # per job, minimum 1
max_seconds = 120         # budget for one run
max_records = 5000        # experiences a summary job reads
max_runs_per_day = 4
```

Jobs: review-experiences, model-profiles, failure-scan, knowledge-freshness, stale-policies, skill-effectiveness,
connector-health, capability-changes, improvement-proposals, project-summary. Jobs run as the `scheduler` actor:
they read, write reports (`.agentforge/m4/schedule-last-report.json`) and draft proposals. The policy registry,
evolution engine and capability lifecycle refuse that actor for any approval or activation.

Safety: a lock file with a per-run token prevents two runs at once (a lock older than 2 x `max_seconds` is
treated as stale, and a run only removes its own lock); `agentforge schedule cancel` stops before the next job; a
failing job is recorded and the others continue; every event goes to `.agentforge/m4/schedule-audit.jsonl`.

Run it locally (there is no always-on service):
```powershell
# Windows Task Scheduler, daily at 02:00, in the project folder
schtasks /Create /TN "Nexora learning" /SC DAILY /ST 02:00 /TR "cmd /c cd /d D:\path\to\project && D:\ai_kernal\nexora-m4\.venv\Scripts\python.exe -m agentforge schedule run-due"
```
```bash
# cron (Linux/macOS)
0 2 * * * cd /path/to/project && /path/to/venv/bin/python -m agentforge schedule run-due
```
`agentforge schedule status|run-due|cancel|audit`.

## Capability lifecycle (`capability_lifecycle.py`)
`scan` reads the existing registries (models from `models refresh`, skills, agents, connectors, plugins). `diff`
compares with the owner-accepted baseline and marks changes that need explicit approval: new permissions, a major
version change, a paid billing mode, or a new integration after the first baseline. Nothing is installed,
downloaded or executed; advertised updates are data only.

`activate`, `retire` and `rollback` flip state in the existing registries, owner only, and log the previous state
to `.agentforge/m4/capability-changes.jsonl`; rollback restores that exact state and never repeats. Plugins are code
and are not switched here.

`agentforge capabilities scan|diff|accept --yes|health|history|activate <kind> <id> --yes|retire <kind> <id> --yes|
rollback --yes`.
