# Fixture: CONTRACT tables pasted into a skill. Cite the section instead.

| Step | Command | Role | Model tier | Deliverable |
|---|---|---|---|---|
| 1 | `pipeline-plan` | `planner` | Frontier model A | `.pipeline/<feature>/plan.md` |

| gate | circuit breaker |
|---|---|
| plan-review | `plan_rejects >= 3` stops for human |
| review | `review_rejects >= 3` stops for human |

| # | shim step |
|---|---|
| 1 | `git pull --rebase` |
| 3 | Read `.pipeline/current.json` |
