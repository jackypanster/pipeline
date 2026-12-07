# Fixture: CONTRACT.md write-set table at 6cc205c^ (header later shortened).
# A skill that pastes it is a second source of truth.

| stage | write-set (may create/modify) | must NOT touch |
|---|---|---|
| `plan` | `plan.md`, optional `CONTEXT.md`, `docs/adr/*`, `current.json` (`plan_rejects` preserved, `stage: plan`), optional `control.json` (on explicit operator request) | product `src/**`, product tests |
| `plan-review` | `reviews/plan-review-NN.md`, `current.json` (`stage`, `plan_rejects`) | `plan.md`, product `src/**`, tests |
| `impl` | on `feat/<feature>`: product `src/**` + unit/integration tests covering T1–T10; on trunk: `impl-report.md`, `current.json` (`stage: impl`, `pr`) | `plan.md`, any path in `plan.md` `forbid-paths` |
| `review` | `reviews/code-review-NN.md`, `current.json` (`stage`, `review_rejects`); squash-merge `feat/<feature>` on GO-gate | product code/tests (except temporary uncommitted mutation spot-check reverted immediately) |
| `hunt` | diagnosis appended to `journal.md` / `reviews/hunt-NN.md`; reset `plan_rejects` or `review_rejects` to `0` on informed re-queue | product code, `plan.md` |
