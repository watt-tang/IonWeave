#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
repro=${REPRO_PYTHON:-../../.venv-repro/bin/python}
jit=${JIT_PYTHON:-.venv-jit/bin/python}
"$repro" -m unittest discover -s tests -v
"$repro" src/profile_original.py --n 200 --k 2
"$repro" src/validate_fast_kernel.py
"$repro" src/validate_compact_oracle.py
"$jit" src/validate_numba_oracle.py
"$jit" src/benchmark_kernels.py --repeats 3 --k 2
"$repro" src/safe_pruning.py --count 3 --n 200 --k 2
"$repro" src/mechanism_analysis.py
"$repro" src/k1_negative_control.py
"$repro" src/lifetime_audit.py
"$jit" src/dag_ablation.py --all-e2 --k 2 --kernel numba
cp results/dag_ablation_k2_all80_w8_c8_d8.csv results/dag_ablation_k2_all80.csv
"$jit" src/dag_ablation.py --all-e2 --k 2 --kernel numba --dag-budget 2
"$jit" src/controlled_ablation.py
"$jit" src/anytime.py --repeats "${REPEATS:-1}"
"$jit" src/strict_comparison.py
"$repro" src/summarize_strict.py
"$jit" src/anytime.py --strict --repeats "${REPEATS:-1}"
"$repro" src/analyze_optimization.py
"$repro" src/summarize_budget.py
"$repro" src/summarize_budget.py --strict
"$repro" src/plot_timeline.py
