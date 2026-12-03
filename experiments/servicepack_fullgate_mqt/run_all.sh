#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
tket=${TKET_PYTHON:-../../.venv-tket/bin/python}
legacy=${LEGACY_PYTHON:-../servicepack_k_optimization/.venv-jit/bin/python}
mqt=${MQT_PYTHON:-.venv-ionshuttler/bin/python}
"$tket" src/export.py circuits
"$legacy" src/export.py schedules
"$mqt" -m unittest discover -s tests -v
"$mqt" src/evaluate.py
"$mqt" src/source_validation.py
"$mqt" src/crosscheck.py
"$mqt" src/analysis.py
"$mqt" src/validate_outputs.py
"$mqt" src/reoptimize.py
