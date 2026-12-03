#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON_BIN:-$ROOT/.venv-repro/bin/python}"
if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="python3.10"
fi

"$PYTHON_BIN" experiments/servicepack_fidelity/fidelity_experiment.py \
  --figure4-replicates 30 \
  --figure4-depths 10,20,30,40,50,60,70,80,90,100 \
  --figure4-seed 20261118 \
  --paired-seeds 90001,90002,90003 \
  --paired-sizes 20,100,150,200 \
  --alpha-sensitivity \
  --alpha-seed 90001 \
  --alpha-sizes 100,200 \
  > experiments/servicepack_fidelity/results/full_run.log 2>&1

"$PYTHON_BIN" experiments/servicepack_fidelity/analyze_results.py \
  > experiments/servicepack_fidelity/results/analysis_validation.log 2>&1
