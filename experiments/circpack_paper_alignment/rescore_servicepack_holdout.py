#!/usr/bin/env python3
"""Score the true checked-in CircPack worker against saved ServicePack F runs."""
from __future__ import annotations

import csv
import importlib.util
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
V2 = HERE.parent / "servicepack_v2"
sys.path.insert(0, str(V2))
sys.path.insert(0, str(HERE.parent / "servicepack_pilot"))
spec = importlib.util.spec_from_file_location("servicepack_v2_runner", V2 / "run_experiment.py")
runner = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(runner)
import scheduler as sp
from alignment_experiments import root_worker_schedule


def main() -> None:
    source = ROOT / "experiments/servicepack_v2/results/primary_results.csv"
    with source.open(newline="", encoding="utf-8") as f:
        old = list(csv.DictReader(f))
    f_rows = {r["case"]: r for r in old
              if r["method"] == "F_batch_local_search" and r["case"].startswith("holdout_")}
    rows = []
    for seed in runner.HOLDOUT_SEEDS:
        for n in (20, 50, 100, 200):
            for profile in ("uniform", "homogeneous", "heterogeneous"):
                case = f"holdout_s{seed}_n{n}_{profile}"
                q = runner.circuit_queue(case, runner.make_holdout(seed, n, profile))
                s = root_worker_schedule(q)
                replay = sp.validate_schedule(s, 170, 10)
                a = sp.summarize(s, replay)
                frow = f_rows[case]
                rows.append({"case": case, "seed": seed, "n": n, "profile": profile,
                    "root_circpack_logical_makespan": s["logical_makespan_layers"],
                    "root_circpack_utilization_percent": s["logical_utilization_percent"],
                    "root_circpack_cutoffs": s["cutoff_count"],
                    "root_circpack_gate_service_us": a["physical_gate_makespan_us"],
                    "root_circpack_gate_imbalance_percent": a["mean_trap_imbalance_percent"],
                    "root_circpack_gate_zone_utilization_percent": a["gate_zone_utilization_percent"],
                    "root_circpack_algorithm_cpu_s": s["algorithm_cpu_s"],
                    "F_gate_service_us": int(frow["physical_gate_makespan_us"]),
                    "F_logical_makespan_layers": int(frow["logical_makespan_layers"]),
                    "F_cutoffs": int(frow["cutoff_count"]),
                    "F_improvement_vs_root_percent": 100 * (a["physical_gate_makespan_us"] -
                        int(frow["physical_gate_makespan_us"])) / max(1, a["physical_gate_makespan_us"]),
                    "root_schedule_replay_valid": replay["valid"],
                    "F_original_replay_valid": frow["event_replay_valid"]})
    p = OUT / "servicepack_holdout_root_baseline.csv"
    with p.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    summary = {}
    for n in (20, 50, 100, 200):
        subset = [r for r in rows if r["n"] == n]
        gains = [r["F_improvement_vs_root_percent"] for r in subset]
        summary[str(n)] = {
            "queues": len(subset), "mean_gate_service_gain_percent": statistics.mean(gains),
            "positive_ties_negative": [sum(x > 0 for x in gains), sum(x == 0 for x in gains), sum(x < 0 for x in gains)],
            "mean_root_logical_makespan": statistics.mean(r["root_circpack_logical_makespan"] for r in subset),
            "mean_F_logical_makespan": statistics.mean(r["F_logical_makespan_layers"] for r in subset),
            "mean_root_cutoffs": statistics.mean(r["root_circpack_cutoffs"] for r in subset),
            "mean_F_cutoffs": statistics.mean(r["F_cutoffs"] for r in subset),
            "all_replays_valid": all(r["root_schedule_replay_valid"] and
                                      r["F_original_replay_valid"] == "True" for r in subset),
        }
    (OUT / "servicepack_holdout_root_summary.json").write_text(json.dumps({
        "baseline": "circpack.schedulers._circpack_worker, not ServicePack wrapper",
        "paired_f_runs": str(source.relative_to(ROOT)),
        "same 360 queue ids, native dimensions, alpha=170, capacity=2x10, CX=100us": True,
        "summary": summary,
    }, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
