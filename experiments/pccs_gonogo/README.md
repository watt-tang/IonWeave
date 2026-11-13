# PCCS Go/No-Go experiment

Run from the project root:

```bash
bash experiments/pccs_gonogo/reproduce.sh
```

Uses the existing CPU `.venv-repro` and pinned MTS sources. No core CircPack or external source edits. Results, input QASM, unmodified operation durations, raw compiler logs and legal execution traces are saved locally.

Read `GONOGO_REPORT.md` and `PARAMETER_SOURCES.md` before interpreting any numeric result. All numeric output is scoped to the historical CX+transport model. Calibrated full target hardware execution is unavailable.

A directly reuses CircPack placements, cutoff batches and wire lifetimes. The common legalizer resolves operation resources with physical timestamps. `ideal` duplicates resource tokens by tenant; all DAG/ion constraints and durations are retained. It is a counterfactual reference. Single-tenant references retain the same covered gates/times.

B profiles all 14 actual benchmarks. **Split includes embedded GateSwap gates.** Their measured modeled duration is removed from transport work and assigned to gate work before classification. No benchmark is genuinely transport-majority after this correction. `formal_B_identifiability.json` records this negative result. Broad and matched `*_proxy` comparisons retain an explicitly labelled exploratory classification by total transport-associated routine time; these are not true Gate-heavy/Shuttle-heavy proof. Actual categories and work covariates are in `work_controlled_mixtures.csv`.

C compares identical operations and restrictions. Only A has an actual CircPack baseline. Wide co-resident programs are legally compiled across multiple traps; their fixed route-order reference is explicitly named `fixed_route_order`. Existing CircPack has no supported placement for widths above 10, so no such result is called CircPack.

The minimal phase strategy uses measured profiles, current resource footprint and a bounded search of actual phase-boundary startup shifts. Shift candidates only win if makespan strictly decreases. Phase overhead includes this search. Queue seeds and load levels are predeclared; failed configurations are retained, not substituted with artificial traces or best seeds.

`cross_tenant_ready_stall_us` is a sum over **dependency-ready operations** blocked by another tenant. It excludes dependency waits, own-resource waits and deliberate release offsets. It is not a wall-clock delay. `makespan_extra_us` is separately reported against the same-DAG ideal reference. Resource wait columns may overlap bottlenecks; the cross-resource attribution selects one blocker per interval to avoid double-counting its total.

All model traps have their declared capacity; `comm_cap=0`. Mixed cohorts reserve one empty position per trap within that capacity. `validate` independently replays starts/ends, implicit swap partners, merge reservations, segment occupancy, ion conservation and gate co-location. Invalid upstream routes are excluded and logged. The pilot directory is failure evidence only and is excluded from final statistics.

Resource utilization means covered operation reservations per makespan. Gate Zone work also includes the embedded GateSwap component. Excluded 1Q, measurement, reset and cooling costs are unknown, not zero-time hardware operations.
