#!/usr/bin/env python3
"""Prove the new gates reject real past mistakes and accept the current tree.

Past cases locked in here:
- eb44ad2 skill exit tables that already disagreed with preflight.sh / run-loop.py
- the CONTRACT write-set table from 6cc205c^ (header later shortened)
- verdict-grammar alternations copied in pipeline-review and pipeline-plan-review
- PR #98's first draft (65e7eb9), whose model table review stripped before merge
- the pipe skill blurb that named Gemini 4 and GPT 6.2
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
FAILS = 0


def run(script: str, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        [PY, str(ROOT / "scripts" / script), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    return proc.returncode, proc.stdout + proc.stderr


def check(name: str, cond: bool, detail: str = "") -> None:
    global FAILS
    if cond:
        print(f"PASS {name}")
        return
    FAILS += 1
    print(f"FAIL {name}")
    if detail:
        print(detail.rstrip())


def main() -> int:
    code, out = run("check-doc-drift.py")
    check("repo-doc-drift-clean", code == 0 and "doc-drift ok (" in out, out)
    if "doc-drift ok (" in out:
        count = int(out.split("doc-drift ok (", 1)[1].split(" ", 1)[0])
        check("repo-doc-drift-scanned-skills", count >= 10, out)

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/coordinate-exit-table.md")
    check(
        "past-coordinate-exit-table",
        code == 1 and "Frozen exit codes" in out and "State authority" not in out,
        out,
    )

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/preflight-exit-table.md")
    check(
        "past-preflight-exit-table",
        code == 1 and "# Exit codes" in out and "Frozen exit codes" not in out,
        out,
    )

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/write-set-historical.md")
    check(
        "past-write-set-table",
        code == 1
        and 'section "State authority & write-sets"' in out
        and "circuit breakers" not in out,
        out,
    )

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/verdict-grammar.md")
    check(
        "past-verdict-grammar",
        code == 1 and out.count("redefines the verdict grammar") >= 2 and "Structured verdict grammar" in out,
        out,
    )

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/protocol-tables.md")
    check(
        "protocol-tables",
        code == 1
        and "Three roles, four steps" in out
        and "circuit breakers" in out
        and "The shim loop" in out
        and "preflight.sh for steps 1/3/4" in out,
        out,
    )

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/watch-pane-exit-table.md")
    check("watch-pane-exit-table", code == 1 and "Exit-code contract" in out, out)

    code, out = run("check-doc-drift.py", "--file", "scripts/fixtures/doc-drift/benign-table.md")
    check("benign-table", code == 0 and "doc-drift ok" in out, out)

    code, out = run("check-model-names.py")
    check(
        "repo-model-names-clean",
        code == 0 and "model-names ok (" in out and "deferred: docs/QUICKSTART.md" in out,
        out,
    )
    if "model-names ok (" in out:
        count = int(out.split("model-names ok (", 1)[1].split(" ", 1)[0])
        check("repo-model-names-scanned-files", count >= 10, out)

    code, out = run("check-model-names.py", "--file", "scripts/fixtures/model-names/pr98-model-table.md")
    required = ("Kimi", "GLM", "Qwen", "DeepSeek", "MiniMax", "runners.json", "skill blurbs")
    check(
        "past-pr98-model-table",
        code == 1 and all(token in out for token in required),
        out,
    )

    code, out = run("check-model-names.py", "--file", "scripts/fixtures/model-names/pipe-skill-blurb.md")
    check(
        "past-pipe-skill-blurb",
        code == 1 and "Gemini" in out and "GPT" in out and "skill blurbs" in out,
        out,
    )

    code, out = run("check-model-names.py", "--file", "scripts/fixtures/model-names/tier-alias.md")
    check("tier-alias-opus", code == 1 and "opus" in out and "runners.json" in out, out)

    code, out = run("check-model-names.py", "--file", "scripts/fixtures/model-names/allowed-prose.md")
    check("allowed-prose", code == 0 and "not allowed" not in out, out)

    code, out = run("check-model-names.py", "--file", "docs/QUICKSTART.md")
    check("quickstart-deferred", code == 0 and "not allowed" not in out, out)

    code, out = run("check-model-names.py", "--file", "skills/pipe/runners.example.json")
    check("runners-example-allowlist", code == 0 and "not allowed" not in out, out)

    if FAILS:
        print(f"{FAILS} failed")
        return 1
    print("ci-checks-test ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
