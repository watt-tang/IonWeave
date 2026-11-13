#!/usr/bin/env python3
"""Run the 5-worker Table 6 workload over repeatable queue seeds."""
from __future__ import annotations

import argparse
import csv
import random
import statistics
from collections import defaultdict
from pathlib import Path

from circpack.benchmarks import load_small_benchmarks
from circpack.model import Circuit
from circpack.schedulers import schedule

ROOT = Path(__file__).resolve().parents[1]
SIZES = (1000, 2000, 3000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--seed-start", type=int, default=20554)
    ap.add_argument("--compiled-metrics", type=Path, default=ROOT / "results/native_compilation/compiled_metrics.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "results/multiworker_sweep")
    args = ap.parse_args()
    with args.compiled_metrics.open(newline="", encoding="utf-8") as f:
        cm = {r["benchmark"]: r for r in csv.DictReader(f)}
    base = load_small_benchmarks()
    catalog = [Circuit(c.circuit_id, c.name, c.qasm_path, int(cm[c.name]["width"]),
                       int(cm[c.name]["depth"]), int(cm[c.name]["two_qubit_gates"]),
                       c.gates, c.source_qubit_ids, c.classical_width, c.source_classical_ids) for c in base]
    args.out.mkdir(parents=True, exist_ok=True)
    raw = []
    for seed in range(args.seed_start, args.seed_start + args.seeds):
        rng = random.Random(seed)
        for size in SIZES:
            queue = []
            for i in range(size):
                src = rng.choice(catalog)
                queue.append(Circuit(f"n{size}-job{i:04d}", src.name, src.qasm_path, src.width, src.depth,
                                     src.two_qubit_gates, src.gates, src.source_qubit_ids,
                                     src.classical_width, src.source_classical_ids))
            result = schedule(queue, "circpack", workers=args.workers)
            for worker in result.workers:
                area = sum(p.width * p.depth for p in worker.placements)
                raw.append({"seed": seed, "size": size, "worker": worker.worker_id,
                            "circuits": len(worker.placements), "makespan_layers": worker.makespan,
                            "average_utilization_percent": 100 * area / (20 * worker.makespan) if worker.makespan else 0,
                            "cutoffs": worker.cutoffs, "worker_pack_seconds": worker.scheduling_seconds,
                            "whole_schedule_seconds": result.scheduling_seconds})
    with (args.out / "raw.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(raw[0])); w.writeheader(); w.writerows(raw)
    groups = defaultdict(list)
    for r in raw: groups[(r["size"], r["worker"])].append(r)
    summary = []
    for (size, worker), rows in sorted(groups.items()):
        out = {"size": size, "worker": worker, "replicates": len(rows)}
        for key in ("circuits", "makespan_layers", "average_utilization_percent", "cutoffs", "worker_pack_seconds", "whole_schedule_seconds"):
            vals = [r[key] for r in rows]
            out[f"{key}_mean"] = statistics.mean(vals)
            out[f"{key}_sd"] = statistics.stdev(vals) if len(vals) > 1 else 0.0
        summary.append(out)
    with (args.out / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0])); w.writeheader(); w.writerows(summary)
    print(f"Wrote {len(raw)} worker schedules over {args.seeds} seeds to {args.out}")
    for row in summary: print(row)


if __name__ == "__main__":
    main()
