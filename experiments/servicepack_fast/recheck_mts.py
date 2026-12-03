#!/usr/bin/env python3
"""Fresh MTS compile and physical-event replay for CircPack vs exact Fast-F."""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
V2 = ROOT / "experiments" / "servicepack_v2"
OUT = HERE / "results" / "mts_recheck"
sys.path.insert(0, str(V2)); sys.path.insert(0, str(HERE))
import run_experiment as runner
import run_paper_queue as paper
import scheduler as sp
import fast_scheduler as fast


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    trace_root = OUT / "traces"
    trace_root.mkdir(parents=True, exist_ok=True)
    bridge = runner.old_runner
    bridge.OUT = OUT
    bridge.TRACES = trace_root
    bridge.PHYSICAL_CACHE.clear()
    case = "paper_small_s90001_n200"
    queue = runner.circuit_queue(case, paper.make_names(90001, 200))
    schedule_specs = []
    circ = sp.original_circpack(queue, 170, 10)
    fast._exact_bound_sorted.cache_clear()
    svc = fast.fast_f(queue, 170, 0, 10)
    # Exact schedule equivalence is required before reusing the original F trace.
    original_f_seed = sp.batch_cost_p2(queue, 170, 0, 10, adaptive_window=True, exact_tail=True)
    original_f = sp.batch_local_search(original_f_seed, 170, 0, 10, max_moves=1)
    def norm(s):
        return ([tuple(j.circuit_id for j in b["jobs"]) for b in s["batches"]],
                sorted((p["circuit_id"], p["trap"], tuple(p["mapping"]),
                        p["local_start_layer"], p["local_end_layer"])
                       for p in s["placements"]))
    assert norm(svc) == norm(original_f), "Fast-F differs from prior F schedule"
    for label, schedule in (("Original-CircPack", circ), ("Fast-F", svc)):
        replay = sp.validate_schedule(schedule, 170, 10)
        assert replay["valid"]
        total = {"gates": 0, "splits": 0, "moves": 0, "merges": 0,
                 "makespan_us": 0, "compile_cpu_s": 0.0}
        batch_rows = []
        paths = []
        for batch_idx, batch in enumerate(schedule["batches"]):
            # Scheduler batch records retain Circuit values; the serialized
            # schedule artifacts use circuit IDs only.
            jobs = list(batch["jobs"])
            metric = runner._old_physical_eval(jobs, batch["placements"],
                f"servicepack_fast_{case}_{label}_batch{batch_idx:03d}")
            verdict = metric["validation"]
            assert verdict["valid"] and verdict["physical_capacity_checked"]
            assert int(metric["gate_events"]) == sum(j.two_qubit_gates for j in jobs)
            for key, src in (("gates", "gate_events"), ("splits", "split_events"),
                             ("moves", "move_events"), ("merges", "merge_events"),
                             ("makespan_us", "physical_makespan_us")):
                total[key] += int(metric[src])
            total["compile_cpu_s"] += float(metric["compile_cpu_s"])
            paths.append(str(metric["trace_path"]))
            batch_rows.append({"method": label, "case": case, "batch": batch_idx,
                "tenant_ids": ";".join(j.circuit_id for j in jobs), "source_cx": sum(j.two_qubit_gates for j in jobs),
                "gate_events": metric["gate_events"], "splits": metric["split_events"],
                "moves": metric["move_events"], "merges": metric["merge_events"],
                "physical_makespan_us": metric["physical_makespan_us"],
                "physical_capacity_checked": verdict["physical_capacity_checked"],
                "event_replay_valid": verdict["valid"], "trace_path": metric["trace_path"]})
        assert total["gates"] == sum(j.two_qubit_gates for j in queue)
        total.update({"method": label, "case": case, "batch_count": len(schedule["batches"]),
                      "source_cx_total": sum(j.two_qubit_gates for j in queue),
                      "all_batches_valid": True,
                      "physical_capacity_checked": True,
                      "transport_event_total": total["splits"] + total["moves"] + total["merges"],
                      "trace_paths": ";".join(paths)})
        schedule_specs.append(total)
        with (OUT / f"{label.lower().replace('-', '_')}_schedule.json").open("w", encoding="utf-8") as f:
            json.dump({"method": label, "case": case, "batches": [
                {"batch": i, "jobs": [j.circuit_id for j in b["jobs"]], "gate_total": b["gate_total"],
                 "trap_service_us": b["trap_service_us"], "placements": b["placements"]}
                for i,b in enumerate(schedule["batches"])]}, f, indent=2)
        write_rows(OUT / f"{label.lower().replace('-', '_')}_batches.csv", batch_rows)
        print(f"MTS replayed {label}: {len(batch_rows)} batches / {total['gates']} CX", flush=True)
    write_rows(OUT / "summary.csv", schedule_specs)
    meta = {"case": case, "seed": 90001, "queue_size": 200, "trap_count": 2,
        "capacity_per_trap": 10, "comm_cap": 0, "alpha": 170,
        "alpha_semantics": "whole-circuit crossing", "fresh_compiler_cache": True,
        "fast_schedule_equals_original_f": True,
        "physical_model": "existing MTS/QCCDSim adapter and event replay; no reset/cooling or non-CX source operations claimed"}
    (OUT / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"saved MTS recheck at {OUT}", flush=True)


if __name__ == "__main__":
    main()
