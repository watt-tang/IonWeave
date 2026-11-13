#!/usr/bin/env python3
"""Repeat Table 4 logical schedules over explicit queue seeds."""
from __future__ import annotations

import argparse
import csv
import random
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from circpack.benchmarks import load_small_benchmarks
from circpack.model import Circuit
from circpack.schedulers import schedule

ROOT = Path(__file__).resolve().parents[1]
SIZES = (20, 100, 150, 200)
METHODS = ("serial", "fifo", "rectpack", "circpack")


def load_catalog(metrics: Path):
    with metrics.open(newline="", encoding="utf-8") as f:
        compiled = {r["benchmark"]: r for r in csv.DictReader(f)}
    src = load_small_benchmarks()
    return [Circuit(c.circuit_id, c.name, c.qasm_path,
                    int(compiled[c.name]["width"]), int(compiled[c.name]["depth"]),
                    int(compiled[c.name]["two_qubit_gates"]), c.gates,
                    c.source_qubit_ids, c.classical_width, c.source_classical_ids) for c in src]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=30)
    ap.add_argument("--seed-start", type=int, default=20554)
    ap.add_argument("--compiled-metrics", type=Path, default=ROOT / "results/native_compilation/compiled_metrics.csv")
    ap.add_argument("--out", type=Path, default=ROOT / "results/sampling_sweep")
    args = ap.parse_args()
    catalog = load_catalog(args.compiled_metrics)
    args.out.mkdir(parents=True, exist_ok=True)
    raw, frequencies = [], []
    for offset in range(args.seeds):
        seed = args.seed_start + offset
        rng = random.Random(seed)
        for size in SIZES:
            queue = []
            counts = Counter()
            for i in range(size):
                src = rng.choice(catalog)
                counts[src.name] += 1
                queue.append(Circuit(f"n{size}-job{i:03d}", src.name, src.qasm_path,
                                     src.width, src.depth, src.two_qubit_gates, src.gates,
                                     src.source_qubit_ids, src.classical_width, src.source_classical_ids))
            gates = sum(c.two_qubit_gates for c in queue)
            frequencies.append({"seed": seed, "size": size, "total_2q_gates": gates,
                                **{c.name: counts[c.name] for c in catalog}})
            for method in METHODS:
                r = schedule(queue, method)
                raw.append({"seed": seed, "size": size, "method": method,
                            "total_2q_gates": gates, "makespan_layers": r.makespan,
                            "cutoffs": r.cutoffs, "average_utilization_percent": 100 * r.average_utilization,
                            "lrf_percent": r.lrf_percent,
                            "scheduling_seconds": r.scheduling_seconds})
    with (args.out / "raw.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(raw[0])); w.writeheader(); w.writerows(raw)
    with (args.out / "sampled_frequencies.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(frequencies[0])); w.writeheader(); w.writerows(frequencies)
    grouped = defaultdict(list)
    for row in raw: grouped[(row["size"], row["method"])].append(row)
    summary = []
    for (size, method), rows in sorted(grouped.items()):
        row = {"size": size, "method": method, "replicates": len(rows)}
        for key in ("total_2q_gates", "makespan_layers", "cutoffs", "average_utilization_percent", "lrf_percent", "scheduling_seconds"):
            vals = [r[key] for r in rows if r[key] is not None]
            row[f"{key}_mean"] = statistics.mean(vals) if vals else None
            row[f"{key}_sd"] = statistics.stdev(vals) if len(vals) > 1 else 0.0 if vals else None
        summary.append(row)
    with (args.out / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0])); w.writeheader(); w.writerows(summary)
    print(f"Wrote {len(raw)} seeded logical schedules over {args.seeds} queue seeds to {args.out}")
    for row in summary: print(row)


if __name__ == "__main__":
    main()
