#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/.venv-repro/bin/python"
if [[ ! -x "$PY" ]]; then
  echo "Expected the tested Python 3.10 environment at $PY" >&2
  exit 2
fi
cd "$ROOT"
export PYTHONDONTWRITEBYTECODE=1
"$PY" experiments/shuttle_aware_packing_pilot/pilot.py
"$PY" experiments/shuttle_aware_packing_pilot/single_circuit_sweep.py
"$PY" experiments/shuttle_aware_packing_pilot/verify_results.py
"$PY" experiments/shuttle_aware_packing_pilot/summarize.py
