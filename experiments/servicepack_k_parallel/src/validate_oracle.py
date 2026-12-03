#!/usr/bin/env python3
"""Independently replay exact-oracle and heuristic gate-event records."""
from __future__ import annotations

import ast
import csv
import json
from collections import defaultdict, Counter
from pathlib import Path

from common import ALPHA, RESULTS, TAU_US, build_batch_graph, crossing_valid, load_cases, terminal_valid, validate_batch_events


def read_csv(name):
    with (RESULTS / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    cases = {c["case"]: c for c in load_cases()}
    subrows = read_csv("oracle_subproblems.csv")
    brs = read_csv("oracle_batch_records.csv")
    results = read_csv("oracle_results.csv")
    sub_by_key = {}
    for row in subrows:
        key = (row["source_case"], int(row["subproblem_tenants"]))
        ids = [x["id"] for x in json.loads(row["jobs_json"])]
        source = cases[row["source_case"]]
        sub = dict(source)
        sub["queue"] = [source["job_by_id"][jid] for jid in ids]
        sub["job_by_id"] = {jid: source["job_by_id"][jid] for jid in ids}
        sub["catalog_by_id"] = {jid: source["catalog_by_id"][jid] for jid in ids}
        sub_by_key[key] = sub

    groups = defaultdict(list)
    for row in brs:
        key = (row["source_case"], int(row["n"]), int(row["k"]), row["method"])
        groups[key].append(row)
    result_by_key = {(r["source_case"], int(r["n"]), int(r["k"]), r["method"]): r
                     for r in results if r["method"] and r["status"] == "OPTIMAL"}

    checked_batches = checked_events = exact_batches = 0
    for key, batch_rows in groups.items():
        case_id, n, k, method = key
        sub = sub_by_key[(case_id, n)]
        batch_rows.sort(key=lambda r: int(r["batch"]))
        ids_seen = []
        makespan = 0
        for bi, row in enumerate(batch_rows):
            ids = ast.literal_eval(row["jobs"])
            ids_seen.extend(ids)
            events = json.loads(row["gate_schedule_json"])
            if row.get("trap_assignment_json"):
                assignment = {jid: int(t) for jid, t in
                              json.loads(row["trap_assignment_json"]).items()}
            else:
                assignment = {}
                for event in events:
                    tenant, trap = event["tenant"], int(event["trap"])
                    if tenant in assignment:
                        assert assignment[tenant] == trap
                    assignment[tenant] = trap
                assert set(assignment) == set(ids)
            nodes, placements = build_batch_graph(ids, assignment, sub, batch_id=bi)
            normalized = []
            for event in events:
                normalized.append({**event, "duration_us": TAU_US,
                                   "start_us": int(event["start_us"]),
                                   "end_us": int(event["end_us"]),
                                   "trap": int(event["trap"]),
                                   "ions": list(map(int, event["ions"]))})
            check = validate_batch_events(nodes, placements, normalized, k)
            assert check["cx_events"] == sum(int(sub["job_by_id"][jid]["cx"]) for jid in ids)
            gate_tenants = Counter(e["tenant"] for e in normalized)
            assert gate_tenants == Counter({jid: int(sub["job_by_id"][jid]["cx"]) for jid in ids})
            for trap in (0, 1):
                trap_end = max((e["end_us"] for e in normalized if e["trap"] == trap), default=0)
                assert trap_end == int(row[f"trap{trap}_exact_us"])
            batch_ms = max(int(row["trap0_exact_us"]), int(row["trap1_exact_us"]))
            assert batch_ms == int(row["batch_exact_us"])
            makespan += batch_ms
            checked_batches += 1
            checked_events += len(normalized)
            if method == "JOINT-OPT":
                exact_batches += 1
            is_last = bi == len(batch_rows) - 1
            assert terminal_valid(ids, sub) if is_last else crossing_valid(ids, sub)

        assert len(ids_seen) == n and len(set(ids_seen)) == n and set(ids_seen) == set(sub["job_by_id"])
        result = result_by_key.get(key)
        if result:
            assert makespan == int(result["exact_gate_schedule_ms"])
        elif method == "JOINT-OPT":
            raise AssertionError(f"joint oracle has no proven result row: {key}")

    out = {"status": "PASS", "proven_schedule_groups_replayed": len(groups),
           "joint_opt_schedule_groups_replayed": sum(key[3] == "JOINT-OPT" for key in groups),
           "joint_opt_batches_replayed": exact_batches, "batches_replayed": checked_batches,
           "cx_events_replayed": checked_events,
           "checks": ["DAG predecessor constraints", "physical ion mutual exclusion",
                      "per-Trap K capacity", "CX identity/count completeness",
                      "Trap placement and Skyline lifetimes", "alpha crossing and terminal batches",
                      "batch and queue makespan recomputation"]}
    (RESULTS / "oracle_independent_validation.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
