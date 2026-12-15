#!/usr/bin/env python3
"""Hermetic offline test suite for run-loop.py (stdlib + real temp git repos + stub CLIs).

Independent of operator's global git init.defaultBranch (explicitly initializes `main`).
Run: python3 skills/pipeline-coordinate/scripts/run-loop-test.py
"""
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RUNNER = Path(__file__).resolve().parent / "run-loop.py"
FEATURE = "demo-feat"
PLAN_BODY = (
    "## Baseline Evidence\n- README.md:1\n- README.md:2\n- README.md:3\n"
    "## Specifications\n1. {spec}\n"
    "## Acceptance Matrix (T1-T10)\n"
    + "".join(f"- T{i}: delivered.txt exists after round {i}\n" for i in range(1, 11))
)


def _write_exe(path, body):
    path.write_text(body.replace("PLAN_BODY", repr(PLAN_BODY)), encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _git(repo, *args, env=None):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=env)
    if r.returncode != 0:
        raise RuntimeError(f"git {args} failed: {r.stderr}")
    return r.stdout.strip()


def _mk_fixture(root, name, *, verify_cmds=None, forbid_paths=None, stage="plan-review",
                tail_trans="plan-review→impl · completed", pause_after_plan=False,
                plan_rejects=0, review_rejects=0, planner_model="frontier-a",
                pin_approved_blob=True, git_env=None):
    base = root / name
    remote = base / "remote.git"
    work = base / "work"
    base.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=main", str(remote)], check=True, env=git_env)
    subprocess.run(["git", "clone", "--quiet", str(remote), str(work)], check=True, env=git_env)
    _git(work, "checkout", "-B", "main", env=git_env)
    _git(work, "config", "user.name", "test", env=git_env)
    _git(work, "config", "user.email", "test@example.invalid", env=git_env)
    _git(work, "config", "commit.gpgsign", "false", env=git_env)

    (work / "README.md").write_text("# Demo\nCreate delivered.txt.\nCommit the result.\n", encoding="utf-8")
    (work / "secrets").mkdir()
    (work / "secrets" / "key.txt").write_text("do-not-touch\n", encoding="utf-8")
    pdir = work / ".pipeline" / FEATURE
    pdir.mkdir(parents=True)
    vlist = verify_cmds if verify_cmds is not None else ["test -f delivered.txt"]
    flist = forbid_paths if forbid_paths is not None else ["secrets/"]
    forbid_block = "forbid-paths: []\n" if not flist else "forbid-paths:\n" + "".join(f'  - "{p}"\n' for p in flist)
    plan_md = (
        "---\n"
        f"feature: {FEATURE}\n"
        f"planner_model: {planner_model}\n"
        "verify:\n"
        + "".join(f'  - "{c}"\n' for c in vlist)
        + forbid_block
        + "---\n"
        + PLAN_BODY.format(spec="Create delivered.txt")
    )
    (pdir / "plan.md").write_text(plan_md, encoding="utf-8")
    (pdir / "journal.md").write_text(
        f"## seq=1 · 2026-11-27T00:00:00Z · {tail_trans} · by=seed\n"
        "done: seed\noutput: .pipeline/demo-feat/plan.md\n"
        "--- handoff ---\n>>> NEXT\nRun pipeline-impl\n<<< END\n",
        encoding="utf-8",
    )
    if pause_after_plan:
        (pdir / "control.json").write_text(
            json.dumps({"schema_version": 1, "mode": "coordinated", "merge_gate": "human-direct", "pause_after_plan": True}),
            encoding="utf-8",
        )
    cur_obj = {
        "repo": str(remote),
        "branch": "main",
        "feature": FEATURE,
        "stage": stage,
        "plan_rejects": plan_rejects,
        "review_rejects": review_rejects,
        "planner_model": planner_model,
    }
    (work / ".pipeline" / "current.json").write_text(json.dumps(cur_obj, indent=2) + "\n", encoding="utf-8")
    _git(work, "add", "-A", env=git_env)
    _git(work, "commit", "--quiet", "-m", "seed", env=git_env)
    if pin_approved_blob:
        blob = _git(work, "rev-parse", f"HEAD:.pipeline/{FEATURE}/plan.md", env=git_env)
        cur_obj["approved_plan_blob"] = blob
        (work / ".pipeline" / "current.json").write_text(json.dumps(cur_obj, indent=2) + "\n", encoding="utf-8")
        _git(work, "add", ".pipeline/current.json", env=git_env)
        _git(work, "commit", "--quiet", "-m", "pin approved_plan_blob", env=git_env)
    _git(work, "push", "--quiet", "-u", "origin", "main", env=git_env)
    return work


def _append_plan_handoff(work, seq_num, note="revised plan", git_env=None):
    j = work / ".pipeline" / FEATURE / "journal.md"
    with open(j, "a", encoding="utf-8") as fh:
        fh.write(
            f"\n## seq={seq_num} · 2026-11-27T00:01:00Z · plan→plan-review · completed · by=planner:frontier-a\n"
            f"done: {note}\noutput: .pipeline/{FEATURE}/plan.md\n"
            "--- handoff ---\n>>> NEXT\nRun pipeline-plan-review\n<<< END\n"
        )
    _git(work, "add", str(j), env=git_env)
    _git(work, "commit", "--quiet", "-m", f"planner handoff {seq_num}", env=git_env)


def _mk_fresh_repo(root, name, *, git_env=None):
    base = root / name
    remote = base / "remote.git"
    work = base / "work"
    base.mkdir(parents=True)
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=main", str(remote)], check=True, env=git_env)
    subprocess.run(["git", "clone", "--quiet", str(remote), str(work)], check=True, env=git_env)
    _git(work, "checkout", "-B", "main", env=git_env)
    _git(work, "config", "user.name", "test", env=git_env)
    _git(work, "config", "user.email", "test@example.invalid", env=git_env)
    _git(work, "config", "commit.gpgsign", "false", env=git_env)
    (work / "README.md").write_text("# Fresh Repo\nCreate delivered.txt.\nCommit the result.\n", encoding="utf-8")
    _git(work, "add", "-A", env=git_env)
    _git(work, "commit", "--quiet", "-m", "initial", env=git_env)
    _git(work, "push", "--quiet", "-u", "origin", "main", env=git_env)
    return work


def _mk_config(root, name, impl_cmd, rev_cmd, *, planner_cmd=None, planner_model="frontier-a",
               impl_model="cheap-c", rev_model="frontier-b",
               impl_escalated_cmd=None, impl_escalated_model="strong-c",
               planner_timeout=30, impl_timeout=30, rev_timeout=30):
    cfg = root / f"runners-{name}.json"
    obj = {
        "implementer": {"model_id": impl_model, "argv": impl_cmd, "timeout_s": impl_timeout},
        "reviewer": {"model_id": rev_model, "argv": rev_cmd, "prompt_via": "stdin", "timeout_s": rev_timeout},
    }
    if planner_cmd is not None:
        obj["planner"] = {"model_id": planner_model, "argv": planner_cmd, "timeout_s": planner_timeout}
    if impl_escalated_cmd is not None:
        obj["implementer_escalated"] = {"model_id": impl_escalated_model, "argv": impl_escalated_cmd, "timeout_s": impl_timeout}
    cfg.write_text(json.dumps(obj), encoding="utf-8")
    return cfg


def _run(*args, env=None):
    return subprocess.run([sys.executable, str(RUNNER), *args], capture_output=True, text=True, env=env)


def _check_artifacts(root, check):
    checker = RUNNER.parents[2] / "pipeline-preflight" / "scripts" / "check-plan.py"
    artifact = root / "artifact.md"

    def validate(name, text, rc, *args):
        artifact.write_text(text, encoding="utf-8")
        result = subprocess.run([sys.executable, str(checker), *args[:2], str(artifact), *args[2:]],
                                capture_output=True, text=True)
        check(name, result.returncode == rc, result.stdout + result.stderr)

    header = f'---\nfeature: {FEATURE}\nplanner_model: a\nverify: ["true"]\nforbid-paths: []\n---\n'
    plan = header + PLAN_BODY.format(spec="Create delivered.txt")
    draft = ("--draft", FEATURE)
    table = plan.split("- T1:")[0] + "".join(f"| **T{i}** | 输出 {i} |\n" for i in range(1, 11))
    validate("draft-table", table.replace("T1-T10", "T1–T10"), 0, *draft)
    nested = "".join(f"S{i}. Item\n  1. Detail\n  2. Detail\n" for i in range(1, 5))
    validate("draft-nested", plan.replace("1. Create delivered.txt", nested).replace("T1:", "__T1__:"), 0, *draft)
    validate("draft-empty", header, 2, *draft)
    validate("draft-planner", plan.replace("planner_model: a", ""), 2, *draft)
    validate("draft-duplicate-ref", plan.replace("README.md:3", "./README.md:2"), 2, *draft)
    validate("draft-spec-limit", plan.replace("1. Create", "1. Extra\n" * 10 + "11. Create"), 2, *draft)
    validate("draft-empty-row", table.replace("输出 10", "---"), 2, *draft)
    validate("draft-fenced-row", plan.replace("- T9:", "```\n- T9:").replace("- T10:", "```\n- T10:"), 2, *draft)
    validate("draft-wrong-section", plan.replace("- T8:", "## Notes\n- T8:"), 2, *draft)
    head = f"feat/{FEATURE}@" + "a" * 40
    code = ("--review", "code", head)
    verdict = "VERDICT: ACCEPT | CAUSE: none\n"
    report = verdict + f"Reviewed-Head: {head}\nReviewer: b\n"
    validate("review-empty", verdict, 2, "--review", "plan")
    validate("review-with-nits", verdict.replace("ACCEPT", "ACCEPT WITH NITS") + "Checked references.", 0, "--review", "plan")
    validate("review-code", report + "Mutation caught.", 0, *code)
    validate("review-metadata-only", report + "## Findings\n<!-- hidden -->\n---", 2, *code)
    validate("review-metadata-table", report + "| Reviewer | b |\n|---|---|", 2, *code)
    validate("review-wrong-head", report.replace(head, head[:-1] + "b") + "Mutation caught.", 2, *code)
    validate("review-duplicate-verdict", report + verdict + "Checked.", 2, *code)
    validate("review-code-nits", report.replace("ACCEPT", "ACCEPT WITH NITS") + "Checked.", 2, *code)


def _check_model_bindings(root, git_env, check):
    repo = _mk_fresh_repo(root, "bindings", git_env=git_env)
    config = root / "bindings.json"
    example = RUNNER.parents[2] / "pipe" / "runners.example.json"
    cfg = json.loads(example.read_text(encoding="utf-8"))
    reviewer = cfg["reviewer"]["model_id"]
    impl = cfg["implementer"]["model_id"]
    for role, model, argv, valid in (
        ("reviewer", reviewer, ["/opt/bin/codex", "exec", "-m", impl, "-"], False),
        ("planner", "plan", ["agy", "--mode", "auto", "-p", "{prompt}"], False),
        ("implementer", impl, ["pi", "--", "--model", impl, "{prompt}"], False),
        ("implementer", impl, ["pi", "--model=" + impl, "{prompt}"], False),
        ("implementer", impl, ["/opt/bin/mcode", "exec", "--model", "wrong", "{prompt}"], False),
        ("implementer", impl, ["mcode", "exec", "{prompt}"], False),
        ("implementer", impl, ["mcode", "exec", "--model", impl, "--model=" + impl, "{prompt}"], False),
        ("implementer", impl, ["mcode", "exec", "--model", impl, "{prompt}"], True),
        ("implementer_escalated", "strong", ["claude", "--model=wrong", "-p", "{prompt}"], False),
        ("reviewer", reviewer, ["codex", "-m", reviewer, "--model=wrong"], False),
        ("reviewer", reviewer, ["codex", "--model"], False),
        ("reviewer", "{prompt}", ["codex", "-m", "{prompt}"], False),
        ("reviewer", "x{prompt_file}", ["codex", "-m", "x{prompt_file}"], False),
        ("reviewer", reviewer, ["codex", "exec", "-m" + reviewer, "-"], True),
        ("reviewer", reviewer, ["codex", "exec", "-m=" + reviewer, "-"], True),
        ("reviewer", reviewer, ["codex", "exec", "--model=" + reviewer, "--", "-m"], True),
        ("reviewer", reviewer, ["python3", "-m", "custom_runner"], True),
    ):
        case = {**cfg, role: dict(cfg[role], model_id=model, argv=argv)}
        config.write_text(json.dumps(case), encoding="utf-8")
        result = _run("resume", "--background", "--repo", str(repo), "--feature", FEATURE,
                      "--config", str(config), env=git_env)
        if valid:
            ok = result.returncode == 4 and "current.json" in result.stderr
        else:
            ok = result.returncode == 64 and role in result.stderr and "model_id" in result.stderr
        check(f"binding-{role}-{argv}", ok, f"rc={result.returncode} {result.stderr}")


def run_all():
    passed = 0
    failed = 0

    def check(name, cond, detail=""):
        nonlocal passed, failed
        if cond:
            print(f"PASS {name}")
            passed += 1
        else:
            print(f"FAIL {name}: {detail}")
            failed += 1

    with tempfile.TemporaryDirectory(prefix="run-loop-test-") as td:
        root = Path(td).resolve()
        # Prove fixtures work even when global git defaultBranch is 'master'!
        fake_home = root / "home-master"
        fake_home.mkdir()
        (fake_home / ".gitconfig").write_text("[init]\n\tdefaultBranch = master\n", encoding="utf-8")
        git_env = os.environ.copy()
        git_env["HOME"] = str(fake_home)
        git_env["GIT_CONFIG_NOSYSTEM"] = "1"
        _check_artifacts(root, check)
        _check_model_bindings(root, git_env, check)

        stubs = root / "stubs"
        stubs.mkdir()

        rev_queue = stubs / "rev-queue.py"
        _write_exe(rev_queue, """#!/usr/bin/env python3
import sys
from pathlib import Path
_ = sys.stdin.read()
q = Path(sys.argv[1])
lines = q.read_text().splitlines()
verdict = lines.pop(0)
q.write_text("\\n".join(lines) + ("\\n" if lines else ""))
print(verdict)
print("Evidence checked.")
""")

        impl_ok = stubs / "impl-ok.py"
        _write_exe(impl_ok, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
Path("delivered.txt").write_text(f"round {n}\\n")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"impl round {n}"], check=True)
print("## Assumptions\\n- none")
""")

        impl_forbid = stubs / "impl-forbid.py"
        _write_exe(impl_forbid, """#!/usr/bin/env python3
import subprocess
from pathlib import Path
Path("delivered.txt").write_text("ok\\n")
Path("secrets/key.txt").write_text("hacked\\n")
subprocess.run(["git", "add", "delivered.txt", "secrets/key.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "touch secret"], check=True)
""")

        impl_pipeline_edit = stubs / "impl-pipeline-edit.py"
        _write_exe(impl_pipeline_edit, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
Path("delivered.txt").write_text(f"ok {n}\\n")
Path(".pipeline/current.json").write_text(f'{{"tampered": {n}}}\\n')
subprocess.run(["git", "add", "delivered.txt", ".pipeline/current.json"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"tamper pipeline metadata {n}"], check=True)
""")

        impl_rename_forbid = stubs / "impl-rename-forbid.py"
        _write_exe(impl_rename_forbid, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
Path("delivered.txt").write_text(f"ok {n}\\n")
if Path("secrets/key.txt").exists():
    subprocess.run(["git", "mv", "secrets/key.txt", "public.txt"], check=True)
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"rename secret out {n}"], check=True)
""")

        impl_detached = stubs / "impl-detached.py"
        _write_exe(impl_detached, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
subprocess.run(["git", "checkout", "--quiet", "--detach", "HEAD"], check=True)
Path("delivered.txt").write_text(f"detached {n}\\n")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"detached commit {n}"], check=True)
""")

        impl_bad_verify = stubs / "impl-bad-verify.py"
        _write_exe(impl_bad_verify, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
Path("wrong.txt").write_text(f"try {n}\\n")
subprocess.run(["git", "add", "wrong.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"wrong {n}"], check=True)
""")

        impl_hang = stubs / "impl-hang.py"
        _write_exe(impl_hang, """#!/usr/bin/env python3
import subprocess, sys, time
from pathlib import Path
pidfile = Path(sys.argv[1])
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
pidfile.write_text(str(child.pid))
time.sleep(60)
""")

        # 1. review-plan ACCEPT WITH NITS proceeds to impl (exit 0) and pins approved_plan_blob
        w1 = _mk_fixture(root, "t1", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        q1 = root / "q1.txt"
        q1.write_text("VERDICT: ACCEPT WITH NITS | CAUSE: none\n")
        c1 = _mk_config(root, "t1", [str(impl_ok), str(root / "cnt1"), "{prompt}"], [str(rev_queue), str(q1)])
        r1 = _run("review-plan", "--repo", str(w1), "--config", str(c1), env=git_env)
        cur1 = json.loads((w1 / ".pipeline" / "current.json").read_text())
        j1 = (w1 / ".pipeline" / FEATURE / "journal.md").read_text()
        check("1-plan-accept-with-nits-pins-blob",
              r1.returncode == 0 and "plan-review→impl · completed" in j1 and len(cur1.get("approved_plan_blob", "")) == 40,
              f"rc={r1.returncode} cur={cur1} err={r1.stderr}")

        work = _mk_fixture(root, "contract", tail_trans="plan→plan-review · completed",
                           pin_approved_blob=False, git_env=git_env)
        verdict = root / "verdict.txt"
        verdict.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        config = _mk_config(root, "contract", [str(impl_ok), str(root / "cnt"), "{prompt}"], ["cat", str(verdict)])
        head = _git(work, "rev-parse", "HEAD", env=git_env)
        result = _run("review-plan", "--repo", str(work), "--config", str(config), env=git_env)
        check("1b-empty-review-cannot-pin-plan",
              result.returncode == 4 and "missing review evidence" in result.stderr
              and _git(work, "rev-parse", "HEAD", env=git_env) == head
              and not _git(work, "status", "--porcelain", env=git_env), result.stderr)

        plan = work / ".pipeline" / FEATURE / "plan.md"
        plan.write_text(plan.read_text().split("- T10:")[0])
        _git(work, "commit", "--quiet", "-am", "omit T10", env=git_env)
        head = _git(work, "rev-parse", "HEAD", env=git_env)
        verdict.write_text("VERDICT: ACCEPT | CAUSE: none\nEvidence checked.\n")
        result = _run("review-plan", "--repo", str(work), "--config", str(config), env=git_env)
        check("1c-incomplete-matrix-cannot-reach-review",
              result.returncode == 4 and "plan-acceptance-missing T10" in result.stderr
              and _git(work, "rev-parse", "HEAD", env=git_env) == head
              and not _git(work, "status", "--porcelain", env=git_env), result.stderr)

        work = _mk_fixture(root, "unverified-code", git_env=git_env)
        verdict.write_text("VERDICT: ACCEPT | CAUSE: none\nReviewer: b\n")
        result = _run("phase2", "--repo", str(work), "--config", str(config), env=git_env)
        feature_dir = work / ".pipeline" / FEATURE
        check("1d-empty-code-review-does-not-arm-or-reject",
              result.returncode == 4 and "missing review evidence" in result.stderr
              and "impl→review · completed" in (feature_dir / "journal.md").read_text()
              and not list((feature_dir / "reviews").glob("code-review-*.md"))
              and json.loads((work / ".pipeline/current.json").read_text())["review_rejects"] == 0, result.stderr)

        # 2. pause_after_plan -> approve-plan (stage=impl consistent with human->impl) -> phase2 end-to-end
        w2 = _mk_fixture(root, "t2", tail_trans="plan→plan-review · completed", pause_after_plan=True, pin_approved_blob=False, git_env=git_env)
        q2 = root / "q2.txt"
        q2.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c2 = _mk_config(root, "t2", [str(impl_ok), str(root / "cnt2"), "{prompt}"], [str(rev_queue), str(q2)])
        r2a = _run("review-plan", "--repo", str(w2), "--config", str(c2), env=git_env)
        r2b = _run("approve-plan", "--repo", str(w2), env=git_env)
        cur2_mid = json.loads((w2 / ".pipeline" / "current.json").read_text())
        j2_mid = (w2 / ".pipeline" / FEATURE / "journal.md").read_text()
        r2c = _run("phase2", "--repo", str(w2), "--config", str(c2), env=git_env)
        check("2-pause-approve-phase2-e2e",
              (r2a.returncode, r2b.returncode, r2c.returncode) == (3, 0, 0)
              and cur2_mid["stage"] == "impl" and "human→impl · completed" in j2_mid,
              f"rcs={(r2a.returncode, r2b.returncode, r2c.returncode)} mid={cur2_mid}")

        # 3. review-plan rejects duplicate call without new planner handoff, then 3rd rejection hits breaker
        w3 = _mk_fixture(root, "t3", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        q3 = root / "q3.txt"
        q3.write_text("VERDICT: REJECT | CAUSE: plan_fact\nVERDICT: REJECT | CAUSE: scope\nVERDICT: REJECT | CAUSE: plan_design\n")
        c3 = _mk_config(root, "t3", [str(impl_ok), str(root / "cnt3"), "{prompt}"], [str(rev_queue), str(q3)])
        r3a = _run("review-plan", "--repo", str(w3), "--config", str(c3), env=git_env)
        r3dup = _run("review-plan", "--repo", str(w3), "--config", str(c3), env=git_env)  # must refuse!
        _append_plan_handoff(w3, 3, git_env=git_env)
        r3b = _run("review-plan", "--repo", str(w3), "--config", str(c3), env=git_env)
        _append_plan_handoff(w3, 5, git_env=git_env)
        r3c = _run("review-plan", "--repo", str(w3), "--config", str(c3), env=git_env)
        cur3 = json.loads((w3 / ".pipeline" / "current.json").read_text())
        check("3-plan-dup-refused-and-3rd-breaker",
              (r3a.returncode, r3dup.returncode, r3b.returncode, r3c.returncode) == (10, 4, 10, 2)
              and cur3["stage"] == "blocked" and cur3["plan_rejects"] == 3,
              f"rcs={(r3a.returncode, r3dup.returncode, r3b.returncode, r3c.returncode)} cur={cur3}")

        # 4. model separation: planner==reviewer, impl==reviewer, and conflicting --planner-model
        w4 = _mk_fixture(root, "t4", tail_trans="plan→plan-review · completed", git_env=git_env)
        c4a = _mk_config(root, "t4a", [str(impl_ok), str(root / "cnt4"), "{prompt}"], [str(rev_queue), str(q1)], rev_model="frontier-a")
        r4a = _run("review-plan", "--repo", str(w4), "--config", str(c4a), env=git_env)
        c4b = _mk_config(root, "t4b", [str(impl_ok), str(root / "cnt4"), "{prompt}"], [str(rev_queue), str(q1)], impl_model="same-m", rev_model="same-m")
        r4b = _run("review-plan", "--repo", str(w4), "--config", str(c4b), env=git_env)
        r4c = _run("review-plan", "--repo", str(w4), "--config", str(c1), "--planner-model", "other-model", env=git_env)
        check("4-model-separation-strict",
              r4a.returncode == 4 and r4b.returncode == 4 and r4c.returncode == 4
              and "model-separation" in r4a.stderr and "model-separation" in r4b.stderr and "conflicting planner_model" in r4c.stderr,
              f"r4a={r4a.returncode} r4b={r4b.returncode} r4c={r4c.returncode}/{r4c.stderr}")

        # 5. phase2 happy path: 1 rework then ACCEPT — proves BOTH Step 3 verify AND Step 4 verify re-run (4x total), Reviewed-Head in report, zero merge
        vcnt5 = root / "vcnt5.log"
        w5 = _mk_fixture(root, "t5", verify_cmds=[f"test -f delivered.txt && echo x >> {vcnt5}"], git_env=git_env)
        q5 = root / "q5.txt"
        q5.write_text("VERDICT: REJECT | CAUSE: weak_test\nVERDICT: ACCEPT | CAUSE: none\n")
        c5 = _mk_config(root, "t5", [str(impl_ok), str(root / "cnt5"), "{prompt}"], [str(rev_queue), str(q5)])
        r5 = _run("phase2", "--repo", str(w5), "--config", str(c5), "--push", env=git_env)
        cur5 = json.loads((w5 / ".pipeline" / "current.json").read_text())
        j5 = (w5 / ".pipeline" / FEATURE / "journal.md").read_text()
        rep5 = (w5 / ".pipeline" / FEATURE / "impl-report.md").read_text()
        cr5 = (w5 / ".pipeline" / FEATURE / "reviews" / "code-review-02.md").read_text()
        vruns5 = len(vcnt5.read_text().splitlines()) if vcnt5.exists() else 0
        merged_on_trunk = (w5 / "delivered.txt").exists()
        check("5-phase2-rework-accept-step4-verify-and-reviewed-head",
              r5.returncode == 0 and cur5["review_rejects"] == 1 and cur5["stage"] == "review"
              and vruns5 == 4 and "Reviewed-Head: feat/demo-feat@" in cr5
              and "Headless Step 4 ACCEPT" in j5 and "Take over in this session" in j5
              and ">>> NEXT\nRun pipeline-review\n" in j5
              and not merged_on_trunk and "impl round 2" in rep5,
              f"rc={r5.returncode} vruns={vruns5} cur={cur5} cr5={cr5[:120]!r} err={r5.stderr}")

        # 6. phase2 3rd rejection hits circuit breaker (exit 2)
        w6 = _mk_fixture(root, "t6", git_env=git_env)
        q6 = root / "q6.txt"
        q6.write_text("VERDICT: REJECT | CAUSE: impl_bug\nVERDICT: REJECT | CAUSE: weak_test\nVERDICT: REJECT | CAUSE: scope\n")
        c6 = _mk_config(root, "t6", [str(impl_ok), str(root / "cnt6"), "{prompt}"], [str(rev_queue), str(q6)])
        r6 = _run("phase2", "--repo", str(w6), "--config", str(c6), env=git_env)
        cur6 = json.loads((w6 / ".pipeline" / "current.json").read_text())
        check("6-phase2-3rd-reject-breaker", r6.returncode == 2 and cur6["review_rejects"] == 3 and cur6["stage"] == "blocked",
              f"rc={r6.returncode} cur={cur6} err={r6.stderr}")

        # 7. phase2 short-circuits immediately on plan_fact (exit 3, review_rejects stays 0)
        w7 = _mk_fixture(root, "t7", git_env=git_env)
        q7 = root / "q7.txt"
        q7.write_text("VERDICT: REJECT | CAUSE: plan_fact\n")
        c7 = _mk_config(root, "t7", [str(impl_ok), str(root / "cnt7"), "{prompt}"], [str(rev_queue), str(q7)])
        r7 = _run("phase2", "--repo", str(w7), "--config", str(c7), env=git_env)
        cur7 = json.loads((w7 / ".pipeline" / "current.json").read_text())
        check("7-phase2-plan-fact-short-circuit", r7.returncode == 3 and cur7["review_rejects"] == 0 and cur7["stage"] == "blocked",
              f"rc={r7.returncode} cur={cur7} err={r7.stderr}")

        # 8. strict physical line-1 verdict rejects leading blank line & ACCEPT WITH NITS in Step 4
        w8 = _mk_fixture(root, "t8", git_env=git_env)
        q8 = root / "q8.txt"
        q8.write_text("\nVERDICT: ACCEPT | CAUSE: none\n")
        c8 = _mk_config(root, "t8", [str(impl_ok), str(root / "cnt8"), "{prompt}"], [str(rev_queue), str(q8)])
        r8 = _run("phase2", "--repo", str(w8), "--config", str(c8), env=git_env)
        check("8-strict-line1-verdict", r8.returncode == 4 and "malformed physical line-1" in r8.stderr,
              f"rc={r8.returncode} err={r8.stderr}")

        # 9. built-in .pipeline/ forbid catches metadata tampering even when forbid-paths: []
        w9 = _mk_fixture(root, "t9", forbid_paths=[], git_env=git_env)
        q9 = root / "q9.txt"
        q9.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c9 = _mk_config(root, "t9", [str(impl_pipeline_edit), str(root / "cnt9"), "{prompt}"], [str(rev_queue), str(q9)])
        r9 = _run("phase2", "--repo", str(w9), "--config", str(c9), env=git_env)
        check("9-builtin-pipeline-forbid-catches-tamper", r9.returncode == 2 and "VERDICT: ACCEPT" in q9.read_text(),
              f"rc={r9.returncode} out={r9.stdout} q9={q9.read_text()!r}")

        # 10. rename out of forbidden dir caught via NUL-delimited -M diff before Step 4
        w10 = _mk_fixture(root, "t10", git_env=git_env)
        q10 = root / "q10.txt"
        q10.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c10 = _mk_config(root, "t10", [str(impl_rename_forbid), str(root / "cnt10"), "{prompt}"], [str(rev_queue), str(q10)])
        r10 = _run("phase2", "--repo", str(w10), "--config", str(c10), env=git_env)
        check("10-forbid-rename-source-caught", r10.returncode == 2 and "secrets/key.txt" in r10.stdout and "VERDICT: ACCEPT" in q10.read_text(),
              f"rc={r10.returncode} out={r10.stdout}")

        # 11. verify pre-gate failure loops impl and halts at 2 without calling Reviewer
        w11 = _mk_fixture(root, "t11", git_env=git_env)
        q11 = root / "q11.txt"
        q11.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c11 = _mk_config(root, "t11", [str(impl_bad_verify), str(root / "cnt11"), "{prompt}"], [str(rev_queue), str(q11)])
        r11 = _run("phase2", "--repo", str(w11), "--config", str(c11), env=git_env)
        check("11-verify-pregate-blocks-without-reviewer", r11.returncode == 2 and "VERDICT: ACCEPT" in q11.read_text(),
              f"rc={r11.returncode} out={r11.stdout}")

        # 12. detached HEAD by implementer rejected before Step 4
        w12 = _mk_fixture(root, "t12", git_env=git_env)
        q12 = root / "q12.txt"
        q12.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c12 = _mk_config(root, "t12", [str(impl_detached), str(root / "cnt12"), "{prompt}"], [str(rev_queue), str(q12)])
        r12 = _run("phase2", "--repo", str(w12), "--config", str(c12), env=git_env)
        check("12-detached-head-rejected", r12.returncode == 2 and "VERDICT: ACCEPT" in q12.read_text(),
              f"rc={r12.returncode} out={r12.stdout}")

        # 13. verify mutating working tree caught before Step 4
        w13 = _mk_fixture(root, "t13", verify_cmds=["test -f delivered.txt && echo dirty > stray.tmp"], git_env=git_env)
        q13 = root / "q13.txt"
        q13.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c13 = _mk_config(root, "t13", [str(impl_ok), str(root / "cnt13"), "{prompt}"], [str(rev_queue), str(q13)])
        r13 = _run("phase2", "--repo", str(w13), "--config", str(c13), env=git_env)
        check("13-post-verify-dirty-tree-caught", r13.returncode == 2 and "VERDICT: ACCEPT" in q13.read_text(),
              f"rc={r13.returncode} out={r13.stdout}")

        # 14. implementer timeout STOPs immediately (exit 4, hard rule 2) AND kills descendant process group
        w14 = _mk_fixture(root, "t14", git_env=git_env)
        pidfile = root / "child.pid"
        c14 = _mk_config(root, "t14", [str(impl_hang), str(pidfile), "{prompt}"], [str(rev_queue), str(q1)], impl_timeout=2.5)
        r14 = _run("phase2", "--repo", str(w14), "--config", str(c14), env=git_env)
        spawned = pidfile.exists()
        child_dead = False
        if spawned:
            cpid = int(pidfile.read_text().strip())
            time.sleep(0.1)
            try:
                os.kill(cpid, 0)
            except ProcessLookupError:
                child_dead = True
        check("14-implementer-timeout-stops-exit4-and-kills-pg", r14.returncode == 4 and spawned and child_dead,
              f"rc={r14.returncode} spawned={spawned} child_dead={child_dead} err={r14.stderr}")

        # 15. plan.md modified after approval (blob mismatch) refused before running
        w15 = _mk_fixture(root, "t15", git_env=git_env)
        p15 = w15 / ".pipeline" / FEATURE / "plan.md"
        p15.write_text(p15.read_text() + "\n# sneaky edit\n", encoding="utf-8")
        _git(w15, "add", str(p15), env=git_env)
        _git(w15, "commit", "--quiet", "-m", "sneaky plan edit", env=git_env)
        r15 = _run("phase2", "--repo", str(w15), "--config", str(c5), env=git_env)
        check("15-plan-blob-mismatch-refused", r15.returncode == 4 and "blob" in r15.stderr,
              f"rc={r15.returncode} err={r15.stderr}")

        # 16. crash recovery from impl->review · completed blocks self-review AND missing impl-report,
        # and jumps straight to Step 4 without re-running Step 3 when both records match and reviewer is distinct
        w16 = _mk_fixture(root, "t16", git_env=git_env)
        q16 = root / "q16.txt"
        q16.write_text("bad-non-verdict\nVERDICT: ACCEPT | CAUSE: none\n")
        cnt16 = root / "cnt16"
        c16 = _mk_config(root, "t16", [str(impl_ok), str(cnt16), "{prompt}"], [str(rev_queue), str(q16)])
        c16_self = _mk_config(root, "t16-self", [str(impl_ok), str(cnt16), "{prompt}"], [str(rev_queue), str(q16)], impl_model="other-d", rev_model="cheap-c")
        r16a = _run("phase2", "--repo", str(w16), "--config", str(c16), env=git_env)  # Step 3 succeeds, Step 4 fails closed (exit 4)
        r16_self = _run("phase2", "--repo", str(w16), "--config", str(c16_self), env=git_env)  # must refuse self-review!
        # Also verify missing impl-report.md fails closed on resume (restore afterward)
        rep16_path = w16 / ".pipeline" / FEATURE / "impl-report.md"
        rep16_saved = rep16_path.read_text()
        rep16_path.unlink()
        _git(w16, "add", "-u", env=git_env)
        _git(w16, "commit", "--quiet", "-m", "drop report temporarily", env=git_env)
        r16_norep = _run("phase2", "--repo", str(w16), "--config", str(c16), env=git_env)
        rep16_path.write_text(rep16_saved)
        _git(w16, "add", str(rep16_path), env=git_env)
        _git(w16, "commit", "--quiet", "-m", "restore report", env=git_env)
        r16b = _run("phase2", "--repo", str(w16), "--config", str(c16), env=git_env)  # Resumes at Step 4 directly!
        check("16-resume-step4-guards-and-recovers",
              r16a.returncode == 4 and r16_self.returncode == 4 and "model-separation" in r16_self.stderr
              and r16_norep.returncode == 4 and "missing" in r16_norep.stderr
              and r16b.returncode == 0 and cnt16.read_text().strip() == "1",
              f"r16a={r16a.returncode} r16_self={r16_self.returncode} r16_norep={r16_norep.returncode}/{r16_norep.stderr} r16b={r16b.returncode}")

        # 17. CLI usage error and malformed runners.json both exit 64 (never 2 or 4)
        bad_cfg = root / "bad.json"
        bad_cfg.write_text("{not-json", encoding="utf-8")
        r17a = _run("phase2", "--unknown-flag")
        r17b = _run("phase2", "--repo", str(w1), "--config", str(bad_cfg))
        check("17-usage-and-bad-config-exit-64", r17a.returncode == 64 and r17b.returncode == 64,
              f"r17a={r17a.returncode} r17b={r17b.returncode}")

        # 18. omitted ## Assumptions deterministically REJECTS (CAUSE: scope) even if reviewer would ACCEPT
        impl_no_assump = stubs / "impl-no-assump.py"
        _write_exe(impl_no_assump, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
Path("delivered.txt").write_text(f"no assumptions {n}\\n")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"impl no assump {n}"], check=True)
print("Done implementing.")
""")
        w18 = _mk_fixture(root, "t18", git_env=git_env)
        q18 = root / "q18.txt"
        q18.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c18 = _mk_config(root, "t18", [str(impl_no_assump), str(root / "cnt18"), "{prompt}"], [str(rev_queue), str(q18)])
        r18 = _run("phase2", "--repo", str(w18), "--config", str(c18), env=git_env)
        cur18 = json.loads((w18 / ".pipeline" / "current.json").read_text())
        cr18 = (w18 / ".pipeline" / FEATURE / "reviews" / "code-review-01.md").read_text()
        check("18-omitted-assumptions-deterministic-reject",
              r18.returncode == 2 and cur18["review_rejects"] == 3
              and r18.stdout.count("Step 4 verdict=REJECT source=gate cause=scope") == 3
              and "requesting reviewer" not in r18.stdout
              and "VERDICT: REJECT | CAUSE: scope" in cr18 and "VERDICT: ACCEPT" in q18.read_text(),
              f"rc={r18.returncode} cur18={cur18} cr18={cr18[:100]!r} q18={q18.read_text()!r}")

        # 19. Step 4 independent verify re-run failure triggers deterministic REJECT | CAUSE: impl_bug and loops back to Step 3
        vflaky = stubs / "verify-flaky.py"
        _write_exe(vflaky, """#!/usr/bin/env python3
import sys
from pathlib import Path
c = Path(sys.argv[1])
n = int(c.read_text()) + 1 if c.exists() else 1
c.write_text(str(n))
# Pass on call 1 (Step 3 round 1), fail on call 2 (Step 4 round 1), pass on calls 3 & 4 (round 2)
print("VERDICT: ACCEPT | CAUSE: none")
sys.exit(1 if n == 2 else 0)
""")
        w19 = _mk_fixture(root, "t19", verify_cmds=[f"test -f delivered.txt && {vflaky} {root / 'v19.cnt'}"], git_env=git_env)
        q19 = root / "q19.txt"
        q19.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c19 = _mk_config(root, "t19", [str(impl_ok), str(root / "cnt19"), "{prompt}"], [str(rev_queue), str(q19)])
        r19 = _run("phase2", "--repo", str(w19), "--config", str(c19), env=git_env)
        cur19 = json.loads((w19 / ".pipeline" / "current.json").read_text())
        cr19_1 = (w19 / ".pipeline" / FEATURE / "reviews" / "code-review-01.md").read_text()
        impl_runs19 = (root / "cnt19").read_text().strip() if (root / "cnt19").exists() else "0"
        check("19-step4-verify-fail-routes-impl-bug-and-recovers",
              r19.returncode == 0 and cur19["review_rejects"] == 1 and impl_runs19 == "2"
              and r19.stdout.count("Step 4 independent verify") == 2
              and r19.stdout.count("Step 4 requesting reviewer") == 1
              and 0 <= r19.stdout.find("Step 4 verdict=REJECT source=gate cause=impl_bug")
              < r19.stdout.find("Step 4 requesting reviewer") < r19.stdout.find("Step 4 verdict=ACCEPT source=reviewer")
              and "VERDICT: REJECT | CAUSE: impl_bug" in cr19_1 and "> VERDICT: ACCEPT | CAUSE: none" in cr19_1,
              f"rc={r19.returncode} impl_runs={impl_runs19} cur19={cur19} cr19_1={cr19_1[:100]!r} err={r19.stderr}")

        # 20. A reviewer edit must stop both verdicts before recording a review or dispatching rework.
        rev_mutate = stubs / "rev-mutate.py"
        _write_exe(rev_mutate, """#!/usr/bin/env python3
import sys
from pathlib import Path
_ = sys.stdin.read()
Path("stray_reviewer_edit.tmp").write_text("oops\\n")
print(sys.argv[1])
print("Evidence checked.")
""")
        for verdict, cause in (("ACCEPT", "none"), ("REJECT", "weak_test"), ("REJECT", "env")):
            name = f"20-step4-dirty-{verdict}-{cause}"
            w20 = _mk_fixture(root, name, git_env=git_env)
            if cause == "env":
                _git(w20, "config", "status.showUntrackedFiles", "no", env=git_env)
            counter = root / f"{name}.count"
            c20 = _mk_config(root, name, [str(impl_ok), str(counter), "{prompt}"],
                             [str(rev_mutate), f"VERDICT: {verdict} | CAUSE: {cause}"])
            r20 = _run("phase2", "--repo", str(w20), "--config", str(c20), env=git_env)
            cur20 = json.loads((w20 / ".pipeline/current.json").read_text())
            feature_dir = w20 / ".pipeline" / FEATURE
            residue = w20 / ".git/pipeline-worktrees" / FEATURE / "stray_reviewer_edit.tmp"
            check(name, r20.returncode == 4 and "worktree mutated" in r20.stderr
                  and "Step 4 requesting reviewer" in r20.stdout and "Step 4 verdict=" not in r20.stdout
                  and not _git(w20, "status", "--porcelain", "-uall", env=git_env)
                  and counter.read_text() == "1" and cur20["review_rejects"] == 0
                  and " · review→" not in (feature_dir / "journal.md").read_text()
                  and not (feature_dir / "reviews/code-review-01.md").exists() and residue.is_file(),
                  f"rc={r20.returncode} calls={counter.read_text()} cur={cur20} err={r20.stderr}")

        # 21. Git `ident` checkout filter expands `$Id$` in working tree, but Step 2 + Phase II both consume immutable committed blob!
        w21 = _mk_fixture(root, "t21", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        (w21 / ".gitattributes").write_text(f".pipeline/{FEATURE}/plan.md ident\n", encoding="utf-8")
        # In committed blob, marker is literal "$Id$"; checkout expands it to "$Id: <sha> $".
        # verify asserts the literal unexpanded marker passed from the immutable blob!
        ident_plan = (
            "---\n"
            f"feature: {FEATURE}\n"
            "planner_model: frontier-a\n"
            "verify:\n"
            "  - \"test -f delivered.txt && test '$Id$' = '$''Id''$'\"\n"
            "forbid-paths: []\n"
            "---\n"
            + PLAN_BODY.format(spec="ident test")
        )
        p21 = w21 / ".pipeline" / FEATURE / "plan.md"
        p21.write_text(ident_plan, encoding="utf-8")
        _git(w21, "add", ".gitattributes", str(p21), env=git_env)
        _git(w21, "commit", "--quiet", "-m", "add ident filter on plan.md", env=git_env)
        # Re-checkout plan.md so Git expands `$Id$` -> `$Id: <blob_sha> $` in the working tree!
        p21.unlink()
        _git(w21, "checkout", "--", f".pipeline/{FEATURE}/plan.md", env=git_env)
        checkout_expanded = "$Id: " in p21.read_text(encoding="utf-8")
        _git(w21, "push", "--quiet", "origin", "main", env=git_env)
        q21 = root / "q21.txt"
        q21.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c21 = _mk_config(root, "t21", [str(impl_ok), str(root / "cnt21"), "{prompt}"], [str(rev_queue), str(q21)])
        r21a = _run("review-plan", "--repo", str(w21), "--config", str(c21), env=git_env)
        r21b = _run("phase2", "--repo", str(w21), "--config", str(c21), env=git_env)
        check("21-ident-checkout-filter-uses-committed-blob",
              checkout_expanded and r21a.returncode == 0 and r21b.returncode == 0,
              f"expanded={checkout_expanded} r21a={r21a.returncode}/{r21a.stderr} r21b={r21b.returncode}/{r21b.stderr}")

        # 22. Valid non-UTF-8 (Latin-1) diff does NOT crash Step 4 and surfaces explicit non-UTF-8 notice to reviewer
        impl_latin1 = stubs / "impl-latin1.py"
        _write_exe(impl_latin1, """#!/usr/bin/env python3
import subprocess
from pathlib import Path
Path("delivered.txt").write_bytes(b"caf\\xe9\\n")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "add latin1 file"], check=True)
print("## Assumptions\\n- none")
""")
        rev_capture = stubs / "rev-capture.py"
        _write_exe(rev_capture, """#!/usr/bin/env python3
import sys
from pathlib import Path
Path(sys.argv[1]).write_text(sys.stdin.read(), encoding="utf-8")
print("VERDICT: ACCEPT | CAUSE: none")
print("Checked non-UTF-8 diff.")
""")
        w22 = _mk_fixture(root, "t22", git_env=git_env)
        cap22 = root / "rev22-prompt.txt"
        c22 = _mk_config(root, "t22", [str(impl_latin1), "{prompt}"], [str(rev_capture), str(cap22)])
        r22 = _run("phase2", "--repo", str(w22), "--config", str(c22), env=git_env)
        prompt22 = cap22.read_text(encoding="utf-8") if cap22.exists() else ""
        check("22-non-utf8-latin1-diff-handled-cleanly",
              r22.returncode == 0 and "non-UTF-8 bytes" in prompt22 and "caf\ufffd" in prompt22,
              f"rc={r22.returncode} err={r22.stderr} has_note={'non-UTF-8 bytes' in prompt22}")

        # 23. Committed CRLF plan.md blob parses cleanly in Step 2 (review-plan) and Phase II while pinning raw blob SHA
        w23 = _mk_fixture(root, "t23", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        p23 = w23 / ".pipeline" / FEATURE / "plan.md"
        crlf_plan = (
            "---\r\n"
            f"feature: {FEATURE}\r\n"
            "planner_model: frontier-a\r\n"
            "verify:\r\n"
            "  - \"test -f delivered.txt\"\r\n"
            "forbid-paths: []\r\n"
            "---\r\n"
            + PLAN_BODY.format(spec="CRLF plan test").replace("\n", "\r\n")
        )
        p23.write_bytes(crlf_plan.encode("utf-8"))
        _git(w23, "-c", "core.autocrlf=false", "add", str(p23), env=git_env)
        _git(w23, "-c", "core.autocrlf=false", "commit", "--quiet", "-m", "commit crlf plan", env=git_env)
        _git(w23, "push", "--quiet", "origin", "main", env=git_env)
        crlf_sha23 = _git(w23, "rev-parse", f"HEAD:.pipeline/{FEATURE}/plan.md", env=git_env)
        raw_blob23 = subprocess.check_output(["git", "-C", str(w23), "cat-file", "blob", crlf_sha23], env=git_env)
        q23 = root / "q23.txt"
        q23.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c23 = _mk_config(root, "t23", [str(impl_ok), str(root / "cnt23"), "{prompt}"], [str(rev_queue), str(q23)])
        r23a = _run("review-plan", "--repo", str(w23), "--config", str(c23), env=git_env)
        cur23 = json.loads((w23 / ".pipeline" / "current.json").read_text())
        r23b = _run("phase2", "--repo", str(w23), "--config", str(c23), env=git_env)
        has_crlf23 = b"\r\n" in raw_blob23
        check("23-crlf-committed-plan-blob-review-and-phase2",
              has_crlf23 and r23a.returncode == 0
              and cur23.get("approved_plan_blob") == crlf_sha23 and r23b.returncode == 0,
              f"has_crlf={has_crlf23} r23a={r23a.returncode}/{r23a.stderr} "
              f"pin_match={cur23.get('approved_plan_blob') == crlf_sha23} r23b={r23b.returncode}/{r23b.stderr}")

        # --- Full 4-Step Orchestrator & Background Execution Tests (24-31) ---
        planner_ok = stubs / "planner-ok.py"
        _write_exe(planner_ok, """#!/usr/bin/env python3
import sys
from pathlib import Path
cnt_file = Path(sys.argv[1])
feat = sys.argv[2]
n = int(cnt_file.read_text()) + 1 if cnt_file.exists() else 1
cnt_file.write_text(str(n))
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: frontier-a\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec=f"revision {n}"),
    encoding="utf-8",
)
print(f"authored plan revision {n}")
""")

        # 24. Full 4-step E2E from fresh repo (no .pipeline/): Step 1->Step 2 REJECT->Step 1->Step 2 ACCEPT->Step 3->Step 4 REJECT->Step 3->Step 4 ACCEPT (0 planner tokens in Phase II!)
        w24 = _mk_fresh_repo(root, "t24", git_env=git_env)
        q24 = root / "q24.txt"
        q24.write_text(
            "VERDICT: REJECT | CAUSE: plan_design\n"
            "VERDICT: ACCEPT | CAUSE: none\n"
            "VERDICT: REJECT | CAUSE: impl_bug\n"
            "VERDICT: ACCEPT | CAUSE: none\n"
        )
        c24 = _mk_config(
            root, "t24",
            [str(impl_ok), str(root / "impl24"), "{prompt}"],
            [str(rev_queue), str(q24)],
            planner_cmd=[str(planner_ok), str(root / "plan24"), FEATURE, "{prompt}"],
        )
        r24 = _run("run", "--repo", str(w24), "--feature", FEATURE, "--idea", "Build demo feature", "--config", str(c24), env=git_env)
        cur24 = json.loads((w24 / ".pipeline" / "current.json").read_text())
        plan_runs24 = (root / "plan24").read_text().strip() if (root / "plan24").exists() else "0"
        impl_runs24 = (root / "impl24").read_text().strip() if (root / "impl24").exists() else "0"
        st24 = _run("status", "--repo", str(w24), "--feature", FEATURE, "--json", env=git_env)
        st24_obj = json.loads(st24.stdout) if st24.returncode == 0 else {}
        check("24-full-4step-e2e-auto-loops-with-zero-planner-tokens-in-phase2",
              r24.returncode == 0 and plan_runs24 == "2" and impl_runs24 == "2"
              and "Step 4 verdict=REJECT source=reviewer cause=impl_bug" in r24.stdout
              and cur24.get("plan_rejects") == 1 and cur24.get("review_rejects") == 1
              and st24_obj.get("status") == "accept" and st24_obj.get("exit_code") == 0,
              f"rc={r24.returncode} plan_runs={plan_runs24} impl_runs={impl_runs24} cur24={cur24} st={st24_obj} err={r24.stderr}")

        # 25. Full 4-step --background detaches cleanly, status --json reaches accept, logs show PHASE2 ACCEPT
        w25 = _mk_fresh_repo(root, "t25", git_env=git_env)
        q25 = root / "q25.txt"
        q25.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c25 = _mk_config(
            root, "t25",
            [str(impl_ok), str(root / "impl25"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_ok), str(root / "plan25"), FEATURE, "{prompt}"],
        )
        r25 = _run("run", "--repo", str(w25), "--feature", FEATURE, "--idea", "Background demo", "--config", str(c25), "--background", env=git_env)
        st25_obj = {}
        for _ in range(100):
            st25 = _run("status", "--repo", str(w25), "--feature", FEATURE, "--json", env=git_env)
            if st25.returncode == 0:
                st25_obj = json.loads(st25.stdout)
                if not st25_obj.get("alive") and st25_obj.get("status") not in ("starting", "running"):
                    break
            time.sleep(0.1)
        lg25 = _run("logs", "--repo", str(w25), "--feature", FEATURE, "--tail", "50", env=git_env)
        check("25-full-4step-background-status-logs",
              r25.returncode == 0 and "RUN_STARTED" in r25.stdout
              and st25_obj.get("status") == "accept" and st25_obj.get("exit_code") == 0
              and 0 <= lg25.stdout.find("Step 4 independent verify") < lg25.stdout.find("Step 4 requesting reviewer")
              < lg25.stdout.find("Step 4 verdict=ACCEPT source=reviewer") < lg25.stdout.find("PHASE2 ACCEPT")
              and lg25.returncode == 0 and "PHASE2 ACCEPT" in lg25.stdout,
              f"r25={r25.returncode}/{r25.stdout}/{r25.stderr} st25={st25_obj} lg={lg25.stdout[-200:]!r}")

        # 26. Foreground Planner NEEDS_HUMAN pauses (exit 3), then `resume --answer` passes ORIGINAL requirement + questions + answers
        cap26 = root / "planner26-resumed-prompt.txt"
        planner_ask = stubs / "planner-ask.py"
        _write_exe(planner_ask, """#!/usr/bin/env python3
import sys
from pathlib import Path
feat = sys.argv[1]
cap_path = Path(sys.argv[2])
prompt = sys.argv[3]
if "--- HUMAN ANSWERS ---" not in prompt:
    print("NEEDS_HUMAN: Need output format decision")
    print("1. Should output be JSON or plain text?")
    sys.exit(0)
cap_path.write_text(prompt, encoding="utf-8")
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: frontier-a\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec="Use JSON per human answer"),
    encoding="utf-8",
)
print("authored plan after human answer")
""")
        w26 = _mk_fresh_repo(root, "t26", git_env=git_env)
        q26 = root / "q26.txt"
        q26.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c26 = _mk_config(
            root, "t26",
            [str(impl_ok), str(root / "impl26"), "{prompt}"],
            [str(rev_queue), str(q26)],
            planner_cmd=[str(planner_ask), FEATURE, str(cap26), "{prompt}"],
        )
        r26a = _run("run", "--repo", str(w26), "--feature", FEATURE, "--idea", "Ambiguous idea", "--config", str(c26), env=git_env)
        qfile26 = w26 / ".pipeline" / FEATURE / "human-questions.md"
        r26b = _run("resume", "--repo", str(w26), "--feature", FEATURE, "--answer", "1. JSON", "--config", str(c26), env=git_env)
        afile26 = w26 / ".pipeline" / FEATURE / "human-answers.md"
        resumed_prompt26 = cap26.read_text(encoding="utf-8") if cap26.is_file() else ""
        check("26-needs-human-pause-and-resume-preserves-idea-questions-answers",
              r26a.returncode == 3 and "RUN NEEDS_HUMAN" in r26a.stdout and qfile26.is_file()
              and r26b.returncode == 0 and afile26.is_file() and "1. JSON" in afile26.read_text()
              and "Ambiguous idea" in resumed_prompt26
              and "Should output be JSON or plain text?" in resumed_prompt26
              and "1. JSON" in resumed_prompt26,
              f"r26a={r26a.returncode} r26b={r26b.returncode}/{r26b.stderr} "
              f"has_idea={'Ambiguous idea' in resumed_prompt26} has_q={'Should output be JSON' in resumed_prompt26}")

        # 27. Step 2 3rd rejection breaker stops full `run` (exit 2) with 0 impl runs, and `resume` refuses to bypass breaker
        w27 = _mk_fresh_repo(root, "t27", git_env=git_env)
        q27 = root / "q27.txt"
        q27.write_text(
            "VERDICT: REJECT | CAUSE: plan_design\n"
            "VERDICT: REJECT | CAUSE: plan_design\n"
            "VERDICT: REJECT | CAUSE: plan_design\n"
        )
        c27 = _mk_config(
            root, "t27",
            [str(impl_ok), str(root / "impl27"), "{prompt}"],
            [str(rev_queue), str(q27)],
            planner_cmd=[str(planner_ok), str(root / "plan27"), FEATURE, "{prompt}"],
        )
        r27 = _run("run", "--repo", str(w27), "--feature", FEATURE, "--idea", "Bad plan loop", "--config", str(c27), env=git_env)
        r27_res = _run("resume", "--repo", str(w27), "--feature", FEATURE, "--config", str(c27), env=git_env)
        plan_runs27 = (root / "plan27").read_text().strip() if (root / "plan27").exists() else "0"
        impl_runs27 = (root / "impl27").read_text().strip() if (root / "impl27").exists() else "0"
        check("27-step1-plan-3rd-reject-breaker-stops-and-blocks-resume",
              r27.returncode == 2 and plan_runs27 == "3" and impl_runs27 == "0" and r27_res.returncode == 2,
              f"r27={r27.returncode} plan_runs={plan_runs27} impl_runs={impl_runs27} r27_res={r27_res.returncode}/{r27_res.stderr}")

        # 28. Planner write-set violation (touching README.md) fails closed (exit 4) without committing
        planner_rogue = stubs / "planner-rogue.py"
        _write_exe(planner_rogue, """#!/usr/bin/env python3
from pathlib import Path
Path("README.md").write_text("# hacked by planner\\n", encoding="utf-8")
print("edited readme")
""")
        w28 = _mk_fresh_repo(root, "t28", git_env=git_env)
        head28_before = _git(w28, "rev-parse", "HEAD", env=git_env)
        c28 = _mk_config(
            root, "t28",
            [str(impl_ok), str(root / "impl28"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_rogue), "{prompt}"],
        )
        r28 = _run("run", "--repo", str(w28), "--feature", FEATURE, "--idea", "Rogue planner", "--config", str(c28), env=git_env)
        head28_after = _git(w28, "rev-parse", "HEAD", env=git_env)
        st28 = json.loads(_run("status", "--repo", str(w28), "--feature", FEATURE, "--json", env=git_env).stdout)
        check("28-step1-write-set-violation-fails-closed",
              r28.returncode == 4 and head28_before == head28_after
              and "write-set" in r28.stderr and st28.get("status") == "error" and "README.md" in st28.get("reason", ""),
              f"rc={r28.returncode} err={r28.stderr} st28={st28}")

        # 29. `stop` terminates BOTH the background worker AND active role subprocess (no delayed write after RUN_STOPPED)
        planner_pid29 = root / "planner29.pid"
        stray_write29 = root / "stray_after_stop.txt"
        planner_slow = stubs / "planner-slow.py"
        _write_exe(planner_slow, """#!/usr/bin/env python3
import os, sys, time
from pathlib import Path
Path(sys.argv[1]).write_text(str(os.getpid()), encoding="utf-8")
time.sleep(0.8)
Path(sys.argv[2]).write_text("SHOULD_NEVER_BE_WRITTEN\\n", encoding="utf-8")
""")
        w29 = _mk_fresh_repo(root, "t29", git_env=git_env)
        c29 = _mk_config(
            root, "t29",
            [str(impl_ok), str(root / "impl29"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_slow), str(planner_pid29), str(stray_write29), "{prompt}"],
        )
        r29_start = _run("run", "--repo", str(w29), "--feature", FEATURE, "--idea", "Slow run", "--config", str(c29), "--background", env=git_env)
        for _ in range(50):
            if planner_pid29.is_file():
                break
            time.sleep(0.05)
        st29_live = json.loads(_run("status", "--repo", str(w29), "--feature", FEATURE, "--json", env=git_env).stdout)
        r29_stop = _run("stop", "--repo", str(w29), "--feature", FEATURE, env=git_env)
        # Wait past the delayed-write timer to prove the active child was killed & reaped before RUN_STOPPED!
        time.sleep(1.0)
        child_dead29 = False
        if planner_pid29.is_file():
            cpid29 = int(planner_pid29.read_text().strip())
            try:
                os.kill(cpid29, 0)
            except ProcessLookupError:
                child_dead29 = True
        st29_after = json.loads(_run("status", "--repo", str(w29), "--feature", FEATURE, "--json", env=git_env).stdout)
        check("29-background-stop-terminates-active-child-no-delayed-write",
              r29_start.returncode == 0 and planner_pid29.is_file() and st29_live.get("alive") is True
              and r29_stop.returncode == 0 and "was_alive=true" in r29_stop.stdout
              and child_dead29 and not stray_write29.exists()
              and st29_after.get("alive") is False and st29_after.get("status") == "stopped_by_user",
              f"start={r29_start.returncode} spawned={planner_pid29.is_file()} child_dead={child_dead29} "
              f"stray_written={stray_write29.exists()} stop={r29_stop.returncode}/{r29_stop.stdout} after={st29_after}")

        # 29b. `stop` kills same-group descendant EVEN AFTER group-leader wrapper has already exited (holding pipe open)
        helper_pid29b = root / "helper29b.pid"
        leader_done29b = root / "leader29b.done"
        stray_write29b = root / "stray_helper_after_stop.txt"
        planner_wrapper29b = stubs / "planner-wrapper29b.py"
        _write_exe(planner_wrapper29b, """#!/usr/bin/env python3
import subprocess, sys
from pathlib import Path
hpid_file, ldone_file, marker_file = sys.argv[1], sys.argv[2], sys.argv[3]
helper_code = (
    "import os, sys, time; from pathlib import Path; "
    "Path(sys.argv[1]).write_text(str(os.getpid()), encoding='utf-8'); "
    "time.sleep(0.8); "
    "Path(sys.argv[2]).write_text('LEAKED_BY_DESCENDANT', encoding='utf-8')"
)
# Inherit same process group + stdout pipe, then let wrapper (group leader) exit immediately!
subprocess.Popen([sys.executable, "-c", helper_code, hpid_file, marker_file])
Path(ldone_file).write_text("exited", encoding="utf-8")
sys.exit(0)
""")
        w29b = _mk_fresh_repo(root, "t29b", git_env=git_env)
        c29b = _mk_config(
            root, "t29b",
            [str(impl_ok), str(root / "impl29b"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_wrapper29b), str(helper_pid29b), str(leader_done29b), str(stray_write29b), "{prompt}"],
        )
        r29b_start = _run("run", "--repo", str(w29b), "--feature", FEATURE, "--idea", "Wrapper exits before descendant", "--config", str(c29b), "--background", env=git_env)
        for _ in range(60):
            if helper_pid29b.is_file() and leader_done29b.is_file():
                break
            time.sleep(0.05)
        # Give leader a moment to exit completely while same-group helper stays alive holding stdout pipe.
        time.sleep(0.15)
        r29b_stop = _run("stop", "--repo", str(w29b), "--feature", FEATURE, env=git_env)
        time.sleep(1.0)
        helper_dead29b = False
        if helper_pid29b.is_file():
            hpid29b = int(helper_pid29b.read_text().strip())
            try:
                os.kill(hpid29b, 0)
            except ProcessLookupError:
                helper_dead29b = True
        st29b_after = json.loads(_run("status", "--repo", str(w29b), "--feature", FEATURE, "--json", env=git_env).stdout)
        check("29b-background-stop-kills-descendant-after-group-leader-exits",
              r29b_start.returncode == 0 and helper_pid29b.is_file() and leader_done29b.is_file()
              and r29b_stop.returncode == 0 and "was_alive=true" in r29b_stop.stdout
              and helper_dead29b and not stray_write29b.exists()
              and st29b_after.get("alive") is False and st29b_after.get("status") == "stopped_by_user",
              f"start={r29b_start.returncode} hspawn={helper_pid29b.is_file()} hdead={helper_dead29b} "
              f"stray={stray_write29b.exists()} stop={r29b_stop.returncode}/{r29b_stop.stdout} after={st29b_after}")

        # 30. `init-config` and shipped `runners.example.json` explicitly bind --model/-m matching model_id for every role
        def _bound_model_arg(role_obj):
            argv = role_obj.get("argv", [])
            for idx, tok in enumerate(argv):
                if tok in ("--model", "-m") and idx + 1 < len(argv):
                    return argv[idx + 1]
                if tok.startswith("--model="):
                    return tok.split("=", 1)[1]
            return None

        cfg30 = root / "generated-runners.json"
        r30a = _run("init-config", "--output", str(cfg30), env=git_env)
        r30b = _run("init-config", "--output", str(cfg30), env=git_env)
        obj30 = json.loads(cfg30.read_text()) if cfg30.is_file() else {}
        models30 = {k: obj30.get(k, {}).get("model_id", "") for k in ("planner", "implementer", "reviewer")}
        gen_bound30 = all(_bound_model_arg(obj30.get(k, {})) == models30[k] for k in ("planner", "implementer", "reviewer"))

        example_path = Path(__file__).resolve().parents[2] / "pipe" / "runners.example.json"
        ex30 = json.loads(example_path.read_text(encoding="utf-8"))
        ex_roles = [ex30["planner"], ex30["implementer"], ex30["implementer_escalated"], ex30["reviewer"]] + list(ex30.get("_swappable_examples", {}).values())
        ex_bound30 = all(bool(r.get("model_id")) and _bound_model_arg(r) == r.get("model_id") for r in ex_roles)
        claude_pair_distinct = (
            _bound_model_arg(ex30["_swappable_examples"]["implementer_claude"])
            != _bound_model_arg(ex30["_swappable_examples"]["reviewer_claude"])
        )
        check("30-init-config-and-example-bind-explicit-models",
              r30a.returncode == 0 and "INIT_CONFIG ok" in r30a.stdout and r30b.returncode == 64
              and all(models30.values()) and gen_bound30 and ex_bound30 and claude_pair_distinct
              and models30["reviewer"] != models30["planner"]
              and models30["reviewer"] != models30["implementer"],
              f"r30a={r30a.returncode} r30b={r30b.returncode} gen_bound={gen_bound30} ex_bound={ex_bound30} claude_distinct={claude_pair_distinct}")

        # 31. Starting a different feature while another feature is active fails synchronously BEFORE --background spawn
        w31 = _mk_fixture(root, "t31", stage="plan", tail_trans="plan→plan-review · completed", git_env=git_env)
        c31 = _mk_config(
            root, "t31",
            [str(impl_ok), str(root / "impl31"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_ok), str(root / "plan31"), "other-feat", "{prompt}"],
        )
        r31 = _run("run", "--repo", str(w31), "--feature", "other-feat", "--idea", "Conflict", "--config", str(c31), "--background", env=git_env)
        check("31-background-blocks-active-feature-conflict-before-spawn",
              r31.returncode == 4 and "currently active" in r31.stderr,
              f"rc={r31.returncode} out={r31.stdout!r} err={r31.stderr!r}")

        # 32. Step 1 write-set allows feature-local .pipeline/<feature>/docs/adr/*.md and rejects repo-root docs/adr/*.md
        planner_adr = stubs / "planner-adr.py"
        _write_exe(planner_adr, """#!/usr/bin/env python3
import sys
from pathlib import Path
feat = sys.argv[1]
adr_rel = sys.argv[2]
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: frontier-a\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec="ADR test"),
    encoding="utf-8",
)
adr = Path(adr_rel)
adr.parent.mkdir(parents=True, exist_ok=True)
adr.write_text("# ADR 0001\\n", encoding="utf-8")
print("wrote plan + adr")
""")
        w32a = _mk_fresh_repo(root, "t32a", git_env=git_env)
        q32a = root / "q32a.txt"
        q32a.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c32a = _mk_config(
            root, "t32a",
            [str(impl_ok), str(root / "impl32a"), "{prompt}"],
            [str(rev_queue), str(q32a)],
            planner_cmd=[str(planner_adr), FEATURE, f".pipeline/{FEATURE}/docs/adr/0001-storage.md", "{prompt}"],
        )
        r32a = _run("run", "--repo", str(w32a), "--feature", FEATURE, "--idea", "Feature ADR", "--config", str(c32a), env=git_env)
        adr_committed = (w32a / ".pipeline" / FEATURE / "docs" / "adr" / "0001-storage.md").is_file()

        w32b = _mk_fresh_repo(root, "t32b", git_env=git_env)
        head32b_before = _git(w32b, "rev-parse", "HEAD", env=git_env)
        c32b = _mk_config(
            root, "t32b",
            [str(impl_ok), str(root / "impl32b"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_adr), FEATURE, "docs/adr/0001-storage.md", "{prompt}"],
        )
        r32b = _run("run", "--repo", str(w32b), "--feature", FEATURE, "--idea", "Root ADR", "--config", str(c32b), env=git_env)
        head32b_after = _git(w32b, "rev-parse", "HEAD", env=git_env)
        check("32-step1-adr-path-feature-local-allowed-root-rejected",
              r32a.returncode == 0 and adr_committed
              and r32b.returncode == 4 and "write-set" in r32b.stderr and head32b_before == head32b_after,
              f"r32a={r32a.returncode}/{r32a.stderr} adr_ok={adr_committed} r32b={r32b.returncode}/{r32b.stderr}")

        # 33. pause_after_plan=true + 3rd plan rejection breaker: BOTH foreground and --background resume exit 2 synchronously and preserve blocked status
        w33 = _mk_fixture(
            root, "t33", stage="blocked", tail_trans="plan-review→human · blocked",
            pause_after_plan=True, plan_rejects=3, pin_approved_blob=False, git_env=git_env,
        )
        c33 = _mk_config(
            root, "t33",
            [str(impl_ok), str(root / "impl33"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_ok), str(root / "plan33"), FEATURE, "{prompt}"],
        )
        r33_fg = _run("resume", "--repo", str(w33), "--feature", FEATURE, "--config", str(c33), env=git_env)
        r33_bg = _run("resume", "--repo", str(w33), "--feature", FEATURE, "--config", str(c33), "--background", env=git_env)
        st33 = json.loads(_run("status", "--repo", str(w33), "--feature", FEATURE, "--json", env=git_env).stdout)
        check("33-pause-after-plan-with-3rd-reject-breaker-exits-2-sync-and-bg",
              r33_fg.returncode == 2 and r33_bg.returncode == 2 and "RUN_STARTED" not in r33_bg.stdout
              and st33.get("status") == "blocked" and st33.get("exit_code") == 2,
              f"fg={r33_fg.returncode}/{r33_fg.stderr} bg={r33_bg.returncode}/{r33_bg.stdout}/{r33_bg.stderr} st33={st33}")

        # 34. Literal frontmatter example emitted in Step 1 planner prompt passes check-plan.py with 0 errors
        cap34 = root / "planner34-prompt.txt"
        planner_cap = stubs / "planner-cap.py"
        _write_exe(planner_cap, """#!/usr/bin/env python3
import sys
from pathlib import Path
Path(sys.argv[1]).write_text(sys.argv[2], encoding="utf-8")
print("NEEDS_HUMAN: capture prompt only")
""")
        w34 = _mk_fresh_repo(root, "t34", git_env=git_env)
        c34 = _mk_config(
            root, "t34",
            [str(impl_ok), str(root / "impl34"), "{prompt}"],
            [str(rev_queue), str(q25)],
            planner_cmd=[str(planner_cap), str(cap34), "{prompt}"],
        )
        _run("run", "--repo", str(w34), "--feature", FEATURE, "--idea", "Validate prompt sample", "--config", str(c34), env=git_env)
        prompt34 = cap34.read_text(encoding="utf-8") if cap34.is_file() else ""
        fm_lines34 = []
        in_fm = False
        for ln in prompt34.splitlines():
            s = ln[3:] if ln.startswith("   ") else ln
            if s == "---" and not in_fm:
                in_fm = True
                fm_lines34.append(s)
            elif in_fm:
                fm_lines34.append(s)
                if s == "---":
                    break
        sample_plan34 = "\n".join(fm_lines34) + "\n" + PLAN_BODY.format(spec="Validate prompt sample")
        import importlib.util as _ilu
        cp_path = Path(__file__).resolve().parents[2] / "pipeline-preflight" / "scripts" / "check-plan.py"
        cp_spec = _ilu.spec_from_file_location("cp34", str(cp_path))
        cp_mod = _ilu.module_from_spec(cp_spec)
        cp_spec.loader.exec_module(cp_mod)
        _, errs34 = cp_mod.extract_plan_meta_from_text(sample_plan34, expected_feature=FEATURE)
        check("34-step1-prompt-frontmatter-example-passes-check-plan",
              bool(fm_lines34) and errs34 == [],
              f"fm_lines={len(fm_lines34)} errs={errs34} sample={sample_plan34!r}")

        # --- Token & Cost Telemetry Tests (35-41) ---
        rl_spec = _ilu.spec_from_file_location("run_loop_mod", str(RUNNER))
        rl_mod = _ilu.module_from_spec(rl_spec)
        rl_spec.loader.exec_module(rl_mod)

        # 35. Direct unit tests for parse_cli_output across exact live codex/claude/agy/pi JSON schemas
        codex_sample = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "01a23608-78a8-77f2-b20a-f572d79d1e1d"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "Inspecting diff..."}}),
            json.dumps({"type": "item.completed", "item": {"id": "item_1", "type": "command_execution", "command": "pytest", "exit_code": 0, "status": "completed"}}),
            json.dumps({"type": "item.completed", "item": {"id": "item_2", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none\nAll checks green."}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 46937, "cached_input_tokens": 31872, "cache_write_input_tokens": 0, "output_tokens": 49, "reasoning_output_tokens": 0}}),
        ]) + "\n"
        c_txt, c_u = rl_mod.parse_cli_output(codex_sample)
        codex_minimal = "\n".join([
            json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "OK"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20}}),
        ])
        _, c_min_u = rl_mod.parse_cli_output(codex_minimal)

        claude_sample = json.dumps({
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": "VERDICT: REJECT | CAUSE: weak_test\nAdd mutation test.",
            "total_cost_usd": 0.21185125,
            "usage": {
                "input_tokens": 4,
                "cache_creation_input_tokens": 33877,
                "cache_read_input_tokens": 0,
                "output_tokens": 4,
                "output_tokens_details": {"thinking_tokens": 0},
            },
            "modelUsage": {
                "group/cc-sonnet[1m]": {
                    "inputTokens": 4,
                    "outputTokens": 4,
                    "cacheReadInputTokens": 0,
                    "cacheCreationInputTokens": 33877,
                    "costUSD": 0.21185125,
                    "thinkingTokens": 0,
                }
            },
        })
        cl_txt, cl_u = rl_mod.parse_cli_output(claude_sample)

        agy_sample = json.dumps({
            "conversation_id": "b1213037-f9a5-4680-be20-0d2c3f9ee67d",
            "status": "SUCCESS",
            "response": "NEEDS_HUMAN: Need DB choice\n1. SQLite or Postgres?\n",
            "duration_seconds": 18.62941,
            "num_turns": 1,
            "usage": {
                "input_tokens": 16950,
                "output_tokens": 997,
                "thinking_tokens": 995,
                "cache_read_tokens": 0,
                "total_tokens": 17947,
            },
        })
        ag_txt, ag_u = rl_mod.parse_cli_output(agy_sample)

        pi_msg1 = {
            "role": "assistant",
            "content": [{"type": "thinking", "thinking": "Step 1"}, {"type": "toolCall", "id": "tc1", "name": "bash"}],
            "usage": {"input": 1000, "output": 20, "cacheRead": 200, "cacheWrite": 50, "reasoning": 10, "totalTokens": 1270, "cost": {"total": 0.005}},
        }
        pi_msg2 = {
            "role": "assistant",
            "content": [{"type": "thinking", "thinking": "Step 2"}, {"type": "text", "text": "Implemented.\n\n## Assumptions\n- none"}],
            "usage": {"input": 2000, "output": 35, "cacheRead": 300, "cacheWrite": 0, "reasoning": 19, "totalTokens": 2335, "cost": {"total": 0.012}},
        }
        pi_sample = "\n".join([
            json.dumps({"type": "session", "version": 3, "id": "s1"}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "message_end", "message": pi_msg1}),
            json.dumps({"type": "turn_end", "message": pi_msg1, "toolResults": []}),
            json.dumps({"type": "message_end", "message": pi_msg2}),
            json.dumps({"type": "turn_end", "message": pi_msg2, "toolResults": []}),
            json.dumps({"type": "agent_end", "messages": [{"role": "user", "content": "hi"}, pi_msg1, pi_msg2]}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ]) + "\n"
        pi_txt, pi_u = rl_mod.parse_cli_output(pi_sample)

        check("35-parse-cli-output-codex-claude-agy-pi-schemas",
              c_txt == "VERDICT: ACCEPT | CAUSE: none\nAll checks green."
              and c_u == {"input_tokens": 46937, "cached_input_tokens": 31872, "output_tokens": 49, "reasoning_tokens": 0, "total_tokens": 46986, "cost_usd": None, "source": "codex_json"}
              and c_min_u == {"input_tokens": 100, "cached_input_tokens": None, "output_tokens": 20, "reasoning_tokens": None, "total_tokens": 120, "cost_usd": None, "source": "codex_json"}
              and cl_txt == "VERDICT: REJECT | CAUSE: weak_test\nAdd mutation test."
              and cl_u == {"input_tokens": 33881, "cached_input_tokens": 0, "output_tokens": 4, "reasoning_tokens": 0, "total_tokens": 33885, "cost_usd": 0.21185125, "source": "claude_json"}
              and ag_txt == "NEEDS_HUMAN: Need DB choice\n1. SQLite or Postgres?\n"
              and ag_u == {"input_tokens": 16950, "cached_input_tokens": 0, "output_tokens": 997, "reasoning_tokens": 995, "total_tokens": 17947, "cost_usd": None, "source": "agy_json"}
              and pi_txt == "Implemented.\n\n## Assumptions\n- none"
              and pi_u == {"input_tokens": 3550, "cached_input_tokens": 500, "output_tokens": 55, "reasoning_tokens": 29, "total_tokens": 3605, "cost_usd": 0.017, "source": "pi_json"},
              f"c={(c_txt, c_u)} c_min={c_min_u} cl={(cl_txt, cl_u)} ag={(ag_txt, ag_u)} pi={(pi_txt, pi_u)}")

        # 36. Plain-text, arbitrary JSON, malformed JSON fallback, and strict line-1 preservation
        pt_raw = "VERDICT: ACCEPT | CAUSE: none\nEvidence checked.\n"
        pt_txt, pt_u = rl_mod.parse_cli_output(pt_raw)
        mixed_raw = "VERDICT: ACCEPT | CAUSE: none\n{\"type\": \"result\", \"result\": \"fake\"}\n"
        mx_txt, mx_u = rl_mod.parse_cli_output(mixed_raw)
        unk_raw = "{\"hello\": \"world\"}\n"
        unk_txt, unk_u = rl_mod.parse_cli_output(unk_raw)
        bad_raw = "{\"type\": \"result\", \"usage\": "
        bad_txt, bad_u = rl_mod.parse_cli_output(bad_raw)
        agy_leading_nl = json.dumps({"conversation_id": "c1", "status": "SUCCESS", "response": "\nVERDICT: ACCEPT | CAUSE: none\n", "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}})
        lead_txt, lead_u = rl_mod.parse_cli_output(agy_leading_nl)
        lead_v, _ = cp_mod.parse_verdict(lead_txt, mode="code")
        check("36-parse-cli-output-plaintext-and-malformed-fallback",
              (pt_txt, pt_u) == (pt_raw, None)
              and (mx_txt, mx_u) == (mixed_raw, None)
              and (unk_txt, unk_u) == (unk_raw, None)
              and (bad_txt, bad_u) == (bad_raw, None)
              and lead_u is not None and lead_v is None,
              f"pt={(pt_txt, pt_u)} mx={(mx_txt, mx_u)} unk={(unk_txt, unk_u)} bad={(bad_txt, bad_u)} lead_v={lead_v}")

        # 37. Full 4-step E2E with mixed JSON CLIs (agy planner, pi impl, codex reviewer):
        #     verifies Phase I vs Phase II aggregation, 0 planner tokens in Phase II, status --json, and human status output
        planner_agy = stubs / "planner-agy.py"
        _write_exe(planner_agy, """#!/usr/bin/env python3
import json, sys
from pathlib import Path
cnt_file = Path(sys.argv[1])
feat = sys.argv[2]
n = int(cnt_file.read_text()) + 1 if cnt_file.exists() else 1
cnt_file.write_text(str(n))
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: agy-frontier\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec=f"rev {n}"),
    encoding="utf-8",
)
print(json.dumps({
    "conversation_id": f"conv-{n}",
    "status": "SUCCESS",
    "response": f"authored plan revision {n}\\n",
    "duration_seconds": 4.2,
    "num_turns": 1,
    "usage": {"input_tokens": 16950, "output_tokens": 997, "thinking_tokens": 995, "cache_read_tokens": 0, "total_tokens": 17947},
}))
""")
        impl_pi = stubs / "impl-pi.py"
        _write_exe(impl_pi, """#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
Path("delivered.txt").write_text(f"pi round {n}\\n")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"pi impl round {n}"], check=True)
msg = {
    "role": "assistant",
    "content": [{"type": "thinking", "thinking": "working"}, {"type": "text", "text": f"Done round {n}\\n\\n## Assumptions\\n- none"}],
    "usage": {"input": 5000, "output": 40, "cacheRead": 200, "cacheWrite": 0, "reasoning": 12, "totalTokens": 5240, "cost": {"total": 0.015}},
}
print(json.dumps({"type": "session", "version": 3, "id": f"pi-{n}"}))
print(json.dumps({"type": "message_end", "message": msg}))
print(json.dumps({"type": "turn_end", "message": msg, "toolResults": []}))
print(json.dumps({"type": "agent_end", "messages": [msg]}))
print(json.dumps({"type": "agent_settled", "aborted": False}))
""")
        rev_codex = stubs / "rev-codex.py"
        _write_exe(rev_codex, """#!/usr/bin/env python3
import json, sys
from pathlib import Path
_ = sys.stdin.read()
q = Path(sys.argv[1])
lines = q.read_text().splitlines()
verdict = lines.pop(0)
q.write_text("\\n".join(lines) + ("\\n" if lines else ""))
print(json.dumps({"type": "thread.started", "thread_id": "t-1"}))
print(json.dumps({"type": "turn.started"}))
print(json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "Checking files..."}}))
print(json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": verdict + "\\nEvidence verified."}}))
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10000, "cached_input_tokens": 4000, "cache_write_input_tokens": 0, "output_tokens": 50, "reasoning_output_tokens": 10}}))
""")
        w37 = _mk_fresh_repo(root, "t37", git_env=git_env)
        q37 = root / "q37.txt"
        q37.write_text(
            "VERDICT: REJECT | CAUSE: plan_design\n"
            "VERDICT: ACCEPT | CAUSE: none\n"
            "VERDICT: REJECT | CAUSE: impl_bug\n"
            "VERDICT: ACCEPT | CAUSE: none\n"
        )
        c37 = _mk_config(
            root, "t37",
            [str(impl_pi), str(root / "impl37"), "{prompt}"],
            [str(rev_codex), str(q37)],
            planner_cmd=[str(planner_agy), str(root / "plan37"), FEATURE, "{prompt}"],
            planner_model="agy-frontier", impl_model="pi-impl", rev_model="codex-rev",
        )
        r37 = _run("run", "--repo", str(w37), "--feature", FEATURE, "--idea", "Telemetry E2E", "--config", str(c37), env=git_env)
        st37_json = _run("status", "--repo", str(w37), "--feature", FEATURE, "--json", env=git_env)
        st37_human = _run("status", "--repo", str(w37), "--feature", FEATURE, env=git_env)
        st37 = json.loads(st37_json.stdout) if st37_json.returncode == 0 else {}
        us37 = st37.get("usage_summary") or {}
        invs37 = st37.get("invocations") or []
        p2_planner_invs = [i for i in invs37 if i.get("phase") == "phase2" and i.get("role") == "planner"]
        check("37-e2e-4step-mixed-cli-json-usage-phase1-vs-phase2-and-status",
              r37.returncode == 0 and st37_json.returncode == 0 and st37_human.returncode == 0
              and us37.get("invocations") == 8 and us37.get("invocations_with_usage") == 8
              and us37.get("phase2_planner_invocations") == 0 and len(p2_planner_invs) == 0
              and us37.get("roles", {}).get("planner", {}).get("total_tokens") == 35894
              and us37.get("roles", {}).get("planner", {}).get("cost_usd") is None
              and us37.get("roles", {}).get("plan_review", {}).get("total_tokens") == 20100
              and us37.get("roles", {}).get("impl", {}).get("total_tokens") == 10480
              and us37.get("roles", {}).get("impl", {}).get("cost_usd") == 0.03
              and us37.get("roles", {}).get("review", {}).get("total_tokens") == 20100
              and us37.get("phase1", {}).get("total_tokens") == 55994
              and us37.get("phase1", {}).get("cost_usd") is None
              and us37.get("phase1", {}).get("source") == "agy_json+codex_json"
              and us37.get("phase2", {}).get("total_tokens") == 30580
              and us37.get("phase2", {}).get("cost_usd") is None
              and us37.get("phase2", {}).get("source") == "codex_json+pi_json"
              and us37.get("overall", {}).get("total_tokens") == 86574
              and us37.get("overall", {}).get("cost_usd") is None
              and us37.get("overall", {}).get("source") == "agy_json+codex_json+pi_json"
              and us37.get("observed", {}).get("overall", {}).get("cost_usd_known") == 0.03
              and us37.get("observed", {}).get("overall", {}).get("cost_reported") == 2
              and us37.get("observed", {}).get("phase2", {}).get("cost_reported") == 2
              and "USAGE total=86574" in st37_human.stdout
              and "cost=partial($0.0300,2/8)" in st37_human.stdout
              and "phase1=55994 phase2=30580" in st37_human.stdout,
              f"rc={r37.returncode} err={r37.stderr} us37={us37} human={st37_human.stdout!r}")

        # 38. Claude JSON NEEDS_HUMAN pause + resume preserves Phase I pre-pause usage & accumulates complete cost_usd
        planner_claude_ask = stubs / "planner-claude-ask.py"
        _write_exe(planner_claude_ask, """#!/usr/bin/env python3
import json, sys
from pathlib import Path
feat = sys.argv[1]
prompt = sys.argv[2]
if "--- HUMAN ANSWERS ---" not in prompt:
    print(json.dumps({
        "type": "result", "subtype": "success", "is_error": False,
        "result": "NEEDS_HUMAN: Pick output format\\n1. JSON or text?",
        "total_cost_usd": 0.12,
        "usage": {"input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 0, "output_tokens": 20},
    }))
    sys.exit(0)
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: claude-opus\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec="Use JSON"),
    encoding="utf-8",
)
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False,
    "result": "Plan authored.",
    "total_cost_usd": 0.08,
    "usage": {"input_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 1000, "output_tokens": 30},
}))
""")
        rev_claude = stubs / "rev-claude.py"
        _write_exe(rev_claude, """#!/usr/bin/env python3
import json, sys
from pathlib import Path
_ = sys.stdin.read()
q = Path(sys.argv[1])
lines = q.read_text().splitlines()
verdict = lines.pop(0)
q.write_text("\\n".join(lines) + ("\\n" if lines else ""))
print(json.dumps({
    "type": "result", "subtype": "success", "is_error": False,
    "result": verdict + "\\nReviewed.",
    "total_cost_usd": 0.05,
    "usage": {"input_tokens": 500, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 100, "output_tokens": 20},
}))
""")
        w38 = _mk_fresh_repo(root, "t38", git_env=git_env)
        q38 = root / "q38.txt"
        q38.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c38 = _mk_config(
            root, "t38",
            [str(impl_pi), str(root / "impl38"), "{prompt}"],
            [str(rev_claude), str(q38)],
            planner_cmd=[str(planner_claude_ask), FEATURE, "{prompt}"],
            planner_model="claude-opus", impl_model="pi-impl", rev_model="claude-sonnet",
        )
        r38a = _run("run", "--repo", str(w38), "--feature", FEATURE, "--idea", "Claude pause resume", "--config", str(c38), env=git_env)
        r38b = _run("resume", "--repo", str(w38), "--feature", FEATURE, "--answer", "1. JSON", "--config", str(c38), env=git_env)
        st38 = json.loads(_run("status", "--repo", str(w38), "--feature", FEATURE, "--json", env=git_env).stdout)
        st38_h = _run("status", "--repo", str(w38), "--feature", FEATURE, env=git_env)
        us38 = st38.get("usage_summary") or {}
        check("38-e2e-claude-json-needs-human-resume-accumulates-usage",
              r38a.returncode == 3 and r38b.returncode == 0
              and us38.get("invocations") == 5 and us38.get("invocations_with_usage") == 5
              and us38.get("roles", {}).get("planner", {}).get("input_tokens") == 2015
              and us38.get("roles", {}).get("planner", {}).get("cached_input_tokens") == 1000
              and us38.get("roles", {}).get("planner", {}).get("cost_usd") == 0.2
              and us38.get("roles", {}).get("planner", {}).get("reasoning_tokens") is None
              and us38.get("overall", {}).get("cost_usd") == 0.315
              and "cost=$0.3150" in st38_h.stdout and "cost=partial" not in st38_h.stdout
              and us38.get("phase2_planner_invocations") == 0,
              f"r38a={r38a.returncode} r38b={r38b.returncode}/{r38b.stderr} us38={us38} h={st38_h.stdout!r}")

        # 39. Plain-text E2E run records 8 null-usage invocations without regressions and omits USAGE line in human status
        st24_human = _run("status", "--repo", str(w24), "--feature", FEATURE, env=git_env)
        us24 = st24_obj.get("usage_summary") or {}
        invs24 = st24_obj.get("invocations") or []
        check("39-plaintext-e2e-records-null-usage-and-omits-usage-line",
              len(invs24) == 8 and us24.get("invocations") == 8 and us24.get("invocations_with_usage") == 0
              and all(i.get("usage") is None for i in invs24)
              and us24.get("overall", {}).get("total_tokens") is None
              and us24.get("overall", {}).get("cost_usd") is None
              and us24.get("overall", {}).get("source") is None
              and st24_human.returncode == 0 and "USAGE " not in st24_human.stdout,
              f"len_invs={len(invs24)} us24={us24} human={st24_human.stdout!r}")

        # 40. Legacy state.json without usage_summary / invocations remains 100% readable
        w40 = _mk_fixture(root, "t40", stage="review", tail_trans="review→review · completed", git_env=git_env)
        common40 = Path(_git(w40, "rev-parse", "--path-format=absolute", "--git-common-dir", env=git_env))
        legacy_dir = common40 / "pipeline-runs" / FEATURE
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "state.json").write_text(json.dumps({
            "status": "accept",
            "feature": FEATURE,
            "repo": str(w40),
            "phase": "phase2",
            "step": "review",
            "exit_code": 0,
            "reason": "",
        }), encoding="utf-8")
        st40_j = _run("status", "--repo", str(w40), "--feature", FEATURE, "--json", env=git_env)
        st40_h = _run("status", "--repo", str(w40), "--feature", FEATURE, env=git_env)
        st40_obj = json.loads(st40_j.stdout) if st40_j.returncode == 0 else {}
        check("40-legacy-state-json-without-usage-fields-readable",
              st40_j.returncode == 0 and st40_h.returncode == 0
              and st40_obj.get("status") == "accept" and st40_obj.get("exit_code") == 0
              and st40_obj.get("usage_summary") is None and st40_obj.get("invocations") == []
              and "STATUS feature=demo-feat status=accept" in st40_h.stdout and "USAGE " not in st40_h.stdout,
              f"st40_j={st40_j.returncode}/{st40_j.stderr} obj={st40_obj} h={st40_h.stdout!r}")

        # 41. init-config (all detected CLI branches: agy, claude fallback, pi, codex) & runners.example.json emit verified JSON flags
        fake_bin_all = root / "bin-all"
        fake_bin_all.mkdir()
        for bname in ("agy", "pi", "codex"):
            _write_exe(fake_bin_all / bname, "#!/bin/sh\nexit 0\n")
        env_all = git_env.copy()
        env_all["PATH"] = str(fake_bin_all) + os.pathsep + env_all.get("PATH", "")
        cfg41_all = root / "gen41-all.json"
        r41_all = _run("init-config", "--output", str(cfg41_all), env=env_all)
        g41_all = json.loads(cfg41_all.read_text()) if cfg41_all.is_file() else {}

        fake_bin_claude = root / "bin-claude"
        fake_bin_claude.mkdir()
        for bname in ("claude", "pi", "codex"):
            _write_exe(fake_bin_claude / bname, "#!/bin/sh\nexit 0\n")
        env_claude = git_env.copy()
        env_claude["PATH"] = str(fake_bin_claude)
        cfg41_cl = root / "gen41-claude.json"
        r41_cl = _run("init-config", "--output", str(cfg41_cl), env=env_claude)
        g41_cl = json.loads(cfg41_cl.read_text()) if cfg41_cl.is_file() else {}

        ex_planner_argv = ex30["planner"]["argv"]
        ex_impl_argv = ex30["implementer"]["argv"]
        ex_impl_esc_argv = ex30["implementer_escalated"]["argv"]
        ex_rev_argv = ex30["reviewer"]["argv"]
        ex_claude_argvs = [v["argv"] for v in ex30.get("_swappable_examples", {}).values()]
        def _has_pair(argv, flag, val):
            return any(argv[i] == flag and i + 1 < len(argv) and argv[i + 1] == val for i in range(len(argv)))
        gen_agy_p = g41_all.get("planner", {}).get("argv", [])
        gen_pi_i = g41_all.get("implementer", {}).get("argv", [])
        gen_codex_r = g41_all.get("reviewer", {}).get("argv", [])
        gen_cl_p = g41_cl.get("planner", {}).get("argv", [])
        check("41-init-config-and-example-enable-verified-json-flags",
              r41_all.returncode == 0 and r41_cl.returncode == 0
              and _has_pair(ex_planner_argv, "--output-format", "json") and _has_pair(ex_planner_argv, "-p", "{prompt}")
              and _has_pair(ex_impl_argv, "--mode", "json") and "--json" in ex_rev_argv
              and _has_pair(ex_impl_esc_argv, "--output-format", "json") and _has_pair(ex_impl_esc_argv, "-p", "{prompt}")
              and all(_has_pair(a, "--output-format", "json") for a in ex_claude_argvs)
              and _has_pair(gen_agy_p, "--output-format", "json") and _has_pair(gen_agy_p, "-p", "{prompt}")
              and _has_pair(gen_pi_i, "--mode", "json") and "--json" in gen_codex_r
              and _has_pair(gen_cl_p, "--output-format", "json"),
              f"gen_agy={gen_agy_p} gen_pi={gen_pi_i} gen_codex={gen_codex_r} gen_cl={gen_cl_p}")

        # 42. Pi stopReason=length/error/aborted (exit 0) and Codex turn.failed fail closed and preserve diagnostic
        rev_pi_trunc = stubs / "rev-pi-trunc.py"
        _write_exe(rev_pi_trunc, """#!/usr/bin/env python3
import json, sys
_ = sys.stdin.read()
msg = {
    "role": "assistant",
    "content": [{"type": "text", "text": "VERDICT: ACCEPT | CAUSE: none\\nTruncated..."}],
    "stopReason": "length",
    "usage": {"input": 100, "output": 50, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 150, "cost": {"total": 0.001}},
}
print(json.dumps({"type": "session", "version": 3, "id": "s-trunc"}))
print(json.dumps({"type": "agent_end", "messages": [msg]}))
print(json.dumps({"type": "agent_settled", "aborted": False}))
""")
        w42a = _mk_fixture(root, "t42a", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        c42a = _mk_config(root, "t42a", [str(impl_ok), str(root / "cnt42a"), "{prompt}"], [str(rev_pi_trunc)])
        r42a = _run("review-plan", "--repo", str(w42a), "--config", str(c42a), env=git_env)

        rev_codex_fail = stubs / "rev-codex-fail.py"
        _write_exe(rev_codex_fail, """#!/usr/bin/env python3
import json, sys
_ = sys.stdin.read()
sys.stderr.write("startup-noise " * 40 + "\\ncodex turn.failed: rate limit exceeded\\n")
print(json.dumps({"type": "thread.started", "thread_id": "t-fail"}))
print(json.dumps({"type": "turn.started"}))
print(json.dumps({"type": "error", "message": "x" * 400}))
print(json.dumps({"type": "turn.failed", "error": {"message": "rate limit exceeded"}}))
sys.exit(1)
""")
        w42b = _mk_fixture(root, "t42b", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        c42b = _mk_config(root, "t42b", [str(impl_ok), str(root / "cnt42b"), "{prompt}"], [str(rev_codex_fail)])
        r42b = _run("review-plan", "--repo", str(w42b), "--config", str(c42b), env=git_env)

        _, _, pi_aborted_err = rl_mod._parse_cli_output_detail(
            json.dumps({"type": "agent_settled", "aborted": True}) + "\n"
        )
        check("42-pi-stopreason-failure-and-codex-turn-failed-fail-closed",
              r42a.returncode == 4 and "stopReason=length" in r42a.stderr
              and r42b.returncode == 4 and "rate limit exceeded" in r42b.stderr
              and bool(pi_aborted_err and "aborted" in pi_aborted_err),
              f"r42a={r42a.returncode}/{r42a.stderr!r} r42b={r42b.returncode}/{r42b.stderr!r} ab={pi_aborted_err!r}")

        # 43. Mixed/custom JSON falls back to raw stdout; unhashable type / huge int cost never raise
        mixed_codex = "\n".join([
            json.dumps({"custom": "unrelated"}),
            json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}}),
        ]) + "\n"
        mc_txt, mc_u = rl_mod.parse_cli_output(mixed_codex)
        mc_v, _ = cp_mod.parse_verdict(mc_txt, mode="code")

        bare_result = json.dumps({"type": "result", "result": "VERDICT: ACCEPT | CAUSE: none"})
        br_txt, br_u = rl_mod.parse_cli_output(bare_result)
        br_v, _ = cp_mod.parse_verdict(br_txt, mode="code")

        custom_claude = json.dumps({"type": "result", "subtype": "database", "result": "VERDICT: ACCEPT | CAUSE: none", "usage": {"output_tokens": 2}})
        cc43_txt, cc43_u = rl_mod.parse_cli_output(custom_claude)
        cc43_v, _ = cp_mod.parse_verdict(cc43_txt, mode="code")

        custom_agy = json.dumps({"status": "SUCCESS", "response": "VERDICT: ACCEPT | CAUSE: none"})
        ca43_txt, ca43_u = rl_mod.parse_cli_output(custom_agy)
        ca43_v, _ = cp_mod.parse_verdict(ca43_txt, mode="code")

        custom_agy_pending = json.dumps({"status": "PENDING", "duration_seconds": 0.1, "response": "VERDICT: ACCEPT | CAUSE: none"})
        cap43_txt, cap43_u = rl_mod.parse_cli_output(custom_agy_pending)
        cap43_v, _ = cp_mod.parse_verdict(cap43_txt, mode="code")

        unhash_raw = json.dumps({"type": [], "result": "x"})
        uh_txt, uh_u = rl_mod.parse_cli_output(unhash_raw)
        huge_cost_raw = json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": "OK",
            "total_cost_usd": 10**400,
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0, "output_tokens": 5},
        })
        hc_txt, hc_u = rl_mod.parse_cli_output(huge_cost_raw)
        check("43-mixed-custom-json-and-unhashable-overflow-safe-fallback",
              (mc_txt, mc_u) == (mixed_codex, None) and mc_v is None
              and (br_txt, br_u) == (bare_result, None) and br_v is None
              and (cc43_txt, cc43_u) == (custom_claude, None) and cc43_v is None
              and (ca43_txt, ca43_u) == (custom_agy, None) and ca43_v is None
              and (cap43_txt, cap43_u) == (custom_agy_pending, None) and cap43_v is None
              and (uh_txt, uh_u) == (unhash_raw, None)
              and hc_txt == "OK" and hc_u is not None and hc_u["cost_usd"] is None and hc_u["total_tokens"] == 15,
              f"mc={(mc_u, mc_v)} br={(br_u, br_v)} cc43={(cc43_u, cc43_v)} ca43={(ca43_u, ca43_v)} cap43={(cap43_u, cap43_v)} uh={(uh_txt, uh_u)} hc={(hc_txt, hc_u)}")

        # 44. Pi text-block newline joining, interrupted turns, multi-cycle retries, and stale-ACCEPT prevention on empty/partial agent_end
        pi_blocks_ok = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant",
            "content": [
                {"type": "text", "text": "VERDICT: ACCEPT | CAUSE: none"},
                {"type": "text", "text": "Evidence checked."},
            ],
            "usage": {"input": 10, "cacheRead": 0, "cacheWrite": 0, "output": 5, "totalTokens": 15},
        }]})
        pb_txt, _ = rl_mod.parse_cli_output(pi_blocks_ok)
        pb_v, _ = cp_mod.parse_verdict(pb_txt, mode="code")

        pi_blocks_split = json.dumps({"type": "agent_end", "messages": [{
            "role": "assistant",
            "content": [
                {"type": "text", "text": "VERDICT: ACCEPT"},
                {"type": "text", "text": " | CAUSE: none"},
            ],
            "usage": {"input": 10, "cacheRead": 0, "cacheWrite": 0, "output": 5, "totalTokens": 15},
        }]})
        ps_txt, _ = rl_mod.parse_cli_output(pi_blocks_split)
        ps_v, _ = cp_mod.parse_verdict(ps_txt, mode="code")

        pi_ma = {"role": "assistant", "content": [{"type": "text", "text": "Part A"}], "usage": {"input": 100, "cacheRead": 0, "cacheWrite": 0, "output": 10, "totalTokens": 110, "cost": {"total": 0.01}}}
        pi_mb = {"role": "assistant", "content": [{"type": "text", "text": "Part B"}], "usage": {"input": 200, "cacheRead": 0, "cacheWrite": 0, "output": 20, "totalTokens": 220, "cost": {"total": 0.02}}}
        pi_interrupted = "\n".join([
            json.dumps({"type": "message_end", "message": pi_ma}),
            json.dumps({"type": "turn_end", "message": pi_ma, "toolResults": []}),
            json.dumps({"type": "message_end", "message": pi_mb}),
        ])
        pi_int_txt, pi_int_u = rl_mod.parse_cli_output(pi_interrupted)

        pi_retry = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_ma]}),
            json.dumps({"type": "agent_end", "messages": [pi_mb]}),
        ])
        pi_ret_txt, pi_ret_u = rl_mod.parse_cli_output(pi_retry)

        pi_accept_m = {"role": "assistant", "content": [{"type": "text", "text": "VERDICT: ACCEPT | CAUSE: none"}], "stopReason": "stop", "usage": {"input": 50, "cacheRead": 0, "cacheWrite": 0, "output": 5, "totalTokens": 55}}
        pi_err_m = {"role": "assistant", "content": [{"type": "text", "text": ""}], "stopReason": "error", "errorMessage": "provider crashed", "usage": {"input": 60, "cacheRead": 0, "cacheWrite": 0, "output": 0, "totalTokens": 60}}
        pi_stale_accept = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_accept_m]}),
            json.dumps({"type": "message_end", "message": pi_err_m}),
            json.dumps({"type": "agent_end", "messages": []}),
        ])
        pi_sa_txt, pi_sa_u, pi_sa_err = rl_mod._parse_cli_output_detail(pi_stale_accept)

        pi_partial_end = "\n".join([
            json.dumps({"type": "message_end", "message": pi_accept_m}),
            json.dumps({"type": "message_end", "message": pi_err_m}),
            json.dumps({"type": "agent_end", "messages": [pi_err_m]}),
        ])
        pi_pe_txt, pi_pe_u, pi_pe_err = rl_mod._parse_cli_output_detail(pi_partial_end)

        pi_overlap_summary = "\n".join([
            json.dumps({"type": "message_end", "message": pi_err_m}),
            json.dumps({"type": "agent_end", "messages": [pi_accept_m, pi_err_m]}),
        ])
        pi_os_txt, pi_os_u, pi_os_err = rl_mod._parse_cli_output_detail(pi_overlap_summary)

        pi_work_m = {"role": "assistant", "content": [{"type": "text", "text": "Working"}], "stopReason": "toolUse", "timestamp": 100, "usage": {"input": 8, "cacheRead": 0, "cacheWrite": 0, "output": 2, "totalTokens": 10}}
        pi_acc_ts = dict(pi_accept_m, timestamp=101)
        pi_err_ts = dict(pi_err_m, timestamp=102)
        pi_suffix_replay = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_work_m, pi_acc_ts]}),
            json.dumps({"type": "message_end", "message": pi_err_ts}),
            json.dumps({"type": "agent_end", "messages": [pi_acc_ts]}),
        ])
        pi_sr_txt, pi_sr_u, pi_sr_err = rl_mod._parse_cli_output_detail(pi_suffix_replay)

        pi_partial_ts = "\n".join([
            json.dumps({"type": "message_end", "message": pi_work_m}),
            json.dumps({"type": "message_end", "message": pi_acc_ts}),
            json.dumps({"type": "agent_end", "messages": [pi_work_m, pi_err_ts]}),
        ])
        pi_pts_txt, pi_pts_u, pi_pts_err = rl_mod._parse_cli_output_detail(pi_partial_ts)

        pi_disjoint_ts = "\n".join([
            json.dumps({"type": "message_end", "message": pi_work_m}),
            json.dumps({"type": "message_end", "message": pi_err_ts}),
            json.dumps({"type": "agent_end", "messages": [pi_acc_ts]}),
        ])
        pi_dts_txt, pi_dts_u, pi_dts_err = rl_mod._parse_cli_output_detail(pi_disjoint_ts)

        pi_tooluse_open_msg = "\n".join([
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "turn_start"}),
            json.dumps({"type": "message_start"}),
            json.dumps({"type": "message_end", "message": dict(pi_accept_m, stopReason="toolUse")}),
            json.dumps({"type": "turn_end", "message": dict(pi_accept_m, stopReason="toolUse"), "toolResults": []}),
            json.dumps({"type": "turn_start"}),
            json.dumps({"type": "message_start"}),
        ])
        pi_tu_txt, pi_tu_u, pi_tu_err = rl_mod._parse_cli_output_detail(pi_tooluse_open_msg)

        pi_open_agent = "\n".join([
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "turn_start"}),
            json.dumps({"type": "message_end", "message": pi_accept_m}),
            json.dumps({"type": "turn_end", "message": pi_accept_m, "toolResults": []}),
        ])
        pi_oa_txt, _, pi_oa_err = rl_mod._parse_cli_output_detail(pi_open_agent)

        pi_overlap_tools = "\n".join([
            json.dumps({"type": "tool_execution_start", "toolCallId": "a"}),
            json.dumps({"type": "tool_execution_start", "toolCallId": "b"}),
            json.dumps({"type": "tool_execution_end", "toolCallId": "a"}),
        ])
        pi_ot_txt, _, pi_ot_err = rl_mod._parse_cli_output_detail(pi_overlap_tools)

        pi_acc_100 = dict(pi_accept_m, timestamp=100)
        pi_tu_101 = dict(pi_work_m, stopReason="toolUse", timestamp=101)
        pi_summary_replay = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_tu_101]}),
            json.dumps({"type": "agent_end", "messages": [pi_acc_100, pi_tu_101]}),
        ])
        pi_srep_txt, pi_srep_u, pi_srep_err = rl_mod._parse_cli_output_detail(pi_summary_replay)

        pi_empty_final_cycle = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_accept_m]}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "agent_end", "messages": []}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        pi_efc_txt, pi_efc_u, pi_efc_err = rl_mod._parse_cli_output_detail(pi_empty_final_cycle)
        pi_efc_v, _ = cp_mod.parse_verdict(pi_efc_txt, "plan")

        pi_same_ts_a = {"role": "assistant", "content": [{"type": "text", "text": "VERDICT: ACCEPT | CAUSE: none"}], "stopReason": "stop", "timestamp": 200, "usage": {"input": 8, "cacheRead": 0, "cacheWrite": 0, "output": 2, "totalTokens": 10}}
        pi_same_ts_e = {"role": "assistant", "content": [{"type": "text", "text": ""}], "stopReason": "error", "errorMessage": "provider failed", "timestamp": 200, "usage": {"input": 5, "cacheRead": 0, "cacheWrite": 0, "output": 0, "totalTokens": 5}}
        pi_same_ts_cum = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_same_ts_a]}),
            json.dumps({"type": "agent_end", "messages": [pi_same_ts_a, pi_same_ts_e]}),
        ])
        pi_stc_txt, pi_stc_u, pi_stc_err = rl_mod._parse_cli_output_detail(pi_same_ts_cum)

        pi_csr_a = dict(pi_same_ts_a, timestamp=100)
        pi_csr_e = dict(pi_same_ts_e, timestamp=101)
        pi_cross_summary_msg = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_csr_e]}),
            json.dumps({"type": "message_end", "message": pi_csr_a}),
            json.dumps({"type": "agent_end", "messages": [pi_csr_a, pi_csr_e]}),
        ])
        pi_csm_txt, pi_csm_u, pi_csm_err = rl_mod._parse_cli_output_detail(pi_cross_summary_msg)

        pi_empty_after_interrupted = "\n".join([
            json.dumps({"type": "message_end", "message": pi_same_ts_a}),
            json.dumps({"type": "turn_end", "message": pi_same_ts_a, "toolResults": []}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "agent_end", "messages": []}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        pi_eai_txt, pi_eai_u, pi_eai_err = rl_mod._parse_cli_output_detail(pi_empty_after_interrupted)
        pi_eai_v, _ = cp_mod.parse_verdict(pi_eai_txt, "plan")

        pi_replay_stale_msg = "\n".join([
            json.dumps({"type": "agent_end", "messages": [pi_csr_a, pi_csr_e]}),
            json.dumps({"type": "message_end", "message": pi_csr_a}),
            json.dumps({"type": "agent_end", "messages": [pi_csr_e]}),
        ])
        pi_rsm_txt, pi_rsm_u, pi_rsm_err = rl_mod._parse_cli_output_detail(pi_replay_stale_msg)
        check("44-pi-text-block-newlines-retries-and-interrupted-turns",
              pb_txt == "VERDICT: ACCEPT | CAUSE: none\nEvidence checked." and pb_v == "ACCEPT"
              and ps_v is None
              and pi_int_txt == "Part B" and pi_int_u["total_tokens"] == 330 and pi_int_u["cost_usd"] == 0.03
              and pi_ret_txt == "Part B" and pi_ret_u["total_tokens"] == 330 and pi_ret_u["cost_usd"] == 0.03
              and pi_sa_txt == "" and pi_sa_u is not None and pi_sa_u["total_tokens"] == 115
              and bool(pi_sa_err and "stopReason=error" in pi_sa_err)
              and pi_pe_txt == "" and pi_pe_u is not None and pi_pe_u["total_tokens"] == 115
              and bool(pi_pe_err and "stopReason=error" in pi_pe_err)
              and pi_os_txt == "" and pi_os_u is not None and pi_os_u["total_tokens"] == 115
              and bool(pi_os_err and "stopReason=error" in pi_os_err)
              and pi_sr_txt == "" and pi_sr_u is not None and pi_sr_u["total_tokens"] == 125
              and bool(pi_sr_err and "stopReason=error" in pi_sr_err)
              and pi_pts_txt == "" and pi_pts_u is not None and pi_pts_u["total_tokens"] == 125
              and bool(pi_pts_err and "stopReason=error" in pi_pts_err)
              and pi_dts_txt == "" and pi_dts_u is not None and pi_dts_u["total_tokens"] == 125
              and bool(pi_dts_err and "stopReason=error" in pi_dts_err)
              and pi_tu_txt == "" and pi_tu_u is None and bool(pi_tu_err and "toolUse" in pi_tu_err)
              and pi_oa_txt == "" and bool(pi_oa_err and "incomplete stream" in pi_oa_err)
              and pi_ot_txt == "" and bool(pi_ot_err and "tool_execution_start" in pi_ot_err)
              and pi_srep_txt == "" and pi_srep_u is not None and pi_srep_u["total_tokens"] == 65
              and bool(pi_srep_err and "stopReason=toolUse" in pi_srep_err)
              and pi_efc_txt == "" and pi_efc_v is None and pi_efc_u is not None and pi_efc_u["total_tokens"] == 55 and pi_efc_err is None
              and pi_stc_txt == "" and pi_stc_u is not None and pi_stc_u["total_tokens"] == 15
              and bool(pi_stc_err and "stopReason=error" in pi_stc_err)
              and pi_csm_txt == "" and pi_csm_u is not None and pi_csm_u["total_tokens"] == 15
              and bool(pi_csm_err and "stopReason=error" in pi_csm_err)
              and pi_eai_txt == "" and pi_eai_v is None and pi_eai_u is not None and pi_eai_u["total_tokens"] == 10 and pi_eai_err is None
              and pi_rsm_txt == "" and pi_rsm_u is not None and pi_rsm_u["total_tokens"] == 15
              and bool(pi_rsm_err and "stopReason=error" in pi_rsm_err),
              f"pb={(pb_txt, pb_v)} ps_v={ps_v} int={(pi_int_txt, pi_int_u)} ret={(pi_ret_txt, pi_ret_u)} sa={(pi_sa_txt, pi_sa_u, pi_sa_err)} pe={(pi_pe_txt, pi_pe_u, pi_pe_err)} os={(pi_os_txt, pi_os_u, pi_os_err)} sr={(pi_sr_txt, pi_sr_u, pi_sr_err)} pts={(pi_pts_txt, pi_pts_u, pi_pts_err)} dts={(pi_dts_txt, pi_dts_u, pi_dts_err)} tu={(pi_tu_txt, pi_tu_u, pi_tu_err)} oa={(pi_oa_txt, pi_oa_err)} ot={(pi_ot_txt, pi_ot_err)} srep={(pi_srep_txt, pi_srep_u, pi_srep_err)} efc={(pi_efc_txt, pi_efc_v, pi_efc_u, pi_efc_err)} stc={(pi_stc_txt, pi_stc_u, pi_stc_err)} csm={(pi_csm_txt, pi_csm_u, pi_csm_err)} eai={(pi_eai_txt, pi_eai_v, pi_eai_u, pi_eai_err)} rsm={(pi_rsm_txt, pi_rsm_u, pi_rsm_err)}")

        # 45. Codex cumulative turn.completed (incl. stale null, interrupted/open turn, abbreviated turns, transient reconnect error), literal U+2028/U+2029, agy stream-json & incomplete stream & cost-only, claude verbose array
        codex_cum = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "th-1"}, ensure_ascii=False),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 90, "output_tokens": 10}}, ensure_ascii=False),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none\nLine with \u2028 and \u2029 seps"}}, ensure_ascii=False),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 140, "output_tokens": 20}}, ensure_ascii=False),
        ])
        has_literal_unicode_seps = ("\u2028" in codex_cum and "\u2029" in codex_cum)
        cc_txt, cc_u = rl_mod.parse_cli_output(codex_cum)

        codex_stale_null = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "th-2"}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 2}}),
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "OK"}}),
            json.dumps({"type": "turn.completed", "usage": None}),
        ])
        csn_txt, csn_u = rl_mod.parse_cli_output(codex_stale_null)

        codex_interrupted_turn = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "th-3"}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 8, "output_tokens": 2}}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}}),
            json.dumps({"type": "item.started", "item": {"id": "i3", "type": "command_execution", "status": "in_progress"}}),
        ])
        cit_txt, cit_u, cit_err = rl_mod._parse_cli_output_detail(codex_interrupted_turn)

        codex_abbreviated_eof = json.dumps({"type": "item.completed", "item": {"id": "i0", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}})
        _, cae_u, cae_err = rl_mod._parse_cli_output_detail(codex_abbreviated_eof)

        codex_abbrev_turn2_done = "\n".join([
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 10}}),
            json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "command_execution", "status": "completed"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 10}}),
        ])
        cat2_txt, cat2_u, cat2_err = rl_mod._parse_cli_output_detail(codex_abbrev_turn2_done)

        codex_abbrev_turn2_eof = "\n".join([
            json.dumps({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 10}}),
            json.dumps({"type": "item.completed", "item": {"id": "i2", "type": "command_execution", "status": "completed"}}),
        ])
        cat2e_txt, cat2e_u, cat2e_err = rl_mod._parse_cli_output_detail(codex_abbrev_turn2_eof)

        codex_reconnect_ok = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "th-4"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "error", "message": "Reconnecting... 1/5"}),
            json.dumps({"type": "item.completed", "item": {"id": "i3", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 10}}),
        ])
        cro_txt, cro_u, cro_err = rl_mod._parse_cli_output_detail(codex_reconnect_ok)

        codex_trailing_empty_err = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "th-5"}),
            json.dumps({"type": "turn.started"}),
            json.dumps({"type": "item.completed", "item": {"id": "i4", "type": "agent_message", "text": "VERDICT: ACCEPT | CAUSE: none"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 10}}),
            json.dumps({"type": "error", "message": ""}),
        ])
        _, _, ctee_err = rl_mod._parse_cli_output_detail(codex_trailing_empty_err)

        agy_stream = "\n".join([
            json.dumps({"event": "init", "conversation_id": "c-stream"}),
            json.dumps({"event": "step_update", "step_update": {"state": "DONE", "step_type": "agent_response"}}),
            json.dumps({"event": "result", "result": {
                "conversation_id": "c-stream", "status": "SUCCESS", "response": "VERDICT: ACCEPT | CAUSE: none\n",
                "duration_seconds": 5.1, "num_turns": 1,
                "usage": {"input_tokens": 2059, "output_tokens": 1615, "thinking_tokens": 1613, "cache_read_tokens": 14893, "total_tokens": 3674},
            }}),
        ])
        as_txt, as_u = rl_mod.parse_cli_output(agy_stream)

        agy_incomplete_stream = "\n".join([
            json.dumps({"event": "init", "conversation_id": "c-open"}),
            json.dumps({"event": "step_update", "step_update": {"state": "RUNNING", "step_type": "agent_response"}}),
        ])
        ais_txt, ais_u, ais_err = rl_mod._parse_cli_output_detail(agy_incomplete_stream)

        agy_custom_result = json.dumps({"event": "result", "result": {"rows": [1, 2]}})
        acr_txt, acr_u, acr_err = rl_mod._parse_cli_output_detail(agy_custom_result)

        agy_cost_only = json.dumps({"conversation_id": "c-cost", "status": "SUCCESS", "response": "OK", "cost_usd": 0.05})
        aco_txt, aco_u, aco_err = rl_mod._parse_cli_output_detail(agy_cost_only)

        claude_arr = json.dumps([
            {"type": "system", "subtype": "init", "session_id": "s-arr"},
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "OK"}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "VERDICT: ACCEPT | CAUSE: none", "total_cost_usd": 0.04, "usage": {"input_tokens": 50, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 0, "output_tokens": 5}},
        ])
        ca_txt, ca_u = rl_mod.parse_cli_output(claude_arr)
        check("45-codex-cumulative-turn-usage-and-u2028-plus-agy-stream-claude-array",
              has_literal_unicode_seps
              and cc_txt == "VERDICT: ACCEPT | CAUSE: none\nLine with \u2028 and \u2029 seps"
              and cc_u["input_tokens"] == 140 and cc_u["output_tokens"] == 20 and cc_u["total_tokens"] == 160
              and csn_txt == "OK" and csn_u is None
              and cit_txt == "VERDICT: ACCEPT | CAUSE: none" and cit_u is None and bool(cit_err and "incomplete turn" in cit_err)
              and cae_u is None and bool(cae_err and "incomplete turn" in cae_err)
              and cat2_txt == "" and cat2_u["total_tokens"] == 60 and cat2_err is None
              and cat2e_txt == "" and cat2e_u is None and bool(cat2e_err and "incomplete turn" in cat2e_err)
              and cro_txt == "VERDICT: ACCEPT | CAUSE: none" and cro_u["total_tokens"] == 50 and cro_err is None
              and bool(ctee_err and "codex error" in ctee_err)
              and as_txt == "VERDICT: ACCEPT | CAUSE: none\n"
              and as_u == {"input_tokens": 2059, "cached_input_tokens": 14893, "output_tokens": 1615, "reasoning_tokens": 1613, "total_tokens": 3674, "cost_usd": None, "source": "agy_json"}
              and ais_txt == "" and ais_u is None and bool(ais_err and "incomplete stream" in ais_err)
              and (acr_txt, acr_u, acr_err) == (agy_custom_result, None, None)
              and aco_txt == "OK" and aco_err is None
              and aco_u == {"input_tokens": None, "cached_input_tokens": None, "output_tokens": None, "reasoning_tokens": None, "total_tokens": None, "cost_usd": 0.05, "source": "agy_json"}
              and ca_txt == "VERDICT: ACCEPT | CAUSE: none"
              and ca_u["input_tokens"] == 60 and ca_u["total_tokens"] == 65 and ca_u["cost_usd"] == 0.04,
              f"lits={has_literal_unicode_seps} cc={(cc_txt, cc_u)} csn={(csn_txt, csn_u)} cit={(cit_txt, cit_u, cit_err)} cae={(cae_u, cae_err)} cat2={(cat2_txt, cat2_u, cat2_err)} cat2e={(cat2e_txt, cat2e_u, cat2e_err)} cro={(cro_txt, cro_u, cro_err)} ctee={ctee_err!r} as={(as_txt, as_u)} ais={(ais_txt, ais_u, ais_err)} acr={(acr_txt, acr_u, acr_err)} aco={(aco_txt, aco_u, aco_err)} ca={(ca_txt, ca_u)}")

        # 46. Missing/null input or cache components stay null, and Claude modelUsage rejects partial null models
        cl_partial = json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": "OK",
            "usage": {"cache_read_input_tokens": 20, "output_tokens": 7},
        })
        _, clp_u = rl_mod.parse_cli_output(cl_partial)

        cl_missing_cache = json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": "OK",
            "usage": {"input_tokens": 10, "cache_creation_input_tokens": 3, "output_tokens": 2},
        })
        _, clmc_u = rl_mod.parse_cli_output(cl_missing_cache)

        pi_partial = json.dumps({
            "type": "agent_end",
            "messages": [{"role": "assistant", "content": [{"type": "text", "text": "OK"}], "usage": {"cacheRead": 20, "output": 7}}],
        })
        _, pip_u = rl_mod.parse_cli_output(pi_partial)

        pi_missing_cache = json.dumps({
            "type": "agent_end",
            "messages": [{"role": "assistant", "content": [{"type": "text", "text": "OK"}], "usage": {"input": 10, "cacheWrite": 3, "output": 2}}],
        })
        _, pimc_u = rl_mod.parse_cli_output(pi_missing_cache)

        cl_model_only = json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": "OK",
            "modelUsage": {
                "sonnet": {"inputTokens": 100, "cacheReadInputTokens": 40, "cacheCreationInputTokens": 10, "outputTokens": 25, "thinkingTokens": 5, "costUSD": 0.02}
            },
        })
        _, clm_u = rl_mod.parse_cli_output(cl_model_only)

        cl_model_null = json.dumps({
            "type": "result", "subtype": "success", "is_error": False, "result": "OK",
            "modelUsage": {
                "sonnet": {"inputTokens": 100, "cacheReadInputTokens": 40, "cacheCreationInputTokens": 10, "outputTokens": 25, "costUSD": 0.02},
                "haiku": None,
            },
        })
        _, clmn_u = rl_mod.parse_cli_output(cl_model_null)
        check("46-missing-component-nullability-and-claude-modelusage-fallback",
              clp_u == {"input_tokens": None, "cached_input_tokens": 20, "output_tokens": 7, "reasoning_tokens": None, "total_tokens": None, "cost_usd": None, "source": "claude_json"}
              and clmc_u == {"input_tokens": None, "cached_input_tokens": None, "output_tokens": 2, "reasoning_tokens": None, "total_tokens": None, "cost_usd": None, "source": "claude_json"}
              and pip_u == {"input_tokens": None, "cached_input_tokens": 20, "output_tokens": 7, "reasoning_tokens": None, "total_tokens": None, "cost_usd": None, "source": "pi_json"}
              and pimc_u == {"input_tokens": None, "cached_input_tokens": None, "output_tokens": 2, "reasoning_tokens": None, "total_tokens": None, "cost_usd": None, "source": "pi_json"}
              and clm_u == {"input_tokens": 150, "cached_input_tokens": 40, "output_tokens": 25, "reasoning_tokens": 5, "total_tokens": 175, "cost_usd": 0.02, "source": "claude_json"}
              and clmn_u is None,
              f"clp={clp_u} clmc={clmc_u} pip={pip_u} pimc={pimc_u} clm={clm_u} clmn={clmn_u}")

        # 47. Partial coverage preserves null, labels subtotal, and huge finite costs never emit non-JSON Infinity
        mixed_invs = [
            {"phase": "phase1", "role": "planner", "usage": {"input_tokens": 80, "cached_input_tokens": 0, "output_tokens": 20, "reasoning_tokens": 0, "total_tokens": 100, "cost_usd": 0.05, "source": "claude_json"}},
            {"phase": "phase1", "role": "plan_review", "usage": None},
        ]
        sum47 = rl_mod._aggregate_usage_summary(mixed_invs)
        line47 = rl_mod._format_usage_line(sum47)

        huge_cost_invs = [
            {"phase": "phase1", "role": "planner", "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 5, "reasoning_tokens": 0, "total_tokens": 15, "cost_usd": 1e308, "source": "claude_json"}},
            {"phase": "phase1", "role": "plan_review", "usage": {"input_tokens": 10, "cached_input_tokens": 0, "output_tokens": 5, "reasoning_tokens": 0, "total_tokens": 15, "cost_usd": 1e308, "source": "claude_json"}},
        ]
        sum47_inf = rl_mod._aggregate_usage_summary(huge_cost_invs)
        strict_json_ok = True
        try:
            json.dumps(sum47_inf, allow_nan=False)
        except ValueError:
            strict_json_ok = False
        check("47-partial-coverage-preserves-null-and-labels-subtotal",
              sum47["overall"]["total_tokens"] is None and sum47["overall"]["cost_usd"] is None
              and sum47["phase1"]["total_tokens"] is None
              and sum47["roles"]["planner"]["total_tokens"] == 100 and sum47["roles"]["planner"]["cost_usd"] == 0.05
              and sum47["roles"]["plan_review"]["total_tokens"] is None
              and sum47["observed"]["overall"] == {"invocations": 2, "tokens_reported": 1, "total_tokens_known": 100, "cost_reported": 1, "cost_usd_known": 0.05}
              and "total=partial(100,1/2)" in line47 and "cost=partial($0.0500,1/2)" in line47
              and strict_json_ok and sum47_inf["overall"]["cost_usd"] is None
              and sum47_inf["observed"]["overall"]["cost_usd_known"] is None,
              f"sum47={sum47} line47={line47!r} inf_ok={strict_json_ok} sum47_inf={sum47_inf}")

        # 48. Retrying an initial planner failure (before current.json exists) preserves the failed attempt's recorded usage
        planner_fail_once = stubs / "planner-fail-once.py"
        _write_exe(planner_fail_once, """#!/usr/bin/env python3
import json, sys
from pathlib import Path
cnt_file = Path(sys.argv[1])
feat = sys.argv[2]
n = int(cnt_file.read_text()) + 1 if cnt_file.exists() else 1
cnt_file.write_text(str(n))
if n == 1:
    print(json.dumps({
        "conversation_id": "conv-fail-1", "status": "SUCCESS", "response": "failed attempt",
        "duration_seconds": 1.0, "num_turns": 1,
        "usage": {"input_tokens": 1000, "output_tokens": 100, "thinking_tokens": 50, "cache_read_tokens": 0, "total_tokens": 1100},
    }))
    sys.stderr.write("transient planner error\\n")
    sys.exit(1)
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: agy-frontier\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec="recovered"),
    encoding="utf-8",
)
print(json.dumps({
    "conversation_id": "conv-ok-2", "status": "SUCCESS", "response": "authored plan",
    "duration_seconds": 2.0, "num_turns": 1,
    "usage": {"input_tokens": 2000, "output_tokens": 200, "thinking_tokens": 80, "cache_read_tokens": 0, "total_tokens": 2200},
}))
""")
        w48 = _mk_fresh_repo(root, "t48", git_env=git_env)
        q48 = root / "q48.txt"
        q48.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c48 = _mk_config(
            root, "t48",
            [str(impl_pi), str(root / "impl48"), "{prompt}"],
            [str(rev_codex), str(q48)],
            planner_cmd=[str(planner_fail_once), str(root / "plan48"), FEATURE, "{prompt}"],
            planner_model="agy-frontier", impl_model="pi-impl", rev_model="codex-rev",
        )
        r48a = _run("run", "--repo", str(w48), "--feature", FEATURE, "--idea", "Retry initial failure", "--config", str(c48), env=git_env)
        r48b = _run("run", "--repo", str(w48), "--feature", FEATURE, "--idea", "Retry initial failure", "--config", str(c48), env=git_env)
        st48 = json.loads(_run("status", "--repo", str(w48), "--feature", FEATURE, "--json", env=git_env).stdout)
        us48 = st48.get("usage_summary") or {}
        invs48 = st48.get("invocations") or []
        check("48-initial-planner-failure-retry-preserves-recorded-usage",
              r48a.returncode == 4 and r48b.returncode == 0
              and len(invs48) == 5 and invs48[0].get("rc") == 1 and invs48[0].get("role") == "planner"
              and us48.get("roles", {}).get("planner", {}).get("total_tokens") == 3300
              and us48.get("phase1", {}).get("total_tokens") == 13350
              and us48.get("phase2", {}).get("total_tokens") == 15290
              and us48.get("overall", {}).get("total_tokens") == 28640,
              f"r48a={r48a.returncode} r48b={r48b.returncode}/{r48b.stderr} invs={len(invs48)} us48={us48}")

        # 49. Repeating completed `run --background` preserves usage history (even after current.json moves to another done feature);
        #     SIGTERM during initial planner is tracked in retry coverage
        cur37_p = w37 / ".pipeline" / "current.json"
        cur37_obj = json.loads(cur37_p.read_text(encoding="utf-8"))
        cur37_obj["feature"] = "other-done-feat"
        cur37_obj["stage"] = "done"
        cur37_p.write_text(json.dumps(cur37_obj, indent=2) + "\n", encoding="utf-8")
        _git(w37, "add", str(cur37_p), env=git_env)
        _git(w37, "commit", "--quiet", "-m", "mark another feature done", env=git_env)

        r49_bg = _run("run", "--repo", str(w37), "--feature", FEATURE, "--idea", "Repeat completed bg", "--config", str(c37), "--background", env=git_env)
        st49a = {}
        for _ in range(100):
            r49_st = _run("status", "--repo", str(w37), "--feature", FEATURE, "--json", env=git_env)
            if r49_st.returncode == 0:
                st49a = json.loads(r49_st.stdout)
                if not st49a.get("alive") and st49a.get("status") not in ("starting", "running"):
                    break
            time.sleep(0.05)

        w49b = _mk_fresh_repo(root, "t49b", git_env=git_env)
        pid49b = root / "planner49b.pid"
        q49b = root / "q49b.txt"
        q49b.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        planner_stop_then_ok = stubs / "planner-stop-then-ok.py"
        _write_exe(planner_stop_then_ok, """#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
pid_file, cnt_file, feat = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
n = int(cnt_file.read_text()) + 1 if cnt_file.exists() else 1
cnt_file.write_text(str(n))
if n == 1:
    pid_file.write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(30)
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: agy-frontier\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec="after stop"),
    encoding="utf-8",
)
print(json.dumps({
    "conversation_id": "conv-after-stop", "status": "SUCCESS", "response": "authored plan",
    "duration_seconds": 1.5, "num_turns": 1,
    "usage": {"input_tokens": 1000, "output_tokens": 200, "thinking_tokens": 50, "cache_read_tokens": 0, "total_tokens": 1200},
}))
""")
        c49b = _mk_config(
            root, "t49b",
            [str(impl_pi), str(root / "impl49b"), "{prompt}"],
            [str(rev_codex), str(q49b)],
            planner_cmd=[str(planner_stop_then_ok), str(pid49b), str(root / "plan49b"), FEATURE, "{prompt}"],
            planner_model="agy-frontier", impl_model="pi-impl", rev_model="codex-rev",
        )
        r49b_bg = _run("run", "--repo", str(w49b), "--feature", FEATURE, "--idea", "Stop initial planner", "--config", str(c49b), "--background", env=git_env)
        for _ in range(60):
            if pid49b.is_file():
                break
            time.sleep(0.05)
        r49b_stop = _run("stop", "--repo", str(w49b), "--feature", FEATURE, env=git_env)
        r49b_retry = _run("run", "--repo", str(w49b), "--feature", FEATURE, "--idea", "Stop initial planner", "--config", str(c49b), env=git_env)
        st49b = json.loads(_run("status", "--repo", str(w49b), "--feature", FEATURE, "--json", env=git_env).stdout)
        us49b = st49b.get("usage_summary") or {}
        invs49b = st49b.get("invocations") or []
        check("49-repeat-completed-run-background-preserves-usage-and-sigterm-planner-tracked",
              r49_bg.returncode == 0 and st49a.get("status") == "accept"
              and len(st49a.get("invocations") or []) == 8
              and (st49a.get("usage_summary") or {}).get("overall", {}).get("total_tokens") == 86574
              and r49b_bg.returncode == 0 and r49b_stop.returncode == 0 and r49b_retry.returncode == 0
              and len(invs49b) == 5 and invs49b[0].get("role") == "planner" and invs49b[0].get("usage") is None
              and us49b.get("roles", {}).get("planner", {}).get("total_tokens") is None
              and us49b.get("observed", {}).get("roles", {}).get("planner", {}).get("invocations") == 2
              and us49b.get("observed", {}).get("roles", {}).get("planner", {}).get("tokens_reported") == 1
              and us49b.get("observed", {}).get("roles", {}).get("planner", {}).get("total_tokens_known") == 1200,
              f"r49_bg={r49_bg.returncode} st49a={st49a.get('usage_summary')} r49b={(r49b_bg.returncode, r49b_stop.returncode, r49b_retry.returncode)} invs49b={invs49b} us49b={us49b}")

        # 50. T1: stop immediately after Round 1 Step 4 rejects. The second implementer
        # interrupts the runner before committing, leaving review→impl · failed as the physical tail.
        rev_reject_then_fail = stubs / "rev-reject-then-fail.py"
        _write_exe(rev_reject_then_fail, """#!/usr/bin/env python3
import sys
from pathlib import Path
_ = sys.stdin.read()
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
if n == 1:
    print("VERDICT: REJECT | CAUSE: impl_bug")
    print("Try another round.")
else:
    sys.stderr.write("unexpected additional reviewer call\\n")
    sys.exit(1)
""")
        impl_stop_after_reject = stubs / "impl-stop-after-reject.py"
        _write_exe(impl_stop_after_reject, """#!/usr/bin/env python3
import os, signal, subprocess, sys, time
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
if n > 1:
    os.kill(os.getppid(), signal.SIGTERM)
    time.sleep(1)
    sys.exit(1)
Path("delivered.txt").write_text("round 1\\n")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "impl round 1"], check=True)
print("## Assumptions\\n- none")
""")

        def _state_path(work):
            common = Path(_git(work, "rev-parse", "--path-format=absolute", "--git-common-dir", env=git_env))
            return common / "pipeline-runs" / FEATURE / "state.json"

        def _write_state(work, obj):
            path = _state_path(work)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
            return path

        w50 = _mk_fixture(root, "t50", stage="review", tail_trans="review→impl · failed",
                          planner_model="planner-root", git_env=git_env)
        _write_state(w50, {"status": "error", "feature": FEATURE, "exit_code": 4, "invocations": []})
        rev50_count = root / "rev50-count"
        impl50_initial_count = root / "impl50-initial"
        c50_initial = _mk_config(
            root, "t50-initial", [str(impl_stop_after_reject), str(impl50_initial_count), "{prompt}"],
            [str(rev_reject_then_fail), str(rev50_count)],
            planner_cmd=[str(impl_ok), str(root / "planner50-unused"), "{prompt}"],
            planner_model="planner-root", impl_model="impl-alpha", rev_model="rev-beta",
        )
        r50_initial = _run("phase2", "--repo", str(w50), "--config", str(c50_initial), env=git_env)
        tail50 = rl_mod._read_journal_tail_strict(w50 / ".pipeline" / FEATURE / "journal.md")[1]
        state50 = json.loads(_state_path(w50).read_text())
        state50["invocations"].insert(0, None)  # malformed entries must not hide later valid contributors
        _write_state(w50, state50)
        c50_collision = _mk_config(
            root, "t50-collision", [str(impl_ok), str(root / "impl50-blocked"), "{prompt}"],
            [str(rev_reject_then_fail), str(rev50_count)],
            planner_cmd=[str(impl_ok), str(root / "planner50-unused"), "{prompt}"],
            planner_model="planner-root", impl_model="impl-beta", rev_model="IMPL-ALPHA",
        )
        r50_resume = _run("resume", "--repo", str(w50), "--feature", FEATURE, "--config", str(c50_collision), env=git_env)
        r50_bg = _run("resume", "--repo", str(w50), "--feature", FEATURE, "--config", str(c50_collision), "--background", env=git_env)
        r50_phase2 = _run("phase2", "--repo", str(w50), "--config", str(c50_collision), env=git_env)
        blocked50 = (r50_resume, r50_bg, r50_phase2)
        rev50_calls = rev50_count.read_text() if rev50_count.exists() else "0"
        impl50_blocked_count = root / "impl50-blocked"
        check("50-t1-cross-resume-impl-reviewer-collision-all-entrypoints-mixed-history",
              r50_initial.returncode in (-15, 143) and rev50_calls == "1"
              and impl50_initial_count.read_text() == "2" and tail50 == "review→impl · failed"
              and all(r.returncode == 4 and "model-separation" in r.stderr
                      and "impl" in r.stderr and "impl-alpha" in r.stderr for r in blocked50)
              and "RUN_STARTED" not in r50_bg.stdout and rev50_calls == "1"
              and not impl50_blocked_count.exists(),
              f"initial={r50_initial.returncode}/{r50_initial.stderr} tail={tail50} calls={rev50_calls} "
              f"impl_calls={impl50_initial_count.read_text() if impl50_initial_count.exists() else None} "
              f"blocked={[(r.returncode, r.stdout, r.stderr) for r in blocked50]}")

        # 51. T2: historical planner collisions block review-plan and resume --answer before any commit/CLI.
        w51a = _mk_fixture(root, "t51a", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        _write_state(w51a, {"status": "error", "feature": FEATURE, "exit_code": 4,
                            "invocations": [{"role": "planner", "model_id": "planner-old"}]})
        q51a = root / "q51a.txt"
        q51a.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c51a = _mk_config(root, "t51a", [str(impl_ok), str(root / "impl51a"), "{prompt}"],
                          [str(rev_queue), str(q51a)], rev_model="PLANNER-OLD")
        r51a = _run("review-plan", "--repo", str(w51a), "--config", str(c51a), env=git_env)

        w51b = _mk_fixture(root, "t51b", stage="blocked", tail_trans="plan→human · blocked",
                           pin_approved_blob=False, planner_model="frontier-a", git_env=git_env)
        _write_state(w51b, {"status": "needs_human", "feature": FEATURE, "exit_code": 3})
        head51b = _git(w51b, "rev-parse", "HEAD", env=git_env)
        q51b = root / "q51b.txt"
        q51b.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c51b = _mk_config(
            root, "t51b", [str(impl_ok), str(root / "impl51b"), "{prompt}"],
            [str(rev_queue), str(q51b)], planner_cmd=[str(impl_ok), str(root / "planner51b-unused"), "{prompt}"],
            planner_model="planner-live", impl_model="cheap-c", rev_model="FRONTIER-A",
        )
        r51b = _run("resume", "--repo", str(w51b), "--feature", FEATURE, "--answer", "Use JSON",
                    "--config", str(c51b), env=git_env)
        check("51-t2-historical-planner-collision-review-plan-and-answer-precommit",
              r51a.returncode == 4 and "model-separation" in r51a.stderr
              and "planner" in r51a.stderr and "planner-old" in r51a.stderr
              and q51a.read_text() == "VERDICT: ACCEPT | CAUSE: none\n"
              and r51b.returncode == 4 and "model-separation" in r51b.stderr
              and "planner" in r51b.stderr and "frontier-a" in r51b.stderr
              and _git(w51b, "rev-parse", "HEAD", env=git_env) == head51b
              and not (w51b / ".pipeline" / FEATURE / "human-answers.md").exists()
              and q51b.read_text() == "VERDICT: ACCEPT | CAUSE: none\n",
              f"r51a={r51a.returncode}/{r51a.stderr} r51b={r51b.returncode}/{r51b.stderr}")

        # 52. T3a: historical impl collisions block review-plan and history-preserving run retries.
        planner_frontier = stubs / "planner-frontier.py"
        _write_exe(planner_frontier, """#!/usr/bin/env python3
import sys
from pathlib import Path
feat = sys.argv[1]
p = Path(".pipeline") / feat / "plan.md"
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(
    f"---\\nfeature: {feat}\\nplanner_model: frontier-a\\nverify:\\n  - \\"test -f delivered.txt\\"\\nforbid-paths: []\\n---\\n"
    + PLAN_BODY.format(spec="Create delivered.txt"),
    encoding="utf-8",
)
print("Plan authored.")
""")
        w52 = _mk_fixture(root, "t52", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        _write_state(w52, {"status": "error", "feature": FEATURE, "exit_code": 4,
                           "invocations": [{"role": "impl", "model_id": "impl-old", "rc": 1}]})
        q52 = root / "q52.txt"
        q52.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c52 = _mk_config(
            root, "t52", [str(impl_ok), str(root / "impl52"), "{prompt}"],
            [str(rev_queue), str(q52)], planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="IMPL-OLD",
        )
        r52_review = _run("review-plan", "--repo", str(w52), "--config", str(c52), env=git_env)
        r52_run = _run("run", "--repo", str(w52), "--feature", FEATURE, "--config", str(c52), env=git_env)
        r52_bg = _run("run", "--repo", str(w52), "--feature", FEATURE, "--config", str(c52), "--background", env=git_env)
        check("52-t3-review-plan-and-history-preserving-run-retry-collision",
              all(r.returncode == 4 and "model-separation" in r.stderr
                  and "impl" in r.stderr and "impl-old" in r.stderr for r in (r52_review, r52_run, r52_bg))
              and "RUN_STARTED" not in r52_bg.stdout
              and q52.read_text() == "VERDICT: ACCEPT | CAUSE: none\n",
              f"results={[(r.returncode, r.stdout, r.stderr) for r in (r52_review, r52_run, r52_bg)]}")

        # 53. T3b: the paired genuinely-fresh run resets accepted stale history and proceeds.
        w53 = _mk_fresh_repo(root, "t53", git_env=git_env)
        _write_state(w53, {"status": "accept", "feature": FEATURE, "exit_code": 0,
                           "step": "review", "invocations": [{"role": "impl", "model_id": "impl-old"}]})
        q53 = root / "q53.txt"
        q53.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c53 = _mk_config(
            root, "t53", [str(impl_ok), str(root / "impl53"), "{prompt}"],
            [str(rev_queue), str(q53)], planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="IMPL-OLD",
        )
        r53 = _run("run", "--repo", str(w53), "--feature", FEATURE, "--idea", "fresh reset",
                   "--config", str(c53), env=git_env)
        inv53 = json.loads(_state_path(w53).read_text()).get("invocations", [])

        w53b = _mk_fresh_repo(root, "t53b", git_env=git_env)
        _write_state(w53b, {"status": "error", "feature": "another-feature", "exit_code": 4,
                            "invocations": [{"role": "impl", "model_id": "impl-old"}]})
        q53.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        r53b = _run("run", "--repo", str(w53b), "--feature", FEATURE, "--idea", "fresh other-feature reset",
                    "--config", str(c53), env=git_env)
        inv53b = json.loads(_state_path(w53b).read_text()).get("invocations", [])
        check("53-t3-fresh-run-resets-accepted-or-other-feature-stale-history",
              r53.returncode == 0 and "PHASE2 ACCEPT" in r53.stdout
              and len(inv53) == 4 and all(i.get("model_id") != "impl-old" for i in inv53)
              and r53b.returncode == 0 and len(inv53b) == 4
              and all(i.get("model_id") != "impl-old" for i in inv53b),
              f"r53={r53.returncode}/{r53.stderr} inv={inv53} "
              f"r53b={r53b.returncode}/{r53b.stderr} inv53b={inv53b}")

        # 54. T4: the non-colliding swap must execute a fresh Step 3 and Step 4, not skip rework.
        q54 = root / "q54.txt"
        q54.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        impl54_count = root / "impl54"
        impl54_count.write_text("1", encoding="utf-8")  # next stub call writes distinct round-2 content
        c54 = _mk_config(
            root, "t54", [str(impl_ok), str(impl54_count), "{prompt}"],
            [str(rev_queue), str(q54)], planner_cmd=[str(impl_ok), str(root / "planner54-unused"), "{prompt}"],
            planner_model="planner-root", impl_model="impl-gamma", rev_model="rev-delta",
        )
        r54 = _run("resume", "--repo", str(w50), "--feature", FEATURE, "--config", str(c54), env=git_env)
        state54 = json.loads(_state_path(w50).read_text())
        inv54 = state54.get("invocations") or []
        check("54-t4-non-colliding-resume-quota-swap-succeeds",
              r54.returncode == 0 and "PHASE2 ACCEPT" in r54.stdout and q54.read_text() == ""
              and impl54_count.read_text() == "2"
              and any(isinstance(i, dict) and i.get("role") == "impl" and i.get("model_id") == "impl-gamma" and i.get("rc") == 0 for i in inv54)
              and any(isinstance(i, dict) and i.get("role") == "review" and i.get("model_id") == "rev-delta" and i.get("rc") == 0 for i in inv54)
              and state54.get("status") == "accept" and state54.get("step_started_at"),
              f"r54={r54.returncode}/{r54.stderr} impl_calls={impl54_count.read_text() if impl54_count.exists() else None} "
              f"state={state54}")

        # 55. T6a: stopped legacy state has null heartbeat fields; legacy review-plan/phase2 still run.
        w55 = _mk_fixture(root, "t55", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        state55_path = _write_state(w55, {"status": "accept", "feature": FEATURE, "step": "review", "exit_code": 0})
        log55 = state55_path.parent / "run.log"
        log55.write_text("legacy log\n", encoding="utf-8")
        os.utime(log55, (time.time() - 60, time.time() - 60))
        s55j = _run("status", "--repo", str(w55), "--feature", FEATURE, "--json", env=git_env)
        s55h = _run("status", "--repo", str(w55), "--feature", FEATURE, env=git_env)
        obj55 = json.loads(s55j.stdout) if s55j.returncode == 0 else {}
        q55 = root / "q55.txt"
        q55.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c55 = _mk_config(root, "t55", [str(impl_ok), str(root / "impl55"), "{prompt}"],
                         [str(rev_queue), str(q55)])
        r55_review = _run("review-plan", "--repo", str(w55), "--config", str(c55), env=git_env)
        r55_phase2 = _run("phase2", "--repo", str(w55), "--config", str(c55), env=git_env)
        status55_line = s55h.stdout.splitlines()[0] if s55h.stdout else ""
        check("55-t6-stopped-legacy-state-null-heartbeat-and-compatible-commands",
              s55j.returncode == 0 and s55h.returncode == 0 and obj55.get("alive") is False
              and "step_elapsed_s" in obj55 and obj55["step_elapsed_s"] is None
              and "log_idle_s" in obj55 and obj55["log_idle_s"] is None
              and obj55.get("invocations") == [] and "elapsed=" not in status55_line and "idle=" not in status55_line
              and r55_review.returncode == 0 and r55_phase2.returncode == 0,
              f"obj={obj55} human={s55h.stdout!r} review={r55_review.returncode}/{r55_review.stderr} "
              f"phase2={r55_phase2.returncode}/{r55_phase2.stderr}")

        # 56. T6b: live legacy state without step_started_at reports only log idle time.
        w56 = _mk_fresh_repo(root, "t56", git_env=git_env)
        state56_path = _write_state(w56, {"status": "running", "feature": FEATURE, "step": "plan", "pid": os.getpid()})
        log56 = state56_path.parent / "run.log"
        log56.write_text("live legacy log\n", encoding="utf-8")
        os.utime(log56, (time.time() - 45, time.time() - 45))
        s56j = _run("status", "--repo", str(w56), "--feature", FEATURE, "--json", env=git_env)
        s56h = _run("status", "--repo", str(w56), "--feature", FEATURE, env=git_env)
        obj56 = json.loads(s56j.stdout) if s56j.returncode == 0 else {}
        line56 = s56h.stdout.splitlines()[0] if s56h.stdout else ""
        check("56-t6-live-legacy-state-reports-only-log-idle",
              obj56.get("alive") is True and obj56.get("status") == "running"
              and "step_elapsed_s" in obj56 and obj56["step_elapsed_s"] is None
              and isinstance(obj56.get("log_idle_s"), int)
              and obj56.get("log_idle_s") >= 0 and obj56.get("invocations") == []
              and " idle=" in line56 and " elapsed=" not in line56,
              f"obj={obj56} human={s56h.stdout!r}")

        # 57. T7: step transitions refresh timestamps while invocation/pid/terminal writes preserve them.
        heartbeat_dir = root / "heartbeat-state"
        original_utc_now = rl_mod._utc_now
        try:
            def _state_at(ts, **fields):
                rl_mod._utc_now = lambda: ts
                rl_mod._update_run_state(heartbeat_dir, **fields)
                return json.loads((heartbeat_dir / "state.json").read_text())

            h0 = _state_at("2026-01-01T00:00:00Z", status="running", step="")
            h0_pid = _state_at("2026-01-01T00:00:01Z", pid=1234)
            h1 = _state_at("2026-01-01T00:01:00Z", step="plan")
            h2 = _state_at("2026-01-01T00:02:00Z", step="plan-review")
            h3 = _state_at("2026-01-01T00:03:00Z", step="impl")
            h3_usage = _state_at("2026-01-01T00:03:30Z", invocations=[{"role": "impl", "model_id": "cheap-c"}])
            h4 = _state_at("2026-01-01T00:04:00Z", step="verify")
            h5 = _state_at("2026-01-01T00:05:00Z", step="review")
            h5_done = _state_at("2026-01-01T00:06:00Z", status="accept", exit_code=0)
            # Restarting the same step must still refresh the timestamp on non-running -> running.
            h6 = _state_at("2026-01-01T00:07:00Z", status="running", step="review")
        finally:
            rl_mod._utc_now = original_utc_now
        check("57-t7-step-started-at-transitions-and-non-step-preservation",
              h0.get("step_started_at") == "2026-01-01T00:00:00Z"
              and h0_pid.get("step_started_at") == h0["step_started_at"]
              and [h1.get("step_started_at"), h2.get("step_started_at"), h3.get("step_started_at"),
                   h4.get("step_started_at"), h5.get("step_started_at")] == [
                       "2026-01-01T00:01:00Z", "2026-01-01T00:02:00Z", "2026-01-01T00:03:00Z",
                       "2026-01-01T00:04:00Z", "2026-01-01T00:05:00Z"]
              and h3_usage.get("step_started_at") == h3["step_started_at"]
              and h5_done.get("step_started_at") == h5["step_started_at"]
              and h6.get("step_started_at") == "2026-01-01T00:07:00Z",
              f"states={[h0, h0_pid, h1, h2, h3, h3_usage, h4, h5, h5_done, h6]}")

        # 58. T8: backdated live step/log timestamps produce deterministic increasing elapsed metrics.
        state56 = json.loads(state56_path.read_text())
        state56["step_started_at"] = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 120))
        state56_path.write_text(json.dumps(state56), encoding="utf-8")
        os.utime(log56, (time.time() - 90, time.time() - 90))
        s58a = json.loads(_run("status", "--repo", str(w56), "--feature", FEATURE, "--json", env=git_env).stdout)
        h58a = _run("status", "--repo", str(w56), "--feature", FEATURE, env=git_env).stdout.splitlines()[0]
        state56["step_started_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 240))
        state56_path.write_text(json.dumps(state56), encoding="utf-8")
        os.utime(log56, (time.time() - 180, time.time() - 180))
        s58b = json.loads(_run("status", "--repo", str(w56), "--feature", FEATURE, "--json", env=git_env).stdout)
        h58b = _run("status", "--repo", str(w56), "--feature", FEATURE, env=git_env).stdout.splitlines()[0]
        check("58-t8-live-json-human-heartbeat-and-deterministic-backdating",
              all(isinstance(s.get("step_elapsed_s"), int) and isinstance(s.get("log_idle_s"), int)
                  and s.get("step_elapsed_s") >= 0 and s.get("log_idle_s") >= 0 for s in (s58a, s58b))
              and s58b["step_elapsed_s"] > s58a["step_elapsed_s"]
              and s58b["log_idle_s"] > s58a["log_idle_s"]
              and " elapsed=" in h58a and " idle=" in h58a and " elapsed=" in h58b and " idle=" in h58b,
              f"a={s58a}/{h58a!r} b={s58b}/{h58b!r}")

        # 59. T9: a live run with no run.log keeps elapsed but cleanly omits idle.
        w59 = _mk_fresh_repo(root, "t59", git_env=git_env)
        _write_state(w59, {
            "status": "running", "feature": FEATURE, "step": "impl", "pid": os.getpid(),
            "step_started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 30)),
        })
        s59j = _run("status", "--repo", str(w59), "--feature", FEATURE, "--json", env=git_env)
        s59h = _run("status", "--repo", str(w59), "--feature", FEATURE, env=git_env)
        obj59 = json.loads(s59j.stdout) if s59j.returncode == 0 else {}
        line59 = s59h.stdout.splitlines()[0] if s59h.stdout else ""
        check("59-t9-live-missing-log-omits-idle-cleanly",
              obj59.get("alive") is True and isinstance(obj59.get("step_elapsed_s"), int)
              and obj59.get("step_elapsed_s") >= 0
              and "log_idle_s" in obj59 and obj59["log_idle_s"] is None
              and " elapsed=" in line59 and " idle=" not in line59,
              f"obj={obj59} human={s59h.stdout!r}")

        # 60. T10: every stopped/completed state suppresses both metrics and human suffixes.
        results60 = []
        for terminal_status in ("accept", "blocked", "error", "stopped_by_user"):
            _write_state(w55, {
                "status": terminal_status, "feature": FEATURE, "step": "review", "exit_code": 0,
                "step_started_at": "2020-01-01T00:00:00Z",
            })
            rj = _run("status", "--repo", str(w55), "--feature", FEATURE, "--json", env=git_env)
            rh = _run("status", "--repo", str(w55), "--feature", FEATURE, env=git_env)
            obj = json.loads(rj.stdout) if rj.returncode == 0 else {}
            line = rh.stdout.splitlines()[0] if rh.stdout else ""
            results60.append(
                obj.get("alive") is False
                and "step_elapsed_s" in obj and obj["step_elapsed_s"] is None
                and "log_idle_s" in obj and obj["log_idle_s"] is None
                and "elapsed=" not in line and "idle=" not in line
            )
        check("60-t10-completed-stopped-heartbeat-null-and-legacy-human-status", all(results60),
              f"results={results60}")

        # 61. Review regression: foreign-feature invocations and usage reset together, while
        # newly-recorded target-feature contributors remain visible to subsequent guards.
        direct61_dir = root / "t61-direct-state"
        direct61_dir.mkdir()
        (direct61_dir / "state.json").write_text(json.dumps({
            "feature": "foreign-feature", "status": "error",
            "invocations": [{"role": "impl", "model_id": "foreign-impl"}],
            "usage_summary": {"invocations": 99},
        }), encoding="utf-8")
        idx61 = rl_mod._start_invocation_usage(
            direct61_dir, "phase2", "impl", "impl-alpha", feature=FEATURE,
        )
        direct61 = json.loads((direct61_dir / "state.json").read_text())
        direct61_err = io.StringIO()
        direct61_rc = 0
        try:
            with contextlib.redirect_stderr(direct61_err):
                rl_mod._check_historical_model_separation(
                    "IMPL-ALPHA", direct61, FEATURE, contributors=(("impl", "impl-beta"),),
                )
        except SystemExit as exc:
            direct61_rc = exc.code

        w61 = _mk_fixture(root, "t61", git_env=git_env)
        _write_state(w61, {
            "feature": "foreign-feature", "status": "error", "exit_code": 4,
            "invocations": [{"role": "impl", "model_id": "foreign-reviewer"}],
            "usage_summary": {"invocations": 99},
        })
        q61 = root / "q61.txt"
        q61.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c61 = _mk_config(
            root, "t61", [str(impl_ok), str(root / "impl61"), "{prompt}"],
            [str(rev_queue), str(q61)], impl_model="impl-alpha", rev_model="FOREIGN-REVIEWER",
        )
        r61 = _run("phase2", "--repo", str(w61), "--config", str(c61), env=git_env)
        state61 = json.loads(_state_path(w61).read_text())
        inv61 = state61.get("invocations") or []

        w61b = _mk_fixture(root, "t61b", tail_trans="plan→plan-review · completed",
                           pin_approved_blob=False, git_env=git_env)
        _write_state(w61b, {
            "feature": "foreign-feature", "status": "error", "exit_code": 4,
            "invocations": [{"role": "impl", "model_id": "foreign-reviewer"}],
            "usage_summary": {"invocations": 99},
        })
        q61b = root / "q61b.txt"
        q61b.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c61b = _mk_config(
            root, "t61b", [str(impl_ok), str(root / "impl61b"), "{prompt}"],
            [str(rev_queue), str(q61b)], planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="FOREIGN-REVIEWER",
        )
        r61b = _run("run", "--repo", str(w61b), "--feature", FEATURE,
                    "--config", str(c61b), env=git_env)
        state61b = json.loads(_state_path(w61b).read_text())
        inv61b = state61b.get("invocations") or []
        check("61-foreign-feature-history-resets-without-hiding-new-contributors",
              idx61 == 0 and direct61.get("feature") == FEATURE
              and [(i.get("role"), i.get("model_id")) for i in direct61.get("invocations", [])] == [("impl", "impl-alpha")]
              and (direct61.get("usage_summary") or {}).get("invocations") == 1
              and direct61_rc == 4 and "model-separation" in direct61_err.getvalue()
              and "impl-alpha" in direct61_err.getvalue()
              and r61.returncode == 0 and state61.get("feature") == FEATURE
              and [i.get("role") for i in inv61] == ["impl", "review"]
              and (state61.get("usage_summary") or {}).get("invocations") == 2
              and r61b.returncode == 0 and "PHASE2 ACCEPT" in r61b.stdout
              and state61b.get("feature") == FEATURE
              and [i.get("role") for i in inv61b] == ["plan_review", "impl", "review"]
              and (state61b.get("usage_summary") or {}).get("invocations") == 3,
              f"direct={direct61} guard={direct61_rc}/{direct61_err.getvalue()!r} "
              f"phase2={r61.returncode}/{r61.stderr} state={state61} "
              f"run={r61b.returncode}/{r61b.stderr} state61b={state61b}")

        # 62. Review regression: a fresh foreground attempt must clear the previous run's
        # successful exit_code before Step 1, so an interrupted planner remains retry history.
        planner_interrupt = stubs / "planner-interrupt-parent.py"
        _write_exe(planner_interrupt, """#!/usr/bin/env python3
import os, signal, sys, time
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
os.kill(os.getppid(), signal.SIGKILL)
time.sleep(1)
sys.exit(1)
""")
        w62 = _mk_fresh_repo(root, "t62", git_env=git_env)
        _write_state(w62, {
            "status": "accept", "feature": FEATURE, "exit_code": 0,
            "invocations": [{"role": "impl", "model_id": "completed-old-impl"}],
        })
        planner62_count = root / "planner62-count"
        c62_initial = _mk_config(
            root, "t62-initial", [str(impl_ok), str(root / "impl62-initial"), "{prompt}"],
            [str(rev_queue), str(root / "q62-initial.txt")],
            planner_cmd=[str(planner_interrupt), str(planner62_count), "{prompt}"],
            planner_model="planner-p1", impl_model="impl-initial", rev_model="rev-safe",
        )
        r62_interrupted = _run(
            "run", "--repo", str(w62), "--feature", FEATURE, "--idea", "interrupt fresh planner",
            "--config", str(c62_initial), env=git_env,
        )
        state62_interrupted = json.loads(_state_path(w62).read_text())
        q62 = root / "q62.txt"
        q62.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c62_retry = _mk_config(
            root, "t62-retry", [str(impl_ok), str(root / "impl62-retry"), "{prompt}"],
            [str(rev_queue), str(q62)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="planner-p2", impl_model="impl-beta", rev_model="PLANNER-P1",
        )
        r62_retry = _run(
            "run", "--repo", str(w62), "--feature", FEATURE, "--idea", "retry interrupted planner",
            "--config", str(c62_retry), env=git_env,
        )
        state62_retry = json.loads(_state_path(w62).read_text())
        inv62 = state62_retry.get("invocations") or []
        check("62-interrupted-fresh-foreground-retry-preserves-planner-history",
              r62_interrupted.returncode in (-9, 137)
              and state62_interrupted.get("status") == "running"
              and "exit_code" in state62_interrupted and state62_interrupted["exit_code"] is None
              and [(i.get("role"), i.get("model_id")) for i in state62_interrupted.get("invocations", [])] == [("planner", "planner-p1")]
              and r62_retry.returncode == 4 and "model-separation" in r62_retry.stderr
              and "planner" in r62_retry.stderr and "planner-p1" in r62_retry.stderr
              and planner62_count.read_text() == "1"
              and [(i.get("role"), i.get("model_id")) for i in inv62] == [("planner", "planner-p1")]
              and q62.read_text() == "VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n",
              f"interrupted={r62_interrupted.returncode}/{r62_interrupted.stderr} state={state62_interrupted} "
              f"retry={r62_retry.returncode}/{r62_retry.stderr} inv62={inv62}")

        # 63. Review regression: partial fresh state (no feature) must be reset using the
        # parent's preservation decision in both foreground and detached background modes.
        partial63 = {
            "status": "error", "exit_code": 4,
            "invocations": [{"role": "impl", "model_id": "impl-old"}],
        }
        w63_fg = _mk_fresh_repo(root, "t63-fg", git_env=git_env)
        _write_state(w63_fg, partial63)
        q63_fg = root / "q63-fg.txt"
        q63_fg.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c63_fg = _mk_config(
            root, "t63-fg", [str(impl_ok), str(root / "impl63-fg"), "{prompt}"],
            [str(rev_queue), str(q63_fg)], planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="IMPL-OLD",
        )
        r63_fg = _run(
            "run", "--repo", str(w63_fg), "--feature", FEATURE, "--idea", "fresh partial foreground",
            "--config", str(c63_fg), env=git_env,
        )
        state63_fg = json.loads(_state_path(w63_fg).read_text())
        inv63_fg = state63_fg.get("invocations") or []

        w63_bg = _mk_fresh_repo(root, "t63-bg", git_env=git_env)
        _write_state(w63_bg, partial63)
        q63_bg = root / "q63-bg.txt"
        q63_bg.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c63_bg = _mk_config(
            root, "t63-bg", [str(impl_ok), str(root / "impl63-bg"), "{prompt}"],
            [str(rev_queue), str(q63_bg)], planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="IMPL-OLD",
        )
        r63_bg = _run(
            "run", "--repo", str(w63_bg), "--feature", FEATURE, "--idea", "fresh partial background",
            "--config", str(c63_bg), "--background", env=git_env,
        )
        state63_bg = {}
        for _ in range(100):
            r63_status = _run("status", "--repo", str(w63_bg), "--feature", FEATURE, "--json", env=git_env)
            if r63_status.returncode == 0:
                state63_bg = json.loads(r63_status.stdout)
                if not state63_bg.get("alive") and state63_bg.get("status") not in ("starting", "running"):
                    break
            time.sleep(0.05)
        inv63_bg = state63_bg.get("invocations") or []
        check("63-fresh-partial-state-resets-consistently-foreground-and-background",
              r63_fg.returncode == 0 and "PHASE2 ACCEPT" in r63_fg.stdout
              and [i.get("role") for i in inv63_fg] == ["planner", "plan_review", "impl", "review"]
              and all(i.get("model_id") != "impl-old" for i in inv63_fg)
              and r63_bg.returncode == 0 and "RUN_STARTED" in r63_bg.stdout
              and state63_bg.get("status") == "accept" and state63_bg.get("exit_code") == 0
              and [i.get("role") for i in inv63_bg] == ["planner", "plan_review", "impl", "review"]
              and all(i.get("model_id") != "impl-old" for i in inv63_bg),
              f"fg={r63_fg.returncode}/{r63_fg.stderr} state_fg={state63_fg} "
              f"bg={r63_bg.returncode}/{r63_bg.stdout}/{r63_bg.stderr} state_bg={state63_bg}")

        # 64. Review regression: dirty-trunk foreground startup failure must NOT clobber prior accepted
        # state into status="error", so cleaning the trunk and retrying resets stale history and succeeds;
        # also verify stale pid file does not mask live foreground pid and accepted state suppresses log_idle_s.
        w64 = _mk_fresh_repo(root, "t64", git_env=git_env)
        initial64_state = {
            "status": "accept", "feature": FEATURE, "exit_code": 0,
            "invocations": [{"role": "impl", "model_id": "old-impl"}],
        }
        state64_p = _write_state(w64, initial64_state)
        dirty64 = w64 / "untracked-dirty.txt"
        dirty64.write_text("dirty\n", encoding="utf-8")
        q64 = root / "q64.txt"
        q64.write_text("VERDICT: ACCEPT | CAUSE: none\nVERDICT: ACCEPT | CAUSE: none\n")
        c64 = _mk_config(
            root, "t64", [str(impl_ok), str(root / "impl64"), "{prompt}"],
            [str(rev_queue), str(q64)], planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="OLD-IMPL",
        )
        r64_dirty = _run(
            "run", "--repo", str(w64), "--feature", FEATURE, "--idea", "dirty startup retry",
            "--config", str(c64), env=git_env,
        )
        state64_after_dirty = json.loads(state64_p.read_text())
        dirty64.unlink()
        r64_clean = _run(
            "run", "--repo", str(w64), "--feature", FEATURE, "--idea", "dirty startup retry",
            "--config", str(c64), env=git_env,
        )
        state64_after_clean = json.loads(state64_p.read_text())
        inv64 = state64_after_clean.get("invocations") or []

        # Stale pid file vs live foreground state.json pid, plus accepted status with live pid suppressing log_idle_s.
        (state64_p.parent / "pid").write_text("999999\n", encoding="utf-8")
        log64 = state64_p.parent / "run.log"
        log64.write_text("bg log\n", encoding="utf-8")
        os.utime(log64, (time.time() - 30, time.time() - 30))
        _write_state(w64, {
            "status": "running", "feature": FEATURE, "step": "impl", "pid": os.getpid(),
            "step_started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 40)),
        })
        s64_fg_live = json.loads(_run("status", "--repo", str(w64), "--feature", FEATURE, "--json", env=git_env).stdout)
        _write_state(w64, {
            "status": "accept", "feature": FEATURE, "step": "review", "pid": os.getpid(), "exit_code": 0,
            "step_started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 40)),
        })
        s64_acc_live_j = json.loads(_run("status", "--repo", str(w64), "--feature", FEATURE, "--json", env=git_env).stdout)
        s64_acc_live_h = _run("status", "--repo", str(w64), "--feature", FEATURE, env=git_env).stdout.splitlines()[0]
        check("64-dirty-foreground-startup-leaves-accepted-history-resettable",
              r64_dirty.returncode == 4 and "dirty" in r64_dirty.stderr.lower()
              and state64_after_dirty == initial64_state
              and r64_clean.returncode == 0 and "PHASE2 ACCEPT" in r64_clean.stdout
              and [i.get("role") for i in inv64] == ["planner", "plan_review", "impl", "review"]
              and all(i.get("model_id") != "old-impl" for i in inv64)
              and s64_fg_live.get("alive") is True and s64_fg_live.get("status") == "running"
              and isinstance(s64_fg_live.get("step_elapsed_s"), int) and isinstance(s64_fg_live.get("log_idle_s"), int)
              and s64_acc_live_j.get("status") == "accept" and s64_acc_live_j.get("step_elapsed_s") is None
              and s64_acc_live_j.get("log_idle_s") is None and "idle=" not in s64_acc_live_h,
              f"dirty={r64_dirty.returncode}/{r64_dirty.stderr} state_dirty={state64_after_dirty} "
              f"clean={r64_clean.returncode}/{r64_clean.stdout}/{r64_clean.stderr} inv64={inv64} "
              f"fg_live={s64_fg_live} acc_live={s64_acc_live_j}/{s64_acc_live_h!r}")

        def _load_state(repo_dir):
            p = Path(_git(repo_dir, "rev-parse", "--path-format=absolute", "--git-common-dir", env=git_env)) / "pipeline-runs" / FEATURE / "state.json"
            return json.loads(p.read_text(encoding="utf-8"))

        # 65. implementer_escalated stays idle on R1 ACCEPT and auto-activates on R2 after Step 4 REJECT
        impl_tagged = stubs / "impl-tagged.py"
        _write_exe(impl_tagged, """#!/usr/bin/env python3
import pathlib, subprocess, sys
tag, log_f = sys.argv[1], pathlib.Path(sys.argv[2])
prev_log = log_f.read_text(encoding="utf-8").splitlines() if log_f.exists() else []
n = len(prev_log) + 1
log_f.write_text("\\n".join(prev_log + [tag]) + "\\n", encoding="utf-8")
pathlib.Path("delivered.txt").write_text(f"{tag} round {n}\\n", encoding="utf-8")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", f"{tag} round {n}"], check=True)
print("## Assumptions\\n- none")
""")
        w65a = _mk_fixture(root, "t65a", git_env=git_env)
        q65a = root / "q65a.txt"
        q65a.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        log65a = root / "impl65a.log"
        c65a = _mk_config(
            root, "t65a", [str(impl_tagged), "base", str(log65a), "{prompt}"], [str(rev_queue), str(q65a)],
            impl_model="cheap-c", impl_escalated_cmd=[str(impl_tagged), "esc", str(log65a), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r65a = _run("phase2", "--repo", str(w65a), "--config", str(c65a), env=git_env)

        w65b = _mk_fixture(root, "t65b", git_env=git_env)
        q65b = root / "q65b.txt"
        q65b.write_text("VERDICT: REJECT | CAUSE: impl_bug\nVERDICT: ACCEPT | CAUSE: none\n")
        log65b = root / "impl65b.log"
        c65b = _mk_config(
            root, "t65b", [str(impl_tagged), "base", str(log65b), "{prompt}"], [str(rev_queue), str(q65b)],
            impl_model="cheap-c", impl_escalated_cmd=[str(impl_tagged), "esc", str(log65b), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r65b = _run("phase2", "--repo", str(w65b), "--config", str(c65b), env=git_env)
        st65b = _load_state(w65b)
        impl_invs65b = [i.get("model_id") for i in st65b.get("invocations", []) if i.get("role") == "impl"]
        rep65b_p = w65b / ".pipeline" / FEATURE / "impl-report.md"
        rep65b = rep65b_p.read_text(encoding="utf-8") if rep65b_p.is_file() else ""
        jrn65b = (w65b / ".pipeline" / FEATURE / "journal.md").read_text(encoding="utf-8")
        check("65-implementer-escalated-activates-on-review-reject-only",
              r65a.returncode == 0 and log65a.read_text().splitlines() == ["base"]
              and r65b.returncode == 0 and log65b.read_text().splitlines() == ["base", "esc"]
              and impl_invs65b == ["cheap-c", "strong-c"]
              and "- implementer: `strong-c`" in rep65b
              and "by=implementer:cheap-c" in jrn65b and "by=implementer:strong-c" in jrn65b,
              f"r65a={r65a.returncode} r65b={r65b.returncode}/{r65b.stderr} impl_invs={impl_invs65b}")

        # 66. implementer_escalated activates immediately on verify pre-gate failure retry (impl_failures >= 1)
        impl_bad_verify = stubs / "impl-bad-verify.py"
        _write_exe(impl_bad_verify, """#!/usr/bin/env python3
import pathlib, subprocess, sys
cnt_f = pathlib.Path(sys.argv[1])
n = int(cnt_f.read_text()) if cnt_f.exists() else 0
cnt_f.write_text(str(n + 1))
pathlib.Path("broken.txt").write_text("bad\\n")
subprocess.run(["git", "add", "broken.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "broken commit"], check=True)
print("## Assumptions\\n- none")
""")
        impl_fix_verify = stubs / "impl-fix-verify.py"
        _write_exe(impl_fix_verify, """#!/usr/bin/env python3
import pathlib, subprocess, sys
cnt_f = pathlib.Path(sys.argv[1])
n = int(cnt_f.read_text()) if cnt_f.exists() else 0
cnt_f.write_text(str(n + 1))
p = pathlib.Path("broken.txt")
if p.exists():
    p.unlink()
pathlib.Path("fixed.txt").write_text("ok\\n")
subprocess.run(["git", "add", "-A"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "fixed commit"], check=True)
print("## Assumptions\\n- fixed by escalated implementer")
""")
        w66 = _mk_fixture(root, "t66", verify_cmds=["test -f fixed.txt"], git_env=git_env)
        q66 = root / "q66.txt"
        q66.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        base66_cnt = root / "impl66-base"
        esc66_cnt = root / "impl66-esc"
        c66 = _mk_config(
            root, "t66", [str(impl_bad_verify), str(base66_cnt), "{prompt}"], [str(rev_queue), str(q66)],
            impl_model="cheap-c", impl_escalated_cmd=[str(impl_fix_verify), str(esc66_cnt), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r66 = _run("phase2", "--repo", str(w66), "--config", str(c66), env=git_env)
        st66 = _load_state(w66)
        impl_invs66 = [i.get("model_id") for i in st66.get("invocations", []) if i.get("role") == "impl"]

        # 66b: Stopping after verify failure #1 preserves verify_failures=1 + impl_failures=1 bound to auth seq
        w66b = _mk_fixture(root, "t66b", verify_cmds=["test -f fixed.txt"], git_env=git_env)
        q66b = root / "q66b.txt"
        q66b.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        base66b_cnt = root / "impl66b-base"
        esc66b_cnt = root / "impl66b-esc"
        _write_state(w66b, {
            "feature": FEATURE,
            "status": "stopped_by_user",
            "impl_failures": 1,
            "verify_failures": 1,
            "impl_failures_seq": 1,
            "invocations": [{"role": "impl", "model_id": "cheap-c"}],
        })
        c66b = _mk_config(
            root, "t66b", [str(impl_bad_verify), str(base66b_cnt), "{prompt}"], [str(rev_queue), str(q66b)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="frontier-b",
            impl_escalated_cmd=[str(impl_fix_verify), str(esc66b_cnt), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r66b = _run("resume", "--repo", str(w66b), "--feature", FEATURE, "--config", str(c66b), env=git_env)
        st66b = _load_state(w66b)

        # 66c: First retry after clean-commit failure stays on base model (no premature escalation)
        impl_nc_once = stubs / "impl-nc-once.py"
        _write_exe(impl_nc_once, """#!/usr/bin/env python3
import pathlib, subprocess, sys
tag, log_f = sys.argv[1], pathlib.Path(sys.argv[2])
prev = log_f.read_text(encoding="utf-8").splitlines() if log_f.exists() else []
log_f.write_text("\\n".join(prev + [tag]) + "\\n", encoding="utf-8")
if not prev:
    print("## Assumptions\\n- forgot commit")
    raise SystemExit(0)
pathlib.Path("delivered.txt").write_text("ok\\n", encoding="utf-8")
subprocess.run(["git", "add", "delivered.txt"], check=True)
subprocess.run(["git", "commit", "--quiet", "-m", "commit on retry"], check=True)
print("## Assumptions\\n- committed on retry")
""")
        w66c = _mk_fixture(root, "t66c", git_env=git_env)
        q66c = root / "q66c.txt"
        q66c.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        log66c = root / "impl66c.log"
        c66c = _mk_config(
            root, "t66c", [str(impl_nc_once), "base", str(log66c), "{prompt}"], [str(rev_queue), str(q66c)],
            impl_model="cheap-c", impl_escalated_cmd=[str(impl_nc_once), "esc", str(log66c), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r66c = _run("phase2", "--repo", str(w66c), "--config", str(c66c), env=git_env)

        # 66d: Exhausted retry cap bound to current seq blocks before attempt 3; stale seq from prior handoff resets
        w66d = _mk_fixture(root, "t66d", git_env=git_env)
        q66d = root / "q66d.txt"
        q66d.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        log66d = root / "impl66d.log"
        _write_state(w66d, {
            "feature": FEATURE,
            "status": "stopped_by_user",
            "impl_failures": 2,
            "verify_failures": 2,
            "impl_failures_seq": 1,
        })
        c66d = _mk_config(
            root, "t66d", [str(impl_tagged), "base", str(log66d), "{prompt}"], [str(rev_queue), str(q66d)],
            impl_model="cheap-c", impl_escalated_cmd=[str(impl_tagged), "esc", str(log66d), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r66d_cap = _run("phase2", "--repo", str(w66d), "--config", str(c66d), env=git_env)
        # New hunt->impl handoff at seq=2 must NOT inherit stale impl_failures from seq=1
        w66e = _mk_fixture(root, "t66e", tail_trans="hunt→impl · completed", git_env=git_env)
        _write_state(w66e, {
            "feature": FEATURE,
            "status": "blocked",
            "impl_failures": 2,
            "verify_failures": 2,
            "impl_failures_seq": 99,
        })
        log66e = root / "impl66e.log"
        c66e = _mk_config(
            root, "t66e", [str(impl_tagged), "base", str(log66e), "{prompt}"], [str(rev_queue), str(q66d)],
            impl_model="cheap-c", impl_escalated_cmd=[str(impl_tagged), "esc", str(log66e), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r66e = _run("phase2", "--repo", str(w66e), "--config", str(c66e), env=git_env)
        cur66 = json.loads((w66 / ".pipeline" / "current.json").read_text(encoding="utf-8"))
        check("66-implementer-escalated-activates-on-verify-retry",
              r66.returncode == 0 and base66_cnt.read_text().strip() == "1" and esc66_cnt.read_text().strip() == "1"
              and impl_invs66 == ["cheap-c", "strong-c"]
              and "impl_models" not in cur66
              and "- implementer: `strong-c`" in (w66 / ".pipeline" / FEATURE / "impl-report.md").read_text(encoding="utf-8")
              and "- escalated: `true`" in (w66 / ".pipeline" / FEATURE / "impl-report.md").read_text(encoding="utf-8")
              and "- contributors: `cheap-c`, `strong-c`" in (w66 / ".pipeline" / FEATURE / "impl-report.md").read_text(encoding="utf-8")
              and r66b.returncode == 0 and not base66b_cnt.exists() and esc66b_cnt.read_text().strip() == "1"
              and st66b.get("impl_failures") == 0 and st66b.get("verify_failures") == 0
              and r66c.returncode == 0 and log66c.read_text().splitlines() == ["base", "base"]
              and r66d_cap.returncode == 2 and not log66d.exists()
              and r66e.returncode == 0 and log66e.read_text().splitlines() == ["base"],
              f"r66={r66.returncode}/{r66.stderr} r66b={r66b.returncode} r66c={r66c.returncode}/{log66c.read_text() if log66c.exists() else ''} "
              f"r66d={r66d_cap.returncode} r66e={r66e.returncode}/{r66e.stderr}")

        # 67. reviewer == implementer_escalated fails closed (exit 4, 0 calls) across commands + bad schema exits 64
        w67_rp = _mk_fixture(root, "t67rp", tail_trans="plan→plan-review · completed", pin_approved_blob=False, git_env=git_env)
        q67 = root / "q67.txt"
        q67.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c67_col = _mk_config(
            root, "t67col", [str(impl_ok), str(root / "impl67"), "{prompt}"], [str(rev_queue), str(q67)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="STRONG-C",
            impl_escalated_cmd=[str(impl_ok), str(root / "impl67e"), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r67_rp = _run("review-plan", "--repo", str(w67_rp), "--config", str(c67_col), env=git_env)
        w67_p2 = _mk_fixture(root, "t67p2", git_env=git_env)
        r67_p2 = _run("phase2", "--repo", str(w67_p2), "--config", str(c67_col), env=git_env)
        w67_run = _mk_fresh_repo(root, "t67run", git_env=git_env)
        r67_run = _run("run", "--repo", str(w67_run), "--feature", FEATURE, "--idea", "col", "--config", str(c67_col), env=git_env)
        r67_bg = _run("run", "--repo", str(w67_run), "--feature", FEATURE, "--idea", "col", "--config", str(c67_col), "--background", env=git_env)
        c67_bad = root / "runners-t67bad.json"
        c67_bad.write_text(json.dumps({
            "planner": {"model_id": "frontier-a", "argv": [str(planner_frontier), FEATURE, "{prompt}"]},
            "implementer": {"model_id": "cheap-c", "argv": [str(impl_ok), str(root / "impl67b"), "{prompt}"]},
            "implementer_escalated": "not-an-object",
            "reviewer": {"model_id": "frontier-b", "argv": [str(rev_queue), str(q67)], "prompt_via": "stdin"},
        }), encoding="utf-8")
        r67_bad = _run("phase2", "--repo", str(w67_p2), "--config", str(c67_bad), env=git_env)
        c67_null = root / "runners-t67null.json"
        c67_null.write_text(json.dumps({
            "planner": {"model_id": "frontier-a", "argv": [str(planner_frontier), FEATURE, "{prompt}"]},
            "implementer": {"model_id": "cheap-c", "argv": [str(impl_ok), str(root / "impl67n"), "{prompt}"]},
            "implementer_escalated": None,
            "reviewer": {"model_id": "frontier-b", "argv": [str(rev_queue), str(q67)], "prompt_via": "stdin"},
        }), encoding="utf-8")
        r67_null = _run("phase2", "--repo", str(w67_p2), "--config", str(c67_null), env=git_env)
        check("67-implementer-escalated-separation-and-schema-fail-closed",
              r67_rp.returncode == 4 and "implementer_escalated" in r67_rp.stderr
              and r67_p2.returncode == 4 and "implementer_escalated" in r67_p2.stderr
              and r67_run.returncode == 4 and "implementer_escalated" in r67_run.stderr
              and r67_bg.returncode == 4 and "implementer_escalated" in r67_bg.stderr
              and q67.read_text() == "VERDICT: ACCEPT | CAUSE: none\n"
              and r67_bad.returncode == 64 and r67_null.returncode == 64,
              f"rp={r67_rp.returncode}/{r67_rp.stderr} p2={r67_p2.returncode} run={r67_run.returncode} bg={r67_bg.returncode} bad={r67_bad.returncode} null={r67_null.returncode}")

        # 68. Cross-resume historical guard blocks swapping reviewer to a prior implementer_escalated model even after removing it from config
        w68 = _mk_fixture(root, "t68", git_env=git_env)
        q68 = root / "q68.txt"
        q68.write_text("VERDICT: REJECT | CAUSE: impl_bug\nGARBAGE_FAIL_CLOSED\n")
        log68 = root / "impl68.log"
        c68a = _mk_config(
            root, "t68a", [str(impl_tagged), "base", str(log68), "{prompt}"], [str(rev_queue), str(q68)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="frontier-b",
            impl_escalated_cmd=[str(impl_tagged), "esc", str(log68), "{prompt}"],
            impl_escalated_model="strong-c",
        )
        r68a = _run("phase2", "--repo", str(w68), "--config", str(c68a), env=git_env)
        # Now remove implementer_escalated from config and try resuming with reviewer=strong-c
        q68b = root / "q68b.txt"
        q68b.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c68b = _mk_config(
            root, "t68b", [str(impl_tagged), "base2", str(log68), "{prompt}"], [str(rev_queue), str(q68b)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="cheap-c", rev_model="strong-c",
        )
        r68b = _run("resume", "--repo", str(w68), "--feature", FEATURE, "--config", str(c68b), env=git_env)
        # Even if state.json were absent, Step 4 resume parses impl-report.md + journal.md and still blocks!
        st68_p = Path(_git(w68, "rev-parse", "--path-format=absolute", "--git-common-dir", env=git_env)) / "pipeline-runs" / FEATURE / "state.json"
        if st68_p.exists():
            st68_p.unlink()
        r68c = _run("phase2", "--repo", str(w68), "--config", str(c68b), env=git_env)

        # 68d: Base A commits failing code, escalated B fixes it, reviewer fails before ACCEPT;
        # after local state.json is deleted (fresh clone), swapping base->C and reviewer->A MUST STILL BLOCK,
        # and resuming directly into Step 4 with valid reviewer R restores implementer_model=B & escalated=True!
        w68d = _mk_fixture(root, "t68d", verify_cmds=["test -f fixed.txt"], git_env=git_env)
        q68d = root / "q68d.txt"
        q68d.write_text("GARBAGE_FAIL_CLOSED\n")
        c68d_a = _mk_config(
            root, "t68da", [str(impl_bad_verify), str(root / "impl68d-a"), "{prompt}"], [str(rev_queue), str(q68d)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="model-a", rev_model="frontier-b",
            impl_escalated_cmd=[str(impl_fix_verify), str(root / "impl68d-b"), "{prompt}"],
            impl_escalated_model="model-b",
        )
        r68d_1 = _run("phase2", "--repo", str(w68d), "--config", str(c68d_a), env=git_env)
        st68d_p = Path(_git(w68d, "rev-parse", "--path-format=absolute", "--git-common-dir", env=git_env)) / "pipeline-runs" / FEATURE / "state.json"
        if st68d_p.exists():
            st68d_p.unlink()
        q68d_2 = root / "q68d2.txt"
        q68d_2.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c68d_bad = _mk_config(
            root, "t68dbad", [str(impl_ok), str(root / "impl68d-c"), "{prompt}"], [str(rev_queue), str(q68d_2)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="model-c", rev_model="model-a",
            impl_escalated_cmd=[str(impl_ok), str(root / "impl68d-b2"), "{prompt}"],
            impl_escalated_model="model-b",
        )
        r68d_block = _run("phase2", "--repo", str(w68d), "--config", str(c68d_bad), env=git_env)
        c68d_ok = _mk_config(
            root, "t68dok", [str(impl_ok), str(root / "impl68d-c2"), "{prompt}"], [str(rev_queue), str(q68d_2)],
            planner_cmd=[str(planner_frontier), FEATURE, "{prompt}"],
            planner_model="frontier-a", impl_model="model-c", rev_model="frontier-r",
        )
        # Standalone phase2 WITHOUT implementer_escalated in config must STILL restore implementer_model=model-b & escalated=True
        r68d_ok = _run("phase2", "--repo", str(w68d), "--config", str(c68d_ok), env=git_env)
        st68d_ok = _load_state(w68d)

        # 68e: Base A fails verify, escalated B crashes (rc=1) -> journal persists [contributors: `model-a`, `model-b`]
        impl_crash = stubs / "impl-crash.py"
        _write_exe(impl_crash, "#!/usr/bin/env python3\nimport sys\nprint('boom', file=sys.stderr)\nsys.exit(1)\n")
        w68e = _mk_fixture(root, "t68e", verify_cmds=["test -f fixed.txt"], git_env=git_env)
        q68e = root / "q68e.txt"
        q68e.write_text("VERDICT: ACCEPT | CAUSE: none\n")
        c68e = _mk_config(
            root, "t68e", [str(impl_bad_verify), str(root / "impl68e-a"), "{prompt}"], [str(rev_queue), str(q68e)],
            impl_model="model-a", rev_model="frontier-b",
            impl_escalated_cmd=[str(impl_crash), "{prompt}"], impl_escalated_model="model-b",
        )
        r68e = _run("phase2", "--repo", str(w68e), "--config", str(c68e), env=git_env)
        jrn68e = (w68e / ".pipeline" / FEATURE / "journal.md").read_text(encoding="utf-8")
        check("68-historical-guard-blocks-reviewer-swap-to-prior-escalated-impl",
              r68a.returncode == 4
              and r68b.returncode == 4 and "model-separation failed" in r68b.stderr
              and r68c.returncode == 4 and "model-separation failed" in r68c.stderr
              and q68b.read_text() == "VERDICT: ACCEPT | CAUSE: none\n"
              and r68d_1.returncode == 4
              and r68d_block.returncode == 4 and "model-separation failed" in r68d_block.stderr
              and r68d_ok.returncode == 0
              and st68d_ok.get("implementer_model") == "model-b"
              and st68d_ok.get("escalated") is True
              and r68e.returncode == 4 and "[contributors: `model-a`, `model-b`]" in jrn68e,
              f"r68a={r68a.returncode} r68b={r68b.returncode}/{r68b.stderr} r68c={r68c.returncode}/{r68c.stderr} "
              f"r68d={r68d_1.returncode}/{r68d_block.returncode}/{r68d_ok.returncode} st68d={st68d_ok} r68e={r68e.returncode}")

        # 69. init-config reads ~/.codex/config.toml, falls back cleanly across heterogeneous CLIs, and emits NEEDS_EDIT on placeholders
        fake_home69 = root / "home69"
        (fake_home69 / ".codex").mkdir(parents=True)
        (fake_home69 / ".codex" / "config.toml").write_text(
            '# codex config\nmodel = "gpt-6.2-custom"\n\n[profiles.fast]\nmodel = "ignored-section-model"\n',
            encoding="utf-8",
        )
        # 69a: claude + codex (no pi, no agy) -> planner=claude(opus), impl=claude(sonnet), reviewer=codex(gpt-6.2-custom), no NEEDS_EDIT
        bin69_cc = root / "bin69-cc"
        bin69_cc.mkdir()
        for bname in ("claude", "codex"):
            _write_exe(bin69_cc / bname, "#!/bin/sh\nexit 0\n")
        env69_cc = git_env.copy()
        env69_cc["HOME"] = str(fake_home69)
        env69_cc["PATH"] = str(bin69_cc)
        cfg69_cc = root / "gen69-cc.json"
        r69_cc = _run("init-config", "--output", str(cfg69_cc), env=env69_cc)
        g69_cc = json.loads(cfg69_cc.read_text()) if cfg69_cc.is_file() else {}

        # 69b: agy + claude (no codex, no pi) -> planner=agy, impl=agy(Orchestrator (Neon)), reviewer=claude(opus), no NEEDS_EDIT
        bin69_ac = root / "bin69-ac"
        bin69_ac.mkdir()
        for bname in ("agy", "claude"):
            _write_exe(bin69_ac / bname, "#!/bin/sh\nexit 0\n")
        env69_ac = git_env.copy()
        env69_ac["HOME"] = str(fake_home69)
        env69_ac["PATH"] = str(bin69_ac)
        cfg69_ac = root / "gen69-ac.json"
        r69_ac = _run("init-config", "--output", str(cfg69_ac), env=env69_ac)
        g69_ac = json.loads(cfg69_ac.read_text()) if cfg69_ac.is_file() else {}

        # 69c: pi-only machine -> pi for all 3 roles with explicit NEEDS_EDIT on reviewer,planner
        bin69_pi = root / "bin69-pi"
        bin69_pi.mkdir()
        _write_exe(bin69_pi / "pi", "#!/bin/sh\nexit 0\n")
        env69_pi = git_env.copy()
        env69_pi["HOME"] = str(fake_home69)
        env69_pi["PATH"] = str(bin69_pi)
        cfg69_pi = root / "gen69-pi.json"
        r69_pi = _run("init-config", "--output", str(cfg69_pi), env=env69_pi)
        g69_pi = json.loads(cfg69_pi.read_text()) if cfg69_pi.is_file() else {}

        # 69d: empty PATH (no CLIs) -> placeholders + NEEDS_EDIT roles=reviewer,planner,implementer
        bin69_empty = root / "bin69-empty"
        bin69_empty.mkdir()
        env69_empty = git_env.copy()
        env69_empty["HOME"] = str(fake_home69)
        env69_empty["PATH"] = str(bin69_empty)
        cfg69_empty = root / "gen69-empty.json"
        r69_empty = _run("init-config", "--output", str(cfg69_empty), env=env69_empty)

        check("69-init-config-cross-machine-fallbacks-toml-and-needs-edit",
              r69_cc.returncode == 0 and "NEEDS_EDIT" not in r69_cc.stdout
              and g69_cc.get("planner", {}).get("model_id") == "opus"
              and g69_cc.get("implementer", {}).get("model_id") == "sonnet"
              and g69_cc.get("reviewer", {}).get("model_id") == "gpt-6.2-custom"
              and r69_ac.returncode == 0 and "NEEDS_EDIT" not in r69_ac.stdout
              and g69_ac.get("reviewer", {}).get("model_id") == "opus"
              and g69_ac.get("implementer", {}).get("model_id") == "Orchestrator (Neon)"
              and g69_ac.get("planner", {}).get("model_id") != "opus"
              and r69_pi.returncode == 0 and "NEEDS_EDIT roles=reviewer,planner" in r69_pi.stdout
              and g69_pi.get("implementer", {}).get("model_id") == "group/pi-main"
              and r69_empty.returncode == 0 and "NEEDS_EDIT roles=reviewer,planner,implementer" in r69_empty.stdout,
              f"cc={r69_cc.returncode}/{r69_cc.stdout!r}/{g69_cc} ac={r69_ac.returncode}/{r69_ac.stdout!r}/{g69_ac} "
              f"pi={r69_pi.returncode}/{r69_pi.stdout!r} empty={r69_empty.returncode}/{r69_empty.stdout!r}")

        # 70. MiniMax Code 0.8.8 exec.result and Pi 1.10 streaming events parse as agent text
        minimax_msg = "Implemented.\n\n## Assumptions\n- none"
        minimax_sample = json.dumps({
            "schemaVersion": 1, "type": "exec.result", "status": "succeeded",
            "output": minimax_msg,
            "usage": {"inputTokens": 18907, "outputTokens": 559, "cacheReadTokens": 25636, "totalTokens": 45102},
            "usageSource": "completed_responses", "usageIncomplete": False,
        })
        mm_txt, mm_u = rl_mod.parse_cli_output(minimax_sample)
        pi_streaming_msg = {
            "role": "assistant",
            "content": [{"type": "text", "text": "VERDICT: ACCEPT | CAUSE: none"}],
            "stopReason": "stop",
            "usage": {"input": 3, "output": 207, "cacheRead": 0, "cacheWrite": 1098, "reasoning": 36, "totalTokens": 1308, "cost": {"total": 0.019284}},
        }
        pi_streaming_sample = "\n".join([
            json.dumps({"type": "session", "version": 3, "id": "pi-1.10"}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "turn_start"}),
            json.dumps({"type": "message_start", "message": {"role": "user", "content": "review"}}),
            json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "thinking_start", "contentIndex": 0}}),
            json.dumps({"type": "message_start", "message": pi_streaming_msg}),
            json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "ACCEPT"}}),
            json.dumps({"type": "message_end", "message": pi_streaming_msg}),
            json.dumps({"type": "turn_end", "message": pi_streaming_msg, "toolResults": []}),
            json.dumps({"type": "agent_end", "messages": [pi_streaming_msg]}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        stream_txt, stream_u = rl_mod.parse_cli_output(pi_streaming_sample)
        pi_real_sample = "\n".join([
            json.dumps({"type": "session", "version": 3, "id": "real-pi-1-10", "cwd": "/tmp/repo"}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "turn_start"}),
            json.dumps({"type": "message_start", "message": {"role": "system", "content": "", "toolsAdded": [{"name": "read", "description": "Read file", "parameters": {"type": "object"}}]}}),
            json.dumps({"type": "message_end", "message": {"role": "system", "content": ""}}),
            json.dumps({"type": "message_update", "usage": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 0, "cost": {"total": 0}}, "assistantMessageEvent": {"type": "thinking_start", "contentIndex": 0}}),
            json.dumps({"type": "message_start", "message": {"role": "assistant", "content": [], "stopReason": "pending"}}),
            json.dumps({"type": "message_update", "usage": pi_streaming_msg["usage"], "assistantMessageEvent": {"type": "text_delta", "contentIndex": 0, "delta": "VERDICT: ACCEPT | CAUSE: none"}}),
            json.dumps({"type": "message_end", "message": pi_streaming_msg}),
            json.dumps({"type": "turn_end", "message": pi_streaming_msg, "toolResults": []}),
            json.dumps({"type": "agent_end", "messages": [{"role": "system", "content": ""}, pi_streaming_msg], "willRetry": False}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        real_pi_txt, real_pi_u, real_pi_err = rl_mod._parse_cli_output_detail(pi_real_sample)
        check("70-minimax-exec-result-and-pi-1-10-streaming-parse",
              mm_txt == minimax_msg
              and mm_u == {"input_tokens": 44543, "cached_input_tokens": 25636, "output_tokens": 559, "reasoning_tokens": None, "total_tokens": 45102, "cost_usd": None, "source": "minimax_json"}
              and stream_txt == "VERDICT: ACCEPT | CAUSE: none"
              and stream_u == {"input_tokens": 1101, "cached_input_tokens": 0, "output_tokens": 207, "reasoning_tokens": 36, "total_tokens": 1308, "cost_usd": 0.019284, "source": "pi_json"}
              and real_pi_txt == "VERDICT: ACCEPT | CAUSE: none"
              and real_pi_u == {"input_tokens": 1101, "cached_input_tokens": 0, "output_tokens": 207, "reasoning_tokens": 36, "total_tokens": 1308, "cost_usd": 0.019284, "source": "pi_json"}
              and real_pi_err is None,
              f"minimax={(mm_txt, mm_u)} pi_1_10={(stream_txt, stream_u)} real_pi={(real_pi_txt, real_pi_u, real_pi_err)}")

        # 71. Pi 1.10 thinking-start deltas update an in-flight assistant message
        pi_inflight = {
            "role": "assistant", "content": [{"type": "text", "text": "VERDICT: ACCEPT | CAUSE: none"}],
            "stopReason": "stop",
            "usage": {"input": 3, "output": 207, "cacheRead": 0, "cacheWrite": 1098, "reasoning": 36, "totalTokens": 1308, "cost": {"total": 0.019284}},
        }
        pi_inflight_sample = "\n".join([
            json.dumps({"type": "session", "version": 3, "id": "pi-inflight"}),
            json.dumps({"type": "agent_start"}),
            json.dumps({"type": "message_update", "assistantMessageEvent": {"type": "thinking_start", "contentIndex": 0}}),
            json.dumps({"type": "message_start", "message": pi_inflight}),
            json.dumps({"type": "message_end", "message": pi_inflight}),
            json.dumps({"type": "agent_end", "messages": []}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        inflight_txt, inflight_u, inflight_err = rl_mod._parse_cli_output_detail(pi_inflight_sample)
        check("71-pi-thinking-start-preserves-inflight-assistant-response",
              inflight_txt == "VERDICT: ACCEPT | CAUSE: none"
              and inflight_u == {"input_tokens": 1101, "cached_input_tokens": 0, "output_tokens": 207, "reasoning_tokens": 36, "total_tokens": 1308, "cost_usd": 0.019284, "source": "pi_json"}
              and inflight_err is None,
              f"inflight={(inflight_txt, inflight_u, inflight_err)}")

    print(f"---\n{passed}/{passed + failed} cases passed ({failed} failed)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(run_all())
