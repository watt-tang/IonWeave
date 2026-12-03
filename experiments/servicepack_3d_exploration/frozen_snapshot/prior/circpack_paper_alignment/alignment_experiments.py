#!/usr/bin/env python3
"""Controlled alignment experiments for the public CircPack specification.

Uses only the checked-in local reproduction and fixed Table-III queue pools.
No authors' unpublished implementation or queue traces are assumed.
"""
from __future__ import annotations

import csv
import json
import math
import random
import statistics
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
sys.path.insert(0, str(HERE.parent / "servicepack_v2"))
sys.path.insert(0, str(HERE.parent / "servicepack_pilot"))
import scheduler as sp
import run_paper_queue as paperq
import run_experiment as runner
from circpack.schedulers import _circpack_worker

ALPHA = 170
CAPACITY = 10
SEEDS = tuple(range(90001, 90031))
SIZES = (20, 100, 150, 200)
PAPER_DEPTHS = {k: int(v["depth"]) for k, v in runner.TABLE3.items()}


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def read_local_depths() -> dict[str, int]:
    p = ROOT / "results/native_compilation/compiled_metrics.csv"
    with p.open(newline="", encoding="utf-8") as f:
        return {r["benchmark"]: int(r["depth"]) for r in csv.DictReader(f)}


def with_depths(queue, depths):
    return [replace(j, depth=depths[j.name]) for j in queue]


def schedules(queue):
    a = sp.original_circpack(queue, ALPHA, CAPACITY)
    adaptive = sp.batch_cost_p2(queue, ALPHA, 0, CAPACITY,
                                adaptive_window=True, exact_tail=True)
    f = sp.batch_local_search(adaptive, ALPHA, 0, CAPACITY, max_moves=1)
    return a, f


def root_worker_schedule(queue):
    """Adapt the checked-in reproduction's actual _circpack_worker output."""
    w = _circpack_worker(queue, worker=0, alpha=ALPHA)
    by_id = {j.circuit_id: j for j in queue}
    batches = []
    placements = []
    for batch_id, depth in enumerate(w.batch_makespans):
        root_ps = [p for p in w.placements if p.batch == batch_id]
        jobs = [by_id[p.circuit_id] for p in root_ps]
        ps = []
        for p in root_ps:
            row = {"circuit_id": p.circuit_id, "name": p.circuit_name,
                   "batch": batch_id, "trap": p.trap_ids[0],
                   "mapping": p.qubit_mapping, "width": p.width, "depth": p.depth,
                   "local_start_layer": p.start_layer, "local_end_layer": p.end_layer,
                   "global_start_layer": p.global_start_layer,
                   "global_end_layer": p.global_end_layer,
                   "two_qubit_gates": p.two_qubit_gates}
            ps.append(row)
            placements.append(row)
        loads = [sum(j.two_qubit_gates * sp.GATE_US for j in jobs
                     if next(p for p in ps if p["circuit_id"] == j.circuit_id)["trap"] == t)
                 for t in range(2)]
        batches.append({"batch": batch_id, "jobs": jobs, "placements": ps,
                        "trap_service_us": loads,
                        "service_bound_us": max(loads, default=0),
                        "gate_total": sum(j.two_qubit_gates for j in jobs),
                        "logical_makespan_layers": depth})
    return {"method": "A_root_circpack_worker", "batches": batches,
            "placements": placements, "logical_makespan_layers": w.makespan,
            "logical_utilization_percent": 100 * sum(j.width * j.depth for j in queue) /
                max(1, 20 * w.makespan),
            "cutoff_count": w.cutoffs, "total_2q_gates": sum(j.two_qubit_gates for j in queue),
            "alpha": ALPHA, "capacity_per_trap": CAPACITY,
            "algorithm_cpu_s": w.scheduling_seconds,
            "detail": {"source": "circpack.schedulers._circpack_worker"}}


def per_trap_cutoff_count(queue) -> int:
    """Counterfactual; intentionally does not satisfy published Eq. (7)."""
    ordered = sorted(queue, key=lambda c: -c.width)
    skyline = [[0] * CAPACITY for _ in range(2)]
    trap_gates = [0, 0]
    cutoffs = 0
    for pos, job in enumerate(ordered):
        options = [(max(skyline[t][q:q + job.width]), t, q)
                   for t in range(2) for q in range(CAPACITY - job.width + 1)]
        layer, trap, qstart = min(options)
        for q in range(qstart, qstart + job.width):
            skyline[trap][q] = layer + job.depth
        trap_gates[trap] += job.two_qubit_gates
        if max(trap_gates) >= ALPHA and pos < len(ordered) - 1:
            cutoffs += 1
            trap_gates = [0, 0]
            skyline = [[0] * CAPACITY for _ in range(2)]
    return cutoffs


def exact_sum_distribution(n: int, gate_values: list[int]) -> list[int]:
    counts = [1]
    for _ in range(n):
        nxt = [0] * (len(counts) + max(gate_values))
        for subtotal, multiplicity in enumerate(counts):
            if multiplicity:
                for g in gate_values:
                    nxt[subtotal + g] += multiplicity
        counts = nxt
    return counts


def paper_cutoff_bounds() -> list[dict]:
    gates = [int(r["two_qubit_gates"]) for r in runner.TABLE3.values()
             if r["benchmark"] in paperq.PAPER_SMALL]
    max_gate = max(gates)
    rows = []
    for n, published_cutoffs in zip(SIZES, (0, 4, 5, 8)):
        # Each closed batch is [alpha, alpha+max(C)-1], and the final batch
        # has fewer than alpha gates. This gives a necessary total-gate range.
        lower = published_cutoffs * ALPHA
        upper = published_cutoffs * (ALPHA + max_gate - 1) + ALPHA - 1
        dist = exact_sum_distribution(n, gates)
        total_outcomes = len(gates) ** n
        tail_count = sum(dist[:upper + 1])
        rows.append({
            "n": n, "published_cutoffs": published_cutoffs,
            "uniform_pool_expected_total_cx": n * statistics.mean(gates),
            "necessary_total_cx_min": lower,
            "necessary_total_cx_max": upper,
            "exact_uniform_probability_total_cx_at_most_upper": tail_count / total_outcomes,
            "probability_interpretation": "upper bound on P(cutoffs<=published count), uniform with replacement from 8 small Table-III circuits",
        })
    return rows


def main() -> None:
    local_depths = read_local_depths()
    input_rows = []
    result_rows = []
    tie_rows = []
    per_trap_rows = []
    width_for_order = {}
    for seed in SEEDS:
        for n in SIZES:
            case = f"paper_small_s{seed}_n{n}"
            names = paperq.make_names(seed, n)
            base = runner.circuit_queue(case, names)
            for i, job in enumerate(base):
                width_for_order[i] = job.width
            total_cx = sum(j.two_qubit_gates for j in base)
            per_trap_rows.append({"case": case, "seed": seed, "n": n,
                "global_cutoffs": sp.original_circpack(base, ALPHA, CAPACITY)["cutoff_count"],
                "per_trap_threshold_cutoffs": per_trap_cutoff_count(base),
                "note": "per-trap rule is a hypothesis only and violates the paper's Equation (7) global sum"})
            input_rows.append({"case": case, "seed": seed, "n": n,
                               "total_cx": total_cx,
                               "mean_cx_per_tenant": total_cx / n,
                               "benchmark_counts": json.dumps({name: names.count(name) for name in sorted(set(names))}, sort_keys=True)})
            for profile, depths in (("paper_table3_depth", PAPER_DEPTHS),
                                    ("local_pytket_depth", local_depths)):
                q = with_depths(base, depths)
                current_a, f = schedules(q)
                root_a = root_worker_schedule(q)
                for schedule in (root_a, current_a, f):
                    replay = sp.validate_schedule(schedule, ALPHA, CAPACITY)
                    m = sp.summarize(schedule, replay)
                    result_rows.append({
                        "case": case, "seed": seed, "n": n, "depth_profile": profile,
                    "method": schedule["method"], "total_cx": total_cx,
                        "sum_circuit_depth": sum(j.depth for j in q),
                        "logical_makespan_layers": schedule["logical_makespan_layers"],
                        "logical_utilization_percent": schedule["logical_utilization_percent"],
                        "cutoffs": schedule["cutoff_count"],
                        "batch_count": len(schedule["batches"]),
                        "gate_service_makespan_us": m["physical_gate_makespan_us"],
                        "gate_zone_utilization_percent": m["gate_zone_utilization_percent"],
                        "trap_imbalance_percent": m["mean_trap_imbalance_percent"],
                        "algorithm_cpu_s": schedule["algorithm_cpu_s"],
                        "replay_valid": replay["valid"],
                    })

            if n == 200:
                q = with_depths(base, PAPER_DEPTHS)
                orderings = {
                    "stable_input_ties": list(q),
                    "depth_desc_ties": sorted(q, key=lambda j: (-j.depth, j.circuit_id)),
                    "cx_desc_ties": sorted(q, key=lambda j: (-j.two_qubit_gates, j.circuit_id)),
                    "name_ties": sorted(q, key=lambda j: (j.name, j.circuit_id)),
                }
                for tie_name, ordered in orderings.items():
                    s = sp.original_circpack(ordered, ALPHA, CAPACITY)
                    replay = sp.validate_schedule(s, ALPHA, CAPACITY)
                    tie_rows.append({"case": case, "seed": seed, "tie_rule": tie_name,
                        "logical_makespan_layers": s["logical_makespan_layers"],
                        "logical_utilization_percent": s["logical_utilization_percent"],
                        "cutoffs": s["cutoff_count"], "total_cx": total_cx,
                        "replay_valid": replay["valid"]})

    write_csv(OUT / "depth_control.csv", result_rows)
    write_csv(OUT / "queue_inputs.csv", input_rows)
    write_csv(OUT / "skyline_tie_sensitivity.csv", tie_rows)
    write_csv(OUT / "per_trap_cutoff_hypothesis.csv", per_trap_rows)
    write_csv(OUT / "cutoff_uniform_probability_bounds.csv", paper_cutoff_bounds())

    # Small hand-checkable cases expose literal pseudocode errors without
    # implementing them as a silently accepted alternate scheduler.
    hand = [
        {"case": "one tenant q=2,d=3", "init_min_i": 0,
         "candidate_layers": [0, 0], "literal_strict_less_update_possible": False,
         "literal_result": "Trap remains initialization value; no placement chosen",
         "intended_result": "Trap 0, qstart 0, start layer 0"},
        {"case": "two tenants q=2,d=3 then q=2,d=1", "init_min_i": 0,
         "candidate_layers": [0, 0], "literal_strict_less_update_possible": False,
         "literal_result": "Second tenant also sees no selected candidate",
         "intended_result": "Trap 0, qstart 0, start layer 3"},
    ]
    (OUT / "algorithm2_pseudocode_cases.json").write_text(json.dumps({
        "paper_version": "arXiv 2512.20554v2, Algorithm 2 lines 11-19",
        "cases": hand,
        "analysis": [
            "Literal min_i=0 combined with min_cur<min_i cannot select nonnegative skyline candidates.",
            "The assignment line indexes G using min_i (time) rather than qs_i (qubit position).",
            "The local intended interpretation initializes the best layer to infinity and writes qs_i:qs_i+q_i.",
            "These are proven pseudocode defects/typos; without author source their presence in implementation is unknown."
        ]}, indent=2), encoding="utf-8")

    summary = {
        "paper": "arXiv:2512.20554v2; published IEEE TQE Vol.7, article sequence 2500215",
        "paired_cases": len(input_rows), "paired_schedule_rows": len(result_rows),
        "tie_sensitivity_cases": len(tie_rows),
        "counterfactual_cutoff_cases": len(per_trap_rows),
        "depth_profiles": ["paper_table3_depth", "local_pytket_depth"],
        "queue_seeds": list(SEEDS), "queue_sizes": list(SIZES),
        "sampling": "same deterministic uniform-with-replacement small Table-III queue generator as servicepack_v2",
        "hardware": {"traps": 2, "capacity_per_trap": CAPACITY, "alpha": ALPHA,
                     "alpha_semantics": "place whole circuit; close nonterminal batch after cumulative CX >= alpha"},
        "paper_queue_seed_disclosure": "none found in full paper text",
        "source_disclosure": "no author CircPack repository/source snapshot found in local project or linked public records during this audit",
        "note": "Table-IV published single-run values cannot be reproduced exactly without its sampled queue and author's implementation. This is a paired local algorithm interpretation, not a recovered author run."
    }
    (OUT / "alignment_metadata.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
