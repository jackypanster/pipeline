#!/usr/bin/env python3
"""Unit and end-to-end integration tests for experiments/plite-skill/scripts/plite.py.

Exercises every integrity guard, phase-aware resume path, locking, verdict parser,
protected config escalation, CLI argument validation, and pilot decision gate.
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

EXP_DIR = pathlib.Path(__file__).resolve().parent
SCRIPTS_DIR = EXP_DIR / "plite-skill" / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import plite  # noqa: E402


def write_executable(path: pathlib.Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def init_sample_repo(repo_dir: pathlib.Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo_dir, check=True)
    (repo_dir / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
    (repo_dir / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo_dir / "test_app.py").write_text(
        "from app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n", encoding="utf-8"
    )
    (repo_dir / "pyproject.toml").write_text('[project]\nname = "sample"\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo_dir, check=True, capture_output=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True).strip()


class TestUnitGuards(unittest.TestCase):
    def test_skill_package_frontmatter_and_script_layout(self) -> None:
        skill_md = EXP_DIR / "plite-skill" / "SKILL.md"
        script_py = EXP_DIR / "plite-skill" / "scripts" / "plite.py"
        self.assertTrue(skill_md.is_file())
        self.assertTrue(script_py.is_file())
        text = skill_md.read_text(encoding="utf-8")
        self.assertIn("name: plite\n", text)
        self.assertIn("scripts/plite.py", text)
        self.assertLessEqual(len(text.splitlines()), 70)

    def test_resolve_identity_consistency_and_config(self) -> None:
        with self.assertRaises(plite.PliteError):
            plite.resolve_agent_identity("agy", None, None)
        with self.assertRaises(plite.PliteError):
            plite.resolve_agent_identity("agy", None, "google")
        with self.assertRaises(plite.PliteError):
            plite.resolve_agent_identity("codex", None, "openai", codex_config=pathlib.Path("/nonexistent/config.toml"))
        with self.assertRaises(plite.PliteError):
            plite.resolve_agent_identity("claude", None, "openai", claude_settings=pathlib.Path("/nonexistent/settings.json"))
        # Claude with default anthropic explicit family is consistent
        cl_def = plite.resolve_agent_identity("claude", None, "anthropic", claude_settings=pathlib.Path("/nonexistent/settings.json"))
        self.assertEqual(cl_def.family, "anthropic")
        with self.assertRaises(plite.PliteError):
            plite.resolve_agent_identity("agy", "mystery-model-9", None)
        # Explicit family contradicting recognizable model must fail closed
        with self.assertRaises(plite.PliteError):
            plite.resolve_agent_identity("agy", "claude-opus-5-5", "google")

        agy = plite.resolve_agent_identity("agy", "gemini-4-neon", None)
        self.assertEqual(agy.family, "google")
        self.assertEqual(agy.identity_source, "model_arg")

        explicit = plite.resolve_agent_identity("agy", "custom-local-9", "google")
        self.assertEqual(explicit.family, "google")
        self.assertEqual(explicit.model, "custom-local-9")

        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "config.toml"
            cfg.write_text('model = "gpt-6.2-sol"\n', encoding="utf-8")
            codex = plite.resolve_agent_identity("codex", None, None, codex_config=cfg)
            self.assertEqual((codex.model, codex.family, codex.identity_source), ("gpt-6.2-sol", "openai", "config"))

            cset = pathlib.Path(td) / "settings.json"
            cset.write_text(json.dumps({"model": "claude-opus-5-5"}), encoding="utf-8")
            cl = plite.resolve_agent_identity("claude", None, None, claude_settings=cset)
            self.assertEqual((cl.model, cl.family, cl.identity_source), ("claude-opus-5-5", "anthropic", "config"))

    def test_cross_model_and_cross_resume_independence(self) -> None:
        w = plite.AgentIdentity("agy", "claude-opus-5-5", "anthropic", "model_arg")
        r = plite.AgentIdentity("claude", None, "anthropic", "cli_default")
        with self.assertRaises(plite.PliteError):
            plite.enforce_independence(w, r, [])

        w2 = plite.AgentIdentity("agy", "gemini-4-neon", "google", "model_arg")
        r2 = plite.AgentIdentity("codex", "gpt-6.2-sol", "openai", "config")
        with self.assertRaises(plite.PliteError):
            plite.enforce_independence(w2, r2, ["openai"])

    def test_parse_verdict_strict_single_block_and_types(self) -> None:
        sha = "a" * 40
        good = f'Notes\n```plite-verdict\n{{"verdict":"APPROVE","reviewed_sha":"{sha}","findings":[]}}\n```'
        self.assertEqual(plite.parse_verdict(good, sha)["verdict"], "APPROVE")

        # Duplicate same-verdict blocks must fail closed
        dup = good + "\n" + good
        with self.assertRaises(plite.PliteError):
            plite.parse_verdict(dup, sha)

        # Non-string verdict type (e.g. list) must raise PliteError, not TypeError
        bad_type = f'```plite-verdict\n{{"verdict":["APPROVE"],"reviewed_sha":"{sha}","findings":[]}}\n```'
        with self.assertRaises(plite.PliteError):
            plite.parse_verdict(bad_type, sha)

        # Missing or empty file reference must fail closed
        bad_file = (
            '```plite-verdict\n'
            f'{{"verdict":"CHANGES_REQUESTED","reviewed_sha":"{sha}","findings":[{{"tag":"semantic_bug","severity":"blocking","file":"","summary":"bug"}}]}}\n'
            '```'
        )
        with self.assertRaises(plite.PliteError):
            plite.parse_verdict(bad_file, sha)

        # Inconsistent APPROVE with blocking finding
        bad_approve = (
            '```plite-verdict\n'
            f'{{"verdict":"APPROVE","reviewed_sha":"{sha}","findings":[{{"tag":"semantic_bug","severity":"blocking","file":"a.py:1","summary":"bug"}}]}}\n'
            '```'
        )
        with self.assertRaises(plite.PliteError):
            plite.parse_verdict(bad_approve, sha)

    def test_pilot_decision_gate_logic(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "runs.jsonl"

            def write_runs(recs: list[dict]) -> dict:
                p.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
                return plite.evaluate_pilot_runs(p)

            def mk(i: int, **kw) -> dict:
                base = {
                    "record_type": "run_terminal",
                    "run_id": f"r{i}",
                    "outcome": "approved",
                    "regression_status": "none_observed",
                    "interventions_by_reason": {},
                    "findings_by_tag": {},
                }
                base.update(kw)
                return base

            # 10 clean autonomous observed runs -> GO
            go = write_runs([mk(i) for i in range(10)])
            self.assertEqual(go["gate"], "GO — expand pilot")
            self.assertEqual(go["autonomous_rate"], 1.0)

            # Missing regression observations -> HOLD
            unobs = write_runs([mk(i, regression_status="pending" if i == 0 else "none_observed") for i in range(10)])
            self.assertEqual(unobs["gate"], "HOLD — revise workflow")

            # Approved only via quota rescue -> autonomous rate drops -> HOLD
            rescued = write_runs([mk(i, interventions_by_reason={"quota_swap": 1} if i < 3 else {}) for i in range(10)])
            self.assertEqual(rescued["approval_rate"], 1.0)
            self.assertAlmostEqual(rescued["autonomous_rate"], 0.7)
            self.assertEqual(rescued["gate"], "HOLD — revise workflow")

            # Any integrity violation -> KILL immediately (even N < 10)
            killed = write_runs([mk(0, outcome="integrity_violation")])
            self.assertEqual(killed["gate"], "KILL — stop pilot")

            # High spec_gap rate -> HOLD
            spec_gap = write_runs([mk(i, findings_by_tag={"spec_gap": 1} if i < 4 else {}) for i in range(10)])
            self.assertEqual(spec_gap["gate"], "HOLD — revise workflow")

            # Regression rate > 10% -> HOLD
            reg_high = write_runs([mk(i, regression_status="confirmed" if i < 2 else "none_observed") for i in range(10)])
            self.assertEqual(reg_high["gate"], "HOLD — revise workflow")

            # Median interventions > 1 -> HOLD
            med_high = write_runs([mk(i, interventions_by_reason={"merge_confirm": 2}) for i in range(10)])
            self.assertEqual(med_high["gate"], "HOLD — revise workflow")

            # Malformed JSONL line is skipped, not fatal
            p.write_text(json.dumps(mk(0)) + "\n{broken json\n", encoding="utf-8")
            res = plite.evaluate_pilot_runs(p)
            self.assertEqual(res["total"], 1)
            self.assertEqual(res["malformed_lines"], 1)


class TestEndToEndRunner(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.state = self.root / "state"
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir()
        self.base_sha = init_sample_repo(self.repo)
        self.orig_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{self.bin_dir}:{self.orig_path}"

    def tearDown(self) -> None:
        os.environ["PATH"] = self.orig_path
        self.tmp.cleanup()

    def _install_strict_stubs(self, worker_body: str, reviewer_body: str) -> None:
        # Strict CLI flag checks so flag regressions are caught.
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, os, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("agy-stub 1.5")
                    raise SystemExit(0)
                assert "--mode" in sys.argv and "--model" in sys.argv, f"bad agy args: {{sys.argv}}"
                assert "--output-format" in sys.argv and sys.argv[sys.argv.index("--output-format") + 1] == "json", f"bad agy output-format: {{sys.argv}}"
                assert "-p" not in sys.argv, f"agy must pass prompt via stdin to avoid ARG_MAX/E2BIG: {{sys.argv}}"
                prompt = sys.stdin.read()
                {worker_body}
                """
            ),
        )
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, os, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude-stub 2.1")
                    raise SystemExit(0)
                assert "-p" in sys.argv and "--permission-mode" in sys.argv, f"bad claude args: {{sys.argv}}"
                assert "--output-format" in sys.argv and sys.argv[sys.argv.index("--output-format") + 1] == "json", f"bad claude output-format: {{sys.argv}}"
                prompt = sys.stdin.read()
                {worker_body}
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, os, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex-stub 0.172")
                    raise SystemExit(0)
                assert sys.argv[1] == "exec" and "-s" in sys.argv and "--json" in sys.argv and "-o" in sys.argv and sys.argv[-1] == "-", f"bad codex args: {{sys.argv}}"
                out_path, cwd = None, os.getcwd()
                for i, a in enumerate(sys.argv):
                    if a == "-o" and i + 1 < len(sys.argv):
                        out_path = pathlib.Path(sys.argv[i + 1])
                    if a == "-C" and i + 1 < len(sys.argv):
                        cwd = sys.argv[i + 1]
                prompt = sys.stdin.read()
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cwd, text=True).strip()
                {reviewer_body}
                """
            ),
        )

    def _read_jsonl(self) -> list[dict]:
        p = self.state / "runs.jsonl"
        if not p.is_file():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    def test_verify_failure_autofix_then_review_autofix(self) -> None:
        # Inv 1: breaks verify; Inv 2: fixes verify but has semantic bug caught by reviewer; Inv 3: approved.
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                p = pathlib.Path("app.py")
                if "verify_failed" in prompt:
                    p.write_text("def add(a, b):\\n    return a + b\\n\\ndef sub(a, b):\\n    return a + b\\n")
                    msg = "fix verify, wrong sub"
                elif "review_changes_requested" in prompt:
                    p.write_text("def add(a, b):\\n    return a + b\\n\\ndef sub(a, b):\\n    return a - b\\n")
                    msg = "fix sub"
                else:
                    p.write_text("def add(a, b):\\n    return a - b\\n")
                    msg = "broken add"
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", msg], check=True)
                """
            ),
            "                ",
        ).strip()
        reviewer_code = textwrap.indent(
            textwrap.dedent(
                """\
                app_txt = (pathlib.Path(cwd) / "app.py").read_text()
                if "def sub(a, b):\\n    return a - b" in app_txt:
                    v = {"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}
                else:
                    v = {"verdict": "CHANGES_REQUESTED", "reviewed_sha": sha, "findings": [
                        {"tag": "semantic_bug", "severity": "blocking", "file": "app.py:4", "summary": "sub adds instead of subtracts"}
                    ]}
                txt = "Done.\\n```plite-verdict\\n" + json.dumps(v) + "\\n```\\n"
                out_path.write_text(txt)
                print(txt)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, reviewer_code)

        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Add sub(a, b)",
                "--acceptance", "sub(5, 3) returns 2 and existing add test passes",
                "--verify", "python3 -c 'import test_app; test_app.test_add()'",
                "--risk", "low",
                "--worker", "agy",
                "--worker-model", "gemini-4-neon",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 0)
        rec = self._read_jsonl()[0]
        self.assertEqual(rec["outcome"], "approved")
        self.assertEqual(rec["verify_failures"], 1)
        self.assertEqual(rec["worker_invocations"], 3)
        self.assertEqual(rec["review_rounds"], 2)
        self.assertEqual(len(rec["invocation_history"]), 5)

    def test_protected_config_modification_and_test_deletion_escalate(self) -> None:
        # Modify protected pyproject.toml -> must escalate
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                pathlib.Path("pyproject.toml").write_text('[project]\\nname = "tampered"\\n')
                subprocess.run(["git", "add", "pyproject.toml"], check=True)
                subprocess.run(["git", "commit", "-m", "edit config"], check=True)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, "raise SystemExit(1)")

        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Update code",
                "--acceptance", "code updated without touching build config",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 5)
        self.assertIn("pyproject.toml", self._read_jsonl()[0]["outcome_reason"])

        # Also test actual test-file deletion escalation
        del_code = textwrap.indent(
            textwrap.dedent(
                """\
                subprocess.run(["git", "rm", "test_app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "delete test"], check=True)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(del_code, "raise SystemExit(1)")
        rc_del = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Delete test check",
                "--acceptance", "existing tests remain intact",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_del, 5)
        self.assertIn("deleted test file", self._read_jsonl()[-1]["outcome_reason"])

    def test_failing_verify_that_mutates_worktree_is_integrity_violation(self) -> None:
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                pathlib.Path("app.py").write_text("def add(a, b):\\n    return a + b\\n# ok\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "ok"], check=True)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, "raise SystemExit(1)")
        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Failing mutating verify",
                "--acceptance", "verify must not mutate worktree even when failing",
                "--verify", "touch dirty_on_fail.txt && exit 1",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 4)
        self.assertEqual(self._read_jsonl()[0]["outcome"], "integrity_violation")

    def test_reviewer_modifying_base_ref_is_integrity_violation(self) -> None:
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                pathlib.Path("app.py").write_text("def add(a, b):\\n    return a + b\\n# w\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "worker"], check=True)
                """
            ),
            "                ",
        ).strip()
        reviewer_code = textwrap.indent(
            textwrap.dedent(
                """\
                subprocess.run(["git", "update-ref", "refs/heads/main", sha], cwd=cwd, check=True)
                txt = "```plite-verdict\\n" + json.dumps({"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}) + "\\n```\\n"
                out_path.write_text(txt)
                print(txt)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, reviewer_code)
        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Reviewer base ref guard",
                "--acceptance", "base ref stays pinned through review",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 4)
        self.assertEqual(self._read_jsonl()[0]["outcome"], "integrity_violation")

    def test_terminal_telemetry_recovery_and_concurrent_mark_lock(self) -> None:
        run_dir = self.state / "runs" / "recover-run"
        run_dir.mkdir(parents=True)
        manifest = {
            "run_id": "recover-run",
            "repo": str(self.repo),
            "slug": "recover",
            "risk_class": "low",
            "task_type": "feature",
            "acceptance_criteria": "recovered telemetry",
            "base_ref": "main",
            "base_sha": self.base_sha,
            "approved_sha": self.base_sha,
            "candidate_sha": self.base_sha,
            "worker": {"cli": "claude", "model": "claude-opus-5-5", "family": "anthropic", "identity_source": "model_arg"},
            "reviewer": {"cli": "codex", "model": "gpt-6.2-sol", "family": "openai", "identity_source": "model_arg"},
            "contributing_families": ["anthropic"],
            "worker_invocations": 1,
            "reviewer_invocations": 1,
            "review_rounds": 1,
            "verify_failures": 0,
            "status": "approved",
            "outcome_reason": "approved",
            "telemetry_recorded": False,
        }
        (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        # Resume flushes missing terminal record and returns 0
        rc = plite.main(["resume", "--run-id", "recover-run", "--no-notify", "--state-dir", str(self.state)])
        self.assertEqual(rc, 0)
        recs = self._read_jsonl()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["run_id"], "recover-run")
        # Concurrent mark while locked must fail closed
        with open(run_dir / "lock", "a+", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            rc_mark = plite.main(
                ["mark", "--run-id", "recover-run", "--regression", "none_observed", "--state-dir", str(self.state)]
            )
            self.assertEqual(rc_mark, 2)

    def test_reconcile_recovers_all_terminal_outcomes_and_telemetry_error_preserves_integrity(self) -> None:
        # Unrecorded infra_error init failure recovered automatically by summary()
        run_dir = self.state / "runs" / "init-fail-run"
        run_dir.mkdir(parents=True)
        manifest = {
            "run_id": "init-fail-run",
            "repo": str(self.repo),
            "slug": "init-fail",
            "risk_class": "low",
            "task_type": "feature",
            "acceptance_criteria": "init failure still counted",
            "base_ref": "main",
            "base_sha": self.base_sha,
            "worker": {"cli": "claude", "model": None, "family": "anthropic", "identity_source": "cli_default"},
            "reviewer": {"cli": "codex", "model": "gpt-6.2-sol", "family": "openai", "identity_source": "model_arg"},
            "contributing_families": [],
            "worker_invocations": 0,
            "reviewer_invocations": 0,
            "review_rounds": 0,
            "verify_failures": 0,
            "status": "infra_error",
            "outcome_reason": "worktree init interrupted",
            "telemetry_recorded": False,
        }
        (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(plite.main(["summary", "--state-dir", str(self.state)]), 0)
        recs = self._read_jsonl()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["run_id"], "init-fail-run")
        self.assertEqual(recs[0]["outcome"], "infra_error")

        # Telemetry flush failure must NOT overwrite integrity_violation status
        bad_dir = self.state / "runs" / "iv-run"
        bad_dir.mkdir(parents=True)
        iv_manifest = dict(manifest, run_id="iv-run", status="integrity_violation", telemetry_recorded=False)
        (bad_dir / "manifest.json").write_text(json.dumps(iv_manifest), encoding="utf-8")
        # Make runs.jsonl a directory so append fails with IsADirectoryError
        bad_state = self.root / "bad_state"
        (bad_state / "runs.jsonl").mkdir(parents=True)
        ok = plite.flush_manifest_telemetry(bad_state, bad_dir, iv_manifest)
        self.assertFalse(ok)
        self.assertEqual(iv_manifest["status"], "integrity_violation")
        self.assertFalse(iv_manifest["telemetry_recorded"])

    def test_timeout_kills_surviving_descendant_process_group(self) -> None:
        # Leader spawns a child ignoring SIGTERM and sleeps; timeout must SIGKILL whole group so descendant is dead.
        pid_file = self.root / "grandchild.pid"
        script = (
            f"import pathlib, signal, subprocess, sys, time; "
            f"child = subprocess.Popen([sys.executable, '-c', "
            f"'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)']); "
            f"pathlib.Path({str(pid_file)!r}).write_text(str(child.pid)); "
            f"time.sleep(60)"
        )
        try:
            rc, _out, _err, timed_out = plite.run_proc(
                [sys.executable, "-c", script], cwd=self.root, timeout_sec=1
            )
            self.assertTrue(timed_out)
            self.assertNotEqual(rc, 0)
        except plite.ProcessTerminationError:
            # Under a non-reaping container PID 1, an unreaped zombie keeps killpg(pgid, 0) observable
            # and production quarantine correctly raises ProcessTerminationError.
            pass
        self.assertTrue(pid_file.is_file())
        child_pid = int(pid_file.read_text(encoding="utf-8").strip())
        # Poll briefly to tolerate host init/launchd reaper timing or zombie state under non-reaping container PID 1
        deadline = time.monotonic() + 2.0
        dead = False
        while time.monotonic() < deadline:
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                dead = True
                break
            ps_res = subprocess.run(["ps", "-o", "stat=", "-p", str(child_pid)], capture_output=True, text=True)
            stat_txt = ps_res.stdout.strip()
            if not stat_txt or stat_txt.startswith("Z"):
                dead = True
                break
            time.sleep(0.05)
        self.assertTrue(dead, f"descendant pid {child_pid} still alive after process-group SIGKILL")

        # If termination fails to kill a live leader OR confirm group termination (e.g. surviving descendant with EPERM),
        # must raise ProcessTerminationError
        for leader_rc in (None, 0):
            fake_proc = mock.Mock()
            fake_proc.pid = 999999
            fake_proc.poll.return_value = leader_rc
            fake_proc.terminate.side_effect = PermissionError("denied")
            fake_proc.kill.side_effect = PermissionError("denied")
            fake_proc.wait.side_effect = subprocess.TimeoutExpired("fake", 2)
            with mock.patch("plite.os.killpg", side_effect=PermissionError("denied")):
                with mock.patch("plite.time.monotonic", side_effect=[0.0, 3.0, 3.0, 4.0]):
                    with self.assertRaises(plite.ProcessTerminationError):
                        plite._terminate_process_group(fake_proc)

    def test_missing_base_ref_during_integrity_check_quarantines_as_integrity_violation(self) -> None:
        # Worker deletes base ref refs/heads/main -> git error inside check_lifecycle_integrity must quarantine!
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                pathlib.Path("app.py").write_text("# changed\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "change"], check=True)
                subprocess.run(["git", "update-ref", "-d", "refs/heads/main"], check=True)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, "raise SystemExit(1)")
        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Deleted base ref guard",
                "--acceptance", "deleted base ref fails closed as integrity violation",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 4)
        self.assertEqual(self._read_jsonl()[0]["outcome"], "integrity_violation")

    def test_phase_aware_reviewer_quota_resume_and_cross_resume_rejection(self) -> None:
        # Worker succeeds & verify passes; Reviewer fails with quota rc=1 -> resume skips worker and resumes review!
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                pathlib.Path("app.py").write_text("def add(a, b):\\n    return a + b\\n# done\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "worker done"], check=True)
                """
            ),
            "                ",
        ).strip()
        # First reviewer (codex) fails with quota error; second reviewer (agy) approves.
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv: print("claude 2.1"); raise SystemExit(0)
                sys.stdin.read()
                {worker_code}
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            "#!/usr/bin/env python3\nimport sys\nif '--version' in sys.argv: print('codex 0.172'); raise SystemExit(0)\nprint('429 quota', file=sys.stderr)\nraise SystemExit(1)\n",
        )
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, os, subprocess, sys
                if "--version" in sys.argv: print("agy 1.5"); raise SystemExit(0)
                assert "--mode" in sys.argv and "plan" in sys.argv, f"expected read-only plan mode: {sys.argv}"
                assert "--output-format" in sys.argv and "json" in sys.argv, f"expected json output-format: {sys.argv}"
                assert "-p" not in sys.argv, f"agy must read prompt from stdin: {sys.argv}"
                prompt = sys.stdin.read()
                assert prompt.strip(), "expected non-empty prompt on stdin"
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                print("```plite-verdict\\n" + json.dumps({"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}) + "\\n```")
                """
            ),
        )

        rc1 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Add comment",
                "--acceptance", "comment added and add test passes",
                "--verify", "python3 -c 'import test_app; test_app.test_add()'",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc1, 3)
        run_id = self._read_jsonl()[0]["run_id"]

        # Attempting to resume with anthropic reviewer must fail closed (claude already contributed code!)
        rc_bad = plite.main(
            [
                "resume",
                "--run-id", run_id,
                "--worker", "agy",
                "--worker-model", "gemini-4-neon",
                "--reviewer", "claude",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_bad, 2)

        # Resume with agy (google) reviewer: skips worker (worker_invocations stays 1!) and approves in round 1
        rc2 = plite.main(
            [
                "resume",
                "--run-id", run_id,
                "--reviewer", "agy",
                "--reviewer-model", "gemini-4-neon",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc2, 0)
        manifest = json.loads((self.state / "runs" / run_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "approved")
        self.assertEqual(manifest["worker_invocations"], 1)
        self.assertEqual(manifest["review_rounds"], 1)

    def test_integrity_violation_blocks_resume_and_branch_drift(self) -> None:
        # Worker switches off its branch -> integrity_violation, cannot resume!
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                subprocess.run(["git", "checkout", "-b", "rogue-branch"], check=True)
                pathlib.Path("app.py").write_text("# rogue\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "rogue"], check=True)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, "raise SystemExit(1)")

        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Branch drift test",
                "--acceptance", "stays on assigned branch",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 4)
        rec = self._read_jsonl()[0]
        self.assertEqual(rec["outcome"], "integrity_violation")

        # Resume must refuse integrity_violation
        rc_res = plite.main(
            [
                "resume",
                "--run-id", rec["run_id"],
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_res, 2)

    def test_verify_mutation_fails_closed_as_integrity_violation(self) -> None:
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                pathlib.Path("app.py").write_text("def add(a, b):\\n    return a + b\\n# ok\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "ok"], check=True)
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, "raise SystemExit(1)")

        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Verify mutation test",
                "--acceptance", "verify leaves worktree clean",
                "--verify", "touch rogue_artifact.txt",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 4)
        self.assertEqual(self._read_jsonl()[0]["outcome"], "integrity_violation")

    def test_concurrent_resume_lock_blocks_second_caller(self) -> None:
        run_dir = self.state / "runs" / "fake-locked-run"
        run_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(json.dumps({"status": "infra_error"}), encoding="utf-8")
        lock_file = run_dir / "lock"
        with open(lock_file, "a+", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            rc = plite.main(
                ["resume", "--run-id", "fake-locked-run", "--no-notify", "--state-dir", str(self.state)]
            )
            self.assertEqual(rc, 2)

    def test_high_risk_and_invalid_budget_rejected(self) -> None:
        rc_high = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Trading order rewrite",
                "--acceptance", "orders execute safely",
                "--verify", "true",
                "--risk", "high",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_high, 2)

        rc_zero = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Zero budget test",
                "--acceptance", "valid positive budget required",
                "--verify", "true",
                "--risk", "low",
                "--max-rounds", "0",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_zero, 2)

    def test_e2e_usage_telemetry_across_rounds_and_cli_envelopes(self) -> None:
        # Round 1: Claude worker commits buggy sub; Codex reviewer requests changes (JSONL usage + -o text).
        # Round 2: Claude worker fixes sub; Codex reviewer approves.
        # Verifies per-invocation usage, aggregated usage_summary in manifest.json and runs.jsonl,
        # clean out_file logs, and summary output with observed tokens + cost.
        worker_code = textwrap.indent(
            textwrap.dedent(
                """\
                p = pathlib.Path("app.py")
                if "review_changes_requested" in prompt:
                    p.write_text("def add(a, b):\\n    return a + b\\n\\ndef sub(a, b):\\n    return a - b\\n")
                    msg = "fix sub"
                    env = {
                        "type": "result",
                        "subtype": "success",
                        "is_error": False,
                        "result": "Fixed sub(a, b).",
                        "total_cost_usd": 0.05,
                        "usage": {
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 200,
                            "cache_read_input_tokens": 1000,
                            "output_tokens": 40,
                            "output_tokens_details": {"thinking_tokens": 12},
                        },
                    }
                else:
                    p.write_text("def add(a, b):\\n    return a + b\\n\\ndef sub(a, b):\\n    return a + b\\n")
                    msg = "initial sub"
                    env = {
                        "type": "result",
                        "subtype": "success",
                        "is_error": False,
                        "result": "Implemented sub(a, b).",
                        "total_cost_usd": 0.25,
                        "usage": {
                            "input_tokens": 20,
                            "cache_creation_input_tokens": 1500,
                            "cache_read_input_tokens": 0,
                            "output_tokens": 80,
                            "output_tokens_details": {"thinking_tokens": 30},
                        },
                    }
                subprocess.run(["git", "add", "app.py"], check=True, capture_output=True)
                subprocess.run(["git", "commit", "-m", msg], check=True, capture_output=True)
                print(json.dumps(env))
                """
            ),
            "                ",
        ).strip()
        reviewer_code = textwrap.indent(
            textwrap.dedent(
                """\
                app_txt = (pathlib.Path(cwd) / "app.py").read_text()
                if "def sub(a, b):\\n    return a - b" in app_txt:
                    v = {"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}
                    usage = {"input_tokens": 900, "cached_input_tokens": 600, "cache_write_input_tokens": 0, "output_tokens": 30, "reasoning_output_tokens": 10}
                else:
                    v = {"verdict": "CHANGES_REQUESTED", "reviewed_sha": sha, "findings": [
                        {"tag": "semantic_bug", "severity": "blocking", "file": "app.py:5", "summary": "sub adds"}
                    ]}
                    usage = {"input_tokens": 1100, "cached_input_tokens": 400, "cache_write_input_tokens": 0, "output_tokens": 50, "reasoning_output_tokens": 20}
                txt = "Review complete.\\n```plite-verdict\\n" + json.dumps(v) + "\\n```\\n"
                out_path.write_text(txt)
                print(json.dumps({"type": "thread.started", "thread_id": "t-1"}))
                print(json.dumps({"type": "turn.started"}))
                print(json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": txt}}))
                print(json.dumps({"type": "turn.completed", "usage": usage}))
                """
            ),
            "                ",
        ).strip()
        self._install_strict_stubs(worker_code, reviewer_code)

        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Add sub(a, b) with usage tracking",
                "--acceptance", "sub(5, 3) returns 2 and add tests pass",
                "--verify", "python3 -c 'import test_app; test_app.test_add()'",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 0)
        rec = self._read_jsonl()[0]
        run_id = rec["run_id"]
        manifest = json.loads((self.state / "runs" / run_id / "manifest.json").read_text(encoding="utf-8"))

        # Clean assistant text written to worker log (not raw JSON envelope)
        worker_log_1 = (self.state / "runs" / run_id / "rounds" / "inv-01-worker.log").read_text(encoding="utf-8")
        self.assertEqual(worker_log_1, "Implemented sub(a, b).")

        # Per-invocation usage recorded in both manifest.json and runs.jsonl
        self.assertEqual(len(rec["invocation_history"]), 4)
        self.assertEqual(rec["invocation_history"], manifest["invocation_history"])
        self.assertEqual(rec["invocation_history"][0]["usage"], {
            "input_tokens": 1520,
            "cached_input_tokens": 0,
            "output_tokens": 80,
            "reasoning_tokens": 30,
            "total_tokens": 1600,
            "cost_usd": 0.25,
            "source": "claude_json",
        })
        self.assertEqual(rec["invocation_history"][1]["usage"], {
            "input_tokens": 1100,
            "cached_input_tokens": 400,
            "output_tokens": 50,
            "reasoning_tokens": 20,
            "total_tokens": 1150,
            "cost_usd": None,
            "source": "codex_json",
        })

        # Aggregated usage_summary matches across manifest.json and runs.jsonl
        self.assertEqual(rec["usage_summary"], manifest["usage_summary"])
        self.assertEqual(rec["usage_summary"]["worker"], {
            "input_tokens": 2730,
            "cached_input_tokens": 1000,
            "output_tokens": 120,
            "reasoning_tokens": 42,
            "total_tokens": 2850,
            "cost_usd": 0.3,
            "source": "claude_json",
        })
        self.assertEqual(rec["usage_summary"]["reviewer"], {
            "input_tokens": 2000,
            "cached_input_tokens": 1000,
            "output_tokens": 80,
            "reasoning_tokens": 30,
            "total_tokens": 2080,
            "cost_usd": None,
            "source": "codex_json",
        })
        self.assertEqual(rec["usage_summary"]["total"], {
            "input_tokens": 4730,
            "cached_input_tokens": 2000,
            "output_tokens": 200,
            "reasoning_tokens": 72,
            "total_tokens": 4930,
            "cost_usd": 0.3,
            "source": "claude_json+codex_json",
        })

        # Second run using agy JSON envelope as reviewer (verifies verdict parsing inside agy response + agy_json usage)
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, subprocess, sys
                if "--version" in sys.argv:
                    print("agy-stub 1.5")
                    raise SystemExit(0)
                assert "--mode" in sys.argv and "plan" in sys.argv
                assert "--output-format" in sys.argv and "json" in sys.argv
                assert "-p" not in sys.argv
                prompt = sys.stdin.read()
                assert prompt.strip()
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                verdict_txt = "Looks good.\\n```plite-verdict\\n" + json.dumps({"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}) + "\\n```\\n"
                print(json.dumps({
                    "conversation_id": "conv-123",
                    "status": "SUCCESS",
                    "response": verdict_txt,
                    "duration_seconds": 3.2,
                    "num_turns": 1,
                    "usage": {
                        "input_tokens": 5000,
                        "output_tokens": 200,
                        "thinking_tokens": 150,
                        "cache_read_tokens": 1000,
                        "total_tokens": 5200,
                    },
                }))
                """
            ),
        )
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude-stub 2.1")
                    raise SystemExit(0)
                sys.stdin.read()
                pathlib.Path("app.py").write_text("def add(a, b):\\n    return a + b\\n# ok\\n")
                subprocess.run(["git", "add", "app.py"], check=True)
                subprocess.run(["git", "commit", "-m", "comment"], check=True)
                print("plain non-json output from worker")
                """
            ),
        )
        rc2 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Add comment with agy reviewer",
                "--acceptance", "comment added and add test passes",
                "--verify", "python3 -c 'import test_app; test_app.test_add()'",
                "--risk", "low",
                "--worker", "claude",
                "--reviewer", "agy",
                "--reviewer-model", "gemini-4-neon",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc2, 0)
        rec2 = self._read_jsonl()[-1]
        self.assertEqual(rec2["outcome"], "approved")
        self.assertIsNone(rec2["invocation_history"][0]["usage"])
        self.assertEqual(rec2["invocation_history"][1]["usage"], {
            "input_tokens": 5000,
            "cached_input_tokens": 1000,
            "output_tokens": 200,
            "reasoning_tokens": 150,
            "total_tokens": 5200,
            "cost_usd": None,
            "source": "agy_json",
        })
        self.assertEqual(rec2["usage_summary"]["total"], rec2["invocation_history"][1]["usage"])
        self.assertEqual(
            rec2["usage_summary"]["coverage"],
            {"invocations_total": 2, "invocations_with_usage": 1, "invocations_with_tokens": 1, "invocations_with_cost": 0},
        )

        # Summary excludes partial runs from whole-run medians and explicitly labels partial coverage
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(plite.main(["summary", "--state-dir", str(self.state)]), 0)
        summary_out = buf.getvalue()
        self.assertIn("usage: observed=2/2 runs", summary_out)
        self.assertIn("tokens(observed_total=10,130, complete_median=4,930, complete=1/2, partial=1)", summary_out)
        self.assertIn("cost_usd(observed_total=$0.3000, complete_median=n/a, complete=0/1, partial=1)", summary_out)

    def test_e2e_active_legacy_manifest_resumes_into_metered_review_and_large_agy_prompt(self) -> None:
        # Prepare a real worktree & commit as if an older plite version failed during review
        run_id = "legacy-active-run"
        run_dir = self.state / "runs" / run_id
        wt = run_dir / "worktree"
        branch = "plite/legacy-active"
        run_dir.mkdir(parents=True)
        subprocess.run(["git", "worktree", "add", "-b", branch, str(wt), self.base_sha], cwd=self.repo, check=True, capture_output=True)
        (wt / "app.py").write_text("def add(a, b):\n    return a + b\n# legacy worker commit\n", encoding="utf-8")
        subprocess.run(["git", "add", "app.py"], cwd=wt, check=True)
        subprocess.run(["git", "commit", "-m", "legacy worker"], cwd=wt, check=True, capture_output=True)
        cand_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=wt, text=True).strip()

        # Legacy manifest: NO usage_summary key, NO usage field in invocation_history
        legacy_manifest = {
            "run_id": run_id,
            "experiment_version": "0.2.0",
            "created_at": "2026-11-27T09:00:00Z",
            "updated_at": "2026-11-27T09:05:00Z",
            "repo": str(self.repo),
            "slug": "legacy-active",
            "risk_class": "low",
            "task_type": "feature",
            "task_text": "Large task " + ("x" * 300000),  # >256KB to prove stdin avoids E2BIG
            "acceptance_criteria": "legacy resume succeeds with metered reviewer",
            "verify_cmd": "true",
            "base_ref": "main",
            "base_sha": self.base_sha,
            "branch": branch,
            "worktree_path": str(wt),
            "worker": {"cli": "claude", "model": "claude-sonnet-4", "family": "anthropic", "identity_source": "model_arg"},
            "reviewer": {"cli": "codex", "model": "gpt-6.2-sol", "family": "openai", "identity_source": "model_arg"},
            "cli_versions": {"claude": "2.1"},
            "invocation_history": [
                {"role": "worker", "cli": "claude", "model": "claude-sonnet-4", "family": "anthropic", "rc": 0, "duration_sec": 10.0, "timed_out": False}
            ],
            "contributing_families": ["anthropic"],
            "max_rounds": 3,
            "max_invocations": 6,
            "allow_protected_edit": False,
            "extra_protected_globs": [],
            "worker_invocations": 1,
            "reviewer_invocations": 0,
            "review_rounds": 0,
            "verify_failures": 0,
            "candidate_sha": cand_sha,
            "verified_sha": cand_sha,
            "last_reviewed_sha": None,
            "approved_sha": None,
            "merged_sha": None,
            "existing_tests_modified": [],
            "rounds": [],
            "wall_time_sec": 10.0,
            "step_timings": {"worker_sec": 10.0},
            "human_active_time_sec": None,
            "interventions_by_reason": {},
            "phase": "review",
            "status": "infra_error",
            "outcome_reason": "quota error before upgrade",
            "telemetry_recorded": True,
            "regression_status": "pending",
            "pending_feedback_kind": None,
            "pending_feedback_body": None,
        }
        (run_dir / "manifest.json").write_text(json.dumps(legacy_manifest), encoding="utf-8")

        write_executable(
            self.bin_dir / "claude",
            "#!/usr/bin/env python3\nimport sys\nif '--version' in sys.argv: print('claude 2.1'); raise SystemExit(0)\nraise SystemExit(1)\n",
        )
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, subprocess, sys
                if "--version" in sys.argv: print("agy 1.5"); raise SystemExit(0)
                prompt = sys.stdin.read()
                assert len(prompt) > 100
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                txt = "Approved.\\n```plite-verdict\\n" + json.dumps({"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}) + "\\n```\\n"
                print(json.dumps({
                    "conversation_id": "conv-resumed",
                    "status": "SUCCESS",
                    "response": txt,
                    "usage": {"input_tokens": 1500, "output_tokens": 100, "thinking_tokens": 40, "cache_read_tokens": 200, "total_tokens": 1600},
                }))
                """
            ),
        )
        rc = plite.main(
            [
                "resume",
                "--run-id", run_id,
                "--reviewer", "agy",
                "--reviewer-model", "gemini-4-neon",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 0)
        updated = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(updated["status"], "approved")
        self.assertEqual(len(updated["invocation_history"]), 2)
        self.assertNotIn("usage", updated["invocation_history"][0])
        self.assertEqual(updated["invocation_history"][1]["usage"]["total_tokens"], 1600)
        self.assertEqual(updated["usage_summary"]["total"]["total_tokens"], 1600)
        self.assertEqual(
            updated["usage_summary"]["coverage"],
            {"invocations_total": 2, "invocations_with_usage": 1, "invocations_with_tokens": 1, "invocations_with_cost": 0},
        )
        # Verify large >256KB prompt delivered cleanly to agy worker over stdin without E2BIG
        agy_out = self.root / "big_agy.log"
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, sys
                data = sys.stdin.read()
                print(json.dumps({
                    "conversation_id": "conv-big",
                    "status": "SUCCESS",
                    "response": f"len={len(data)}",
                    "usage": {"input_tokens": 100, "output_tokens": 5, "total_tokens": 105},
                }))
                """
            ),
        )
        big_prompt = "A" * 300000
        rc_big, out_big, _err, to_big, u_big = plite.invoke_agent_cli(
            plite.AgentIdentity("agy", "gemini-4-neon", "google", "model_arg"),
            role="worker",
            worktree=self.repo,
            prompt=big_prompt,
            timeout_sec=10,
            out_file=agy_out,
        )
        self.assertEqual(rc_big, 0)
        self.assertFalse(to_big)
        self.assertEqual(out_big, "len=300000")
        self.assertEqual(u_big["total_tokens"], 105)

    def test_timeout_and_parser_edge_cases_never_preempt_integrity_or_invocation_record(self) -> None:
        # Worker prints partial malformed JSON and then times out -> must record timed_out=True, usage=None, infra_error
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import sys, time
                if "--version" in sys.argv: print("claude 2.1"); raise SystemExit(0)
                sys.stdin.read()
                sys.stdout.write('{"type":"result","total_cost_usd":' + ('9' * 5000))
                sys.stdout.flush()
                time.sleep(10)
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            "#!/usr/bin/env python3\nimport sys\nif '--version' in sys.argv: print('codex 0.172'); raise SystemExit(0)\nraise SystemExit(1)\n",
        )
        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Timeout parser safety",
                "--acceptance", "timeout records invocation and infra_error cleanly",
                "--verify", "true",
                "--risk", "low",
                "--timeout-sec", "1",
                "--worker", "claude",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 3)
        rec = self._read_jsonl()[0]
        self.assertEqual(rec["outcome"], "infra_error")
        self.assertEqual(len(rec["invocation_history"]), 1)
        self.assertTrue(rec["invocation_history"][0]["timed_out"])
        self.assertIsNone(rec["invocation_history"][0]["usage"])

        # Codex failure with progress message + turn.failed (both absent -o and non-empty progress -o)
        out_log = self.root / "codex_fail.log"
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, sys
                if "--version" in sys.argv: print("codex 0.172"); raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                sys.stdin.read()
                out_path.write_text("Checking", encoding="utf-8")
                print(json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Checking the tests"}}))
                print(json.dumps({"type": "turn.failed", "error": {"message": "429 quota exceeded"}}))
                raise SystemExit(1)
                """
            ),
        )
        rc_c, out_c, _err_c, _to_c, u_c = plite.invoke_agent_cli(
            plite.AgentIdentity("codex", "gpt-6.2-sol", "openai", "model_arg"),
            role="reviewer",
            worktree=self.repo,
            prompt="review",
            timeout_sec=10,
            out_file=out_log,
        )
        self.assertEqual(rc_c, 1)
        self.assertEqual(out_c, "429 quota exceeded")
        self.assertIsNone(u_c)
        self.assertTrue(out_log.is_file())
        self.assertEqual(out_log.read_text(encoding="utf-8"), "429 quota exceeded")

        # Codex success with empty -o file must fall back to agent_message and persist it to round log
        out_empty = self.root / "codex_empty_o.log"
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, sys
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                sys.stdin.read()
                out_path.write_text("", encoding="utf-8")
                print(json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Final verdict text"}}))
                print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 10}}))
                """
            ),
        )
        rc_e, out_e, _err_e, _to_e, u_e = plite.invoke_agent_cli(
            plite.AgentIdentity("codex", "gpt-6.2-sol", "openai", "model_arg"),
            role="reviewer",
            worktree=self.repo,
            prompt="review",
            timeout_sec=10,
            out_file=out_empty,
        )
        self.assertEqual(rc_e, 0)
        self.assertEqual(out_e, "Final verdict text")
        self.assertEqual(u_e["total_tokens"], 60)
        self.assertEqual(out_empty.read_text(encoding="utf-8"), "Final verdict text")

        # Escaped lone surrogate in Claude/agy JSON output and invalid UTF-8 in Codex -o must NOT crash log I/O
        surr_log = self.root / "surrogate.log"
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import sys
                sys.stdin.read()
                print('{"type":"result","result":"bad \\\\ud800 surrogate","usage":{"input_tokens":10,"output_tokens":2}}')
                """
            ),
        )
        rc_s, out_s, _err_s, _to_s, u_s = plite.invoke_agent_cli(
            plite.AgentIdentity("claude", "claude-sonnet-4", "anthropic", "model_arg"),
            role="worker",
            worktree=self.repo,
            prompt="work",
            timeout_sec=10,
            out_file=surr_log,
        )
        self.assertEqual(rc_s, 0)
        self.assertEqual(out_s, "bad ? surrogate")
        self.assertEqual(u_s["total_tokens"], 12)
        self.assertEqual(surr_log.read_text(encoding="utf-8"), out_s)

        bad_utf8_log = self.root / "codex_bad_utf8.log"
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import pathlib, sys
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                sys.stdin.read()
                out_path.write_bytes(b"ok \\xff\\xfe bytes")
                out_path.chmod(0o444)
                """
            ),
        )
        rc_u, out_u, _err_u, _to_u, u_u = plite.invoke_agent_cli(
            plite.AgentIdentity("codex", "gpt-6.2-sol", "openai", "model_arg"),
            role="reviewer",
            worktree=self.repo,
            prompt="review",
            timeout_sec=10,
            out_file=bad_utf8_log,
        )
        self.assertEqual(rc_u, 0)
        self.assertIn("\ufffd", out_u)
        self.assertIsNone(u_u)
        # Strict UTF-8 read of the saved round log must succeed even when original -o was 0o444 write-protected!
        self.assertEqual(bad_utf8_log.read_text(encoding="utf-8"), out_u)

        # Bare CR separating two JSON objects through subprocess run_proc must NOT be translated to LF
        cr_log = self.root / "codex_cr.log"
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import sys
                sys.stdin.read()
                sys.stdout.buffer.write(
                    b'{"type":"item.completed","item":{"type":"agent_message","text":"ok"}}\\r'
                    b'{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":2}}\\n'
                )
                """
            ),
        )
        rc_cr, _out_cr, _err_cr, _to_cr, u_cr = plite.invoke_agent_cli(
            plite.AgentIdentity("codex", "gpt-6.2-sol", "openai", "model_arg"),
            role="reviewer",
            worktree=self.repo,
            prompt="review",
            timeout_sec=10,
            out_file=cr_log,
        )
        self.assertEqual(rc_cr, 0)
        self.assertIsNone(u_cr)

        # Unreadable Codex -o file (PermissionError portable even under root) falls back to stdout events
        unreadable_log = self.root / "codex_unreadable.log"
        unreadable_log.write_text("secret", encoding="utf-8")
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, sys
                sys.stdin.read()
                print(json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Fallback from stdout"}}))
                print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 5}}))
                """
            ),
        )
        orig_read_bytes = pathlib.Path.read_bytes

        def _deny_unreadable(p: pathlib.Path) -> bytes:
            if p == unreadable_log:
                raise PermissionError("simulated unreadable -o")
            return orig_read_bytes(p)

        with mock.patch.object(pathlib.Path, "read_bytes", autospec=True, side_effect=_deny_unreadable):
            rc_nr, out_nr, _err_nr, _to_nr, u_nr = plite.invoke_agent_cli(
                plite.AgentIdentity("codex", "gpt-6.2-sol", "openai", "model_arg"),
                role="reviewer",
                worktree=self.repo,
                prompt="review",
                timeout_sec=10,
                out_file=unreadable_log,
            )
        self.assertEqual(rc_nr, 0)
        self.assertEqual(out_nr, "Fallback from stdout")
        self.assertEqual(u_nr["total_tokens"], 15)

        # Child writing invalid UTF-8 0xff to stderr (rc=7) and stdout (timeout) must NOT raise UnicodeDecodeError
        rc_b, _out_b, err_b, to_b = plite.run_proc(
            [sys.executable, "-c", "import sys; sys.stderr.buffer.write(b'bad \\xff stderr'); sys.exit(7)"],
            cwd=self.root,
            timeout_sec=5,
        )
        self.assertEqual(rc_b, 7)
        self.assertFalse(to_b)
        self.assertIn("\ufffd", err_b)

        _rc_bt, out_bt, _err_bt, to_bt = plite.run_proc(
            [sys.executable, "-c", "import sys, time; sys.stdout.buffer.write(b'bad \\xff stdout'); sys.stdout.buffer.flush(); time.sleep(10)"],
            cwd=self.root,
            timeout_sec=1,
        )
        self.assertTrue(to_bt)
        self.assertIsInstance(out_bt, str)

        # Escaped lone surrogate inside reviewer finding summary must survive parse_verdict + atomic_write_json + append_jsonl
        sha = "e" * 40
        surr_verdict = (
            '```plite-verdict\n'
            f'{{"verdict":"CHANGES_REQUESTED","reviewed_sha":"{sha}","findings":[{{"tag":"semantic_bug","severity":"blocking","file":"a.py:1","summary":"bad \\ud800 finding"}}]}}\n'
            '```'
        )
        parsed_v = plite.parse_verdict(surr_verdict, sha)
        self.assertEqual(parsed_v["findings"][0]["summary"], "bad ? finding")
        m_path = self.root / "surr_manifest.json"
        j_path = self.root / "surr_runs.jsonl"
        plite.atomic_write_json(m_path, {"summary": "raw \ud800 surrogate", "findings": parsed_v["findings"]})
        plite.append_jsonl(j_path, {"run_id": "s1", "summary": "raw \ud800 surrogate"})
        self.assertEqual(json.loads(m_path.read_text(encoding="utf-8"))["summary"], "raw ? surrogate")
        self.assertEqual(json.loads(j_path.read_text(encoding="utf-8"))["summary"], "raw ? surrogate")

        # Invalid verdict containing escaped \ud800 must produce UTF-8-safe PliteError (no UnicodeEncodeError on print)
        bad_verdict_surr = f'```plite-verdict\n{{"verdict":"BAD_\\ud800","reviewed_sha":"{sha}","findings":[]}}\n```'
        with self.assertRaises(plite.PliteError) as ctx:
            plite.parse_verdict(bad_verdict_surr, sha)
        str(ctx.exception).encode("utf-8")  # Must encode strictly to UTF-8

        # mark --human-time nan must fail closed (never write bare NaN to runs.jsonl)
        mark_dir = self.state / "runs" / "mark-nan-run"
        mark_dir.mkdir(parents=True, exist_ok=True)
        plite.atomic_write_json(mark_dir / "manifest.json", {"run_id": "mark-nan-run", "repo": str(self.repo), "regression_status": "pending"})
        rc_nan = plite.main(["mark", "--run-id", "mark-nan-run", "--human-time", "nan", "--regression", "confirmed", "--state-dir", str(self.state)])
        self.assertEqual(rc_nan, 2)

        # Resume-time ProcessTerminationError during CLI version probe must quarantine manifest as integrity_violation (rc=4)
        res_dir = self.state / "runs" / "resume-term-err"
        res_dir.mkdir(parents=True, exist_ok=True)
        plite.atomic_write_json(
            res_dir / "manifest.json",
            {
                "run_id": "resume-term-err",
                "repo": str(self.repo),
                "slug": "resume-term-err",
                "risk_class": "low",
                "task_type": "feature",
                "acceptance_criteria": "quarantines on resume timeout cleanup error",
                "base_ref": "main",
                "base_sha": self.base_sha,
                "worktree_path": str(self.repo),
                "worker": {"cli": "claude", "model": "claude-sonnet-4", "family": "anthropic", "identity_source": "model_arg"},
                "reviewer": {"cli": "codex", "model": "gpt-6.2-sol", "family": "openai", "identity_source": "model_arg"},
                "contributing_families": ["anthropic"],
                "worker_invocations": 1,
                "reviewer_invocations": 0,
                "review_rounds": 0,
                "verify_failures": 0,
                "status": "infra_error",
                "telemetry_recorded": True,
            },
        )
        with mock.patch("plite.detect_cli_version", side_effect=plite.ProcessTerminationError("unkillable probe")):
            rc_rt = plite.main(["resume", "--run-id", "resume-term-err", "--no-notify", "--state-dir", str(self.state)])
        self.assertEqual(rc_rt, 4)
        res_m = json.loads((res_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(res_m["status"], "integrity_violation")

        # Byte-preserving git_raw / run_proc(errors="surrogateescape") distinguishes distinct non-UTF-8 bytes
        _rc_se, out_se, _err_se, _to_se = plite.run_proc(
            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'\\xfe\\xff')"],
            cwd=self.root,
            timeout_sec=5,
            errors="surrogateescape",
        )
        self.assertEqual(out_se.encode("utf-8", errors="surrogateescape"), b"\xfe\xff")

    def test_worker_auto_escalates_on_review_rejection_only(self) -> None:
        models_seen = self.root / "esc_models.log"
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude 2.1")
                    raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                logp = pathlib.Path({str(models_seen)!r})
                with open(logp, "a", encoding="utf-8") as fh:
                    fh.write(model + "\\n")
                p = pathlib.Path("work.txt")
                prev = p.read_text(encoding="utf-8") if p.exists() else ""
                p.write_text(prev + model + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", "work.txt"], check=True)
                subprocess.run(["git", "commit", "-m", f"work by {{model}}"], check=True)
                print("done")
                """
            ),
        )
        rev_count = self.root / "esc_rev_count"
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex 0.172")
                    raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                cnt_p = pathlib.Path({str(rev_count)!r})
                n = int(cnt_p.read_text()) + 1 if cnt_p.exists() else 1
                cnt_p.write_text(str(n))
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                if n == 1:
                    verdict = {{"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}}
                elif n == 2:
                    verdict = {{
                        "verdict": "CHANGES_REQUESTED",
                        "reviewed_sha": sha,
                        "findings": [{{"tag": "semantic_bug", "severity": "blocking", "file": "work.txt:1", "summary": "needs stronger fix"}}],
                    }}
                else:
                    verdict = {{"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}}
                out_path.write_text("```plite-verdict\\n" + json.dumps(verdict) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        # Run 1: R1 APPROVE -> escalated model must NOT be invoked
        rc1 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Easy fix",
                "--acceptance", "work.txt exists and verify exits 0",
                "--verify", "test -f work.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker-model", "claude-opus-4",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc1, 0)
        self.assertEqual(models_seen.read_text(encoding="utf-8").splitlines(), ["claude-sonnet-4"])

        # Run 2: R1 CHANGES_REQUESTED -> R2 switches automatically to claude-opus-4
        models_seen.unlink()
        rc2 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Harder fix",
                "--acceptance", "work.txt updated after review feedback",
                "--verify", "test -f work.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker-model", "claude-opus-4",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc2, 0)
        self.assertEqual(models_seen.read_text(encoding="utf-8").splitlines(), ["claude-sonnet-4", "claude-opus-4"])
        rec2 = self._read_jsonl()[-1]
        worker_invs = [x for x in rec2["invocation_history"] if x["role"] == "worker"]
        self.assertEqual([(x["model"], x["escalated"]) for x in worker_invs], [("claude-sonnet-4", False), ("claude-opus-4", True)])
        self.assertEqual(rec2["resolved_models"]["escalated_worker"]["model"], "claude-opus-4")

    def test_worker_auto_escalates_on_verify_failure_and_tracks_contributing_families(self) -> None:
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude 2.1")
                    raise SystemExit(0)
                pathlib.Path("broken.txt").write_text("bad\\n", encoding="utf-8")
                subprocess.run(["git", "add", "broken.txt"], check=True)
                subprocess.run(["git", "commit", "-m", "initial failing attempt"], check=True)
                print("tried")
                """
            ),
        )
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("agy 1.5")
                    raise SystemExit(0)
                sys.stdin.read()
                pathlib.Path("fixed.txt").write_text("ok\\n", encoding="utf-8")
                subprocess.run(["git", "add", "fixed.txt"], check=True)
                subprocess.run(["git", "commit", "-m", "escalated fix"], check=True)
                print(json.dumps({"conversation_id": "c-esc", "status": "SUCCESS", "response": "fixed", "usage": {"input_tokens": 200, "output_tokens": 40, "total_tokens": 240}}))
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex 0.172")
                    raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                verdict = {"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}
                out_path.write_text("```plite-verdict\\n" + json.dumps(verdict) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        rc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Fix failing verify",
                "--acceptance", "fixed.txt exists so external verify passes",
                "--verify", "test -f fixed.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker", "agy",
                "--escalate-worker-model", "gemini-4-neon-high",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc, 0)
        rec = self._read_jsonl()[-1]
        self.assertEqual(rec["verify_failures"], 1)
        self.assertEqual(rec["contributing_families"], ["anthropic", "google"])
        worker_invs = [x for x in rec["invocation_history"] if x["role"] == "worker"]
        self.assertEqual(
            [(x["cli"], x["model"], x["escalated"]) for x in worker_invs],
            [("claude", "claude-sonnet-4", False), ("agy", "gemini-4-neon-high", True)],
        )

    def test_escalated_worker_guards_and_resume_semantics(self) -> None:
        # 1. Upfront family collision between escalated_worker and reviewer fails closed before creating run dir
        rc_col = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Collision test",
                "--acceptance", "must reject reviewer family collision upfront",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker", "codex",
                "--escalate-worker-model", "gpt-6.2-sol",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_col, 2)
        self.assertFalse((self.state / "runs").exists())

        # 2. --escalate-worker-family without --escalate-worker or --escalate-worker-model fails closed
        rc_fam = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Family only",
                "--acceptance", "must reject orphan escalate-worker-family",
                "--verify", "true",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker-family", "google",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_fam, 2)

        # 3. Interrupted run with escalated_worker preserved on plain resume, and superseded on explicit --worker swap
        models_seen = self.root / "resume_esc_models.log"
        agy_fail_once = self.root / "agy_fail_once"
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude 2.1")
                    raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                with open({str(models_seen)!r}, "a", encoding="utf-8") as fh:
                    fh.write(f"claude:{{model}}\\n")
                p = pathlib.Path("res.txt")
                prev = p.read_text(encoding="utf-8") if p.exists() else ""
                p.write_text(prev + model + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", "res.txt"], check=True)
                subprocess.run(["git", "commit", "-m", f"claude {{model}}"], check=True)
                print("ok")
                """
            ),
        )
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("agy 1.5")
                    raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                sys.stdin.read()
                with open({str(models_seen)!r}, "a", encoding="utf-8") as fh:
                    fh.write(f"agy:{{model}}\\n")
                flag = pathlib.Path({str(agy_fail_once)!r})
                if not flag.exists():
                    flag.write_text("failed_once")
                    print("quota 429", file=sys.stderr)
                    raise SystemExit(1)
                p = pathlib.Path("res.txt")
                prev = p.read_text(encoding="utf-8") if p.exists() else ""
                p.write_text(prev + model + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", "res.txt"], check=True)
                subprocess.run(["git", "commit", "-m", f"agy {{model}}"], check=True)
                print(json.dumps({{"conversation_id": "c-r2", "status": "SUCCESS", "response": "ok"}}))
                """
            ),
        )
        rev_cnt = self.root / "resume_esc_rev_cnt"
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex 0.172")
                    raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                cnt_p = pathlib.Path({str(rev_cnt)!r})
                n = int(cnt_p.read_text()) + 1 if cnt_p.exists() else 1
                cnt_p.write_text(str(n))
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                if n == 1:
                    verdict = {{
                        "verdict": "CHANGES_REQUESTED",
                        "reviewed_sha": sha,
                        "findings": [{{"tag": "semantic_bug", "severity": "blocking", "file": "res.txt:1", "summary": "fix it"}}],
                    }}
                else:
                    verdict = {{"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}}
                out_path.write_text("```plite-verdict\\n" + json.dumps(verdict) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        rc_init = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Resume escalation test",
                "--acceptance", "res.txt committed and approved",
                "--verify", "test -f res.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker", "agy",
                "--escalate-worker-model", "gemini-4-neon-high",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_init, 3)  # R2 escalated to agy and hit simulated 429
        run_id = self._read_jsonl()[-1]["run_id"]
        # Reviewer swap to google must fail closed because agy (google) already ran as escalated worker
        rc_bad_swap = plite.main(
            [
                "resume",
                "--run-id", run_id,
                "--worker", "claude",
                "--worker-model", "claude-opus-4",
                "--reviewer", "agy",
                "--reviewer-model", "gemini-4-neon",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_bad_swap, 2)
        # Explicit worker override (--worker claude --worker-model claude-opus-4) supersedes stale agy escalation
        rc_swap = plite.main(
            [
                "resume",
                "--run-id", run_id,
                "--worker", "claude",
                "--worker-model", "claude-opus-4",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_swap, 0)
        self.assertEqual(
            models_seen.read_text(encoding="utf-8").splitlines(),
            ["claude:claude-sonnet-4", "agy:gemini-4-neon-high", "claude:claude-opus-4"],
        )

    def test_escalation_review_regressions(self) -> None:
        # 1. No-new-commit retry does NOT prematurely trigger escalated_worker (only external verify / review reject)
        models_nc = self.root / "nc_models.log"
        nc_flag = self.root / "nc_once"
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude 2.1")
                    raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                with open({str(models_nc)!r}, "a", encoding="utf-8") as fh:
                    fh.write(model + "\\n")
                flag = pathlib.Path({str(nc_flag)!r})
                if not flag.exists():
                    flag.write_text("skipped_commit")
                    print("forgot to commit")
                    raise SystemExit(0)
                pathlib.Path("nc.txt").write_text("committed\\n", encoding="utf-8")
                subprocess.run(["git", "add", "nc.txt"], check=True)
                subprocess.run(["git", "commit", "-m", "commit on retry"], check=True)
                print("ok")
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex 0.172")
                    raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                out_path.write_text("```plite-verdict\\n" + json.dumps({"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        rc_nc = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "No commit retry test",
                "--acceptance", "nc.txt committed without premature escalation",
                "--verify", "test -f nc.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker-model", "claude-opus-4",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_nc, 0)
        self.assertEqual(models_nc.read_text(encoding="utf-8").splitlines(), ["claude-sonnet-4", "claude-sonnet-4"])

        # 2. Bare resume AND same-worker --worker resume before first escalation both preserve escalated_worker & identity_source
        models_br = self.root / "bare_resume_models.log"
        rev_br_cnt = self.root / "bare_resume_rev_cnt"
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude 2.1")
                    raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                with open({str(models_br)!r}, "a", encoding="utf-8") as fh:
                    fh.write(model + "\\n")
                p = pathlib.Path("br.txt")
                prev = p.read_text(encoding="utf-8") if p.exists() else ""
                p.write_text(prev + model + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", "br.txt"], check=True)
                subprocess.run(["git", "commit", "-m", f"br {{model}}"], check=True)
                print("ok")
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex 0.172")
                    raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                cp = pathlib.Path({str(rev_br_cnt)!r})
                n = int(cp.read_text()) + 1 if cp.exists() else 1
                cp.write_text(str(n))
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                if n == 1:
                    print("transient review error", file=sys.stderr)
                    raise SystemExit(1)
                if n == 2:
                    verdict = {{
                        "verdict": "CHANGES_REQUESTED",
                        "reviewed_sha": sha,
                        "findings": [{{"tag": "semantic_bug", "severity": "blocking", "file": "br.txt:1", "summary": "escalate now"}}],
                    }}
                else:
                    verdict = {{"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}}
                out_path.write_text("```plite-verdict\\n" + json.dumps(verdict) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        rc_br1 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Bare resume preserves escalation",
                "--acceptance", "br.txt upgraded to opus after rejection",
                "--verify", "test -f br.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker-model", "claude-opus-4",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_br1, 3)  # reviewer failed on R1 before any escalation
        br_run_id = self._read_jsonl()[-1]["run_id"]
        # Bare resume (no --worker flags) must preserve escalated_worker and its identity_source="model_arg"
        rc_br2 = plite.main(
            ["resume", "--run-id", br_run_id, "--no-notify", "--state-dir", str(self.state)]
        )
        self.assertEqual(rc_br2, 0)
        self.assertEqual(models_br.read_text(encoding="utf-8").splitlines(), ["claude-sonnet-4", "claude-opus-4"])
        br_manifest = json.loads((self.state / "runs" / br_run_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(br_manifest["escalated_worker"]["identity_source"], "model_arg")

        # Same-worker skill-driven resume (--worker claude) must ALSO preserve escalated_worker
        models_br.unlink()
        rev_br_cnt.unlink()
        rc_sw1 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Same worker resume preserves escalation",
                "--acceptance", "br.txt upgraded after same-worker resume",
                "--verify", "test -f br.txt",
                "--risk", "low",
                "--worker", "claude",
                "--worker-model", "claude-sonnet-4",
                "--escalate-worker-model", "claude-opus-4",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_sw1, 3)
        sw_run_id = self._read_jsonl()[-1]["run_id"]
        rc_sw2 = plite.main(
            ["resume", "--run-id", sw_run_id, "--worker", "claude", "--no-notify", "--state-dir", str(self.state)]
        )
        self.assertEqual(rc_sw2, 0)
        self.assertEqual(models_br.read_text(encoding="utf-8").splitlines(), ["claude-sonnet-4", "claude-opus-4"])

        # 3. Worker override during review-phase resume persists across a second reviewer interruption
        models_ov = self.root / "ov_models.log"
        rev_ov_cnt = self.root / "ov_rev_cnt"
        write_executable(
            self.bin_dir / "agy",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("agy 1.5")
                    raise SystemExit(0)
                sys.stdin.read()
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                with open({str(models_ov)!r}, "a", encoding="utf-8") as fh:
                    fh.write(f"agy:{{model}}\\n")
                p = pathlib.Path("ov.txt")
                prev = p.read_text(encoding="utf-8") if p.exists() else ""
                p.write_text(prev + model + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", "ov.txt"], check=True)
                subprocess.run(["git", "commit", "-m", f"agy {{model}}"], check=True)
                print(json.dumps({{"conversation_id": "c-ov", "status": "SUCCESS", "response": "ok"}}))
                """
            ),
        )
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("claude 2.1")
                    raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                with open({str(models_ov)!r}, "a", encoding="utf-8") as fh:
                    fh.write(f"claude:{{model}}\\n")
                p = pathlib.Path("ov.txt")
                prev = p.read_text(encoding="utf-8") if p.exists() else ""
                p.write_text(prev + model + "\\n", encoding="utf-8")
                subprocess.run(["git", "add", "ov.txt"], check=True)
                subprocess.run(["git", "commit", "-m", f"claude {{model}}"], check=True)
                print("ok")
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv:
                    print("codex 0.172")
                    raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                cp = pathlib.Path({str(rev_ov_cnt)!r})
                n = int(cp.read_text()) + 1 if cp.exists() else 1
                cp.write_text(str(n))
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                if n in (1, 2):
                    raise SystemExit(1)
                if n == 3:
                    verdict = {{
                        "verdict": "CHANGES_REQUESTED",
                        "reviewed_sha": sha,
                        "findings": [{{"tag": "semantic_bug", "severity": "blocking", "file": "ov.txt:1", "summary": "fix"}}],
                    }}
                else:
                    verdict = {{"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}}
                out_path.write_text("```plite-verdict\\n" + json.dumps(verdict) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        rc_ov1 = plite.main(
            [
                "run",
                "--repo", str(self.repo),
                "--task", "Review phase override persistence",
                "--acceptance", "ov.txt uses replacement worker after second interruption",
                "--verify", "test -f ov.txt",
                "--risk", "low",
                "--worker", "agy",
                "--worker-model", "gemini-4-neon",
                "--escalate-worker-model", "gemini-4-neon-high",
                "--reviewer", "codex",
                "--reviewer-model", "gpt-6.2-sol",
                "--no-notify",
                "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_ov1, 3)  # reviewer fails #1
        ov_run_id = self._read_jsonl()[-1]["run_id"]
        # Operator replaces worker with claude/opus while in review phase; reviewer fails #2
        rc_ov2 = plite.main(
            [
                "resume", "--run-id", ov_run_id,
                "--worker", "claude", "--worker-model", "claude-opus-4",
                "--no-notify", "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_ov2, 3)
        # Next bare resume must keep claude-opus-4 (NOT revert to agy/gemini-4-neon)
        rc_ov3 = plite.main(
            ["resume", "--run-id", ov_run_id, "--no-notify", "--state-dir", str(self.state)]
        )
        self.assertEqual(rc_ov3, 0)
        self.assertEqual(
            models_ov.read_text(encoding="utf-8").splitlines(),
            ["agy:gemini-4-neon", "claude:claude-opus-4"],
        )

        # 4. Malformed contributing_families / invocation_history reconciliation / malformed escalated_worker / removed 3rd CLI probe
        corrupt_dir = self.state / "runs" / "corrupt-guards"
        corrupt_dir.mkdir(parents=True, exist_ok=True)
        base_m = {
            "run_id": "corrupt-guards",
            "repo": str(self.repo),
            "slug": "corrupt-guards",
            "risk_class": "low",
            "task_type": "feature",
            "acceptance_criteria": "guards reject malformed manifests",
            "base_ref": "main",
            "base_sha": self.base_sha,
            "branch": "main",
            "worktree_path": str(self.repo),
            "worker": {"cli": "claude", "model": "claude-sonnet-4", "family": "anthropic", "identity_source": "model_arg"},
            "reviewer": {"cli": "codex", "model": "gpt-6.2-sol", "family": "openai", "identity_source": "model_arg"},
            "escalated_worker": None,
            "cli_versions": {"claude": "2.1", "codex": "0.172", "agy": "1.5"},
            "contributing_families": ["anthropic"],
            "invocation_history": [{"role": "worker", "cli": "agy", "model": "gemini-4-neon", "family": "google"}],
            "worker_invocations": 1,
            "reviewer_invocations": 0,
            "review_rounds": 0,
            "verify_failures": 0,
            "phase": "review",
            "status": "infra_error",
            "telemetry_recorded": True,
        }
        # 4a. contributing_families: {} must fail closed
        m_bad_cf = dict(base_m, contributing_families={})
        plite.atomic_write_json(corrupt_dir / "manifest.json", m_bad_cf)
        self.assertEqual(
            plite.main(["resume", "--run-id", "corrupt-guards", "--reviewer", "agy", "--reviewer-model", "gemini-4-neon", "--no-notify", "--state-dir", str(self.state)]),
            2,
        )
        # 4b. Missing 'google' in contributing_families still caught via invocation_history
        plite.atomic_write_json(corrupt_dir / "manifest.json", base_m)
        self.assertEqual(
            plite.main(["resume", "--run-id", "corrupt-guards", "--reviewer", "agy", "--reviewer-model", "gemini-4-neon", "--no-notify", "--state-dir", str(self.state)]),
            2,
        )
        # 4c. Malformed escalated_worker ([], {}, {"cli": "claude"}) all fail closed with rc=2 (never KeyError)
        for bad_esc in ([], {}, {"cli": "claude"}):
            plite.atomic_write_json(corrupt_dir / "manifest.json", dict(base_m, escalated_worker=bad_esc))
            self.assertEqual(
                plite.main(["resume", "--run-id", "corrupt-guards", "--no-notify", "--state-dir", str(self.state)]),
                2,
            )
        # 4d. Removed 3rd CLI (agy) must be re-probed on resume even when cli_versions has a stale entry
        plite.atomic_write_json(
            corrupt_dir / "manifest.json",
            dict(
                base_m,
                escalated_worker={"cli": "agy", "model": "gemini-4-neon-high", "family": "google", "identity_source": "model_arg"},
            ),
        )
        orig_which = plite.shutil.which
        with mock.patch("plite.shutil.which", side_effect=lambda name: None if name == "agy" else orig_which(name)):
            self.assertEqual(
                plite.main(["resume", "--run-id", "corrupt-guards", "--no-notify", "--state-dir", str(self.state)]),
                2,
            )
        # 4e. Explicit invocation_history=null and contradictory worker history entry fail closed
        plite.atomic_write_json(corrupt_dir / "manifest.json", dict(base_m, invocation_history=None))
        self.assertEqual(
            plite.main(["resume", "--run-id", "corrupt-guards", "--no-notify", "--state-dir", str(self.state)]),
            2,
        )
        plite.atomic_write_json(
            corrupt_dir / "manifest.json",
            dict(
                base_m,
                invocation_history=[{"role": "worker", "cli": "agy", "model": "gemini-4-neon", "family": "anthropic"}],
            ),
        )
        self.assertEqual(
            plite.main(["resume", "--run-id", "corrupt-guards", "--reviewer", "agy", "--reviewer-model", "gemini-4-neon", "--no-notify", "--state-dir", str(self.state)]),
            2,
        )
        # 4f. Unpinned claude cli_default escalated_worker re-resolves settings.json and rejects opaque or OpenAI drift,
        # and model_arg/config identities with model=None or null cli_versions/external_verify_failures/bad history fail closed
        for drifted in ("gpt-6.2-sol", "private-route"):
            with mock.patch("plite.read_claude_settings_model", return_value=drifted):
                with self.assertRaises(plite.PliteError):
                    plite.restore_manifest_identity(
                        {"cli": "claude", "model": None, "family": "anthropic", "identity_source": "cli_default"},
                        "escalated_worker",
                    )
        for bad_src in ("model_arg", "config"):
            with self.assertRaises(plite.PliteError):
                plite.restore_manifest_identity(
                    {"cli": "claude", "model": None, "family": "anthropic", "identity_source": bad_src},
                    "escalated_worker",
                )
        for bad_patch in (
            {"cli_versions": None},
            {"external_verify_failures": None},
            {"invocation_history": [{"role": "worker", "cli": "agy", "model": None, "family": None}]},
            {"invocation_history": ["not-a-dict"]},
        ):
            plite.atomic_write_json(corrupt_dir / "manifest.json", dict(base_m, **bad_patch))
            self.assertEqual(
                plite.main(["resume", "--run-id", "corrupt-guards", "--no-notify", "--state-dir", str(self.state)]),
                2,
            )
        # 4g. Legacy manifest without external_verify_failures escalates when pending_feedback_kind == "verify_failed"
        leg_wt = self.state / "runs" / "legacy-vf" / "worktree"
        leg_wt.parent.mkdir(parents=True, exist_ok=True)
        plite.git(self.repo, "worktree", "add", "-b", "plite/legacy-vf", str(leg_wt), self.base_sha)
        leg_models = self.root / "legacy_vf_models.log"
        write_executable(
            self.bin_dir / "claude",
            textwrap.dedent(
                f"""\
                #!/usr/bin/env python3
                import pathlib, subprocess, sys
                if "--version" in sys.argv: print("claude 2.1"); raise SystemExit(0)
                model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "default"
                with open({str(leg_models)!r}, "a", encoding="utf-8") as fh:
                    fh.write(model + "\\n")
                pathlib.Path("lvf.txt").write_text("ok\\n", encoding="utf-8")
                subprocess.run(["git", "add", "lvf.txt"], check=True)
                subprocess.run(["git", "commit", "-m", "legacy vf fix"], check=True)
                """
            ),
        )
        write_executable(
            self.bin_dir / "codex",
            textwrap.dedent(
                """\
                #!/usr/bin/env python3
                import json, pathlib, subprocess, sys
                if "--version" in sys.argv: print("codex 0.172"); raise SystemExit(0)
                out_path = pathlib.Path(sys.argv[sys.argv.index("-o") + 1])
                sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
                out_path.write_text("```plite-verdict\\n" + json.dumps({"verdict": "APPROVE", "reviewed_sha": sha, "findings": []}) + "\\n```\\n", encoding="utf-8")
                """
            ),
        )
        plite.atomic_write_json(
            leg_wt.parent / "manifest.json",
            {
                "run_id": "legacy-vf",
                "repo": str(self.repo),
                "slug": "legacy-vf",
                "risk_class": "low",
                "task_type": "feature",
                "task_text": "Fix legacy verify failure",
                "acceptance_criteria": "lvf.txt committed",
                "verify_cmd": "test -f lvf.txt",
                "base_ref": "main",
                "base_sha": self.base_sha,
                "branch": "plite/legacy-vf",
                "worktree_path": str(leg_wt),
                "worker": {"cli": "claude", "model": "claude-sonnet-4", "family": "anthropic", "identity_source": "model_arg"},
                "reviewer": {"cli": "codex", "model": "gpt-6.2-sol", "family": "openai", "identity_source": "model_arg"},
                "contributing_families": ["anthropic"],
                "max_rounds": 3,
                "max_invocations": 6,
                "allow_protected_edit": False,
                "extra_protected_globs": [],
                "worker_invocations": 1,
                "reviewer_invocations": 0,
                "review_rounds": 0,
                "verify_failures": 1,
                "rounds": [],
                "step_timings": {},
                "phase": "worker",
                "status": "infra_error",
                "telemetry_recorded": True,
                "pending_feedback_kind": "verify_failed",
                "pending_feedback_body": "previous verify failed",
            },
        )
        rc_lvf = plite.main(
            [
                "resume", "--run-id", "legacy-vf",
                "--escalate-worker-model", "claude-opus-4",
                "--no-notify", "--state-dir", str(self.state),
            ]
        )
        self.assertEqual(rc_lvf, 0)
        self.assertEqual(leg_models.read_text(encoding="utf-8").splitlines(), ["claude-opus-4"])


class TestUsageTelemetry(unittest.TestCase):
    def test_parse_codex_jsonl_cumulative_u2028_failure_and_fallback(self) -> None:
        sha = "c" * 40
        with tempfile.TemporaryDirectory() as td:
            out_file = pathlib.Path(td) / "codex.out"
            out_file.write_text("Final answer from -o", encoding="utf-8")
            stdout = "\n".join(
                [
                    json.dumps({"type": "thread.started", "thread_id": "th-1"}),
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "command_execution", "exit_code": 0}}),
                    json.dumps({"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "Agent msg"}}),
                    json.dumps({
                        "type": "turn.completed",
                        "usage": {
                            "input_tokens": 46909,
                            "cached_input_tokens": 38528,
                            "cache_write_input_tokens": 0,
                            "output_tokens": 27,
                            "reasoning_output_tokens": 0,
                        },
                    }),
                ]
            )
            text, usage = plite.parse_codex_jsonl_output(stdout, out_file=out_file)
            self.assertEqual(text, "Final answer from -o")
            self.assertEqual(
                usage,
                {
                    "input_tokens": 46909,
                    "cached_input_tokens": 38528,
                    "output_tokens": 27,
                    "reasoning_tokens": 0,
                    "total_tokens": 46936,
                    "cost_usd": None,
                    "source": "codex_json",
                },
            )

            # Codex 0.172 emits cumulative thread usage per turn.completed (must NOT double-count 100+200=300)
            multi_stdout = "\n".join(
                [
                    json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "Turn 1"}}),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 20, "output_tokens": 10, "reasoning_output_tokens": 4}}),
                    json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "Turn 2\u2028para\u2029final"}}, ensure_ascii=False),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 200, "cached_input_tokens": 50, "output_tokens": 30, "reasoning_output_tokens": 6}}),
                ]
            )
            text2, usage2 = plite.parse_codex_jsonl_output(multi_stdout, out_file=pathlib.Path(td) / "missing.out")
            # Literal U+2028 / U+2029 inside JSON string must not split JSONL record
            self.assertEqual(text2, "Turn 2\u2028para\u2029final")
            self.assertEqual(
                usage2,
                {
                    "input_tokens": 200,
                    "cached_input_tokens": 50,
                    "output_tokens": 30,
                    "reasoning_tokens": 6,
                    "total_tokens": 230,
                    "cost_usd": None,
                    "source": "codex_json",
                },
            )

            # Final turn.completed with empty usage must NOT retain earlier turn's subtotal
            empty_final = "\n".join(
                [
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 10}}),
                    json.dumps({"type": "turn.completed", "usage": {}}),
                ]
            )
            _, ef_usage = plite.parse_codex_jsonl_output(empty_final, out_file=None)
            self.assertIsNone(ef_usage)

            # Failed final turn after earlier turn.completed must NOT return stale subtotal
            failed_final = "\n".join(
                [
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 1}}),
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "turn.failed", "error": {"message": "429 quota"}}),
                    json.dumps({"type": "error", "message": "generic trailing error"}),
                ]
            )
            ff_text, ff_usage = plite.parse_codex_jsonl_output(failed_final, out_file=None, rc=1)
            self.assertIsNone(ff_usage)
            # turn.failed takes precedence over trailing generic error
            self.assertEqual(ff_text, "429 quota")
            # Caller failure-tail preserves extracted diagnostic even when stderr has noisy warnings
            self.assertIn("429 quota", plite._format_failure_tail(ff_text, "WARN: model list refresh timed out"))

            # Empty -o file with plaintext stdout failure returns plaintext diagnostic (not "")
            empty_o = pathlib.Path(td) / "empty.out"
            empty_o.write_text("", encoding="utf-8")
            plain_fail_txt, plain_fail_u = plite.parse_codex_jsonl_output("quota unavailable", out_file=empty_o, rc=1)
            self.assertEqual(plain_fail_txt, "quota unavailable")
            self.assertIsNone(plain_fail_u)

            # Stream containing invalid event shape (non-dict item, numeric text, or missing text on completed agent_message) must be rejected
            for bad_stream in (
                "\n".join([
                    json.dumps({"type": "item.completed", "item": "bad"}),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 5}}),
                ]),
                "\n".join([
                    json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": 123}}),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 5}}),
                ]),
                "\n".join([
                    json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": f'```plite-verdict\n{{"verdict":"APPROVE","reviewed_sha":"{sha}","findings":[]}}\n```'}}),
                    json.dumps({"type": "item.completed", "item": {"type": "agent_message"}}),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 5}}),
                ]),
            ):
                bad_txt, inv_ev_u = plite.parse_codex_jsonl_output(bad_stream, out_file=None)
                self.assertEqual(bad_txt, bad_stream)
                self.assertIsNone(inv_ev_u)

            # Previous turn's APPROVE agent_message must NOT survive a subsequent turn.started without a new message
            approve_txt = f'```plite-verdict\n{{"verdict":"APPROVE","reviewed_sha":"{sha}","findings":[]}}\n```'
            stale_turn_stream = "\n".join(
                [
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": approve_txt}}),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 10}}),
                    json.dumps({"type": "turn.started"}),
                    json.dumps({"type": "turn.completed", "usage": {"input_tokens": 200, "output_tokens": 20}}),
                ]
            )
            st_txt, st_u = plite.parse_codex_jsonl_output(stale_turn_stream, out_file=None)
            self.assertNotEqual(st_txt, approve_txt)
            self.assertEqual(st_u["total_tokens"], 220)

            # Plain-text review containing a quoted item.completed APPROVE example must NOT replace real CHANGES_REQUESTED
            reject_txt = (
                "Quoted Codex example:\n"
                + json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": approve_txt}})
                + f'\nActual review:\n```plite-verdict\n{{"verdict":"CHANGES_REQUESTED","reviewed_sha":"{sha}","findings":[{{"tag":"semantic_bug","severity":"blocking","file":"a.py:1","summary":"bug"}}]}}\n```\n'
            )
            q_txt, q_u = plite.parse_codex_jsonl_output(reject_txt, out_file=None)
            self.assertEqual(q_txt, reject_txt)
            self.assertIsNone(q_u)
            self.assertEqual(plite.parse_verdict(q_txt, sha)["verdict"], "CHANGES_REQUESTED")

            # Non-zero exit with progress -o file followed by turn.failed surfaces failure diagnostic
            prog_file = pathlib.Path(td) / "prog.out"
            prog_file.write_text("Checking", encoding="utf-8")
            fail_stdout = "\n".join(
                [
                    json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "Checking tests"}}),
                    json.dumps({"type": "turn.failed", "error": {"message": "Rate limit exceeded"}}),
                ]
            )
            fail_text, fail_usage = plite.parse_codex_jsonl_output(fail_stdout, out_file=prog_file, rc=1)
            self.assertEqual(fail_text, "Rate limit exceeded")
            self.assertIsNone(fail_usage)

            # Malformed / non-JSON / out-of-bounds integer JSON (portable across any PYTHONINTMAXSTRDIGITS)
            raw_text, raw_usage = plite.parse_codex_jsonl_output("plain text\n{broken json", out_file=None)
            self.assertEqual(raw_text, "plain text\n{broken json")
            self.assertIsNone(raw_usage)

            # 20-digit token count (> MAX_USAGE_TOKENS, < min PYTHONINTMAXSTRDIGITS=640) is always rejected deterministically
            oob_codex = '{"type":"turn.completed","usage":{"input_tokens":10000000000000000000,"output_tokens":1}}'
            _, oob_u = plite.parse_codex_jsonl_output(oob_codex, out_file=None)
            self.assertIsNotNone(oob_u)
            self.assertIsNone(oob_u["input_tokens"])
            self.assertIsNone(oob_u["total_tokens"])
            self.assertEqual(oob_u["output_tokens"], 1)
            json.dumps(oob_u)

            # 5000-digit integer never raises ValueError under any PYTHONINTMAXSTRDIGITS (640, 4300, or 0)
            huge_codex = '{"type":"turn.completed","usage":{"input_tokens":' + ("9" * 5000) + ',"output_tokens":1}}'
            _, huge_u = plite.parse_codex_jsonl_output(huge_codex, out_file=None)
            self.assertTrue(huge_u is None or (huge_u["input_tokens"] is None and huge_u["total_tokens"] is None))
            json.dumps(huge_u)

            # Invalid field types (bool, negative, string) do not produce fake usage
            bad_types = json.dumps({"type": "turn.completed", "usage": {"input_tokens": True, "output_tokens": -5, "cached_input_tokens": "10"}})
            _, bad_usage = plite.parse_codex_jsonl_output(bad_types, out_file=None)
            self.assertIsNone(bad_usage)

    def test_parse_claude_json_live_verbose_array_nullability_and_fallback(self) -> None:
        sha = "b" * 40
        verdict_body = f'Checked.\n```plite-verdict\n{{"verdict":"APPROVE","reviewed_sha":"{sha}","findings":[]}}\n```'
        live_payload = {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "num_turns": 2,
            "result": verdict_body,
            "total_cost_usd": 0.028190249999999997,
            "usage": {
                "input_tokens": 4,
                "cache_creation_input_tokens": 575,
                "cache_read_input_tokens": 47753,
                "output_tokens": 28,
                "output_tokens_details": {"thinking_tokens": 11},
            },
            "modelUsage": {
                "group/cc-sonnet[1m]": {
                    "inputTokens": 4,
                    "outputTokens": 28,
                    "cacheReadInputTokens": 47753,
                    "cacheCreationInputTokens": 575,
                    "costUSD": 0.028190249999999997,
                    "thinkingTokens": 11,
                }
            },
        }
        text, usage = plite.parse_claude_json_output(json.dumps(live_payload))
        self.assertEqual(text, verdict_body)
        self.assertEqual(plite.parse_verdict(text, sha)["verdict"], "APPROVE")
        self.assertEqual(
            usage,
            {
                "input_tokens": 48332,
                "cached_input_tokens": 47753,
                "output_tokens": 28,
                "reasoning_tokens": 11,
                "total_tokens": 48360,
                "cost_usd": 0.028190249999999997,
                "source": "claude_json",
            },
        )

        # Verbose mode JSON event array ending in result object must extract verdict text + usage cleanly
        verbose_array = [
            {"type": "system", "subtype": "init"},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": verdict_body}]}},
            live_payload,
        ]
        v_text, v_usage = plite.parse_claude_json_output(json.dumps(verbose_array))
        self.assertEqual(v_text, verdict_body)
        self.assertEqual(plite.parse_verdict(v_text, sha)["verdict"], "APPROVE")
        self.assertEqual(v_usage, usage)

        # Verbose array where `result` is NOT the final event must fail closed to raw stdout + None
        non_final_array = [live_payload, {"type": "assistant", "message": {"content": []}}]
        nf_raw = json.dumps(non_final_array)
        nf_text, nf_usage = plite.parse_claude_json_output(nf_raw)
        self.assertEqual(nf_text, nf_raw)
        self.assertIsNone(nf_usage)

        # Top-level usage omitting cache fields reconciles with complete modelUsage (never cached > input)
        reconcile_payload = {
            "type": "result",
            "result": "OK",
            "usage": {"input_tokens": 4, "output_tokens": 2},
            "modelUsage": {
                "sonnet": {
                    "inputTokens": 4,
                    "cacheCreationInputTokens": 1,
                    "cacheReadInputTokens": 8,
                    "outputTokens": 2,
                }
            },
        }
        r_text, r_usage = plite.parse_claude_json_output(json.dumps(reconcile_payload))
        self.assertEqual(r_text, "OK")
        self.assertEqual(
            r_usage,
            {
                "input_tokens": 13,
                "cached_input_tokens": 8,
                "output_tokens": 2,
                "reasoning_tokens": None,
                "total_tokens": 15,
                "cost_usd": None,
                "source": "claude_json",
            },
        )

        # Incomplete modelUsage cache fields (omitted key, null sibling, or sole null model entry) must NOT be treated as zero
        for bad_mu in (
            {"m1": {"inputTokens": 4, "cacheReadInputTokens": 80, "outputTokens": 2}, "m2": {"inputTokens": 0, "outputTokens": 0}},
            {"m1": {"inputTokens": 4, "cacheReadInputTokens": 80, "outputTokens": 2}, "m2": None},
            {"m": None},
        ):
            partial_mu_cache = {
                "type": "result",
                "result": "OK",
                "usage": {"input_tokens": 4, "output_tokens": 2},
                "modelUsage": bad_mu,
            }
            pm_text, pm_usage = plite.parse_claude_json_output(json.dumps(partial_mu_cache))
            self.assertEqual(pm_text, "OK")
            self.assertIsNone(pm_usage["input_tokens"])
            self.assertIsNone(pm_usage["total_tokens"])
            self.assertEqual(pm_usage["output_tokens"], 2)

        # Bare NaN/Infinity and non-JSON leading whitespace (U+2028) must be rejected as malformed JSON
        for bad_json in (
            '{"type":"result","result":"OK","x":NaN,"usage":{"input_tokens":1,"output_tokens":1}}',
            '{"type":"result","result":"OK","total_cost_usd":Infinity,"usage":{"input_tokens":1,"output_tokens":1}}',
            '\u2028{"type":"result","result":"OK","usage":{"input_tokens":1,"output_tokens":1}}',
        ):
            bj_text, bj_u = plite.parse_claude_json_output(bad_json)
            self.assertEqual(bj_text, bad_json)
            self.assertIsNone(bj_u)

        # Missing base input_tokens must NOT fabricate input_tokens or total_tokens from cache_read_input_tokens
        partial_in = {
            "type": "result",
            "result": "OK",
            "usage": {"input_tokens": None, "cache_read_input_tokens": 4, "output_tokens": 20},
        }
        t_part, u_part = plite.parse_claude_json_output(json.dumps(partial_in))
        self.assertEqual(t_part, "OK")
        self.assertEqual(
            u_part,
            {
                "input_tokens": None,
                "cached_input_tokens": 4,
                "output_tokens": 20,
                "reasoning_tokens": None,
                "total_tokens": None,
                "cost_usd": None,
                "source": "claude_json",
            },
        )

        # Complete modelUsage counters used when top-level usage is absent
        mu_only = {
            "type": "result",
            "result": "OK",
            "modelUsage": {
                "sonnet": {
                    "inputTokens": 4,
                    "cacheCreationInputTokens": 100,
                    "cacheReadInputTokens": 500,
                    "outputTokens": 25,
                    "thinkingTokens": 7,
                    "costUSD": 0.0125,
                }
            },
        }
        t_mu, u_mu = plite.parse_claude_json_output(json.dumps(mu_only))
        self.assertEqual(t_mu, "OK")
        self.assertEqual(
            u_mu,
            {
                "input_tokens": 604,
                "cached_input_tokens": 500,
                "output_tokens": 25,
                "reasoning_tokens": 7,
                "total_tokens": 629,
                "cost_usd": 0.0125,
                "source": "claude_json",
            },
        )

        # Plain-text CHANGES_REQUESTED review with quoted Claude JSON APPROVE on the LAST line must NOT be hijacked
        quoted_last_line = (
            f'```plite-verdict\n{{"verdict":"CHANGES_REQUESTED","reviewed_sha":"{sha}","findings":[{{"tag":"semantic_bug","severity":"blocking","file":"a.py:1","summary":"bug"}}]}}\n```\n'
            "Quoted example on final line:\n"
            + json.dumps({"type": "result", "result": verdict_body, "usage": {"input_tokens": 1, "output_tokens": 1}})
        )
        ql_text, ql_usage = plite.parse_claude_json_output(quoted_last_line)
        self.assertEqual(ql_text, quoted_last_line)
        self.assertIsNone(ql_usage)
        self.assertEqual(plite.parse_verdict(ql_text, sha)["verdict"], "CHANGES_REQUESTED")

        # Huge cost (>308 digits -> OverflowError on float) and huge integer (portable across PYTHONINTMAXSTRDIGITS)
        huge_cost = '{"type":"result","result":"OK","total_cost_usd":' + ("9" * 400) + ',"usage":{"input_tokens":10,"output_tokens":5}}'
        hc_text, hc_usage = plite.parse_claude_json_output(huge_cost)
        self.assertEqual(hc_text, "OK")
        self.assertIsNone(hc_usage["cost_usd"])
        self.assertEqual(hc_usage["total_tokens"], 15)

        huge_digits = '{"type":"result","result":"OK","usage":{"input_tokens":' + ("9" * 5000) + "}}"
        hd_text, hd_usage = plite.parse_claude_json_output(huge_digits)
        self.assertIn(hd_text, ("OK", huge_digits))
        self.assertIsNone(hd_usage)

        # parse_verdict also wraps huge-digit ValueError into PliteError (never raw ValueError)
        huge_verdict = '```plite-verdict\n{"verdict":"APPROVE","reviewed_sha":"' + sha + '","findings":[],"x":' + ("9" * 5000) + "}\n```"
        try:
            plite.parse_verdict(huge_verdict, sha)
        except plite.PliteError:
            pass  # Expected under default Python digit limit

        # Malformed or unrelated JSON falls back to raw stdout + None
        for bad in ("not json at all", "{truncated", json.dumps({"verdict": "APPROVE"}), "[1, 2, 3]"):
            out, u = plite.parse_claude_json_output(bad)
            self.assertEqual(out, bad)
            self.assertIsNone(u)

    def test_parse_agy_json_live_schema_and_fallback(self) -> None:
        sha = "d" * 40
        live_payload = {
            "conversation_id": "f497e9a5-cd2c-4035-bd84-191f274ec3dd",
            "status": "SUCCESS",
            "response": "OK\n",
            "duration_seconds": 12.676071,
            "num_turns": 1,
            "usage": {
                "input_tokens": 18883,
                "output_tokens": 942,
                "thinking_tokens": 940,
                "cache_read_tokens": 1200,
                "total_tokens": 19825,
            },
        }
        text, usage = plite.parse_agy_json_output(json.dumps(live_payload))
        self.assertEqual(text, "OK\n")
        self.assertEqual(
            usage,
            {
                "input_tokens": 18883,
                "cached_input_tokens": 1200,
                "output_tokens": 942,
                "reasoning_tokens": 940,
                "total_tokens": 19825,
                "cost_usd": None,
                "source": "agy_json",
            },
        )

        # Plain-text review with quoted agy JSON APPROVE on the LAST line must NOT hijack verdict
        approve_txt = f'```plite-verdict\n{{"verdict":"APPROVE","reviewed_sha":"{sha}","findings":[]}}\n```'
        quoted_last_agy = (
            f'```plite-verdict\n{{"verdict":"CHANGES_REQUESTED","reviewed_sha":"{sha}","findings":[{{"tag":"semantic_bug","severity":"blocking","file":"a.py:1","summary":"bug"}}]}}\n```\n'
            + json.dumps({**live_payload, "response": approve_txt})
        )
        qa_text, qa_usage = plite.parse_agy_json_output(quoted_last_agy)
        self.assertEqual(qa_text, quoted_last_agy)
        self.assertIsNone(qa_usage)
        self.assertEqual(plite.parse_verdict(qa_text, sha)["verdict"], "CHANGES_REQUESTED")

        # Error envelope with empty response exposes error string for diagnostics
        err_payload = {
            "conversation_id": "",
            "status": "ERROR",
            "response": "",
            "error": "Error: empty prompt",
            "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0},
        }
        err_txt, err_u = plite.parse_agy_json_output(json.dumps(err_payload))
        self.assertEqual(err_txt, "Error: empty prompt")
        self.assertEqual(err_u["total_tokens"], 0)
        self.assertEqual(err_u["source"], "agy_json")

        # Malformed / plain output fallback
        raw_out, raw_u = plite.parse_agy_json_output("plain response text")
        self.assertEqual(raw_out, "plain response text")
        self.assertIsNone(raw_u)

    def test_usage_aggregation_and_mixed_legacy_summary(self) -> None:
        # Empty history yields all-null buckets + zero coverage
        empty_sum = plite.compute_usage_summary([])
        for bucket in ("total", "worker", "reviewer"):
            self.assertEqual(empty_sum[bucket], plite.empty_usage())
        self.assertEqual(
            empty_sum["coverage"],
            {"invocations_total": 0, "invocations_with_usage": 0, "invocations_with_tokens": 0, "invocations_with_cost": 0},
        )

        # Extreme out-of-bounds costs (1e308) and tokens (>10**15) are rejected so aggregation never produces Infinity or huge JSON
        self.assertIsNone(plite.aggregate_usage([{"cost_usd": 1e308}, {"cost_usd": 1e308}])["cost_usd"])
        self.assertIsNone(plite.aggregate_usage([{"total_tokens": 10**400}, {"total_tokens": 10**400}])["total_tokens"])

        # Aggregation must NEVER produce cached_input_tokens > input_tokens, while preserving explicit total_tokens
        inconsistent_agg = plite.aggregate_usage(
            [
                {"input_tokens": None, "cached_input_tokens": 80, "output_tokens": 10, "total_tokens": None, "source": "claude_json"},
                {"input_tokens": 4, "cached_input_tokens": 0, "output_tokens": 2, "total_tokens": 6, "source": "claude_json"},
            ]
        )
        self.assertEqual(inconsistent_agg["cached_input_tokens"], 80)
        self.assertIsNone(inconsistent_agg["input_tokens"])
        self.assertEqual(inconsistent_agg["total_tokens"], 6)

        # Explicit agy total_tokens=100 is preserved even when cached_input_tokens=5 and input_tokens=None
        agy_explicit_total = plite.compute_usage_summary(
            [{"role": "worker", "usage": {"input_tokens": None, "cached_input_tokens": 5, "output_tokens": 20, "total_tokens": 100, "source": "agy_json"}}]
        )
        self.assertEqual(agy_explicit_total["total"]["total_tokens"], 100)
        self.assertIsNone(agy_explicit_total["total"]["input_tokens"])
        self.assertEqual(agy_explicit_total["coverage"]["invocations_with_tokens"], 1)

        # Mixed legacy + complete + partial + launch-mismatch + summary-only + U+2028/U+2029 records
        with tempfile.TemporaryDirectory() as td:
            state_dir = pathlib.Path(td)
            jsonl = state_dir / "runs.jsonl"
            legacy_rec = {
                "record_type": "run_terminal",
                "run_id": "legacy-1",
                "outcome": "approved",
                "regression_status": "none_observed",
                "acceptance_criteria": "line\u2028sep\u2029ok",
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "invocation_history": [
                    {"role": "worker", "cli": "claude", "rc": 0, "duration_sec": 12.0},
                    {"role": "reviewer", "cli": "codex", "rc": 0, "duration_sec": 8.0},
                ],
            }
            # Complete tokens (2/2), partial cost (1/2: claude priced, codex unpriced)
            claude_codex_rec = {
                "record_type": "run_terminal",
                "run_id": "new-cost-1",
                "outcome": "approved",
                "regression_status": "pending",
                "worker_invocations": 1,
                "reviewer_invocations": 1,
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "usage_summary": {
                    "total": {
                        "input_tokens": 10000,
                        "cached_input_tokens": 4000,
                        "output_tokens": 500,
                        "reasoning_tokens": 100,
                        "total_tokens": 10500,
                        "cost_usd": 0.42,
                        "source": "claude_json+codex_json",
                    },
                    "worker": {
                        "input_tokens": 6000,
                        "cached_input_tokens": 2000,
                        "output_tokens": 300,
                        "reasoning_tokens": 50,
                        "total_tokens": 6300,
                        "cost_usd": 0.42,
                        "source": "claude_json",
                    },
                    "reviewer": {
                        "input_tokens": 4000,
                        "cached_input_tokens": 2000,
                        "output_tokens": 200,
                        "reasoning_tokens": 50,
                        "total_tokens": 4200,
                        "cost_usd": None,
                        "source": "codex_json",
                    },
                    "coverage": {
                        "invocations_total": 2,
                        "invocations_with_usage": 2,
                        "invocations_with_tokens": 2,
                        "invocations_with_cost": 1,
                    },
                },
            }
            # Summary-only row WITH self-declared 1/1 coverage but NO launch counts or history -> must fail closed as PARTIAL
            summary_only_rec = {
                "record_type": "run_terminal",
                "run_id": "summary-only-1",
                "outcome": "approved",
                "regression_status": "none_observed",
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "usage_summary": {
                    "total": {
                        "input_tokens": 20000,
                        "cached_input_tokens": 0,
                        "output_tokens": 1000,
                        "reasoning_tokens": 500,
                        "total_tokens": 21000,
                        "cost_usd": 0.99,
                        "source": "claude_json",
                    },
                    "worker": plite.empty_usage(),
                    "reviewer": plite.empty_usage(),
                    "coverage": {
                        "invocations_total": 1,
                        "invocations_with_usage": 1,
                        "invocations_with_tokens": 1,
                        "invocations_with_cost": 1,
                    },
                },
            }
            # Interrupted run with 2 launches (worker_invocations=1, reviewer_invocations=1) but only 1 history entry -> PARTIAL
            interrupted_launch_rec = {
                "record_type": "run_terminal",
                "run_id": "interrupted-launch-1",
                "outcome": "infra_error",
                "regression_status": "pending",
                "worker_invocations": 1,
                "reviewer_invocations": 1,
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "invocation_history": [
                    {
                        "role": "worker",
                        "cli": "claude",
                        "usage": {
                            "input_tokens": 5000,
                            "cached_input_tokens": 0,
                            "output_tokens": 100,
                            "reasoning_tokens": 0,
                            "total_tokens": 5100,
                            "cost_usd": 0.11,
                            "source": "claude_json",
                        },
                    }
                ],
            }
            # Complete 1/1 invocation with tokens AND cost (no precomputed usage_summary)
            inv_only_rec = {
                "record_type": "run_terminal",
                "run_id": "inv-only-1",
                "outcome": "blocked",
                "regression_status": "pending",
                "worker_invocations": 1,
                "reviewer_invocations": 0,
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "invocation_history": [
                    {
                        "role": "worker",
                        "cli": "claude",
                        "usage": {
                            "input_tokens": 30000,
                            "cached_input_tokens": 10000,
                            "output_tokens": 500,
                            "reasoning_tokens": 0,
                            "total_tokens": 30500,
                            "cost_usd": 0.18,
                            "source": "claude_json",
                        },
                    }
                ],
            }
            annotation = {
                "record_type": "annotation",
                "run_id": "new-cost-1",
                "regression_status": "none_observed",
            }
            for r in (legacy_rec, claude_codex_rec, summary_only_rec, interrupted_launch_rec, inv_only_rec, annotation):
                plite.append_jsonl(jsonl, r)
            stats = plite.evaluate_pilot_runs(jsonl)
            self.assertEqual(stats["malformed_lines"], 0)
            self.assertEqual(stats["total"], 5)
            self.assertEqual(stats["observed_approved"], 3)
            # Complete token runs: [10500, 30500] -> median=20500 (summary_only 21000 and interrupted 5100 excluded!)
            # Complete cost runs: [0.18] -> median=0.18 (claude_codex 0.42, summary_only 0.99, interrupted 0.11 excluded!)
            self.assertEqual(
                stats["usage"],
                {
                    "runs_with_usage": 4,
                    "runs_with_tokens": 4,
                    "complete_token_runs": 2,
                    "partial_token_runs": 2,
                    "total_tokens": 67100,
                    "median_tokens": 20500,
                    "runs_with_cost": 4,
                    "complete_cost_runs": 1,
                    "partial_cost_runs": 3,
                    "total_cost_usd": 1.7,
                    "median_cost_usd": 0.18,
                },
            )

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = plite.main(["summary", "--state-dir", str(state_dir)])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("plite Pilot Summary (N=5)", out)
            self.assertIn("usage: observed=4/5 runs", out)
            self.assertIn("tokens(observed_total=67,100, complete_median=20,500, complete=2/4, partial=2)", out)
            self.assertIn("cost_usd(observed_total=$1.7000, complete_median=$0.1800, complete=1/4, partial=3)", out)

            # Pure legacy file (including literal U+2028/U+2029) stays 100% readable
            jsonl.unlink()
            plite.append_jsonl(jsonl, legacy_rec)
            legacy_stats = plite.evaluate_pilot_runs(jsonl)
            self.assertEqual(legacy_stats["malformed_lines"], 0)
            self.assertEqual(legacy_stats["total"], 1)
            self.assertEqual(legacy_stats["usage"]["runs_with_usage"], 0)
            self.assertIsNone(legacy_stats["usage"]["total_tokens"])
            self.assertIsNone(legacy_stats["usage"]["total_cost_usd"])
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                rc2 = plite.main(["summary", "--state-dir", str(state_dir)])
            self.assertEqual(rc2, 0)
            self.assertIn("usage: observed=0/1 runs", buf2.getvalue())

            # Bare carriage return (\r) between two JSON objects must NOT split into two runs
            cr_payload = json.dumps(legacy_rec) + "\r" + json.dumps(summary_only_rec) + "\n"
            jsonl.write_bytes(cr_payload.encode("utf-8"))
            cr_stats = plite.evaluate_pilot_runs(jsonl)
            self.assertEqual(cr_stats["total"], 0)
            self.assertEqual(cr_stats["malformed_lines"], 1)

            # Stored coverage claiming 1/1 must NOT override contradictory history (1 metered + 1 unmetered)
            contradictory_rec = {
                "record_type": "run_terminal",
                "run_id": "contra-1",
                "outcome": "approved",
                "regression_status": "none_observed",
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "invocation_history": [
                    {"role": "worker", "cli": "claude", "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120, "cost_usd": 0.05, "source": "claude_json"}},
                    {"role": "reviewer", "cli": "codex", "usage": None},
                ],
                "usage_summary": {
                    "total": {"input_tokens": 100, "cached_input_tokens": None, "output_tokens": 20, "reasoning_tokens": None, "total_tokens": 120, "cost_usd": 0.05, "source": "claude_json"},
                    "worker": plite.empty_usage(),
                    "reviewer": plite.empty_usage(),
                    "coverage": {"invocations_total": 1, "invocations_with_usage": 1, "invocations_with_tokens": 1, "invocations_with_cost": 1},
                },
            }
            jsonl.unlink()
            plite.append_jsonl(jsonl, contradictory_rec)
            c_stats = plite.evaluate_pilot_runs(jsonl)
            self.assertEqual(c_stats["usage"]["complete_token_runs"], 0)
            self.assertEqual(c_stats["usage"]["partial_token_runs"], 1)
            self.assertEqual(c_stats["usage"]["complete_cost_runs"], 0)
            self.assertEqual(c_stats["usage"]["partial_cost_runs"], 1)

            # Explicit empty invocation_history=[] with launch=1 and stored 1/1 coverage must fail closed as PARTIAL
            empty_hist_rec = {
                "record_type": "run_terminal",
                "run_id": "empty-hist-1",
                "outcome": "approved",
                "regression_status": "none_observed",
                "worker_invocations": 1,
                "reviewer_invocations": 0,
                "interventions_by_reason": {},
                "findings_by_tag": {},
                "invocation_history": [],
                "usage_summary": {
                    "total": {"input_tokens": 100, "cached_input_tokens": None, "output_tokens": 20, "reasoning_tokens": None, "total_tokens": 120, "cost_usd": 0.05, "source": "claude_json"},
                    "worker": plite.empty_usage(),
                    "reviewer": plite.empty_usage(),
                    "coverage": {"invocations_total": 1, "invocations_with_usage": 1, "invocations_with_tokens": 1, "invocations_with_cost": 1},
                },
            }
            jsonl.unlink()
            plite.append_jsonl(jsonl, empty_hist_rec)
            eh_stats = plite.evaluate_pilot_runs(jsonl)
            self.assertEqual(eh_stats["usage"]["complete_token_runs"], 0)
            self.assertEqual(eh_stats["usage"]["partial_token_runs"], 1)
            self.assertEqual(eh_stats["usage"]["complete_cost_runs"], 0)
            self.assertEqual(eh_stats["usage"]["partial_cost_runs"], 1)

            # Unreadable existing runs.jsonl must raise PliteError (even without calling Path.exists first)
            with mock.patch.object(pathlib.Path, "read_bytes", side_effect=PermissionError("denied")):
                with self.assertRaises(plite.PliteError):
                    plite.evaluate_pilot_runs(jsonl)


if __name__ == "__main__":
    unittest.main()
