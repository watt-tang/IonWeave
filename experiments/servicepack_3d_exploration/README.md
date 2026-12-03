# ServicePack 3D resource-time exploration

This isolated experiment asks whether internal gate dependencies create a
useful scheduling dimension beyond width, depth, and total CX service. It does
not modify the prior CircPack, ServicePack, MTS, or QCCDSim results. The prior
four experiment directories are snapshotted under `frozen_snapshot/prior/`;
`snapshot_manifest.sha256` verifies their contents.

## Reproduce

From the CircPack repository root, using the existing Python 3.10 CPU
environment:

```bash
experiments/servicepack_3d_exploration/reproduce.sh
```

This recompiles the fixed candidate set with the unmodified local MTS bridge,
runs the event dispatchers and fixed-route MILP, checks physical invariants,
runs unit tests, and writes the figure. Python dependencies used are pinned in
`requirements.txt`; `MTS-QCCD-Compiler` and QCCDSim are read from
`/root/projects/external/` and are not changed.

## Scope

The event model is the legacy MTS FM CX plus transport model, configured as two
10-ion traps with `comm_cap=0`. It includes emitted Gate, Split, Move, and Merge
events, MTS durations, per-ion dependencies, Trap/Gate Zone resources, linear
segment/junction occupancy, and physical event replay. It does not model 1Q,
measurement, reset, cooling, fidelity, or calibrated hardware noise.

`event_scheduler.py` solves start times and unary-resource order for one fixed
MTS event route. Its MILP is exact only for that route. It does not synthesize
alternate routes or jointly optimize arbitrary tenant batches. The gate-only
case uses a proved per-Gate-Zone work lower bound and does not waste solver time
on an equivalent disjunctive MILP.

`probe_workloads.py` uses two types of input:

* Actual native-CX projections from the local Table III catalog, including the
  real width-5 pair and `qec9xz_n17 + grover_n2`.
* A tiny, hand-authored CNOT DAG pair, stored as QASM under `results/.../inputs/`,
  solely to isolate the effect of dependency order under the actual MTS route
  compiler. These are controls, not published benchmark circuits.

The 17-qubit QEC case exceeds one 10-ion Trap and cannot be fed to the original
CircPack/ServicePack F placement algorithm. It is therefore reported as a QCCD
topology/resource probe rather than a fair CircPack comparison.

## Outputs

* `results/reproduction/policy_metrics.csv`: legal list-scheduler records.
* `results/reproduction/fixed_route_oracle.csv`: MILP/certified fixed-route
  lower-bound results.
* `results/reproduction/route_candidate_search.csv`: five MTS-compiled QEC
  mapping/order candidates.
* `results/reproduction/mts/`: merged QASM, compiler logs, event graphs, maps.
* `results/reproduction/execution/`: event schedules after replay.
* `results/reproduction/figures/`: dependency and route sensitivity plot.

All reported makespans are legacy simulator-model microseconds, not device
measurements. `cross_tenant_ready_stall_exposure_us` is summed blocked
operation-time exposure and can count simultaneous blocked operations; it is
not added to Makespan.
