#!/usr/bin/env bash
set -euo pipefail
ROOT=/root/projects/circpack
PYTHON_BIN="$ROOT/.venv-repro/bin/python"
cd "$ROOT"
mkdir -p experiments/servicepack_hardware_fairness/phase1_hardware_audit/results
mkdir -p experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results/logs

"$PYTHON_BIN" experiments/servicepack_hardware_fairness/phase1_hardware_audit/src/run_minimal_mts.py \
  > experiments/servicepack_hardware_fairness/phase1_hardware_audit/results/run.log 2>&1
"$PYTHON_BIN" experiments/servicepack_hardware_fairness/phase2_fair_evaluation/src/validate_evaluator_against_mts.py \
  > experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results/logs/mts_crosscheck.log 2>&1
"$PYTHON_BIN" experiments/servicepack_hardware_fairness/phase2_fair_evaluation/src/evaluate_frozen_schedules.py \
  > experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results/logs/full_evaluation.log 2>&1
"$PYTHON_BIN" experiments/servicepack_hardware_fairness/phase2_fair_evaluation/src/verify_event_traces.py \
  > experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results/logs/independent_replay.log 2>&1
"$PYTHON_BIN" experiments/servicepack_hardware_fairness/phase2_fair_evaluation/src/plot_results.py \
  > experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results/logs/plots.log 2>&1

