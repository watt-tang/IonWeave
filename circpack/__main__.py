from __future__ import annotations

import argparse
import csv
import random
from pathlib import Path

from .benchmarks import load_small_benchmarks
from .model import Circuit
from .schedulers import schedule
from .export import write_experiment

def load_paper_reference(path: Path):
    import csv
    result = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            size = int(row["size"])
            result.setdefault(size, {})[row["method"]] = {
                "makespan": int(row["makespan_layers"]), "cutoffs": int(row["cutoffs"]),
                "shuttles": int(row["shuttles"]), "fidelity": float(row["fidelity_percent"]),
                "utilization": float(row["average_utilization_percent"]),
                "lrf": float(row["lrf_percent"]) if row["lrf_percent"] else None,
                "seconds": float(row["seconds"]) if row["seconds"] else None,
            }
    return result


def main():
    parser = argparse.ArgumentParser(description="Run CircPack logical schedule experiments")
    parser.add_argument("--sizes", nargs="+", type=int, default=[20, 100, 150, 200])
    parser.add_argument("--seed", type=int, default=20554)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--compiled-metrics", type=Path, default=None,
                        help="Use width/depth/2Q counts from the pytket Table 3 compiler report")
    parser.add_argument("--methods", nargs="+", choices=("serial", "fifo", "rectpack", "circpack"),
                        default=("serial", "fifo", "rectpack", "circpack"))
    parser.add_argument("--out", type=Path, default=Path("results/run"))
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be positive")
    catalog = load_small_benchmarks()
    depth_model = "source-QASM ASAP layers"
    if args.compiled_metrics is not None:
        with args.compiled_metrics.open(newline="", encoding="utf-8") as f:
            compiled = {row["benchmark"]: row for row in csv.DictReader(f)}
        missing = sorted({c.name for c in catalog} - set(compiled))
        if missing:
            parser.error(f"compiled metrics missing Table 4 circuits: {missing}")
        catalog = [Circuit(c.circuit_id, c.name, c.qasm_path,
                           int(compiled[c.name]["width"]), int(compiled[c.name]["depth"]),
                           int(compiled[c.name]["two_qubit_gates"]), c.gates,
                           c.source_qubit_ids, c.classical_width, c.source_classical_ids) for c in catalog]
        depth_model = "pytket==1.33.1: DecomposeBoxes + DecomposeMultiQubitsCX + AutoRebase(TK1,CX,Measure,Reset,Barrier)"
    reference_path = Path(__file__).resolve().parents[1] / "results" / "reference_table4.csv"
    reference = load_paper_reference(reference_path)
    rng = random.Random(args.seed)
    queues: dict[int, list[Circuit]] = {}
    all_results = {}
    for size in args.sizes:
        queue = []
        for idx in range(size):
            source = rng.choice(catalog)
            queue.append(Circuit(f"n{size}-job{idx:03d}", source.name, source.qasm_path,
                                 source.width, source.depth, source.two_qubit_gates,
                                 source.gates, source.source_qubit_ids, source.classical_width,
                                 source.source_classical_ids))
        queues[size] = queue
        all_results[size] = {method: schedule(queue, method, args.workers) for method in args.methods}
    write_experiment(args.out, args.seed, queues, all_results, reference, depth_model)
    print(f"Wrote logical results to {args.out.resolve()}")
    print("Queue sampling: uniform with replacement; one seeded RNG stream across sizes.")
    print("Shuttles/fidelity are NA: no physical QCCD simulation was run.")


if __name__ == "__main__":
    main()
