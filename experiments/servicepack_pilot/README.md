# ServicePack pilot

Trap-local experiments for the CircPack reproduction. The scripts reuse the
unmodified `circpack.schedulers._circpack_worker`, Table 3 compiled CX catalog,
MTS adapter, event legalizer, and physical replay checker. They write only to
this directory. No strategy sends a circuit across a Trap; all compiler traces
must contain zero Split, Move, and Merge events.

## Run

From `/root/projects/circpack`:

```bash
bash experiments/servicepack_pilot/reproduce.sh
```

The run uses `.venv-repro` (Python 3.10.12, NetworkX 2.5, NumPy 1.25.0,
SciPy 1.11.1) and CPU only. It first runs six deterministic unit tests, then
the 19 reused exploration queues plus independent `N=20/100/200` validation
streams for seeds 31001–31003. It performs MTS compilation for all scheduling
methods, and exact physical-assignment enumeration for the small exploration
queues. Every MTS batch trace is independently replayed.

## Methods

- `A_original_circpack`: original local Skyline scheduler and alpha cutoff.
- `B_gate_lpt` / `B_service_lpt`: LPT by 2Q count and by MTS FM gate service.
- `C_exact_batch_balance`: exact subset-sum assignment to two Traps within the
  original CircPack batch boundaries; a separate event-exact oracle enumerates
  every Trap assignment on the small queues.
- `P1_service_bound`: service lower-bound-first local relocation/swap descent
  within original batches; skyline depth and load imbalance break service ties.
- `P2_cotenant_service_aware`: bounded-window (8 jobs, expands to at most 12)
  tenant selection, alpha crossing,
  and exact service balancing within each resulting batch.
- `P3_compiler_k2/k4/k8/all`: cheap service/skyline ranking followed by MTS
  compile and legal event replay of at most the named number of candidates per
  batch. `all` is a small candidate-portfolio reference.

## Artifacts

`results/summary.csv` has one row per workload and method;
`batch_metrics.csv`, `tenant_metrics.csv`, and `event_schedule.csv` retain
batch, tenant response, and physical event timing. `schedules.json` records
placements and batches. `traces/compiled/` contains merged QASM and MTS logs;
`traces/execution/` contains event schedules and replay state. The workload
manifest, seed policy, dependency versions, source hashes, exact-oracle
candidates, compiler candidate budgets, and independent acceptance summary
are also under `results/`.
The run output and independent verifier output are retained as `run.log` and
`verification.log`.

The `trap*_service_us` and `service_bound_us` fields use MTS Gate event
durations (100 us per FM Gate at capacity 10), not raw CX counts. The
independent verifier compares that per-Trap service bound with replayed MTS
makespan for every recorded batch.

The score is historical MTS event-model time, not current hardware measurement.
The accepted model covers native-CX Gate events only because the selected
circuits are reduced to the existing CX catalog; it omits 1Q gates, measurement,
reset, cooling, and calibrated noise. MTS time values and resource policies are
kept unchanged. Batch reset/cooling latency is not added, so cutoff experiments
compare the modeled sum of sequential batch makespans.
