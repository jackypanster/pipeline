# Fixture: skills/pipeline-coordinate/SKILL.md:38-45 at eb44ad2.
# Drift vs run-loop.py Frozen exit codes: this copy omits run, init-config, and NEEDS_HUMAN.

| exit | meaning | next action |
|---|---|---|
| `0` | `review-plan`: passed; `approve-plan`: resumed; `phase2`: headless `ACCEPT` (NOT merged) | `review-plan`/`approve-plan` → `phase2`; `phase2` → interactive `pipeline-review` GO-gate |
| `2` | Breaker hit (`plan_rejects >= 3`, `review_rejects >= 3`, or verify/forbid-paths retry cap) | Human intervention / `pipeline-hunt` |
| `3` | Escalation (`CAUSE: plan_fact \| plan_design \| env`) or `pause_after_plan` | Human/Planner fixes plan or env (or `approve-plan`) |
| `4` | Fail-closed error (impl crash/timeout, model collision, dirty trunk, stale plan, malformed verdict, lock busy) | Inspect stderr + git state |
| `10` | `review-plan` rejected (`plan_rejects < 3`) | Planner revises `plan.md` and re-runs Step 2 |
| `64` | Usage or invalid `runners.json` | Fix CLI args or config |
