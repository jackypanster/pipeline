# Fixture: verdict grammar copied at eb44ad2.
# skills/pipeline-review/SKILL.md:49 and skills/pipeline-plan-review/SKILL.md:29

   `VERDICT: <ACCEPT|REJECT> | CAUSE: <none|impl_bug|weak_test|scope|plan_fact|plan_design|env>`
   - `VERDICT: REJECT | CAUSE: <plan_fact|plan_design|scope|env>` — blocking defect(s) with exact `file:line` or spec-item citations and concrete fix requirements.
