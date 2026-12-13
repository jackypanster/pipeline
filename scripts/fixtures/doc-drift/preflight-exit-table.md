# Fixture: skills/pipeline-preflight/SKILL.md:17-22 at eb44ad2.
# The exit-code table already lives in scripts/preflight.sh (# Exit codes).

| exit | prints | the calling stage then |
|---|---|---|
| `0` | `PREFLIGHT OK stage=<s>` | steps 1/3/4 (+ guard + plan check) DONE — use its printed lines |
| `2` | `PREFLIGHT STOP <reason>` (incl. `STALE_DISPATCH …`, `python3-missing`) | STOPs and reports that reason; zero writes |
| `3` | `PREFLIGHT UNVERIFIED <check>[,<check>]` | everything ELSE passed — does ONLY the named check(s) (`install-check`, `remote-identity`) and STOPs on failure |
| `64` | usage error on stderr | fixes the invocation |
