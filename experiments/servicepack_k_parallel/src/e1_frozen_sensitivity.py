#!/usr/bin/env python3
"""E1: evaluate the 480 frozen schedules with one shared ListScheduler(K)."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE / "src"))
from common import (FROZEN, RESULTS, TAU_US, build_batch_graph, load_cases,
                    list_schedule, validate_batch_events)  # noqa: E402
from k_schedulers import validate_schedule  # noqa: E402

METHODS = ("B0_CircPack", "B1_CircPack_OptTrap", "B2b_GateLPT_Cutoff",
           "A1_FastF_NoRefine", "A2_FastF_Full")
K_VALUES = (1, 2, 3, 4)


def load_legacy_metrics():
    path = FROZEN / "queue_metrics.csv"
    out = {}
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["model"] in ("S_serialtrap1", "P_gatecap2_sensitivity", "P_gatecap4_sensitivity"):
                out[(row["case"], row["method"], int(row["gate_cap_per_trap"]))] = int(row["physical_makespan_us"])
    return out


def write_csv(path, rows):
    rows = list(rows)
    with path.open("w", newline="", encoding="utf-8") as f:
        if not rows:
            return
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--no-full-traces", action="store_true",
                    help="keep full per-event traces only for configured cases")
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    cases = load_cases()
    if args.case:
        wanted = set(args.case)
        cases = [c for c in cases if c["case"] in wanted]
        assert {c["case"] for c in cases} == wanted
    legacy = load_legacy_metrics()
    queue_rows, batch_rows, validations = [], [], []
    event_path = RESULTS / "e1_event_traces.csv.gz"
    with gzip.open(event_path, "wt", encoding="utf-8", newline="", compresslevel=5) as out:
        writer = csv.DictWriter(out, fieldnames=["case", "method", "k", "batch", "event_id",
            "tenant", "trap", "ion0", "ion1", "start_us", "end_us", "duration_us",
            "remaining_cp_us", "depends_json"])
        writer.writeheader()
        for ci, case in enumerate(cases, 1):
            for method in METHODS:
                sched = case["schedules"][method]
                validate_schedule(case, sched)
                for k in K_VALUES:
                    started = time.process_time()
                    total_ms = 0
                    gates = 0
                    sum_lb = 0
                    sum_work_lb = 0
                    sum_cp_lb = 0
                    idle_by_reason = defaultdict(int)
                    gate_time_by_trap = {0: 0, 1: 0}
                    max_peak = {0: 0, 1: 0}
                    queue_max = 0
                    for bi, batch in enumerate(sched["batches"]):
                        nodes, placements = build_batch_graph(batch["jobs"], None, case,
                            placements_override=batch["placements"], batch_id=bi)
                        result = list_schedule(nodes, k, keep_events=True)
                        check = validate_batch_events(nodes, placements, result["events"], k)
                        validations.append({"case": case["case"], "method": method, "k": k,
                            "batch": bi, "valid": True, "cx_events": check["cx_events"],
                            "makespan_us": check["makespan_us"],
                            "cutoff_after": bool(batch["cutoff_after"]),
                            "gate_total": int(batch["gate_total"])})
                        if k == 1:
                            assert result["makespan_us"] == int(batch["service_bound_us"]), (
                                case["case"], method, bi, result["makespan_us"], batch["service_bound_us"])
                        total_ms += result["makespan_us"]
                        gates += len(nodes)
                        sum_lb += result["lower_bound_us"]
                        sum_work_lb += result["work_lb_us"]
                        sum_cp_lb += result["critical_path_lb_us"]
                        queue_max = max(queue_max, result["optimality_gap_percent"])
                        for t in (0, 1):
                            max_peak[t] = max(max_peak[t], result["peak_by_trap"][str(t)])
                            gate_time_by_trap[t] += TAU_US * sum(n["trap"] == t for n in nodes)
                            for why, value in result["idle_reason_slots_us"][str(t)].items():
                                idle_by_reason[f"trap{t}:{why}"] += int(value)
                        save_events = not args.no_full_traces or ci <= 12
                        if save_events:
                            for e in result["events"]:
                                writer.writerow({"case": case["case"], "method": method, "k": k,
                                    "batch": bi, "event_id": e["id"], "tenant": e["tenant"],
                                    "trap": e["trap"], "ion0": e["ions"][0], "ion1": e["ions"][1],
                                    "start_us": e["start_us"], "end_us": e["end_us"],
                                    "duration_us": e["duration_us"],
                                    "remaining_cp_us": e["remaining_cp_us"],
                                    "depends_json": json.dumps(e["depends"], separators=(",", ":"))})
                        batch_rows.append({"case": case["case"], "family": case["family"],
                            "seed": case["seed"], "n": case["n"], "profile": case["profile"],
                            "method": method, "k": k, "batch": bi, "members_json": json.dumps(batch["jobs"]),
                            "cx_count": len(nodes), "trap0_cx": sum(n["trap"] == 0 for n in nodes),
                            "trap1_cx": sum(n["trap"] == 1 for n in nodes),
                            "makespan_us": result["makespan_us"],
                            "work_lb_us": result["work_lb_us"],
                            "critical_path_lb_us": result["critical_path_lb_us"],
                            "lower_bound_us": result["lower_bound_us"],
                            "gap_percent": result["optimality_gap_percent"],
                            "trap0_peak": result["peak_by_trap"]["0"],
                            "trap1_peak": result["peak_by_trap"]["1"],
                            "trap0_avg_parallelism": result["avg_parallelism_by_trap"]["0"],
                            "trap1_avg_parallelism": result["avg_parallelism_by_trap"]["1"],
                            "idle_reason_slots_us_json": json.dumps(result["idle_reason_slots_us"], sort_keys=True),
                            "logical_depth_layers": batch["logical_makespan_layers"],
                            "cutoff_after": bool(batch["cutoff_after"])})
                    avg_by_trap = {t: (gate_time_by_trap[t] / total_ms if total_ms else 0.0)
                                   for t in (0, 1)}
                    legacy_ms = legacy.get((case["case"], method, k), "")
                    queue_rows.append({"case": case["case"], "family": case["family"],
                        "seed": case["seed"], "n": case["n"], "profile": case["profile"],
                        "method": method, "k": k, "makespan_us": total_ms,
                        "legacy_same_k_makespan_us": legacy_ms,
                        "legacy_delta_us": (total_ms - legacy_ms if legacy_ms != "" else ""),
                        "batch_count": len(sched["batches"]), "cutoff_count": sched["cutoff_count"],
                        "cx_count": gates, "logical_makespan_layers": sched["logical_makespan_layers"],
                        "slot_utilization_percent": 100 * gates * TAU_US / (2 * k * total_ms) if total_ms else 0,
                        "avg_parallelism_trap0": avg_by_trap[0], "avg_parallelism_trap1": avg_by_trap[1],
                        "peak_trap0": max_peak[0], "peak_trap1": max_peak[1],
                        "summed_batch_lower_bound_us": sum_lb,
                        "summed_work_lb_us": sum_work_lb, "summed_critical_path_lb_us": sum_cp_lb,
                        "max_batch_gap_percent": queue_max,
                        "cx_events_checked": gates, "valid": True,
                        "evaluation_cpu_ms": 1000 * (time.process_time() - started)})
            if ci % 10 == 0:
                print(f"evaluated {ci}/{len(cases)} frozen queues", flush=True)
    write_csv(RESULTS / "e1_queue_metrics.csv", queue_rows)
    write_csv(RESULTS / "e1_batch_metrics.csv", batch_rows)
    write_csv(RESULTS / "e1_validation.csv", validations)
    summary = {"queues": len(cases), "methods": len(METHODS), "k_values": list(K_VALUES),
               "queue_records": len(queue_rows), "batch_records": len(batch_rows),
               "event_trace_mode": "full" if not args.no_full_traces else "first_12_cases_full_rest_omitted",
               "event_trace_path": str(event_path),
               "all_validations": all(r["valid"] for r in validations),
               "k1_batch_regression_exact": True,
               "k1_queue_regression_max_abs_delta_us": max((abs(int(r["legacy_delta_us"])) for r in queue_rows if r["k"] == 1), default=0),
               "legacy_k2_k4_mismatches": {str(k): sum(1 for r in queue_rows if r["k"] == k and r["legacy_delta_us"] not in ("", 0, "0")) for k in (2, 4)}}
    (RESULTS / "e1_validation_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
