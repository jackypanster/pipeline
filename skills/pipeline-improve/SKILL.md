---
name: pipeline-improve
description: "Meta-command — turn a SKILL-PROPOSAL (a skill gap learned from a real run) into a REVIEWED PR against the pipeline repo. Never edits live/installed skills; never merges its own proposal. Args: the proposal (which skill, what change, why)."
---

# pipeline-improve

Meta-stage: improves the **pipeline repo's own** skills/CONTRACT, gated exactly like any code change.
Operates on the pipeline repo (`github.com/jackypanster/pipeline`), NOT a target project — **so there is
NO `.pipeline/` state here** (no `current.json`, no `plan.md`). **This command does NOT run
the feature shim loop** (whose step 3 would STOP on the missing `current.json`); its own steps are below,
and its gate is `pipeline-review` in **meta-PR mode** (CONTRACT §Self-improvement), not the feature
review steps.

**Session roles (decide BEFORE step 2):** for a change meant for review and merge, the conversation
that invoked this command stays independent and never plans or authors it. Hand steps 2–5 to a
separate noninteractive author run on a different model. That author runs those steps only: it does
not repeat this dispatch, review, merge, or prompt the operator, and it stays inside the authorized
scope (local-only work ⇒ an authorized local commit is fine; no push or PR). If no such route exists, or this conversation
already planned or authored the change, STOP and report it.

## Steps

1. `git pull --rebase` the pipeline repo; read `CONTRACT.md` (esp. §Self-improvement).
2. Take the `SKILL-PROPOSAL` (which skill, what change, why). **Frozen-invariant guard:** if it touches
   3-role model separation, the 4-step state machine & 3-reject breaker, only-reviewer-merges +
   human-direct GO-gate, or never-force-push, **STOP** and flag for explicit human decision — these
   are not routinely improvable.
3. **Resolve `improve` slot from `roles.yaml`; verify installed (else STOP).** Invoke **`think`** — it
   validates the proposal is a real improvement (not a weakening) and produces the minimal, additive
   change that preserves every hard rule. `think` reasons and writes NO files; YOU apply the edit (the
   shim owns I/O — same skill delegation as every other stage; improve skips only the feature-state loop
   steps, not the resolve-and-invoke).
4. Create branch `improve/<slug>`. Apply the edit `think` specified to the relevant `skills/*/SKILL.md`
   or `CONTRACT.md`: **minimal, additive, preserve every existing rule.** Agent-first (dense, no filler).
   One proposal = one focused change. If the edit changes behavior that `README.md`/`DESIGN.md`
   describe, sync them in the SAME PR — doc-code drift is review-rejectable.
5. Commit locally when authorized. Only when publishing is also authorized, push the branch and open a PR to the pipeline repo's `main` via the forge adapter. **If the
   edit trips the size-budget axis** (a `skills/*/SKILL.md` whose net growth > 0 AND post-merge length
   > 120 lines), **lead the PR description with the size-budget justification** — why not net-neutral,
   why not in CONTRACT.md / a reference file — so review doesn't have to ask (CONTRACT §Self-improvement). Not publishing ⇒ STOP here, before PR review. **Do NOT merge.**
6. Hand off to the **originating conversation**, which runs **pipeline-review in meta-PR mode** (CONTRACT §Self-improvement — NOT the feature review
   steps: no `plan.md`, no feature review gates on this repo): semantic-review the
   skill diff — is it a real improvement (not a weakening/破坏)? does it preserve every hard rule + frozen
   invariant? — then the human confirms the squash-merge to `main` through its GO-gate. Improved skill propagates to runtimes
   on their next pull.

## Hard rules

- **NEVER edit a live/installed skill in place; NEVER merge your own proposal.**
- **Additive over destructive** — don't delete a hard rule to "simplify"; flag it for human judgment.
- Skill changes are markdown + git: fully revertible. The review + human-confirm gate is what makes a
  self-improvement safe rather than a silent contract drift.
