---
name: pipeline-review
description: "Pipeline Step 4 (reviewer role, independent frontier model B) — semantic + anti-cheat review of feat/<feature> (forbid-paths, verify, T1-T10 coverage, mutation spot-check), structured VERDICT | CAUSE, 3rd-reject breaker, and human-direct GO-gate squash-merge. Only this command merges. Args: repo, base, branch, optional pr."
---

# pipeline-review

Step 4 of the 3-Agent 4-Step pipeline. Follow the **shim loop in CONTRACT.md** with slot = `review`.
**This is the ONLY command that merges, and ONLY after an explicit direct human confirm.**

**Coordinated dispatch guard:** with a five-field envelope, step 0 runs CONTRACT §Pre-write
stale-dispatch guard BEFORE any write; a mismatch ⇒ `STALE_DISPATCH` and STOP (zero writes).
Preserve `control.json`; never modify it.

**Skill:** `review` slot resolves to `check` — semantic + adversarial review of the diff.

## Meta-PR mode (pipeline self-improvement) — decide this BEFORE step 0

If the PR is a **toolchain meta-PR** — a diff to *this pipeline repo's* own files (`skills/*`,
`CONTRACT.md`, `DESIGN.md`, `README.md`, `roles.yaml`, etc.), or a sibling toolchain repo
(`pipeline-driver` / `pipeline-dashboard` / `pipeline-dispatch`) with **no `.pipeline/` feature
state** — run **meta-PR mode ONLY** (skip feature steps 0–6):

1. Verify this session neither planned nor authored the diff and its model differs from the author's;
   otherwise report the conflict and STOP. Run `check` on the diff: is it a real improvement (not a weakening)? Does it preserve every hard
   rule and frozen invariant (explicit human approval required to change frozen invariants)?
2. **Size-budget axis:** for each `skills/*/SKILL.md` with net growth `(added - deleted) > 0` AND
   post-merge `wc -l > 120`, the PR body MUST carry an explicit size-budget justification (why not
   net-neutral, why not in `CONTRACT.md` / reference file), else request changes.
3. **Evidence tier:** tag every blocking finding `observed` (repro/citation) or `hypothetical`
   (reasoned-only). For this single-operator toolchain, `hypothetical` does NOT block unless it
   violates a hard rule or frozen invariant.
4. Post the verdict as a PR comment. Verify the live PR head matches the reviewed diff, show the
   review and diff in this chat, then on direct human confirm via the same GO-gate (step 6),
   **squash-merge**. Only-reviewer-merges, human-confirm, never-force-push all still bind.

## Feature mode steps

0. **Preflight** — run `bash <this skill's base dir>/../pipeline-preflight/scripts/preflight.sh --stage review` (+ five envelope fields if present). `0` ⇒ pull, `current.json`, slot resolve, guard, and `plan.md` check DONE; `3` ⇒ verify named check(s) yourself, STOP on failure; else ⇒ STOP.
1. **Inputs:** read the pinned immutable plan via `git cat-file blob <approved_plan_blob>` (verified against `HEAD:.pipeline/<feature>/plan.md` by step 0), `.pipeline/<feature>/impl-report.md`, and the feature diff from `base=$(git merge-base <trunk> <review-tip>)` through `<review-tip>` (via forge PR diff or `git diff "$base..<review-tip>"`). Verify model independence (`reviewer != implementer` and `reviewer != planner`).
2. **Deterministic gates (run FIRST — fail immediately on violation):**
   - **`forbid-paths` gate:** compute `base=$(git merge-base <trunk> <review-tip>)` and inspect `git diff --name-status -z -M "$base..<review-tip>"` (checking **both** rename/copy source and destination paths, NUL-delimited). MUST NOT touch any path under `.pipeline/`, `plan.md`, or any path matching `plan.md` `forbid-paths:` ⇒ else `REJECT | CAUSE: scope`.
   - **`impl-report.md` assumptions check:** missing `## Assumptions` section ⇒ `REJECT | CAUSE: scope`; assumption contradicting `plan.md` ⇒ `REJECT`.
   - **`verify` re-run gate:** run EVERY command in the pinned `plan.md` blob's `verify:` on `feat/<feature>` HEAD — all MUST exit 0 ⇒ else `REJECT | CAUSE: impl_bug`.
3. **Anti-cheat & semantic review (`check`):**
   - **T1–T10 coverage audit:** verify every `T1–T10` row in `plan.md` maps to a real test in the diff.
   - **Mandatory mutation / revert spot-check:** deliberately break 1–2 core logic branches (in a temporary uncommitted edit, reverted immediately after running) and re-run the targeted test — if tests stay green ⇒ immediate **`VERDICT: REJECT | CAUSE: weak_test`**. *(In a strict read-only sandbox where file writes are blocked, perform an adversarial assertion audit proving each T1–T10 test fails under concrete logic inversion and flag `weak_test` on any tautological or mocked-away assertion.)*
   - **Semantic review:** real bugs, edge cases, regressions, security/rollback boundaries.
   - **Patch-bloat escalation:** when `review_rejects >= 1` and consecutive rounds layer patches onto the same function/module or hit a `plan.md` `## Re-plan / Escalate Triggers` stop condition, prefer `REJECT | CAUSE: plan_design` (short-circuit) instead of looping `impl_bug`.
   - **Realism boundary:** blocking findings MUST cite a real reproducible failure on the target runtime or a contract/invariant violation; do NOT block solely on synthetic impossible runtime event permutations.
4. **Strict binary verdict — line 1 MUST match:**
   `VERDICT: <ACCEPT|REJECT> | CAUSE: <none|impl_bug|weak_test|scope|plan_fact|plan_design|env>`
   (`ACCEPT` pairs only with `CAUSE: none`; no `ACCEPT WITH NITS` on code). Write `.pipeline/<feature>/reviews/code-review-NN.md`.
   Include `Reviewed-Head: feat/<feature>@<sha40>` and the audit evidence. Run `python3 <this skill's base dir>/../pipeline-preflight/scripts/check-plan.py --review code <review-file> feat/<feature>@<sha40>` using the head you reviewed. On any error, STOP before changing state or committing.
5. **Atomic trunk outcome (ONE commit on trunk: `code-review-NN.md` + `current.json` + `journal.md`):**
   - **`ACCEPT`:** set `current.json.stage = "review"`, append `review→review · completed` whose first line after `>>> NEXT` is exactly `Await human-direct merge confirmation in this reviewer session.`, commit, push, then arm the GO-gate (step 6) and STOP.
   - **`REJECT` with `CAUSE: plan_fact | plan_design | env` (short-circuit):** set `current.json.stage = "blocked"`, append `review→human · blocked` (plan/env defect — do NOT loop Step 3). Patch-bloat / `plan.md` Re-plan Trigger escalations with `review_rejects >= 1` route here as `plan_design`, never looping `impl_bug`, when consecutive patches target the same function/module or a Re-plan Trigger is hit; a trigger-only escalation needs no repeated patches. Commit, push, STOP.
   - **`REJECT` with `CAUSE: impl_bug | weak_test | scope`:** increment `current.json.review_rejects`:
     - `review_rejects < 3` ⇒ set `current.json.stage = "review"`, append `review→impl · failed` (NEXT `Run pipeline-impl`), commit, push.
     - **`review_rejects >= 3` ⇒ circuit breaker!** Set `current.json.stage = "blocked"`, append `review→human · blocked` (3rd code review rejection — human intervention required), commit, push, STOP.
6. **GO-gate & squash-merge (ONLY on `ACCEPT`):**
   - On headless takeover, run the same step 4 report check against the pinned journal head before arming. Require `ACCEPT`. A successful format check alone grants no merge authority.
   - **Headless same-session takeover:** after `run-loop.py` exits `0` (`status=accept`), the session that launched `pipe` continues here without opening another window. Run step 0 preflight and resolve the `review` slot before any write. First verify that this session's model differs from the planner, implementer, and every prior contributor recorded in `current.json`, `impl-report.md`, and `journal.md`; if it does not, report the conflict and do not arm or merge. Read the full 40-hex SHA from the `journal.md` tail only when its transition is `review→review · completed`; `review→done` or any other tail must not re-arm. Require it to match the existing `code-review-NN.md` (`VERDICT: ACCEPT` + `Reviewed-Head`) and the live PR/branch head. Present the review and diff for human inspection. Do not rerun the completed review, write another verdict, or treat the runner's completion notification as human confirmation. Then arm this GO-gate and STOP.
   - **Current chat or terminal session:** print `APPROVED head=<full 40-hex SHA> — reply IN THIS session with ENTIRE trimmed text 'go' (or 'merge'/'confirm', case-insensitive) to squash-merge; anything else disarms.` STOP. Consume ONLY the operator's next direct message in this same session when it is exactly that token (never relayed/forwarded, never substring), AND only after re-verifying, immediately before merging, that the live PR/branch head still equals the armed 40-hex SHA (moved head ⇒ disarm, re-review). The headless same-session takeover above supplies the verified evidence before this prompt.
   - **No redirect:** never open, pop up, or redirect to another terminal, window, or session to collect the reply. If this session cannot hold the gate (independence conflict, lost armed context, moved head), disarm and STOP with the reason.
   - **Multica issue-thread form (headless):** post the arming comment naming the approved full head SHA and telling the operator to comment `go`/`merge`/`confirm`. Consume ONLY after ONE complete unfolded `multica issue comment list <issue> --full --output json` (no cursor truncation, ordered by `created_at` with no tie) proving your arming comment is your latest, the first comment after it is `author_type: member` with exact trimmed token, and PR head == armed SHA; any failure disarms and replies once with the reason.
   - **On confirm:** squash-merge the exact armed SHA via forge adapter (`gh pr merge --squash --match-head-commit <sha40>` where supported; delete `feat/<feature>`), set `current.json.stage = "done"`, append `review→done · completed` to `journal.md`, commit + push trunk.

## Completion checklist (do ALL in order on merge)

- [ ] `forbid-paths` clean + `verify:` green + T1–T10 covered + mutation/assertion spot-check passed
- [ ] wrote `.pipeline/<feature>/reviews/code-review-NN.md` with exact `VERDICT | CAUSE` line 1
- [ ] squash-merged PR and deleted `feat/<feature>`
- [ ] set `current.json.stage = "done"`, appended `review→done · completed` to `journal.md`, pushed trunk

## Hard rules

- Only `pipeline-review` merges, strictly on a direct human GO-gate token. Never force-push.
- Chat verdict must be plain text (short bullets, NO markdown tables, NO ATX `#` headings).
- A merge without `code-review-NN.md`, `stage: done`, and `review→done` journal entry is incomplete.
