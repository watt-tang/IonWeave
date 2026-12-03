# ServicePack Fast-F

An isolated, result-preserving CPU optimization of ServicePack F. The original
CircPack/ServicePack v2 implementation and its results are left untouched.

## Reproduction

From the repository root, using the existing CPU Python 3.10 environment:

```bash
experiments/servicepack_fast/run_all.sh
```

The script compares 360 fixed holdout queues (seeds 70001–70030; N=20/50/100/200;
uniform, homogeneous, heterogeneous) and 120 fixed eight-benchmark-pool queues
(seeds 90001–90030; N=20/100/150/200). It records exact schedule equivalence,
independent legality replays, repeated CPU timings, profiles, and a fresh MTS
event replay. No MTS compilation or QCCDSim analysis is included in scheduler
CPU timings.

Dependencies are listed in `requirements.txt`; the repository environment also
needs the packages documented by `experiments/servicepack_v2/README.md`.
NumPy is used to construct per-window subset summaries. The scheduling policy
keeps α=170 whole-circuit overshoot semantics, 2 traps × 10 ions, comm_cap=0,
the existing 100 μs per Trap-local CX service model, exact residual solving for
up to eight tenants, and one adjacent-batch local-search pass.

## Outputs

Generated files are under `results/`; the core reproducibility files are:

- `equivalence_all_480.csv`: per-queue Original F/Fast-F exact equality.
- `schedule_metrics_all_480.csv`: validated schedules and quality metrics.
- `timing_repeated_raw.csv`, `timing_summary.csv`: seven repeated, interleaved
  CPU measurements on a fixed stratified subset.
- `timing_cold_invocations.csv`, `startup_measurement.json`: first invocation
  and fresh-process import costs, separate from steady-state scheduling.
- `profile/`: cProfile binaries and per-function CSV/text summaries.
- `mts_recheck/`: newly compiled and independently replay-checked MTS traces.

Run only a stage with `run_benchmarks.py --mode equivalence` or
`run_benchmarks.py --mode timing`. The report is `FINAL_REPORT.md`.
