# Shuttle-aware packing pilot

This pilot reuses the CircPack reproduction's Table 3 CX catalog, the unmodified
MTS-QCCD compiler under `/root/projects/external/MTS-QCCD-Compiler`, and the
event-driven scheduler plus independent physical replay checker from
`experiments/pccs_gonogo/`. No original CircPack, MTS, or QCCDSim source is
modified.

## Reproduce

From `/root/projects/circpack`:

```bash
bash experiments/shuttle_aware_packing_pilot/reproduce.sh
```

The tested interpreter is `.venv-repro/bin/python` (Python 3.10.12), with
NetworkX 2.5, NumPy 1.25.0, and SciPy 1.11.1. The script is CPU-only. If the
environment is missing, install the original MTS requirements into an isolated
Python 3.10 environment and keep NetworkX 2.5; the installed project environment
is intentionally left untouched by the experiment.

The run order is:

1. `pilot.py`: three fixed cohorts and 16 queue samples from seeds 20554–20561,
   with 3 or 4 tenants per cohort.
2. `single_circuit_sweep.py`: all 14 Table 3 CX interaction graphs, exact
   capacity-constrained graph cuts, five predeclared tie-break seeds where the
   optimum has ties, and a 12-neighbor local search only where a cross-Trap
   candidate first beats its applicable reference.
3. `verify_results.py`: independent replay of every saved accepted MTS trace,
   including per-tenant CX-pair multiset preservation.
4. `summarize.py`: paired statistics.

## Candidate definitions

- **A** is the repository's original CircPack Trap-local Skyline output for the
  co-resident cohorts and the contiguous single-Trap mapping for supported
  single-circuit inputs.
- **B** exactly enumerates local 2-bin assignments for each small cohort and
  minimizes the maximum measured source-CX gate load, with 10-ion trap capacity.
  This is a stronger local control; it does not split a tenant across Traps.
- **C** alternates logical qubits over physical Traps without looking at the CX
  graph.
- **D** moves at most two ions from one side of a local mapping.
- **E** exhaustively searches capacity-legal two-way partitions of each CX graph,
  prioritizing fewer cut gates and then a balanced gate load; cross-Trap ions are
  placed near the linear junction endpoints.
- **F** compiles and legally replays A–E candidates, then selects the smallest
  measured MTS event-driven makespan. Its reported CPU cost includes candidate
  compilation, not just the final selection step.
- **G** tries at most 12 pairwise logical-ion mapping swaps after a validated
  cross-Trap candidate beats the applicable baseline.

All candidates preserve the input CX multiset and use the same MTS parameters,
initial capacity, event durations, and event-driven legalizer. Each output QASM,
compiler log, physical event stream, execution schedule, and replay result is
saved under `results/`.

## Scope

The physical score is the legacy MTS/QCCDSim model's event time (reported in
microseconds in its source literature), not a calibration for a current device.
The covered circuit model has CX plus MTS-generated Split, Move, Merge and
embedded GateSwap operations. One-qubit gates, measurement, reset, cooling,
laser-control contention and calibrated noise are not modeled. Widths above 10
are extension-only: original CircPack's single-Trap constraint rejects them, so
they are compared only against explicitly labeled legal cross-Trap baselines.

See `FINAL_REPORT.md` for results and the Go/No-Go decision.
