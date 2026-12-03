#!/usr/bin/env python3
"""Independent structural audit of persisted E2 schedules and placements."""
from __future__ import annotations

import csv
import gzip
import json
from collections import defaultdict
from pathlib import Path

from common import (CAPACITY, RESULTS, TAU_US, build_batch_graph,
                    crossing_valid, load_cases, terminal_valid)


def read_csv(name):
    with (RESULTS / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    cases = {c["case"]: c for c in load_cases()}
    queues = read_csv("e2_queue_metrics.csv")
    batches = read_csv("e2_batch_records.csv")
    placements = read_csv("e2_placements.csv")
    validation = read_csv("e2_validation.csv")

    qidx = {}
    for r in queues:
        key = (r["case"], r["method"], int(r["k"]))
        assert key not in qidx
        qidx[key] = r
        assert r["valid"] == "True"

    bgroups = defaultdict(list)
    for r in batches:
        key = (r["case"], r["method"], int(r["k"]))
        assert key in qidx
        bgroups[key].append(r)

    pgroups = defaultdict(list)
    for r in placements:
        pgroups[(r["case"], r["method"], int(r["k"]), int(r["batch"]))].append(r)

    vkeys = {(r["case"], r["method"], int(r["k"]), int(r["batch"])): r
             for r in validation}
    assert len(vkeys) == len(validation)
    for key, qrow in qidx.items():
        case_id, method, k = key
        case = cases[case_id]
        js = case["job_by_id"]
        bs = sorted(bgroups[key], key=lambda r: int(r["batch"]))
        assert len(bs) == int(qrow["batch_count"])
        assert int(qrow["cutoff_count"]) == max(0, len(bs) - 1)
        assert int(qrow["cx_count"]) == sum(int(j["cx"]) for j in case["queue"])
        all_members = []
        for bi, b in enumerate(bs):
            assert int(b["batch"]) == bi
            ids = json.loads(b["members_json"])
            assert len(ids) == len(set(ids))
            all_members.extend(ids)
            assert int(b["gate_total"]) == sum(int(js[jid]["cx"]) for jid in ids)
            assert int(b["trap0_cx"]) + int(b["trap1_cx"]) == int(b["gate_total"])
            assert (b["cutoff_after"] == "True") == (bi < len(bs) - 1)
            if bi < len(bs) - 1:
                assert crossing_valid(ids, case)
            else:
                assert terminal_valid(ids, case)

            pkey = (case_id, method, k, bi)
            ps = pgroups[pkey]
            assert {p["circuit_id"] for p in ps} == set(ids)
            used = defaultdict(list)
            trap_cx = [0, 0]
            for p in ps:
                jid = p["circuit_id"]
                trap = int(p["trap"])
                width = int(p["width"])
                mapping = json.loads(p["mapping_json"])
                assert trap in (0, 1)
                qstart = int(p["qubit_start"])
                assert width == int(js[jid]["width"]) == len(mapping) <= CAPACITY
                assert len(set(mapping)) == width
                assert mapping == list(range(trap * CAPACITY + qstart,
                                             trap * CAPACITY + qstart + width))
                assert all(int(ion) // 10 == trap for ion in mapping)
                assert int(p["local_start_layer"]) >= 0
                assert int(p["local_end_layer"]) - int(p["local_start_layer"]) == int(p["depth"])
                assert int(p["cx_count"]) == int(js[jid]["cx"])
                trap_cx[trap] += int(p["cx_count"])
                for ion in mapping:
                    used[int(ion)].append((int(p["local_start_layer"]),
                                            int(p["local_end_layer"])))
            assert trap_cx == [int(b["trap0_cx"]), int(b["trap1_cx"])]
            for ion, spans in used.items():
                spans.sort()
                assert all(a[1] <= b0[0] for a, b0 in zip(spans, spans[1:])), (pkey, ion)
            assert int(b["trap0_peak"]) <= k and int(b["trap1_peak"]) <= k
            assert vkeys[pkey]["valid"] == "True"
            assert int(vkeys[pkey]["cx_events"]) == int(b["gate_total"])
            assert int(vkeys[pkey]["makespan_us"]) == int(b["makespan_us"])

        assert len(all_members) == len(case["queue"])
        assert len(set(all_members)) == len(all_members)
        assert set(all_members) == set(js)

    expected_placements = sum(len(json.loads(b["members_json"])) for b in batches)
    assert expected_placements == len(placements)

    # Independently replay every persisted event trace (the first eight fixed
    # cases). This rebuilds the expected CX DAG from frozen inputs and checks
    # event identity, dependencies, ion exclusion and per-Trap K capacity.
    trace_groups = defaultdict(list)
    with gzip.open(RESULTS / "e2_event_traces_sample.csv.gz", "rt",
                   encoding="utf-8", newline="") as f:
        for event in csv.DictReader(f):
            key = (event["case"], event["method"], int(event["k"]), int(event["batch"]))
            trace_groups[key].append(event)
    batch_index = {(r["case"], r["method"], int(r["k"]), int(r["batch"])): r
                   for r in batches}
    placement_index = defaultdict(list)
    for p in placements:
        placement_index[(p["case"], p["method"], int(p["k"]), int(p["batch"]))].append(p)
    trace_event_count = 0
    for key, events in trace_groups.items():
        case_id, method, k, bi = key
        batch = batch_index[key]
        ids = json.loads(batch["members_json"])
        ps = placement_index[key]
        override = []
        for p in ps:
            override.append({"circuit_id": p["circuit_id"], "trap": int(p["trap"]),
                "qubit_start": int(p["qubit_start"]),
                "mapping": json.loads(p["mapping_json"]),
                "local_start_layer": int(p["local_start_layer"]),
                "local_end_layer": int(p["local_end_layer"]),
                "width": int(p["width"]), "depth": int(p["depth"])})
        nodes, _ = build_batch_graph(ids, None, cases[case_id],
                                     placements_override=override, batch_id=bi)
        expected = {n["id"]: n for n in nodes}
        observed = {e["event_id"]: e for e in events}
        assert len(observed) == len(events) == len(expected)
        by_ion = defaultdict(list)
        by_trap = defaultdict(list)
        for eid, node in expected.items():
            e = observed[eid]
            start, end = int(e["start_us"]), int(e["end_us"])
            ions = tuple(json.loads(e["ions_json"]))
            deps = set(json.loads(e["depends_json"]))
            assert start >= 0 and end - start == TAU_US == int(e["duration_us"])
            assert e["tenant"] == node["tenant"] and int(e["trap"]) == node["trap"]
            assert ions == tuple(node["ions"]) and deps == set(node["depends"])
            assert all(observed[d]["end_us"] and int(observed[d]["end_us"]) <= start
                       for d in deps)
            assert all(int(ion) // CAPACITY == int(e["trap"]) for ion in ions)
            for ion in ions:
                by_ion[int(ion)].append((start, end))
            by_trap[int(e["trap"])].extend(((start, 1), (end, -1)))
        for ion, spans in by_ion.items():
            spans.sort()
            assert all(a[1] <= b0[0] for a, b0 in zip(spans, spans[1:])), (key, ion)
        for trap, points in by_trap.items():
            active = peak = 0
            for _, delta in sorted(points, key=lambda x: (x[0], x[1])):
                active += delta
                peak = max(peak, active)
                assert active >= 0
            assert peak <= k, (key, trap, peak, k)
        assert max(int(e["end_us"]) for e in events) == int(batch["makespan_us"])
        trace_event_count += len(events)

    result = {
        "status": "PASS",
        "queue_records": len(queues),
        "batch_records": len(batches),
        "placement_records": len(placements),
        "batch_validation_records": len(validation),
        "schedule_groups_checked": len(qidx),
        "event_traces_independently_replayed": len(trace_groups),
        "event_trace_events_replayed": trace_event_count,
        "checks": [
            "each frozen tenant appears exactly once per schedule",
            "CX totals and per-Trap gate counts agree with placements",
            "whole-circuit alpha crossing and terminal semantics",
            "placement width, mapping, Trap identity and Skyline ion lifetimes",
            "per-batch event validation and peak K capacity",
            "independent replay of sampled gate IDs, dependencies, ion mutual exclusion and K capacity",
        ],
    }
    (RESULTS / "e2_independent_validation.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
