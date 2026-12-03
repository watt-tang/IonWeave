#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv-repro/bin/python"
if [[ ! -x "$PY" ]]; then
  echo "Expected tested CPU Python 3.10 environment at $PY" >&2
  exit 2
fi
cd "$ROOT"
export PYTHONDONTWRITEBYTECODE=1
"$PY" -m unittest discover -s experiments/servicepack_v2 -p 'test_*.py' -v
"$PY" -m py_compile experiments/servicepack_v2/scheduler.py \
  experiments/servicepack_v2/run_experiment.py \
  experiments/servicepack_v2/run_remaining.py \
  experiments/servicepack_v2/run_paper_queue.py \
  experiments/servicepack_v2/independent_oracle_audit.py \
  experiments/servicepack_v2/derive_guarded_results.py \
  experiments/servicepack_v2/verify_results.py \
  experiments/servicepack_v2/plot_results.py
"$PY" experiments/servicepack_v2/run_experiment.py --primary-only
"$PY" experiments/servicepack_v2/derive_guarded_results.py
"$PY" experiments/servicepack_v2/run_remaining.py
"$PY" experiments/servicepack_v2/derive_guarded_results.py
"$PY" experiments/servicepack_v2/run_paper_queue.py
"$PY" experiments/servicepack_v2/independent_oracle_audit.py
"$PY" experiments/servicepack_v2/run_experiment.py --mts-only
"$PY" experiments/servicepack_v2/derive_guarded_results.py
"$PY" experiments/servicepack_v2/plot_results.py
"$PY" experiments/servicepack_v2/verify_results.py
