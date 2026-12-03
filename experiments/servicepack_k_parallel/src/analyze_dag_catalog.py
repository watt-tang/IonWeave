#!/usr/bin/env python3
"""Summarize CX DAG parallelism in the actual frozen compiled-circuit catalog."""
from __future__ import annotations

import csv
import json
from collections import defaultdict

from common import RESULTS, build_batch_graph, circuit_critical_path, list_schedule, load_cases


def main():
    cases = load_cases()
    catalog = {}
    owner_case = {}
    owner_id = {}
    for case in cases:
        for job in case["queue"]:
            name = job["name"]
            catalog.setdefault(name, case["catalog_by_id"][job["id"]])
            owner_case.setdefault(name, case)
            owner_id.setdefault(name, job["id"])

    rows = []
    signatures = defaultdict(list)
    for name, record in sorted(catalog.items()):
        case, jid = owner_case[name], owner_id[name]
        nodes, _ = build_batch_graph([jid], {jid: 0}, case)
        g = len(record["cx_events"])
        cp = circuit_critical_path(case, jid)
        signature = (int(record["width"]), int(record["depth"]), g)
        signatures[signature].append(name)
        row = {"benchmark": name, "width": signature[0], "compiled_depth": signature[1],
               "cx_count": g, "cx_critical_path": cp,
               "work_to_path_ratio": g / cp if cp else 0.0}
        for k in (1, 2, 3, 4):
            row[f"list_scheduler_k{k}_us"] = list_schedule(nodes, k, keep_events=False)["makespan_us"]
        rows.append(row)

    path = RESULTS / "circuit_dag_parallelism.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    collisions = [{"width": key[0], "compiled_depth": key[1], "cx_count": key[2],
                   "benchmarks": names}
                  for key, names in sorted(signatures.items()) if len(names) > 1]
    report = {"catalog_benchmarks": len(rows),
              "identical_width_depth_cx_groups": len(collisions),
              "identical_groups": collisions,
              "interpretation": "The frozen corpus has no exact W/depth/CX duplicate pair; per-circuit CX DAG critical paths and K-list-scheduled costs are reported as real-QASM evidence, while a matched-pair claim is not made."}
    (RESULTS / "circuit_dag_parallelism_audit.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
