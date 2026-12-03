#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-$ROOT/.venv-repro/bin/python}"
"$PYTHON" -m unittest discover -s experiments/servicepack_fast/tests -v
"$PYTHON" experiments/servicepack_fast/run_benchmarks.py --mode equivalence
"$PYTHON" experiments/servicepack_fast/profile_compare.py
"$PYTHON" experiments/servicepack_fast/run_benchmarks.py --mode timing --repeats 7
"$PYTHON" experiments/servicepack_fast/recheck_mts.py
"$PYTHON" experiments/servicepack_fast/summarize_results.py
