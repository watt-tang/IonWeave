#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$ROOT/experiments/circpack_paper_alignment/results"
export PYTHONDONTWRITEBYTECODE=1
"$ROOT/.venv-tket/bin/python" "$ROOT/experiments/circpack_paper_alignment/compile_metric_audit.py" > "$OUT/compile_metric_audit.log"
"$ROOT/.venv-repro/bin/python" "$ROOT/experiments/circpack_paper_alignment/alignment_experiments.py" > "$OUT/run.log"
"$ROOT/.venv-repro/bin/python" "$ROOT/experiments/circpack_paper_alignment/rescore_servicepack_holdout.py" > "$OUT/rescore_holdout.log"
"$ROOT/.venv-repro/bin/python" "$ROOT/experiments/circpack_paper_alignment/mts_root_baseline.py" > "$OUT/mts_root_run.log"
