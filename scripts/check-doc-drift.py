#!/usr/bin/env python3
"""Fail when a skill markdown file redefines a mechanical table owned elsewhere.

CONTRACT.md owns the four-step table, write-sets, circuit breakers, the shim
loop, and the verdict grammar. preflight.sh, run-loop.py, and watch-pane.py own
their exit-code tables. Skills cite those sources; they do not paste a second copy.

    python3 scripts/check-doc-drift.py
    python3 scripts/check-doc-drift.py --file path/to/snippet.md
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

WRITE_SET = 'CONTRACT.md section "State authority & write-sets"'
FOUR_STEPS = 'CONTRACT.md section "Three roles, four steps (frozen)"'
VERDICT = 'CONTRACT.md section "Structured verdict grammar (physical line 1)"'
BREAKER = 'CONTRACT.md section "State machine & circuit breakers (frozen)"'
SHIM = (
    'CONTRACT.md section "The shim loop (every stage runs this)" and '
    "skills/pipeline-preflight/scripts/preflight.sh for steps 1/3/4"
)
PREFLIGHT_EXIT = "skills/pipeline-preflight/scripts/preflight.sh (# Exit codes)"
RUN_LOOP_EXIT = "skills/pipeline-coordinate/scripts/run-loop.py (Frozen exit codes)"
WATCH_EXIT = "skills/pipeline-coordinate/scripts/watch-pane.py (Exit-code contract)"
EXIT_GENERIC = (
    "the script that implements these exit codes "
    "(skills/pipeline-preflight/scripts/preflight.sh # Exit codes, "
    "skills/pipeline-coordinate/scripts/run-loop.py Frozen exit codes, or "
    "skills/pipeline-coordinate/scripts/watch-pane.py Exit-code contract)"
)

# Angle-bracket alternations are the grammar itself. A single legal line such as
# `VERDICT: ACCEPT | CAUSE: none` is a stage example, not a second grammar.
GRAMMAR_RE = re.compile(
    r"VERDICT:\s*<[^>\n]*\|[^>\n]*>|CAUSE:\s*<[^>\n]*\|[^>\n]*>"
)
SEP_RE = re.compile(r":?-{3,}:?")


def norm_cell(cell: str) -> str:
    return cell.strip().strip("`").strip().lower()


def split_cells(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [cell.strip() for cell in text.split("|")]


def is_separator(cells: list[str]) -> bool:
    return len(cells) >= 2 and all(SEP_RE.fullmatch(cell.strip()) for cell in cells)


def table_text(header: list[str], body: list[list[str]]) -> str:
    rows = [" ".join(header)]
    rows.extend(" ".join(row) for row in body)
    return "\n".join(rows).lower()


def classify(header: list[str], body: list[list[str]]) -> str | None:
    """Return the source to cite, or None when the table is not a owned mechanical table."""
    cells = [norm_cell(cell) for cell in header]
    text = table_text(header, body)
    if cells and cells[0] == "exit":
        if "preflight" in text:
            return PREFLIGHT_EXIT
        if "watch-pane" in text or "authority lost" in text or "never started" in text:
            return WATCH_EXIT
        if "review-plan" in text or "phase2" in text or "runners.json" in text:
            return RUN_LOOP_EXIT
        return EXIT_GENERIC
    if any("write-set" in cell for cell in cells):
        return WRITE_SET
    if "model tier" in cells or {"step", "command", "role"} <= set(cells):
        return FOUR_STEPS
    if "verdict" in text and "cause" in text:
        return VERDICT
    if any("circuit" in cell or "breaker" in cell for cell in cells) or (
        "plan_rejects" in text and "review_rejects" in text
    ):
        return BREAKER
    if any("shim" in cell for cell in cells) or ("git pull" in text and "current.json" in text):
        return SHIM
    return None


def parse_table(raw_lines: list[str]) -> tuple[list[str], list[list[str]]] | None:
    rows = [split_cells(line) for line in raw_lines]
    sep_at = next((i for i, cells in enumerate(rows) if is_separator(cells)), None)
    if sep_at is None or sep_at == 0:
        return None
    return rows[sep_at - 1], rows[sep_at + 1 :]


def iter_tables(lines: list[str]):
    index = 0
    total = len(lines)
    while index < total:
        if lines[index].lstrip().startswith("|"):
            start = index
            while index < total and lines[index].lstrip().startswith("|"):
                index += 1
            yield start + 1, lines[start:index]
        else:
            index += 1


def scan_text(path: str, text: str) -> list[str]:
    lines = text.splitlines()
    errors = []
    owned_lines: set[int] = set()
    for start, raw in iter_tables(lines):
        parsed = parse_table(raw)
        if parsed is None:
            continue
        citation = classify(*parsed)
        if citation is None:
            continue
        errors.append(
            f"{path}:{start}: redefines a mechanical table already owned elsewhere. "
            f"Cite {citation} instead of copying it."
        )
        owned_lines.update(range(start, start + len(raw)))
    for number, line in enumerate(lines, 1):
        if number in owned_lines:
            continue
        if GRAMMAR_RE.search(line):
            errors.append(
                f"{path}:{number}: redefines the verdict grammar already owned elsewhere. "
                f"Cite {VERDICT} instead of copying it."
            )
    return errors


def skill_markdown(root: Path) -> list[Path]:
    return sorted(path for path in root.glob("skills/**/*.md") if path.is_file())


def resolve_file(root: Path, raw: str) -> Path:
    path = Path(raw)
    if path.is_absolute():
        return path
    from_cwd = Path.cwd() / path
    if from_cwd.exists():
        return from_cwd
    return root / path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        help="scan this file instead of skills/**/*.md (repeatable)",
    )
    args = parser.parse_args(argv)
    if args.file:
        targets = [(raw, resolve_file(ROOT, raw)) for raw in args.file]
    else:
        targets = [(path.relative_to(ROOT).as_posix(), path) for path in skill_markdown(ROOT)]
    errors: list[str] = []
    for label, path in targets:
        if not path.is_file():
            print(f"{label}: not a file", file=sys.stderr)
            return 2
        errors.extend(scan_text(label, path.read_text(encoding="utf-8")))
    if errors:
        print("\n".join(errors))
        return 1
    print(f"doc-drift ok ({len(targets)} skill markdown files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
