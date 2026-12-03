# ServicePack strong-baseline ablation

Run from `/root/projects/circpack`:

```bash
bash experiments/servicepack_ablation/run_all.sh
```

The experiment reads the frozen 480-queue inputs and archived CircPack/Fast-F
schedules under `experiments/servicepack_fast/results/`, then writes all new
outputs under `experiments/servicepack_ablation/results/`. It does not modify
those source results or the CircPack, MTS, or QCCDSim implementations.

Use `--skip-timing` to omit the repeated CPU timing pass, or
`--timing-repeats N` to choose its number of interleaved repetitions (default
5). The main pass validates all 2,880 produced schedules with the existing
independent Skyline, cutoff, gate-count, Trap-capacity, and CX-DAG replay
checker.

For an already-generated result set, `run_ablation.py --timing-only` repeats
the CPU benchmark and `run_ablation.py --analysis-only` rebuilds paired
statistics, seed-cluster confidence intervals, and figures without rescheduling
the queues.

Primary outputs include `queue_metrics.csv`, `batch_records.csv`,
`placement_records.csv`, `all_schedules.json.gz`, paired-comparison tables,
CPU timing data, metadata, and figures.
