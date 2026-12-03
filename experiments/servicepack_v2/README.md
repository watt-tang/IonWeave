# ServicePack v2

CPU-only prototype for batch formation and whole-circuit assignment to two
Trap-local Gate Zones. The proposal (F) selects co-tenants with bounded
service-aware search, handles a residual queue of at most eight circuits with
joint exact search, then applies at most one improving adjacent-batch move.
Its primary comparison is the local CircPack reproduction, using the same
compiled native-CX catalog, queue, capacity, alpha rule, and MTS event model.
The code never modifies CircPack, MTS, or QCCDSim sources.

## Reproduction

Run from the repository root with the tested Python 3.10 CPU environment at
`.venv-repro/`:

```bash
experiments/servicepack_v2/reproduce.sh
```

The staged runner preserves resumable sweep checkpoints. It runs unit and
invariant tests; the primary 30-seed N=20/50/100/200 workload set; original
crossing-alpha and separate strict-cap scans; 2x8 capacity tests; the N=8 joint
batch/Trap exact oracle; paper-pool queue reconstruction at N=20/100/150/200;
an independent explicit-assignment oracle audit on 180 N=8 instances; MTS
compilation and independent event replay; plots; and the final verifier.
Results and seed-level manifests are under `results/`. Alpha, capacity, and
oracle traces are compressed per seed so interrupted scans can resume without
discarding completed records.

For focused runs, use `run_experiment.py --primary-only` or
`run_experiment.py --mts-only`. `run_remaining.py` resumes the alpha, exact,
capacity, and overhead sweeps. `run_paper_queue.py` reconstructs deterministic
queues sampled with replacement from the eight small Table III benchmarks.
Because the paper does not disclose its queue seeds, these are paired local
reconstructions rather than the original sampled workloads.

## Model boundary

The primary event model uses the MTS FM machine at two traps of ten ions,
`comm_cap=0`. MTS assigns a 100 μs duration to each Trap-local CX at this
capacity. Each schedule is replayed against the compiled CX DAG, one exclusive
Gate Zone per Trap, ion-lifetime reuse, Skyline intervals, and the original
whole-circuit alpha crossing rule. Representative merged QASM and placement
records are compiled by the unmodified MTS bridge and checked by the physical
event replay. All studied placements are Trap-local; their zero transport
count is a measured property of these placements, not a synthetic shuttle
model.

The MTS trace used here exposes CX Gate/Split/Move/Merge events, but not
batch-reset, cooling, 1Q, or measurement events. Consequently the 100 μs CX
service Makespan is a compiled simulator event-model result, not an end-to-end
hardware runtime. Batch overhead values are explicit sensitivity scenarios,
not device calibration. Fidelity is omitted because the available QCCDSim
analyzer uses heuristic, uncalibrated fidelity defaults.

## Method map

`scheduler.py` contains Original CircPack, gate/service LPT, Best-Fit
Decreasing, the v1 P2 selector, batch-cost P2, bounded joint beam search,
adaptive-window P2 with exact residual search, local batch relocation/swap,
small joint exact search, and the cost-scored LPT-protected portfolio.
The compact recommended policy is `J_guarded_adaptive_p2`: it compares LPT
against adaptive-window P2 followed by one adjacent-batch local move, then
selects the lower modeled cost.

The original alpha semantics are overshoot-after-an-indivisible-circuit: a
nonterminal batch closes only after the cumulative CX count reaches alpha. A
whole circuit can cross the threshold; it is never split. Strict-cap results
are kept in a separate sensitivity file and are never mixed with the primary
baseline. When a strict-cap circuit itself exceeds alpha, the row is marked
infeasible rather than relaxed.

## Outputs

`primary_results.csv`, `overhead_sweep.csv`, alpha/oracle/capacity CSVs, and
paper-pool comparisons contain measured local runs. `workloads_and_schedules.json.gz`
and `results/sweeps/*.json.gz` retain the inputs and placements. MTS compile
traces are stored under `results/mts_validation*` and
`results/mts_paper_table/`. `verify_results.py` independently reconstructs and
replays the saved schedule constraints before accepting the output set.
