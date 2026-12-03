#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
PY="${PYTHON:-$ROOT/.venv-repro/bin/python}"
if [[ ! -x "$PY" ]]; then PY="$(command -v python3)"; fi
export PYTHONDONTWRITEBYTECODE=1
"$PY" -m unittest discover -s experiments/servicepack_k_parallel/tests -v
"$PY" experiments/servicepack_k_parallel/src/validate_frozen.py
"$PY" experiments/servicepack_k_parallel/src/e1_frozen_sensitivity.py
"$PY" experiments/servicepack_k_parallel/src/validate_e1_monotonicity.py
"$PY" experiments/servicepack_k_parallel/src/legacy_crosscheck.py
"$PY" experiments/servicepack_k_parallel/src/make_e2_expanded_manifest.py --per-stratum 5
"$PY" experiments/servicepack_k_parallel/src/run_e2_chunked.py --manifest experiments/servicepack_k_parallel/results/e2_expanded_manifest.json --chunk-size 16 --reuse-edge32 --trace-sample-cases 8
"$PY" experiments/servicepack_k_parallel/src/validate_e2_records.py
"$PY" experiments/servicepack_k_parallel/src/export_tenant_metrics.py
"$PY" experiments/servicepack_k_parallel/src/summarize_tenant_metrics.py
"$PY" experiments/servicepack_k_parallel/src/analyze_dag_catalog.py
"$PY" experiments/servicepack_k_parallel/src/run_exact_oracles.py
"$PY" experiments/servicepack_k_parallel/src/validate_oracle.py
"$PY" experiments/servicepack_k_parallel/src/analyze.py
"$PY" experiments/servicepack_k_parallel/src/cpu_benchmark.py
"$PY" experiments/servicepack_k_parallel/src/write_metadata.py
