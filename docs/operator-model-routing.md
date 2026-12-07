# Operator model routing: `pipe` and pstack

This is a **model-agnostic operator checklist**, not a model assignment. Concrete
model, vendor, route, account, quota, and credential details belong only in
operator-local configuration, never in repository files. See CONTRACT.md's
model-separation and self-improvement rules.

## Choose the tool by boundary

- **pipe** is the cross-CLI, cross-machine 3-Agent 4-Step protocol. Its durable
  assets are Git state, independent review, and the human-direct merge gate.
- **pstack** is a Claude Code workflow and subagent routing layer. Use it for
  local interactive workflows; do not duplicate its feature set in pipe.

A pstack judge is not automatically pipe's Reviewer. Pipe separately enforces
reviewer separation and merge authorization.

## Allocate by workload, not novelty

| Responsibility | Selection criterion |
|---|---|
| pipe Planner | strongest available reasoning for codebase-grounded plans |
| pipe Implementer | capable coding model, measured by real verify results |
| pipe Reviewer | independent, accurate, protocol-compliant, bounded latency |
| pstack feature/refactor/judgment | reasoning quality first |
| pstack implementation/debug/performance | quality first; paid routes need explicit operator acceptance |
| pstack frequent low-risk work | low-cost, fast, stable route |
| pstack quality-sensitive review | independent and reliable judgment |
| optional premium comparison | explicit opt-in, never a frequent-work default |

A newer or more expensive model is not automatically better. Evaluate factual
errors, omissions, verify pass rate, review defect detection, retries, elapsed
time, and actual cost per completed task.

## Verify the served model, not just configuration

Runtime aliases are routing slots, not evidence of a model's identity. A settings
change or successful CLI exit alone is not proof that the intended model ran.

1. Prefer a fixed, full model identifier in operator-local configuration.
2. Confirm requested and actual served model plus success status in the router's
   usage records.
3. On mismatch or an unavailable fixed-model agent, stop and report it. Never
   silently substitute another model or bypass pipe's separation guard.
4. Keep fallback routes within the same intended model family; do not silently
   change vendor, cost policy, or review independence.
5. Store local paths, provider details, account information, quotas, and secrets
   outside Git. Public docs keep only generic role and routing principles.

## Benchmarks: minimum evidence standard

- Use identical prompts, runtime, reasoning level, and isolated workspaces.
- Implementation scores require real hidden tests, not model self-evaluation.
- Review scores require known planted defects, verdict compliance, false-positive
  inspection, and raw-response retention.
- Planning requires exact code evidence and fixed semantic criteria.
- Record actual served models, elapsed time, retries, and cost where available.
- Quarantine invalid harness runs, fix the harness with a regression test, and
  rerun rather than counting infrastructure failures as model failures.
- One task and one run are a screening result, never a universal quality ranking.
  Repeated tasks across difficulty levels are needed before changing a default on
  claimed quality grounds.

## Follow-up

Run one real low-risk pipe feature before calling the chosen assignment
production-proven. Preserve the frozen 3-role separation, 4-step workflow,
3-rejection breakers, human-direct merge gate, and never-force-push rule.
