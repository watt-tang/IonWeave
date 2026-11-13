#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=.
export OMP_NUM_THREADS=1
.venv-tket/bin/python scripts/compile_benchmarks_pytket.py
.venv-tket/bin/python scripts/compile_quantinuum_sensitivity.py
.venv-repro/bin/python scripts/audit_raw_qasm.py
.venv-repro/bin/python scripts/prepare_h2_inputs.py
.venv-repro/bin/python -m circpack --seed 20554 --compiled-metrics results/native_compilation/compiled_metrics.csv --out results/table4_seed20554
.venv-repro/bin/python scripts/run_sampling_sweep.py
.venv-repro/bin/python scripts/run_multiworker_sweep.py
.venv-repro/bin/python scripts/run_mts_physical.py --schedule results/table4_seed20554/schedule.json --out results/table4_seed20554/physical
.venv-repro/bin/python scripts/run_figure7.py
.venv-repro/bin/python scripts/run_table4_physical_sweep.py
.venv-repro/bin/python scripts/audit_cutoff.py --schedule results/table4_seed20554/schedule.json --seed-sweep results/sampling_sweep/raw.csv --out results/cutoff_audit.json
.venv-repro/bin/python scripts/validate_independent_qasm.py --schedule results/table4_seed20554/schedule.json --out results/table4_seed20554/validation/qasm_all
.venv-repro/bin/python scripts/validate_schedule.py --schedule results/table4_seed20554/schedule.json --physical results/table4_seed20554/physical/physical_schedule.json --out results/table4_seed20554/validation/invariants.json
.venv-repro/bin/python -m unittest discover -s tests -v
.venv-tket/bin/python scripts/h2_emulator.py
.venv-repro/bin/python figures/gen_fig_reproduction.py

python3 scripts/build_report.py
