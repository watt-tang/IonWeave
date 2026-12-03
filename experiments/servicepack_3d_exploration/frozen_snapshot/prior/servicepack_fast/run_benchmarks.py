#!/usr/bin/env python3
"""Exact schedule equivalence and isolated CPU timing for ServicePack Fast-F."""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / "results"
V2 = ROOT / "experiments" / "servicepack_v2"
sys.path.insert(0, str(V2))
sys.path.insert(0, str(HERE))

import run_experiment as runner
import run_paper_queue as paper
import scheduler as sp
import fast_scheduler as fast

ALPHA, CAPACITY, OVERHEAD = 170, 10, 0
HOLDOUT_SEEDS = tuple(range(70001, 70031))
SIZES = (20, 50, 100, 200)
PROFILES = ("uniform", "homogeneous", "heterogeneous")
PAPER_SEEDS = tuple(range(90001, 90031))
PAPER_SIZES = (20, 100, 150, 200)


def csv_write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        writer.writeheader(); writer.writerows(rows)


def old_f(queue):
    seed = sp.batch_cost_p2(queue, ALPHA, OVERHEAD, CAPACITY,
                            adaptive_window=True, exact_tail=True)
    return sp.batch_local_search(seed, ALPHA, OVERHEAD, CAPACITY, max_moves=1)


def fast_f(queue):
    fast._exact_bound_sorted.cache_clear()
    return fast.fast_f(queue, ALPHA, OVERHEAD, CAPACITY)


def cases():
    result = []
    for seed in HOLDOUT_SEEDS:
        for n in SIZES:
            for profile in PROFILES:
                key = f"holdout_s{seed}_n{n}_{profile}"
                q = runner.circuit_queue(key, runner.make_holdout(seed, n, profile))
                result.append((key, "holdout", seed, n, profile, q))
    for seed in PAPER_SEEDS:
        for n in PAPER_SIZES:
            key = f"paper_small_s{seed}_n{n}"
            q = runner.circuit_queue(key, paper.make_names(seed, n))
            result.append((key, "paper_small", seed, n, "uniform_8_benchmark_pool", q))
    return result


def normalized(schedule: dict) -> dict:
    return {
        "batches": [{"jobs": [j.circuit_id for j in b["jobs"]],
                     "gate_total": b["gate_total"],
                     "trap_service_us": list(b["trap_service_us"]),
                     "service_bound_us": b["service_bound_us"],
                     "logical_makespan_layers": b["logical_makespan_layers"]}
                    for b in schedule["batches"]],
        "placements": sorted(({"circuit_id": p["circuit_id"], "trap": p["trap"],
                               "mapping": list(p["mapping"]),
                               "local_start_layer": p["local_start_layer"],
                               "local_end_layer": p["local_end_layer"],
                               "width": p["width"], "depth": p["depth"]}
                              for p in schedule["placements"]),
                             key=lambda p: p["circuit_id"]),
        "cutoff_count": schedule["cutoff_count"],
        "logical_makespan_layers": schedule["logical_makespan_layers"],
        "logical_utilization_percent": schedule["logical_utilization_percent"],
        "total_2q_gates": schedule["total_2q_gates"],
    }


def schedule_for(method, q):
    if method == "circpack":
        return sp.original_circpack(q, ALPHA, CAPACITY)
    if method == "original_f":
        return old_f(q)
    if method == "fast_f":
        return fast_f(q)
    raise KeyError(method)


def equivalence_run(all_cases):
    rows, per_method = [], []
    placement_rows = []
    trace_path = OUT / "schedules_all_480.json.gz"
    with gzip.open(trace_path, "wt", encoding="utf-8", compresslevel=6) as traces:
        traces.write("[")
        for ix, (case, family, seed, n, profile, q) in enumerate(all_cases, 1):
            a = schedule_for("circpack", q)
            f0 = schedule_for("original_f", q)
            ff = schedule_for("fast_f", q)
            norm_old, norm_fast = normalized(f0), normalized(ff)
            same = norm_old == norm_fast
            if not same:
                raise AssertionError(f"Fast-F diverged from original F: {case}")
            if ix > 1:
                traces.write(",")
            json.dump({"case": case, "family": family, "seed": seed, "n": n,
                       "profile": profile, "circpack": normalized(a),
                       "servicepack_f": norm_fast}, traces, separators=(",", ":"))
            reports = {}
            for name, schedule in (("circpack", a), ("original_f", f0), ("fast_f", ff)):
                replay = sp.validate_schedule(schedule, ALPHA, CAPACITY)
                assert replay["valid"] and replay["gate_events"] == sum(j.two_qubit_gates for j in q)
                summary = sp.summarize(schedule, replay, OVERHEAD)
                reports[name] = summary
                per_method.append({"case": case, "family": family, "seed": seed, "n": n,
                    "profile": profile, "method": name, "valid": replay["valid"],
                    "gate_events": replay["gate_events"], **summary})
            rows.append({"case": case, "family": family, "seed": seed, "n": n,
                "profile": profile, "fast_exactly_equal_to_f": same,
                "circpack_schedule_sha256": hashlib.sha256(json.dumps(normalized(a), sort_keys=True).encode()).hexdigest(),
                "f_schedule_sha256": hashlib.sha256(json.dumps(norm_old, sort_keys=True).encode()).hexdigest(),
                "fast_schedule_sha256": hashlib.sha256(json.dumps(norm_fast, sort_keys=True).encode()).hexdigest(),
                "circpack_batches": reports["circpack"]["batch_count"],
                "f_batches": reports["original_f"]["batch_count"],
                "circpack_makespan_us": reports["circpack"]["physical_gate_makespan_us"],
                "f_makespan_us": reports["original_f"]["physical_gate_makespan_us"],
                "fast_makespan_us": reports["fast_f"]["physical_gate_makespan_us"],
                "circpack_utilization_percent": reports["circpack"]["gate_zone_utilization_percent"],
                "f_utilization_percent": reports["original_f"]["gate_zone_utilization_percent"],
                "schedule_valid": True})
            for name, schedule in (("circpack", a), ("fast_f", ff)):
                batch_of = {j.circuit_id: bi for bi, b in enumerate(schedule["batches"])
                            for j in b["jobs"]}
                job_by_id = {j.circuit_id: j for j in q}
                for p in schedule["placements"]:
                    job = job_by_id[p["circuit_id"]]
                    placement_rows.append({"case": case, "family": family, "seed": seed,
                        "n": n, "profile": profile, "method": name,
                        "circuit_id": job.circuit_id, "benchmark": job.name,
                        "width": job.width, "depth": job.depth, "cx_count": job.two_qubit_gates,
                        "batch": batch_of[job.circuit_id], "trap": p["trap"],
                        "mapping_json": json.dumps(p["mapping"], separators=(",", ":")),
                        "start_layer": p["local_start_layer"], "end_layer": p["local_end_layer"]})
            if ix % 20 == 0:
                print(f"validated {ix}/{len(all_cases)} queues", flush=True)
        traces.write("]")
    csv_write(OUT / "equivalence_all_480.csv", rows)
    csv_write(OUT / "schedule_metrics_all_480.csv", per_method)
    csv_write(OUT / "placement_details_all_480.csv", placement_rows)
    meta = {"cases": len(rows), "fast_f_exact_matches": sum(r["fast_exactly_equal_to_f"] for r in rows),
        "valid_schedule_records": len(per_method), "alpha": ALPHA,
        "alpha_semantics": "whole-circuit overshoot crossing; terminal batch retained",
        "trap_count": 2, "capacity_per_trap": CAPACITY, "comm_cap": 0,
        "gate_us": sp.GATE_US, "seed_ranges": {"holdout": [70001, 70030], "paper": [90001, 90030]},
        "runtime": platform.python_version(), "numpy": __import__("numpy").__version__}
    (OUT / "equivalence_metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return rows


def invoke_timed(method, q):
    if method == "fast_f":
        fast._exact_bound_sorted.cache_clear()
    start_cpu = time.process_time(); start_wall = time.perf_counter()
    schedule = schedule_for(method, q)
    return schedule, (time.process_time() - start_cpu) * 1e3, (time.perf_counter() - start_wall) * 1e3


def timing_run(all_cases, repeats=7):
    # Timing subset: five fixed holdout seeds for every N/profile plus five paper seeds/N.
    selected = [x for x in all_cases if
        (x[1] == "holdout" and x[2] in (70001, 70007, 70013, 70019, 70029)) or
        (x[1] == "paper_small" and x[2] in (90001, 90008, 90015, 90022, 90030))]
    methods = ("circpack", "original_f", "fast_f")
    # One un-warmed scheduler call per method/case is recorded separately.
    cold_rows, timed_rows = [], []
    for ix, item in enumerate(selected, 1):
        case, family, seed, n, profile, q = item
        for method in methods:
            _, cpu_ms, wall_ms = invoke_timed(method, q)
            cold_rows.append({"case": case, "family": family, "seed": seed, "n": n,
                "profile": profile, "method": method, "cold_invocation_cpu_ms": cpu_ms,
                "cold_invocation_wall_ms": wall_ms})
        # Warm up one call each; then interleave in deterministic rotation.
        for method in methods:
            invoke_timed(method, q)
        samples = {m: [] for m in methods}
        for rep in range(repeats):
            order = list(methods)
            shift = (rep + seed) % len(order)
            order = order[shift:] + order[:shift]
            for method in order:
                _, cpu_ms, wall_ms = invoke_timed(method, q)
                samples[method].append((cpu_ms, wall_ms))
        for method in methods:
            cpu = [x[0] for x in samples[method]]; wall = [x[1] for x in samples[method]]
            ordered = sorted(cpu)
            p95 = ordered[min(len(ordered)-1, math.ceil(.95 * len(ordered))-1)]
            timed_rows.append({"case": case, "family": family, "seed": seed, "n": n,
                "profile": profile, "method": method, "repeats": repeats,
                "cpu_median_ms": statistics.median(cpu), "cpu_p95_empirical_ms": p95,
                "wall_median_ms": statistics.median(wall), "wall_p95_empirical_ms":
                    sorted(wall)[min(len(wall)-1, math.ceil(.95*len(wall))-1)],
                "cpu_samples_ms": json.dumps(cpu, separators=(",", ":"))})
        if ix % 10 == 0:
            print(f"timed {ix}/{len(selected)} representative queues", flush=True)
    csv_write(OUT / "timing_cold_invocations.csv", cold_rows)
    csv_write(OUT / "timing_repeated_raw.csv", timed_rows)
    grouped = {}
    for row in timed_rows:
        grouped.setdefault((row["family"], row["n"], row["method"]), []).append(row)
    summary = []
    for (family, n, method), vals in sorted(grouped.items()):
        med = [float(v["cpu_median_ms"]) for v in vals]
        p95 = [float(v["cpu_p95_empirical_ms"]) for v in vals]
        wall = [float(v["wall_median_ms"]) for v in vals]
        summary.append({"family": family, "n": n, "method": method,
            "queue_count": len(vals), "queue_median_cpu_ms": statistics.median(med),
            "queue_mean_cpu_ms": statistics.mean(med), "queue_p95_cpu_ms":
                sorted(med)[min(len(med)-1, math.ceil(.95*len(med))-1)],
            "median_within_queue_p95_cpu_ms": statistics.median(p95),
            "queue_median_wall_ms": statistics.median(wall)})
    csv_write(OUT / "timing_summary.csv", summary)
    # Measure interpreter/import cost separately from scheduling.
    probe = "import sys;sys.path.insert(0,sys.argv[1]);sys.path.insert(0,sys.argv[2]);import run_experiment,fast_scheduler"
    startup = []
    for idx in range(7):
        t0 = time.perf_counter()
        proc = subprocess.run([sys.executable, "-c", probe, str(V2), str(HERE)],
                              capture_output=True, text=True, check=True)
        startup.append((time.perf_counter() - t0) * 1000)
    (OUT / "startup_measurement.json").write_text(json.dumps({
        "measurement": "fresh subprocess import of old scheduler stack and Fast-F; excludes queue creation and any scheduler invocation",
        "samples_wall_ms": startup, "median_wall_ms": statistics.median(startup),
        "python": sys.version, "platform": platform.platform()}, indent=2), encoding="utf-8")
    return summary


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=("all", "equivalence", "timing"), default="all")
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    all_cases = cases()
    # Warm all import/catalog paths before any standalone measurement.
    warm = runner.circuit_queue("warm_fast_f", runner.make_holdout(70001, 20, "uniform"))
    old_f(warm); fast_f(warm)
    if args.mode in ("all", "equivalence"):
        equivalence_run(all_cases)
    if args.mode in ("all", "timing"):
        timing_run(all_cases, args.repeats)
    print(f"completed mode={args.mode}; output={OUT}", flush=True)


if __name__ == "__main__":
    main()
