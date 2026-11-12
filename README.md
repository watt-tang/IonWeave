# CircPack core scheduling reproduction

CPU-only implementation of the static scheduling core described in Sections III–V of *CircPack: Hardware-aware and Resource-efficient Circuit Packing and Scheduling on Trapped-Ion Quantum Computers*.

This repository implements qubit-time rectangle placement, trap-aware per-trap skylines, the α=170 two-qubit-gate batch cutoff, the Algorithm 1 least-loaded QPU assignment, and Serial/FIFO/MaxRects-style comparison schedulers. It writes placements, metrics, and one merged OpenQASM 2 file per QPU batch. Fidelity and physical shuttle counts are intentionally left unavailable unless a compatible physical compiler/simulator path is run; layout-only estimates are not reported as measurements.

## Quick start

Python 3.10+; runtime and tests use only the standard library. No GPU, Qiskit, pytket, or rectpack installation is needed.

```bash
cd /root/projects/circpack
python3 -m circpack --sizes 20 100 150 200 --seed 20554 --workers 1 --out results/run-seed-20554
python3 -m unittest discover -s tests -v
```

`--workers N` enables Algorithm 1. Each worker has 20 qubits in two 10-qubit traps. For single-worker Table 4 comparisons use `--workers 1`. Each queue is sampled uniformly with replacement from the eight small benchmark circuits, with Python's `random.Random(seed)` and a single RNG stream across the requested sizes. The paper does not publish its random seed or sampled queues, so these values are an explicitly reproducible new run, not an exact bit-for-bit reproduction of Table 4.

## Algorithms and interpretation

* Circuit depth is computed from OpenQASM operations by ASAP layering with per-qubit dependencies; each two-qubit operation occupies one layer. Two-qubit gate counts come from parsed source operations. These are not pytket-native-gate compiled metrics.
* CircPack sorts circuits by descending width (stable ties), searches every contiguous qubit interval in each trap, and places at the earliest skyline height. Ties prefer the earlier trap and lower qubit index. This is the intended modified Skyline behavior described in the paper.
* The published Algorithm 2 pseudocode initializes `mini=0` and then asks whether a nonnegative candidate is `< mini`, so taken literally no placement can be selected. This implementation follows its prose and uses the minimum feasible candidate (initialized to infinity).
* α is checked after a placement. Reaching or exceeding α closes the current batch if more circuits remain. Batch local layer coordinates reset; global layer coordinates include preceding batch durations. A batch boundary represents a reset/cooling opportunity, not modeled physical time.
* FIFO is a first-fit earliest-layer qubit skyline over all 20 qubits. RectPack is a local MaxRects Best-Short-Side-Fit implementation in a fixed-height strip. This captures the comparator family, but does not claim equivalence to the paper's specific `rectpack` package version/heuristic configuration.
* Average utilization is `sum(width × depth)/(qubits × sum(batch makespans))`; LRF is `(serial depth - makespan)/serial depth`. With multiple workers, makespan is the maximum worker makespan and utilization is normalized by all worker qubits over that duration.

## External repositories

The provided PartIIProject is a QEC/Stim-based QCCD operation compiler and simulator, not an OpenQASM QMP batch packer. Its `QCCDCircuit` parser expects Stim circuit text and its routing/operation APIs require architecture-specific objects. QCCDSim parses an OpenQASM subset and models timed gates, ion movement, junction crossings, and fidelity, but its parser currently builds a dependency graph only for CX-like gates; it does not consume CircPack batch placement records or combine multiple independent circuits. Its pinned dependencies are also obsolete for this Python environment. Neither repository was modified. A physical timing/fidelity adapter remains future integration work.

## Results and caveats

`results/reference_table4.csv` transcribes the paper's Table 4 and is reference data, not output from this program. Running the CLI writes `results.csv`, `placements.csv`, `schedule.json`, `run_metadata.json`, `merged_qasm/`, plus CSV/Markdown comparison tables with deltas. The reference is from [the CircPack paper](https://arxiv.org/abs/2512.20554). Fidelity and shuttle values for the new schedules are blank (`NA`), because this logical scheduler does not simulate them. `results/benchmark_metrics_comparison.csv` shows parsed source dimensions next to Table 3: widths and 2Q counts match, while source-level ASAP depths differ from reported precompiled depths on several circuits. This is a known input-preprocessing difference, not a scheduler result.

Table 4 queue seeds and exact samples were not published. The included run uses seed 20554 and samples uniformly with replacement from the 8 small circuits; this alone can change makespan and cutoff counts. Other reasons for Table 4 deltas are the missing pytket 1.33.1 native-gate preprocessing (several source-level depths differ from Table 3), and the locally implemented MaxRects baseline rather than the paper's exact rectpack configuration. CPU scheduling times are environment-specific. The comparison files show observed values and deltas side by side so none of these results are presented as the paper's measurements.

`scripts/reproduce_table4.sh` runs all four queue sizes with seed 20554. Set `SEED` or `OUT` to change the seed/output directory. `--workers N` runs Algorithm 1 and writes per-worker metrics in `worker_metrics.csv`; `scripts/reproduce_multiworker.sh` runs the 1,000/2,000/3,000-circuit, five-worker scale using the same small-circuit source pool. This is a controlled new run, not the paper's undisclosed queue sample.

Benchmark inputs are under `data/benchmarks/`, with upstream names, checksums, and license/source information in `data/benchmarks/SOURCES.md`. If an upstream source file is missing in this checkout, the loader fails loudly rather than synthesizing a circuit.

## Physical-model integration interface

Every placement records `worker_id`, batch, local/global start and end layers, physical qubit mapping, per-qubit trap assignment, and source QASM path. A future adapter can translate merged batches to QCCDSim/PartIIProject operations, replace each abstract layer with operation durations, and resolve junction, gate-zone, and shared shuttle-path contention through a resource-constrained event queue. Until such an adapter validates its event trace and fidelity against those simulators, `makespan` here remains in logical circuit layers.
