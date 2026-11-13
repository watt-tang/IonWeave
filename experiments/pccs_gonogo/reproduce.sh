#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1
.venv-repro/bin/python -m unittest discover -s experiments/pccs_gonogo -p 'test_*.py' -v > experiments/pccs_gonogo/results/tests.log 2>&1
.venv-repro/bin/python experiments/pccs_gonogo/run.py > experiments/pccs_gonogo/results/run.log 2>&1
.venv-repro/bin/python experiments/pccs_gonogo/matched.py > experiments/pccs_gonogo/results/matched.log 2>&1
.venv-repro/bin/python experiments/pccs_gonogo/audit_rejected.py > experiments/pccs_gonogo/results/source_audit.log
.venv-repro/bin/python experiments/pccs_gonogo/extract_phases.py
.venv-repro/bin/python experiments/pccs_gonogo/verify_references.py
.venv-repro/bin/python experiments/pccs_gonogo/summarize.py > experiments/pccs_gonogo/results/summary.log 2>&1
.venv-repro/bin/python experiments/pccs_gonogo/plot.py
