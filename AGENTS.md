# AGENTS.md

Pointers for agents working in this repo. **This file is not the authority.**

[CONTRACT.md](CONTRACT.md) is the frozen protocol and single source of truth for every `pipeline-*`
skill — the 3-agent 4-step workflow, the shim loop, the state machine, the `.pipeline/` layout, and
the per-stage write-sets. Read it before changing anything under `skills/`. [DESIGN.md](DESIGN.md)
carries the rationale.

## Use `pipe` in a target project

For substantial software development, use the globally installed `pipe` skill: it runs the 3-Agent
4-Step workflow (`plan → plan-review → impl → review`) with one model planning, an independent
model reviewing, and a separate coding CLI implementing. Read [docs/QUICKSTART.md](docs/QUICKSTART.md)
§3 for exact commands. Install once per machine with `pipeline-install`; models and CLIs belong only
in the operator-local `~/.config/pipeline/runners.json`, never in Git. For each target repository,
ensure `.pipeline/roles.yaml` exists (copy [roles.yaml](roles.yaml) only if absent and replace its
`<autonomous-coding-skill>` placeholder with an installed skill), keep the trunk clean, then invoke
`pipe` with the absolute repository path, a feature slug, and clear requirements and acceptance
criteria. The runner records plans and reviews on the trunk and writes product code and tests on an
isolated `feat/<feature>` worktree. Use `status` / `logs` to monitor, `resume` only after resolving
a stop, and never bypass the three-rejection breaker. `ACCEPT` is not a merge: continue in the same
session with interactive `pipeline-review`, verify reviewer independence and the pinned 40-hex SHA,
and present the review for human inspection. No new window is needed. Only that reviewer may merge
after direct human confirmation against the unchanged SHA.

## Agent skills

Config consumed by the `mattpocock/skills` engineering commands that read the issue tracker:
`/wayfinder`, `/to-tickets`, `/to-spec`, `/triage`. These are user-invoked only — none of them fire
automatically.

### Issue tracker

GitHub issues on `jackypanster/pipeline`, driven by the `gh` CLI. See
[docs/agents/issue-tracker.md](docs/agents/issue-tracker.md) for the operation vocabulary, including
the wayfinding map/ticket/blocking conventions.

Triage labels and the `wayfinder:*` labels are **not** created on the repo. No skill creates them, so
the tracker doc carries the `gh label create` commands to run before first use.

### Domain docs

Not configured here **by design**. `CONTEXT.md` and `docs/adr/*` are governed by CONTRACT.md, which
places them under `.pipeline/<feature>/` in the **target** repo and scopes the `plan` write-set to
those paths. Do not add a repo-root domain-doc layout — it would give the `plan` stage a second,
contradicting instruction.
