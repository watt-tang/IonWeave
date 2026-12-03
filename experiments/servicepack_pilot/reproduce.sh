#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv-repro/bin/python"
if [[ ! -x "$PY" ]]; then
  echo "Expected the tested CPU environment at $PY" >&2
  exit 2
fi
cd "$ROOT"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$ROOT/experiments/servicepack_pilot"
"$PY" -m unittest discover -s experiments/servicepack_pilot -p 'test_*.py' -v
rm -rf experiments/servicepack_pilot/results
mkdir -p experiments/servicepack_pilot/results
"$PY" experiments/servicepack_pilot/run_experiment.py > experiments/servicepack_pilot/results/run.log 2>&1
"$PY" experiments/servicepack_pilot/verify_results.py > experiments/servicepack_pilot/results/verification.log 2>&1
tail -n 12 experiments/servicepack_pilot/results/run.log
cat experiments/servicepack_pilot/results/verification.log
