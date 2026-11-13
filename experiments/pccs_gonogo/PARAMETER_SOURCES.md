# Parameter and resource audit

All numeric experiments use the **legacy MTS/QCCDSim CX+transport model**.
There is no numeric result labelled as calibrated H2 or complete QCCD hardware execution.

| Item | Provenance | Status/use |
|---|---|---|
| FM gate duration | QCCDSim `machine.py:gate_time`; [Murali et al. §VII.A](https://arxiv.org/pdf/2004.04706) | Legacy fit `max(100,13.33*N-54)` μs; code uses configured trap capacity for N, whereas paper discusses chain size. Capture actual emitted durations without retuning. |
| Split / Merge 80 μs | MTS `run.py`, QCCDSim `machine.py`; Murali Table I | Source-backed historical characterization model, not a calibration of the selected topology. Split may also include 3 real legacy-model gate times for GateSwap. |
| Segment move 5 μs | Same source, Table I | Legacy default. |
| Two-way junction crossing 5 μs | MTS `run.py` / `machine.py:junction_cross_time` | Simulator default, not a characterized H2 junction. Total emitted linear Move is 10 μs. |
| Y/X junction 100/120 μs | Murali Table I | Source-backed legacy values. No Y/X physical topology is fabricated in this experiment. |
| One operation per trap / zone | `EJFSchedule.SerialTrapOps=1`; Murali §V.B discusses serial gates in a chain and gate/transport overlap in different traps | Legacy architectural assumption. No global laser lock by default. |
| Single junction transit; path occupancy | `schedule.py:junction_traffic_crossing`, `identify_start_time`; Murali §VI | Resource constraints reused. Audit checks segment occupancy throughout gaps, not just operation overlap. |
| Operational trap capacity | Explicit 10 or 12, `comm_cap=0` | Simulation architecture variants. For mixed cohorts initial mapping reserves one vacancy per trap within this same capacity. Never silently 10→12. |
| Within-trap layout and implicit swaps | Actual MTS Split metadata `swap_cnt,i1,i2` | Extra touched ions participate in dependency and overlap checks; local transport transition order is frozen for safe route replay. |
| Global laser limits of 1 or 2; global gate/transport exclusion | Not specified for a matching real target | **Hypothetical sensitivity only**, distinct output tier. |
| 1Q, Measurement, Reset, cooling, coolant ions, feedback, electrical control bandwidth | Missing from MTS CX parser/trace | Not assigned arbitrary durations, not simulated. Zero entries mean no covered event, not zero hardware cost. |

Hardware evidence: [Pino et al. 2021](https://arxiv.org/pdf/2003.01293) demonstrate parallel interaction zones, simultaneous gates/readout across zones and transport primitives. Their device uses different ion crystals and zone geometry; its 50–300 μs transport times must not be spliced into MTS as if they calibrated a 2×10-ion machine.

[Moses et al. H2 2023](https://arxiv.org/html/2305.03828v2), §II and Table 1, describe four gate zones, batch shifts, and cooling overhead. Its private routing schedule and resource overlap matrix are unavailable here. Four gate zones do not establish four simultaneous gates **inside each 10-ion MTS trap**. Public average transport/cooling percentages cannot be converted into per-operation resource occupations.

PartIIProject includes referenced 1Q/measurement/reset constants (`qccd_operations_on_qubits.py`) and an operation scheduler, but it targets a Stim/QEC architecture and has its own routing and timing assumptions (including modified fixed 40 μs two-qubit time). Combining those constants with MTS would create a new hybrid model, so this experiment audits them without treating them as the missing target-device calibration.

Original adapter audit: its exported `depends_on` only follows listed gate/moving ions. It omits the other GateSwap ion and trap-layout dependencies; its segment check allows capacity 16. This experiment retains full raw MTS operation info, checks the implicit partner, freezes layout order and independently enforces one in-flight ion per used segment. All ideal references retain the exact same DAG. Ideal mode relaxes cross-tenant resource capacity only and is explicitly counterfactual.
