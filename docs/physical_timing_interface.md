# Physical-time adapter boundary

The scheduler exports logical placements and merged batches; these are the stable inputs for a later physical simulator adapter. A `Placement` gives the worker, batch, logical start/end, mapped device qubits, trap IDs, and source QASM. Parse each merged batch back into gate events and retain the source `circuit_id` and logical gate layer when constructing physical events.

An event adapter should produce records of the form:

```json
{"event_id":"job-12/gate-8","worker_id":0,"batch":2,"kind":"cx",
 "qubits":[3,4],"earliest_start_ns":1200,"duration_ns":80,
 "resources":["trap-0/gate-zone-0"],"depends_on":["job-12/gate-7"]}
```

Logical layers provide precedence and earliest-start hints. The resource scheduler should then reserve resources over half-open physical intervals, including at minimum: each ion/qubit, each gate zone, each junction, each shuttle segment/path, and any shared cooling resource. Junction or gate-zone conflicts become ordinary resource-capacity constraints; crossing conflicts should use explicit topology edges rather than being inferred from logical layer numbers. Cutoff batches are independent cooling/reset epochs.

## Candidate existing APIs

* QCCDSim: `InputParse.parse_ir()` reads a supported OpenQASM subset and creates a per-qubit dependency graph, with CX gates in its CX map. `QuantumMapper.compute_mapping()` creates an initial ion map; `EJFSchedule` builds a time-stamped schedule over a `Machine`; `Analyzer.move_check()` evaluates gate/shuttle events and its model fidelity. An adapter must create one parser/mapping/schedule per merged batch and reconcile its parser's source-qubit indexing (currently it uses the declared qreg size, including unused wires in the bundled RevLib conversions). The downstream routing path centers on its CX map and does not consume CircPack interval positions or retain multiple independent circuit maps directly.
* PartIIProject: `QCCDCircuit` subclasses `stim.Circuit`; `_parseCircuitString()` converts Stim operations into its `QubitOperation` model and the QCCD compiler routes those physical operations against a `QCCDArch`. This is useful for duration/resource-level routing once an OpenQASM-to-Stim/native-gate bridge exists, but it does not take this scheduler's placement JSON directly.

Validation sequence for that future adapter: (1) preserve each mapped qubit and batch reset, (2) check per-ion gate order and physical resource non-overlap, (3) compare shuttle/gate operation counts against QCCDSim/PartII outputs for a single circuit, then (4) evaluate merged circuits and report fidelity separately from logical layer metrics.
