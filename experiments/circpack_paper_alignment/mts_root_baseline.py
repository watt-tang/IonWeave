#!/usr/bin/env python3
"""Compile and independently replay the actual local CircPack worker output."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = HERE / "results"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "servicepack_v2"))
sys.path.insert(0, str(HERE.parent / "servicepack_pilot"))
import run_paper_queue as paperq
from alignment_experiments import root_worker_schedule


def main() -> None:
    seed, n = 90001, 200
    case = f"paper_small_s{seed}_n{n}"
    jobs = paperq.runner.circuit_queue(case, paperq.make_names(seed, n))
    schedule = root_worker_schedule(jobs)
    physical = paperq.runner.old_runner
    physical.OUT = OUT
    physical.TRACES = OUT / "mts_root_circpack"
    physical.TRACES.mkdir(parents=True, exist_ok=True)
    physical.PHYSICAL_CACHE.clear()
    rows = []
    for bi, batch in enumerate(schedule["batches"]):
        result = paperq.runner._old_physical_eval(
            batch["jobs"], batch["placements"], f"alignment_root_{case}_b{bi:03d}")
        check = result["validation"]
        assert check["valid"] and check["physical_capacity_checked"]
        rows.append({"case": case, "batch": bi, "tenants": len(batch["jobs"]),
            "batch_cx": batch["gate_total"], "root_logical_batch_layers": batch["logical_makespan_layers"],
            "trap_service_us": json.dumps(batch["trap_service_us"]),
            "mts_physical_makespan_us": result["physical_makespan_us"],
            "gate_events": result["gate_events"], "split_events": result["split_events"],
            "move_events": result["move_events"], "merge_events": result["merge_events"],
            "physical_capacity_checked": check["physical_capacity_checked"],
            "event_replay_valid": check["valid"], "trace_path": result["trace_path"]})
    total_cx = sum(int(r["gate_events"]) for r in rows)
    assert total_cx == sum(j.two_qubit_gates for j in jobs)
    with (OUT / "mts_root_baseline_batches.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    summary = {"case": case, "baseline": "circpack.schedulers._circpack_worker",
        "batches": len(rows), "source_cx": sum(j.two_qubit_gates for j in jobs),
        "mts_gate_events": total_cx,
        "mts_makespan_us": sum(int(r["mts_physical_makespan_us"]) for r in rows),
        "shuttle_events_split_move_merge": [sum(int(r[k]) for r in rows)
            for k in ("split_events", "move_events", "merge_events")],
        "all_batches_physically_valid": all(r["event_replay_valid"] and r["physical_capacity_checked"] for r in rows),
        "trace_paths": [r["trace_path"] for r in rows]}
    (OUT / "mts_root_baseline_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
