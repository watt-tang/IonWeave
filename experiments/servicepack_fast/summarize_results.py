#!/usr/bin/env python3
"""Build compact quality, timing, and use-case summaries from raw outputs."""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"


def read_csv(name):
    with (OUT / name).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(name, rows):
    path = OUT / name
    if not rows:
        path.write_text("", encoding="utf-8"); return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader(); w.writerows(rows)


def main():
    eq = read_csv("equivalence_all_480.csv")
    groups = defaultdict(list)
    for r in eq:
        groups[(r["family"], int(r["n"]), r["profile"])].append(r)
    quality = []
    for (family, n, profile), rows in sorted(groups.items()):
        gains = [(int(r["circpack_makespan_us"]) - int(r["f_makespan_us"])) /
                 max(1, int(r["circpack_makespan_us"])) * 100 for r in rows]
        quality.append({"family": family, "n": n, "profile": profile, "queues": len(rows),
            "mean_circpack_service_us": statistics.mean(int(r["circpack_makespan_us"]) for r in rows),
            "mean_servicepack_f_service_us": statistics.mean(int(r["f_makespan_us"]) for r in rows),
            "mean_improvement_percent": statistics.mean(gains),
            "median_improvement_percent": statistics.median(gains),
            "wins": sum(x > 0 for x in gains), "ties": sum(x == 0 for x in gains),
            "losses": sum(x < 0 for x in gains),
            "mean_f_gate_utilization_percent": statistics.mean(float(r["f_utilization_percent"]) for r in rows),
            "exact_fast_f_schedule_matches": sum(r["fast_exactly_equal_to_f"] == "True" for r in rows)})
    write_csv("quality_summary.csv", quality)

    timing = read_csv("timing_repeated_raw.csv")
    tgroups = defaultdict(list)
    for r in timing:
        tgroups[(r["family"], int(r["n"]), r["method"])].append(r)
    timing_summary = []
    for (family, n, method), rows in sorted(tgroups.items()):
        medians = [float(r["cpu_median_ms"]) for r in rows]
        p95s = [float(r["cpu_p95_empirical_ms"]) for r in rows]
        timing_summary.append({"family": family, "n": n, "method": method,
            "sample_queues": len(rows), "median_queue_cpu_ms": statistics.median(medians),
            "mean_queue_cpu_ms": statistics.mean(medians),
            "p95_queue_median_cpu_ms": sorted(medians)[min(len(medians)-1, math.ceil(.95*len(medians))-1)],
            "median_within_queue_p95_cpu_ms": statistics.median(p95s)})
    write_csv("timing_summary.csv", timing_summary)

    lookup = {(r["family"], r["n"], r["method"]): r for r in timing_summary}
    speedups = []
    for fam, n, method in sorted(lookup):
        if method != "fast_f": continue
        old = lookup[(fam, n, "original_f")]
        new = lookup[(fam, n, "fast_f")]
        speedups.append({"family": fam, "n": n,
            "original_f_median_cpu_ms": old["median_queue_cpu_ms"],
            "fast_f_median_cpu_ms": new["median_queue_cpu_ms"],
            "speedup_x": float(old["median_queue_cpu_ms"]) / max(1e-12, float(new["median_queue_cpu_ms"])),
            "original_f_p95_queue_median_ms": old["p95_queue_median_cpu_ms"],
            "fast_f_p95_queue_median_ms": new["p95_queue_median_cpu_ms"]})
    write_csv("timing_speedup.csv", speedups)

    # Paired one-shot/amortized estimate on precisely the queues for which
    # repeated timings were recorded. This avoids mixing sample sets.
    quality_by_case = {r["case"]: r for r in eq if r["family"] == "holdout"}
    timing_by_case_method = {(r["case"], r["method"]): r for r in timing}
    service_groups = defaultdict(list)
    for (case, method), tr in timing_by_case_method.items():
        if method == "circpack" and case in quality_by_case:
            service_groups[int(quality_by_case[case]["n"])].append(case)
    scenarios = []
    for n, case_ids in sorted(service_groups.items()):
        paired = []
        thresholds = []
        for case in case_ids:
            qr = quality_by_case[case]
            ca = timing_by_case_method[(case, "circpack")]
            ff = timing_by_case_method[(case, "fast_f")]
            service_a = int(qr["circpack_makespan_us"]) / 1000.0
            service_f = int(qr["fast_makespan_us"]) / 1000.0
            cpu_a = float(ca["cpu_median_ms"]); cpu_f = float(ff["cpu_median_ms"])
            gain_exec = service_a - service_f
            extra_sched = cpu_f - cpu_a
            one_a = service_a + cpu_a; one_f = service_f + cpu_f
            paired.append({"service_a": service_a, "service_f": service_f,
                "cpu_a": cpu_a, "cpu_f": cpu_f, "one_a": one_a, "one_f": one_f,
                "offline_pct": 100*gain_exec/max(1e-12,service_a),
                "one_pct": 100*(one_a-one_f)/max(1e-12,one_a)})
            if gain_exec > 0:
                thresholds.append(max(1, math.ceil(extra_sched/gain_exec)) if extra_sched > 0 else 1)
            else:
                thresholds.append(None)
        gains = [x["one_pct"] for x in paired]
        valid_thresholds = [x for x in thresholds if x is not None]
        scenarios.append({"n": n, "paired_timed_queues": len(paired),
            "circpack_cx_service_mean_ms": statistics.mean(x["service_a"] for x in paired),
            "fast_f_cx_service_mean_ms": statistics.mean(x["service_f"] for x in paired),
            "offline_execution_improvement_mean_percent": statistics.mean(x["offline_pct"] for x in paired),
            "circpack_median_scheduler_cpu_ms": statistics.median(x["cpu_a"] for x in paired),
            "fast_f_median_scheduler_cpu_ms": statistics.median(x["cpu_f"] for x in paired),
            "fast_f_extra_scheduler_cpu_median_ms": statistics.median(x["cpu_f"]-x["cpu_a"] for x in paired),
            "single_shot_total_improvement_median_percent": statistics.median(gains),
            "single_shot_fast_f_wins": sum(x > 0 for x in gains),
            "single_shot_ties": sum(x == 0 for x in gains),
            "single_shot_losses": sum(x < 0 for x in gains),
            "break_even_shots_median_when_service_saves": statistics.median(valid_thresholds) if valid_thresholds else "n/a",
            "break_even_shots_p95_when_service_saves": sorted(valid_thresholds)[min(len(valid_thresholds)-1, math.ceil(.95*len(valid_thresholds))-1)] if valid_thresholds else "n/a",
            "shot_reuse_assumption": "same queue and placement reused; model omits reset/cooling/host-cloud orchestration"})
    write_csv("deployment_scenarios.csv", scenarios)

    cold = read_csv("timing_cold_invocations.csv")
    cold_groups = defaultdict(list)
    for r in cold:
        cold_groups[(r["family"], int(r["n"]), r["method"])].append(float(r["cold_invocation_cpu_ms"]))
    cold_summary = [{"family": k[0], "n": k[1], "method": k[2],
                     "sample_count": len(v), "median_first_invocation_cpu_ms": statistics.median(v)}
                    for k, v in sorted(cold_groups.items())]
    write_csv("timing_cold_summary.csv", cold_summary)
    print(json.dumps({"equivalence": len(eq), "all_exact": all(r["fast_exactly_equal_to_f"] == "True" for r in eq),
                      "quality_groups": len(quality), "timing_groups": len(timing_summary),
                      "scenario_rows": scenarios}, indent=2))


if __name__ == "__main__":
    main()
