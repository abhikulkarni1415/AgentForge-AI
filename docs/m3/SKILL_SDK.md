# Skill SDK

Module: `skill_engine.py`. CLI: `agentforge skills list|show|select|enable|disable|scan-imports|import`.

A skill is `.agentforge/skills/<name>/SKILL.md`. The M2 front matter (`name`, `description`, `triggers`, `paths`)
still works, and M3 adds `version`, `capabilities`, `tools`, `inputs` (`name:type`), `outputs`, `depends`,
`model` (`reasoning=high`), `max_calls`, `validation` and `status` (active, deprecated, disabled). A project skill
overrides a built-in skill with the same name.

**Built-in skills:** `/fix-bug`, `/review-code`, `/generate-tests`, `/security-audit`, `/performance-audit`,
`/analyze-impact`, `/explain-code`, `/create-document`, `/research`, `/estimate-project`.

**Loading.** A slash command selects exactly one skill. Otherwise trigger words and paths select at most two. Only
the selected skills' instructions are rendered, within a size bound.

**Composition.** `compose(names, agent)` resolves dependencies first and refuses:
- dependency cycles;
- disabled skills;
- tools that the agent may not use.

`check_inputs` validates input types.

**Imports.** `scan-imports` classifies other tools' files as Reuse, Adapt or Ignore. It covers Claude commands and
skills, AGENTS.md, CLAUDE.md, Codex prompts, Cursor rules, Copilot instructions, `.mcp.json`, and hooks and
settings. Hooks, scripts and permission settings are always Ignore. Nothing imported is executed. `import` writes the
skill as `status: disabled` with `tools: read`, and the owner enables it after reviewing it.
