#!/usr/bin/env python3
"""Trace α=170 accounting and quantify the Table 4 N=200 cutoff discrepancy."""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--schedule", type=Path, required=True)
    ap.add_argument("--seed-sweep", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    with (ROOT / "results/reference_table3.csv").open(newline="", encoding="utf-8") as f:
        table3 = list(csv.DictReader(f))
    gates = [int(r["two_qubit_gates"]) for r in table3 if int(r["id"]) <= 8]
    alpha = 170
    doc = json.loads(args.schedule.read_text(encoding="utf-8"))
    run200 = next(r for r in doc["runs"] if r["size"] == 200)
    queue_gates = [int(c["two_qubit_gates"]) for c in run200["queue"]]
    method = run200["methods"]["circpack"]
    batches: dict[int, int] = defaultdict(int)
    for p in method["workers"][0]["placements"]: batches[p["batch"]] += int(p["two_qubit_gates"])

    # Exact integer convolution for i.i.d. uniform draws from the eight Table3
    # small-circuit 2Q counts. Eight cutoff boundaries imply nine batches. Each
    # completed batch crosses 170 on one final circuit of at most 30 CX gates;
    # the last batch also remains below 170+30 when it does not close.
    dist = {0: 1}
    for _ in range(200):
        nxt = defaultdict(int)
        for total, count in dist.items():
            for value in gates: nxt[total + value] += count
        dist = nxt
    max_with_8_cuts = 9 * (alpha + max(gates) - 1)
    event_count = sum(count for total, count in dist.items() if total <= max_with_8_cuts)
    total_outcomes = 8 ** 200
    probability_bound = event_count / total_outcomes
    report = {
        "seed": doc["seed"], "queue_size": 200, "alpha_2q_gates": alpha,
        "small_table3_2q_gate_counts": gates,
        "uniform_with_replacement_mean_2q_per_circuit": sum(gates) / len(gates),
        "uniform_expected_total_2q_gates": 200 * sum(gates) / len(gates),
        "this_queue_total_2q_gates": sum(queue_gates),
        "this_queue_circuit_frequencies": {name: sum(c["benchmark"] == name for c in run200["queue"])
                                           for name in sorted({c["benchmark"] for c in run200["queue"]})},
        "this_queue_circpack_cutoff_count": method["metrics"]["cutoffs"],
        "this_queue_circpack_batch_2q_totals": dict(sorted(batches.items())),
        "gate_count_needed_for_at_most_8_cutoffs_upper_bound": max_with_8_cuts,
        "uniform_iid_probability_upper_bound_for_8_or_fewer_cutoffs": probability_bound,
        "probability_log10": math.log10(probability_bound) if probability_bound else None,
        "interpretation": "The observed 14 cutoffs are consistent with the implemented after-placement alpha threshold and this uniform queue. Under the stated uniform model, 8 cutoffs require an exceptionally low total gate count (at most 1791), whose exact probability is the reported bound. The paper does not publish its sampled queue/seed, so its 8 cannot be tied to this exact trace; the discrepancy is not fixed by changing Skyline placement or cutoff timing.",
        "paper_pseudocode_note": "Algorithm 2's mini=0 followed by candidate<mini cannot select a nonnegative feasible layer. The implementation follows the prose and initializes the best candidate as unset/infinity; a deterministic unit test covers this case.",
    }
    if args.seed_sweep and args.seed_sweep.exists():
        with args.seed_sweep.open(newline="", encoding="utf-8") as f:
            sweep = list(csv.DictReader(f))
        rows = [r for r in sweep if int(r["size"]) == 200 and r["method"] == "circpack"]
        report["seed_sweep"] = {"replicates": len(rows),
                                "cutoff_values": [int(r["cutoffs"]) for r in rows],
                                "gate_totals": [int(r["total_2q_gates"]) for r in rows]}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__": main()
