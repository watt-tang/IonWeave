#!/usr/bin/env python3
"""Check that the 32 edge-seed schedules are unchanged in the 80-queue run."""
from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
RES = HERE / "results"


def read(name):
    with (RES / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def index(rows, keys):
    return {tuple(r[k] for k in keys): r for r in rows}


def main():
    oldq = read("e2_edge32_queue_metrics.csv")
    newq = read("e2_queue_metrics.csv")
    oldb = read("e2_edge32_batch_records.csv")
    newb = read("e2_batch_records.csv")
    oldp = read("e2_edge32_placements.csv")
    newp = read("e2_placements.csv")
    qkeys = ("case", "method", "k")
    bkeys = ("case", "method", "k", "batch")
    oi, ni = index(oldq, qkeys), index(newq, qkeys)
    ob, nb = index(oldb, bkeys), index(newb, bkeys)
    pkeys = ("case", "method", "k", "batch", "circuit_id")
    op, np = index(oldp, pkeys), index(newp, pkeys)
    assert len(oi) == len(oldq) == 768
    assert len(ob) == len(oldb)
    semantic_q = ("makespan_us", "batch_count", "cutoff_count", "cx_count",
        "logical_makespan_layers", "slot_utilization_percent", "avg_parallelism_trap0",
        "avg_parallelism_trap1", "peak_trap0", "peak_trap1")
    semantic_b = ("members_json", "gate_total", "trap0_cx", "trap1_cx", "makespan_us",
        "work_lb_us", "critical_path_lb_us", "lower_bound_us", "cutoff_after")
    semantic_p = ("trap", "qubit_start", "mapping_json", "local_start_layer",
        "local_end_layer", "width", "depth", "cx_count")
    missing_q = sorted(set(oi) - set(ni))
    missing_b = sorted(set(ob) - set(nb))
    qchanges = [(key, field) for key, a in oi.items() for field in semantic_q
                if key not in ni or a[field] != ni[key][field]]
    bchanges = [(key, field) for key, a in ob.items() for field in semantic_b
                if key not in nb or a[field] != nb[key][field]]
    pchanges = [(key, field) for key, a in op.items() for field in semantic_p
                if key not in np or a[field] != np[key][field]]
    with gzip.open(RES / "e2_edge32_event_traces_sample.csv.gz", "rt", encoding="utf-8", newline="") as f:
        old_events = list(csv.DictReader(f))
    with gzip.open(RES / "e2_event_traces_sample.csv.gz", "rt", encoding="utf-8", newline="") as f:
        new_events = list(csv.DictReader(f))
    event_keys = ("case", "method", "k", "batch", "event_id")
    oldei, newei = index(old_events, event_keys), index(new_events, event_keys)
    event_fields = ("tenant", "trap", "ions_json", "start_us", "end_us", "duration_us", "depends_json")
    echanges = [(key, field) for key, a in oldei.items() for field in event_fields
                if key not in newei or a[field] != newei[key][field]]
    assert set(op).issubset(np) and not missing_q and not missing_b and not qchanges and not bchanges and not pchanges and not echanges, (
        missing_q[:2], missing_b[:2], qchanges[:2], bchanges[:2], pchanges[:2], echanges[:2])
    summary = {"status": "PASS", "edge32_queue_rows_replayed": len(oi),
        "edge32_batch_rows_replayed": len(ob), "edge32_placement_rows_replayed": len(op),
        "edge32_event_trace_rows_replayed": len(oldei),
        "semantic_queue_changes": 0, "semantic_batch_changes": 0,
        "semantic_placement_changes": 0, "semantic_event_trace_changes": 0,
        "note": "CPU timings excluded; the 80-queue set contains the identical 32 edge-seed cases and the same B1 exact split limit."}
    (RES / "e2_expansion_replay.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
