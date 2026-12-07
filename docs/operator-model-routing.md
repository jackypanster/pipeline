# Operator model routing: `pipe` and pstack

Date: 2026-12-07. Scope: operator-local role allocation, not a change to the
model-agnostic protocol. `CONTRACT.md` and `roles.yaml` intentionally contain no
concrete model or vendor names.

## Choose the tool by boundary

- **pipe** is the cross-CLI, cross-machine 3-Agent 4-Step protocol. Its durable
  assets are Git state, independent review, and the human-direct merge gate.
- **pstack** is a Claude Code workflow and subagent routing layer. Use it as the
  primary local interactive workflow; do not rebuild its feature set in pipe.

A pstack judge is not automatically pipe's Reviewer. Pipe separately enforces
reviewer separation and merge authorization.

## Quality-first baseline

| Responsibility | Model | Route |
|---|---|---|
| pipe Planner | Kimi K3.1 Pro | `auto/external-kimi-k3.1-pro` |
| pipe Implementer | GLM 5.3 | `auto/external-glm-5.3` via Pi |
| pipe Reviewer | Qwen 3.8 Max | `gf-eagw/external-qwen3.8-max` |
| pstack feature/refactor/judgment | Kimi K3.1 Pro | fixed-model agent |
| pstack implementation/debug/performance | GLM 5.4 | `workbuddy/glm-5.4[1m]` |
| pstack frequent low-risk work | DeepSeek V4 Flash | `auto/external-deepseek-v4-flash` |
| pstack quality-sensitive review | Qwen 3.8 Max | `gf-eagw/external-qwen3.8-max` |
| optional premium comparison | MiniMax M4 | `workbuddy/minimax-m4[1m]`, explicit only |

The quality-first pstack worker deliberately spends WorkBuddy credits. Keep the
frequent-work seat on the cheaper internal DeepSeek route. MiniMax M4 is an
opt-in comparison seat, not a default for frequent tasks or a replacement for a
quality gate.

## Verify the served model, not just configuration

Claude Code's `opus`/`sonnet`/`haiku`/`fable` aliases are routing slots, not
reliable custom-model identities in this environment. Directly assigning the
`haiku` alias to MiniMax M4 was rejected as both cost-inappropriate and
unreliable: a live probe was served by GLM 5.4. An isolated custom agent with a
full model ID was then served by MiniMax M4 correctly.

Therefore:

1. For custom pstack roles, use the fixed-model agent definitions under the
   operator's Claude configuration. Do not silently substitute a tier alias.
2. Confirm `requested_model`, `model`, `served_model`, and HTTP status in Magpie
   usage records. A correct settings file alone is not evidence.
3. If a fixed-model agent cannot be spawned, stop and report the routing problem;
   never silently run a different model.
4. Keep operator-local paths, credentials, account details, and quotas out of Git.

## Small benchmark: evidence and limits

Eleven distinct GF EAGW external 1M candidates each ran one plan, implementation,
and review task through the same Pi JSON headless interface with high reasoning.
All 11 implementations passed the hidden standard-library Python tests, so this
single implementation task does not establish a quality ranking.

The review fixture contained an exclusive-boundary bug, incorrect exception
behavior, and a test encoding the bug. All candidates found substantive issues;
GLM 5.3 and GLM 5.3 Flash did not emit the required physical-line-1 verdict, so
neither should be the default pipe Reviewer. Qwen 3.8 Max found all three,
emitted the correct verdict, and performed a read-only execution check.

For the planning fixture, both Kimi K3.1 Pro and Kimi K3 produced valid bounded
plans. K3 was faster once (59s vs 160s), but one run cannot establish superior
quality or a stable latency ordering. **K3.1 Pro remains the quality-first
Planner.** Do not report this experiment as evidence that K3 is generally better.

Raw benchmark artifacts remain in the operator's separate evaluation workspace,
not in this repository. They include an invalidated first implementation batch
caused by a harness working-directory bug; that batch was excluded, the harness
regression test was added, and the corrected batch was rerun.

## Follow-up

Run one real low-risk pipe feature before treating this as a production-proven
combination. Track factual plan errors, implementation rework, review misses,
latency, and actual credits. Do not add more models or roles without a concrete
failure that the new route addresses.
