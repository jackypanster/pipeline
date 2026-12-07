#!/usr/bin/env python3
"""Deny concrete model and vendor names in tracked docs, skills, and the contract.

Model ids belong in operator-local runner config (~/.config/pipeline/runners.json),
not in skill blurbs or public docs. The only tracked allowlist is
skills/pipe/runners.example.json.

docs/QUICKSTART.md is deferred. It still embeds concrete ids and sample argv;
cleaning it is a handbook rewrite, not this CI change. run-loop.py init-config
defaults are runtime code (and test-pinned) and are not scanned.

    python3 scripts/check-model-names.py
    python3 scripts/check-model-names.py --file path/to/snippet.md
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Example argv only. Real ids stay in ~/.config/pipeline/runners.json.
ALLOWLIST = {"skills/pipe/runners.example.json"}
# Known backlog. Removing this entry makes the handbook fail the gate.
DEFERRED = {"docs/QUICKSTART.md"}

# Runtime install paths and the Claude Code product name are not model ids.
# `CLAUDE.md` is the instruction filename, not a model.
RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("orchestrator", re.compile(r"(?i)orchestrator\s*\(\s*neon\s*\)")),
    ("gf-eagw", re.compile(r"(?i)gf-eagw")),
    ("workbuddy", re.compile(r"(?i)workbuddy")),
    ("gemini", re.compile(r"(?i)gemini")),
    ("gpt", re.compile(r"(?i)(?<![A-Za-z0-9])gpt(?:-\d[\w.-]*|\s+\d[\w.-]*|\b)")),
    ("opus", re.compile(r"(?i)(?<![A-Za-z0-9])opus\b")),
    ("sonnet", re.compile(r"(?i)(?<![A-Za-z0-9])sonnet\b")),
    ("haiku", re.compile(r"(?i)(?<![A-Za-z0-9])haiku\b")),
    ("fable", re.compile(r"(?i)(?<![A-Za-z0-9])fable\b")),
    ("grok", re.compile(r"(?i)(?<![A-Za-z0-9])grok\b")),
    ("deepseek", re.compile(r"(?i)deepseek")),
    ("qwen", re.compile(r"(?i)(?<![A-Za-z0-9])qwen\b")),
    ("kimi", re.compile(r"(?i)(?<![A-Za-z0-9])kimi\b")),
    ("glm", re.compile(r"(?i)(?<![A-Za-z0-9])glm\b")),
    ("minimax", re.compile(r"(?i)minimax")),
    ("openai", re.compile(r"(?i)(?<![A-Za-z0-9])openai\b")),
    ("anthropic", re.compile(r"(?i)(?<![A-Za-z0-9])anthropic\b")),
    ("zhipu", re.compile(r"(?i)(?<![A-Za-z0-9])zhipu\b")),
    ("xai", re.compile(r"(?i)(?<![A-Za-z0-9])xai\b")),
    (
        "claude",
        re.compile(
            r"(?i)(?<![A-Za-z0-9./])claude(?!\s+code\b)(?!\.md\b)(?:[-\s]?\d[\w.]*)?"
        ),
    ),
    ("codex", re.compile(r"(?i)(?<![A-Za-z0-9./])codex\b")),
)

DOC_FILES = (
    "CONTRACT.md",
    "DESIGN.md",
    "README.md",
    "AGENTS.md",
    "roles.yaml",
)
DOC_GLOBS = (
    "docs/**/*.md",
    "docs/**/*.yaml",
    "docs/**/*.yml",
    "skills/**/*.md",
    "skills/**/*.yaml",
    "skills/**/*.yml",
)


def skip_reason(rel: str) -> str | None:
    if rel in ALLOWLIST:
        return "allowlist"
    if rel in DEFERRED:
        return "deferred"
    return None


def scan_text(path: str, text: str) -> list[str]:
    if skip_reason(path):
        return []
    errors = []
    for number, line in enumerate(text.splitlines(), 1):
        for _name, pattern in RULES:
            match = pattern.search(line)
            if match is None:
                continue
            errors.append(
                f"{path}:{number}: concrete model/vendor name {match.group(0)!r} "
                "is not allowed in tracked docs, skills, or the contract. "
                "Model ids belong in operator-local runner config "
                "(~/.config/pipeline/runners.json), not in skill blurbs or public docs. "
                "The only tracked allowlist is skills/pipe/runners.example.json."
            )
    return errors


def repo_files(root: Path) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for name in DOC_FILES:
        path = root / name
        if path.is_file():
            found.append(path)
            seen.add(path.resolve())
    for pattern in DOC_GLOBS:
        for path in root.glob(pattern):
            if not path.is_file():
                continue
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            found.append(path)
    return sorted(found)


def resolve_file(root: Path, raw: str) -> Path:
    path = Path(raw)
    if path.is_absolute():
        return path
    from_cwd = Path.cwd() / path
    if from_cwd.exists():
        return from_cwd
    return root / path


def rel_of(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--file",
        action="append",
        default=[],
        help="scan this file instead of the repo docs (repeatable)",
    )
    args = parser.parse_args(argv)
    if args.file:
        targets = [resolve_file(ROOT, raw) for raw in args.file]
    else:
        targets = repo_files(ROOT)
    errors: list[str] = []
    scanned = 0
    for path in targets:
        if not path.is_file():
            print(f"{path}: not a file", file=sys.stderr)
            return 2
        rel = rel_of(ROOT, path)
        if skip_reason(rel):
            continue
        scanned += 1
        errors.extend(scan_text(rel, path.read_text(encoding="utf-8")))
    if errors:
        print("\n".join(errors))
        return 1
    suffix = ""
    if not args.file:
        allow = ", ".join(sorted(ALLOWLIST))
        deferred = ", ".join(sorted(DEFERRED))
        suffix = f"; allowlist: {allow}; deferred: {deferred}"
    print(f"model-names ok ({scanned} files{suffix})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
