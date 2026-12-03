#!/usr/bin/env python3
"""Reconstruct per-tenant completion times from persisted K-aware schedules."""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from common import RESULTS, build_batch_graph, list_schedule, load_cases


def read_csv(name):
    with (RESULTS / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(name, rows):
    rows = list(rows)
    with (RESULTS / name).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    cases = {c["case"]: c for c in load_cases()}
    queue_rows = read_csv("e2_queue_metrics.csv")
    batch_rows = read_csv("e2_batch_records.csv")
    placement_rows = read_csv("e2_placements.csv")
    batches = defaultdict(list)
    placements = defaultdict(list)
    for row in batch_rows:
        batches[(row["case"], row["method"], int(row["k"]))].append(row)
    for row in placement_rows:
        placements[(row["case"], row["method"], int(row["k"]), int(row["batch"]))].append(row)

    isolated_cache = {}
    output = []
    batch_metrics = []
    for qrow in queue_rows:
        case_id, method, k = qrow["case"], qrow["method"], int(qrow["k"])
        case = cases[case_id]
        batch_list = sorted(batches[(case_id, method, k)], key=lambda r: int(r["batch"]))
        offset = 0
        tenant_seen = set()
        for batch in batch_list:
            bi = int(batch["batch"])
            ids = json.loads(batch["members_json"])
            ps = placements[(case_id, method, k, bi)]
            override = [{
                "circuit_id": p["circuit_id"], "trap": int(p["trap"]),
                "qubit_start": int(p["qubit_start"]),
                "mapping": json.loads(p["mapping_json"]),
                "local_start_layer": int(p["local_start_layer"]),
                "local_end_layer": int(p["local_end_layer"]),
                "width": int(p["width"]), "depth": int(p["depth"]),
            } for p in ps]
            nodes, _ = build_batch_graph(ids, None, case,
                placements_override=override, batch_id=bi)
            result = list_schedule(nodes, k, keep_events=True)
            assert result["makespan_us"] == int(batch["makespan_us"])
            trap_of = {p["circuit_id"]: int(p["trap"]) for p in override}
            trap_cx = [sum(int(case["job_by_id"][jid]["cx"])
                           for jid in ids if trap_of[jid] == t) for t in (0, 1)]
            trap_makespan = [max((e["end_us"] for e in result["events"] if e["trap"] == t),
                                 default=0) for t in (0, 1)]
            batch_metrics.append({
                "case": case_id, "family": qrow["family"], "seed": qrow["seed"],
                "n": qrow["n"], "profile": qrow["profile"], "method": method,
                "k": k, "batch": bi, "gate_count": len(nodes),
                "trap0_cx": trap_cx[0], "trap1_cx": trap_cx[1],
                "trap0_makespan_us": trap_makespan[0], "trap1_makespan_us": trap_makespan[1],
                "batch_makespan_us": result["makespan_us"],
                "trap_service_imbalance_us": abs(trap_makespan[0] - trap_makespan[1]),
                "trap_cx_imbalance": abs(trap_cx[0] - trap_cx[1]),
                "trap0_peak_parallelism": result["peak_by_trap"]["0"],
                "trap1_peak_parallelism": result["peak_by_trap"]["1"],
            })
            for jid in ids:
                tenant_nodes = [n for n in nodes if n["tenant"] == jid]
                local_finish = max((e["end_us"] for e in result["events"]
                                    if e["tenant"] == jid), default=0)
                if jid not in tenant_seen:
                    tenant_seen.add(jid)
                job = case["job_by_id"][jid]
                cache_key = (case_id, jid, k)
                if cache_key not in isolated_cache:
                    single_nodes, _ = build_batch_graph([jid], {jid: trap_of[jid]}, case)
                    isolated_cache[cache_key] = list_schedule(single_nodes, k,
                                                              keep_events=False)["makespan_us"]
                isolated = isolated_cache[cache_key]
                output.append({
                    "case": case_id, "family": qrow["family"], "seed": qrow["seed"],
                    "n": qrow["n"], "profile": qrow["profile"], "method": method,
                    "k": k, "batch": bi, "tenant": jid, "benchmark": job["name"],
                    "trap": trap_of[jid], "cx_count": int(job["cx"]),
                    "completion_us": offset + local_finish,
                    "completion_fraction_of_queue": ((offset + local_finish) /
                        int(qrow["makespan_us"]) if int(qrow["makespan_us"]) else 0.0),
                    "batch_relative_completion_us": local_finish,
                    "isolated_cx_makespan_us": isolated,
                    "slowdown": (local_finish / isolated if isolated else 1.0),
                    "shares_reused_ion": any(n["tenant"] == jid and
                        any(m["tenant"] != jid and set(n["ions"]) & set(m["ions"])
                            for m in nodes) for n in tenant_nodes),
                })
            offset += result["makespan_us"]
        assert tenant_seen == set(case["job_by_id"])
        assert offset == int(qrow["makespan_us"])

    write_csv("e2_tenant_metrics.csv", output)
    write_csv("e2_batch_trap_metrics.csv", batch_metrics)
    print(json.dumps({"status": "PASS", "queue_records": len(queue_rows),
                      "tenant_records": len(output),
                      "batch_trap_records": len(batch_metrics),
                      "mean_tenant_slowdown": sum(float(r["slowdown"]) for r in output) / len(output)},
                     indent=2))


if __name__ == "__main__":
    main()
