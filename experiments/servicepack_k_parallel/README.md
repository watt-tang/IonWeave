# ServicePack-K prototype

This experiment extends the frozen CircPack/ServicePack schedules with an
explicit CX-DAG list scheduler and per-Trap abstract capacity `K`. It is a
CPU-only algorithm/model study; `K=2/3/4` is not a measured Gate Zone count or a
claim about a specific ion-trap processor.

## Reproduction

The recorded environment uses Python 3.10.12, NumPy 1.25.0, SciPy 1.11.1
(HiGHS MILP), NetworkX 2.5 and Matplotlib 3.8.4. The repository's
`.venv-repro` can be used directly. No GPU is used. Run:

```bash
./experiments/servicepack_k_parallel/run_all.sh
```

The runner consumes immutable queue/schedule snapshots and the compiled CX-DAG
catalog copied into `results/` and verified by SHA-256.
It does not resample queues or alter prior experiments. Full E1 event traces are
large; they are gzip-compressed. E2 writes detailed traces for the first eight
cases and complete queue/batch/placement/validation records for every requested
case. The final E2 holdout uses five evenly spaced seeds from each of the 16
frozen workload strata (80 queues total). An earlier 32-queue edge-seed pilot
is preserved as `results/e2_edge32_*`. The remaining 48 cases run in three
durable 16-queue chunks; a resumed `run_e2_chunked.py` invocation skips only a
chunk whose case IDs, K values, validity marker, and artifacts match. The
runner merges the frozen 32-case archive and completed chunks only after
checking the merged case set against the frozen manifest.

For a fast smoke test:

```bash
PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python -m unittest discover -s experiments/servicepack_k_parallel/tests -v
PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python experiments/servicepack_k_parallel/src/run_e2.py --case holdout_s70001_n20_uniform --k 2 --k 4 --trace-sample-cases 1
```

To replay the archived 32-queue edge-seed pilot independently:

```bash
PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python experiments/servicepack_k_parallel/src/make_e2_manifest.py
PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python experiments/servicepack_k_parallel/src/run_e2.py --manifest experiments/servicepack_k_parallel/results/e2_sample_manifest.json --k 2 --k 3 --k 4 --trace-sample-cases 8
```

## Model boundary

The evaluator extracts real compiled CX operations and preserves same-logical-
qubit order. It uses the frozen Skyline physical-ion mapping. If Skyline reuses a
physical ion across tenant lifetimes, the CX projection adds a conservative
whole-tenant barrier for that reuse. A deterministic remaining-critical-path
first ListScheduler enforces DAG dependencies, physical-ion mutual exclusion,
and at most `K` active CX operations in each Trap. Each CX lasts 100 μs. It does
not model shuttle, split/merge, one-qubit gates, measurement, reset, cooling,
laser contention, or calibrated noise.

K=1 is a compatibility path using the exact frozen schedules; E1 independently
replays every K=1 batch and checks its service bound. K>1 outputs are newly
generated schedule candidates. The exact oracle is a time-indexed MILP plus
subset dynamic programming for small queues, exact only for this CX-only model,
the stated alpha rule, and deterministic Skyline placement. Any timeout is
reported as unproven rather than optimal.

To resume the expanded E2 run without repeating completed chunks:

```bash
PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python \
  experiments/servicepack_k_parallel/src/run_e2_chunked.py \
  --manifest experiments/servicepack_k_parallel/results/e2_expanded_manifest.json \
  --chunk-size 16 --reuse-edge32 --trace-sample-cases 8
```

Afterward, run `validate_e2_records.py`, `export_tenant_metrics.py`,
`summarize_tenant_metrics.py`, `run_exact_oracles.py`, `validate_oracle.py`, and
`analyze.py` in that order. `run_all.sh` is the full offline entry point.
