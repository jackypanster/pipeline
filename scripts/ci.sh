#!/usr/bin/env bash
# Same checks as .github/workflows/ci.yml. Run from any cwd: bash scripts/ci.sh
set -euo pipefail
cd "$(dirname "$0")/.."

run() {
  echo "== $* =="
  "$@"
}

run bash skills/pipeline-update/scripts/update-test.sh
run bash skills/pipeline-preflight/scripts/preflight-test.sh
run python3 skills/pipeline-coordinate/scripts/run-loop-test.py
run python3 skills/pipeline-coordinate/scripts/watch-pane-test.py
run python3 scripts/check-doc-drift.py
run python3 scripts/check-model-names.py
run python3 scripts/ci-checks-test.py
run npx --yes markdownlint-cli2@0.17.2
echo "== ci ok =="
