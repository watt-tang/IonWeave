#!/usr/bin/env python3
"""Frozen-input loader, Skyline packing, CX-DAG builder, and K list scheduler.

This experiment intentionally models CX only. Gate durations and K are model
parameters, not a claim about any particular QCCD processing-zone layout.
"""
from __future__ import annotations

import gzip
import heapq
import json
import math
import sys
from collections import defaultdict, deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parents[1]
RESULTS = HERE / "results"
FROZEN = ROOT / "experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results"
CAPACITY = 10
TRAPS = 2
ALPHA = 170
TAU_US = 100

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "experiments/pccs_gonogo"))
from compiler import CATALOG as _LIVE_CATALOG  # noqa: E402
_CATALOG_SNAPSHOT=RESULTS/"compiled_cx_frozen.json"
if _CATALOG_SNAPSHOT.exists():
    _catalog_json=json.loads(_CATALOG_SNAPSHOT.read_text(encoding="utf-8"))
    CATALOG={row["benchmark"]:row for row in _catalog_json["circuits"]}
else:
    CATALOG=_LIVE_CATALOG


def load_cases() -> list[dict]:
    with gzip.open(FROZEN / "all_schedules_frozen.json.gz", "rt", encoding="utf-8") as f:
        cases = json.load(f)
    for case in cases:
        case["job_by_id"] = {j["id"]: j for j in case["queue"]}
        case["catalog_by_id"] = {j["id"]: CATALOG[j["name"]] for j in case["queue"]}
        assert len(case["queue"]) == case["n"]
    assert len(cases) == 480
    return cases


def job_signature(case: dict, jid: str) -> tuple:
    j = case["job_by_id"][jid]
    return (jid, int(j["width"]), int(j["depth"]), int(j["cx"]))


def cx_count(case: dict, ids) -> int:
    return sum(int(case["job_by_id"][jid]["cx"]) for jid in ids)


def circuit_critical_path(case: dict, jid: str) -> int:
    rec = case["catalog_by_id"][jid]
    events = sorted(rec["cx_events"], key=lambda e: int(e["sequence_index"]))
    last = {}
    length = 0
    # The CX-only projection retains each qubit's order. A circuit's longest
    # chain can be found as a two-qubit dependency DAG, not by random synthesis.
    node_depth = {}
    by_seq = {int(e["sequence_index"]): e for e in events}
    for seq, event in by_seq.items():
        qubits = tuple(map(int, event["qubits"]))
        pred = max((node_depth[last[q]] for q in qubits if q in last), default=0)
        node_depth[seq] = pred + 1
        for q in qubits:
            last[q] = seq
        length = max(length, node_depth[seq])
    assert length <= len(events)
    return length


def _pack_ids(ids, assignment: dict[str, int], case: dict,
              capacity: int = CAPACITY, batch_id: int = 0) -> list[dict]:
    skyline = [[0] * capacity for _ in range(TRAPS)]
    placements = []
    order = sorted(ids, key=lambda jid: (-int(case["job_by_id"][jid]["width"]),
                                          -int(case["job_by_id"][jid]["depth"]), jid))
    for jid in order:
        job = case["job_by_id"][jid]
        width, depth = int(job["width"]), int(job["depth"])
        trap = int(assignment[jid])
        if trap not in (0, 1) or width > capacity:
            raise ValueError(f"illegal trap-local job {jid}, width={width}, trap={trap}")
        starts = [(max(skyline[trap][q:q + width]), q)
                  for q in range(capacity - width + 1)]
        start, qstart = min(starts)
        end = start + depth
        for q in range(qstart, qstart + width):
            skyline[trap][q] = end
        mapping = list(range(trap * capacity + qstart, trap * capacity + qstart + width))
        placements.append({"circuit_id": jid, "name": job["name"], "batch": batch_id,
                           "trap": trap, "qubit_start": qstart, "mapping": mapping,
                           "local_start_layer": start, "local_end_layer": end,
                           "width": width, "depth": depth,
                           "two_qubit_gates": int(job["cx"])})
    return placements


def build_batch_graph(ids, assignment: dict[str, int] | None, case: dict,
                      capacity: int = CAPACITY, batch_id: int = 0,
                      placements_override: list[dict] | None = None) -> tuple[list[dict], list[dict]]:
    ids = list(ids)
    placements = (_pack_ids(ids, assignment, case, capacity, batch_id)
                  if placements_override is None else [dict(p) for p in placements_override])
    assert {p["circuit_id"] for p in placements} == set(ids)
    pmap = {p["circuit_id"]: p for p in placements}
    nodes = []
    by_job = {}
    for jid in ids:
        p = pmap[jid]
        rec = case["catalog_by_id"][jid]
        assert len(p["mapping"]) == int(rec["width"])
        assert len(set(p["mapping"])) == len(p["mapping"])
        last_gate = {}
        job_nodes = []
        for event in sorted(rec["cx_events"], key=lambda e: int(e["sequence_index"])):
            seq = int(event["sequence_index"])
            logical = tuple(map(int, event["qubits"]))
            assert len(logical) == 2 and logical[0] != logical[1]
            ions = tuple(int(p["mapping"][q]) for q in logical)
            assert ions[0] != ions[1]
            assert all(q // capacity == p["trap"] for q in ions)
            deps = {last_gate[q] for q in logical if q in last_gate}
            node = {"id": f"{jid}:g{seq}", "tenant": jid, "benchmark": rec["benchmark"],
                    "trap": int(p["trap"]), "ions": ions, "duration_us": TAU_US,
                    "sequence_index": seq, "depends": deps}
            nodes.append(node)
            job_nodes.append(node)
            for q in logical:
                last_gate[q] = node["id"]
        by_job[jid] = job_nodes

    # Preserve whole-circuit lifetime ordering wherever Skyline reused a
    # physical ion. Connect all CX-DAG sinks of the earlier tenant to roots of
    # the later tenant; this is conservative for the CX projection.
    owners = defaultdict(list)
    for jid, p in pmap.items():
        for ion in p["mapping"]:
            owners[ion].append(jid)
    for ion, tenants in owners.items():
        tenants.sort(key=lambda jid: (pmap[jid]["local_start_layer"],
                                      pmap[jid]["local_end_layer"], jid))
        for before, after in zip(tenants, tenants[1:]):
            prior = by_job[before]
            later = by_job[after]
            if not prior or not later:
                continue
            # A sink is an event that is not a predecessor of another event.
            prior_ids = {n["id"] for n in prior}
            has_successor = {dep for n in prior for dep in n["depends"] if dep in prior_ids}
            sinks = [n["id"] for n in prior if n["id"] not in has_successor]
            roots = [n for n in later if not n["depends"]]
            for root in roots:
                root["depends"].update(sinks)

    byid = {n["id"]: n for n in nodes}
    assert len(byid) == len(nodes)
    for n in nodes:
        assert all(d in byid and d != n["id"] for d in n["depends"])
    # Check acyclicity independently of the scheduler.
    indeg = {n["id"]: len(n["depends"]) for n in nodes}
    succ = defaultdict(list)
    for n in nodes:
        for dep in n["depends"]:
            succ[dep].append(n["id"])
    ready = deque(sorted(eid for eid, degree in indeg.items() if degree == 0))
    seen = 0
    while ready:
        eid = ready.popleft()
        seen += 1
        for child in succ[eid]:
            indeg[child] -= 1
            if indeg[child] == 0:
                ready.append(child)
    assert seen == len(nodes), "CX/lifetime dependency cycle"
    expected = sum(int(case["job_by_id"][jid]["cx"]) for jid in ids)
    assert len(nodes) == expected
    return nodes, placements


def _topological_cp(nodes: list[dict]) -> tuple[dict, dict, dict]:
    byid = {n["id"]: n for n in nodes}
    indeg = {n["id"]: len(n["depends"]) for n in nodes}
    succ = defaultdict(list)
    for n in nodes:
        for dep in n["depends"]:
            succ[dep].append(n["id"])
    ready = deque(sorted(eid for eid, d in indeg.items() if d == 0))
    order = []
    while ready:
        eid = ready.popleft()
        order.append(eid)
        for child in succ[eid]:
            indeg[child] -= 1
            if indeg[child] == 0:
                ready.append(child)
    assert len(order) == len(nodes)
    cp = {}
    for eid in reversed(order):
        cp[eid] = TAU_US + max((cp[ch] for ch in succ[eid]), default=0)
    return byid, succ, cp


def list_schedule(nodes: list[dict], k: int, keep_events: bool = True) -> dict:
    """Deterministic remaining-critical-path-first ListScheduler(K).

    K is a per-Trap abstract CX slot limit. Priority is descending remaining
    critical-path length, then stable event ID. This is a list heuristic, not
    an optimal RCPSP solver.
    """
    if k < 1:
        raise ValueError("K must be >= 1")
    if not nodes:
        return {"makespan_us": 0, "events": [], "work_lb_us": 0,
                "critical_path_lb_us": 0, "lower_bound_us": 0,
                "idle_slots_us": {"0": 0, "1": 0},
                "idle_reason_slots_us": {"0": {}, "1": {}},
                "peak_by_trap": {"0": 0, "1": 0},
                "avg_parallelism_by_trap": {"0": 0.0, "1": 0.0}}
    byid, succ, cp = _topological_cp(nodes)
    indeg = {n["id"]: len(n["depends"]) for n in nodes}
    ready = [eid for eid, d in indeg.items() if d == 0]
    priority = lambda eid: (-cp[eid], eid)
    ready.sort(key=priority)
    pending = set(byid)
    running = []
    active_by_trap = {0: set(), 1: set()}
    active_ions = set()
    scheduled = [] if keep_events else None
    max_end = 0
    now = 0
    peak = {0: 0, 1: 0}
    idle_slots = {0: 0, 1: 0}
    idle_reasons = {0: defaultdict(int), 1: defaultdict(int)}
    while pending or running:
        while running and running[0][0] <= now:
            end, eid = heapq.heappop(running)
            node = byid[eid]
            active_by_trap[node["trap"]].remove(eid)
            for ion in node["ions"]:
                active_ions.remove(ion)
            for child in succ[eid]:
                indeg[child] -= 1
                if indeg[child] == 0:
                    ready.append(child)
        ready.sort(key=priority)

        for eid in list(ready):
            node = byid[eid]
            trap = node["trap"]
            if len(active_by_trap[trap]) >= k:
                continue
            if any(q in active_ions for q in node["ions"]):
                continue
            ready.remove(eid)
            pending.remove(eid)
            end = now + int(node["duration_us"])
            event = {"id": eid, "tenant": node["tenant"], "benchmark": node["benchmark"],
                     "sequence_index": node["sequence_index"], "trap": trap,
                     "ions": list(node["ions"]), "start_us": now, "end_us": end,
                     "duration_us": int(node["duration_us"]),
                     "depends": sorted(node["depends"]), "remaining_cp_us": cp[eid],
                     "resources": [f"trap:{trap}", f"gate_slot:{trap}"]}
            if keep_events:
                scheduled.append(event)
            max_end = max(max_end, end)
            active_by_trap[trap].add(eid)
            active_ions.update(node["ions"])
            peak[trap] = max(peak[trap], len(active_by_trap[trap]))
            heapq.heappush(running, (end, eid))

        if not running:
            if pending:
                raise RuntimeError("DAG deadlock / ion-lifetime conflict")
            break
        next_time = running[0][0]
        delta = next_time - now
        for trap in (0, 1):
            free = max(0, k - len(active_by_trap[trap]))
            if not free:
                continue
            pending_on_trap = any(byid[eid]["trap"] == trap for eid in pending)
            if not pending_on_trap:
                reason = "no_remaining_trap_work"
            elif any(byid[eid]["trap"] == trap for eid in ready):
                reason = "ion_conflict"
            else:
                reason = "dependency_wait"
            idle_slots[trap] += free * delta
            idle_reasons[trap][reason] += free * delta
        now = next_time

    makespan = max_end
    by_trap_nodes = {t: [n for n in nodes if n["trap"] == t] for t in (0, 1)}
    work_lb = max((math.ceil(len(v) / k) * TAU_US for v in by_trap_nodes.values()), default=0)
    critical_lb = max((max((cp[n["id"]] for n in v), default=0)
                       for v in by_trap_nodes.values()), default=0)
    lower_bound = max(work_lb, critical_lb)
    if makespan and lower_bound > makespan:
        raise AssertionError(("invalid lower bound", lower_bound, makespan))
    trap_gate_count = {t: len(by_trap_nodes[t]) for t in (0, 1)}
    avg_parallelism = {str(t): (trap_gate_count[t] * TAU_US / makespan if makespan else 0.0)
                       for t in (0, 1)}
    return {"makespan_us": makespan,
            "events": scheduled if keep_events else [],
            "work_lb_us": work_lb, "critical_path_lb_us": critical_lb,
            "lower_bound_us": lower_bound,
            "optimality_gap_percent": (100 * (makespan-lower_bound) / lower_bound if lower_bound else 0.0),
            "idle_slots_us": {str(t): idle_slots[t] for t in (0, 1)},
            "idle_reason_slots_us": {str(t): dict(idle_reasons[t]) for t in (0, 1)},
            "peak_by_trap": {str(t): peak[t] for t in (0, 1)},
            "avg_parallelism_by_trap": avg_parallelism}


def impose_tenant_barriers(nodes: list[dict], placements: list[dict]) -> list[dict]:
    """Add whole-tenant order barriers per Trap for a no-interleaving control.

    The normal graph permits independent tenants in one Trap to interleave.
    This diagnostic keeps the same nodes, mapping and resources but forces
    each Trap's tenants to finish in Skyline start-time order. It is not used
    by any optimizer and only measures the opportunity created by interleaving.
    """
    import copy
    out=copy.deepcopy(nodes)
    by_tenant=defaultdict(list)
    for node in out:by_tenant[node["tenant"]].append(node)
    rank={p["circuit_id"]:(int(p["local_start_layer"]),int(p["local_end_layer"]),p["circuit_id"])
          for p in placements}
    tenant_trap={p["circuit_id"]:int(p["trap"]) for p in placements}
    for trap in (0,1):
        tenants=sorted((j for j in by_tenant if tenant_trap[j]==trap),key=lambda j:rank[j])
        previous_sinks=[]
        for tenant in tenants:
            group=by_tenant[tenant]
            ids={n["id"] for n in group}
            own_predecessors={d for n in group for d in n["depends"] if d in ids}
            sinks=[n["id"] for n in group if n["id"] not in own_predecessors]
            roots=[n for n in group if not any(d in ids for d in n["depends"])]
            for root in roots:root["depends"].update(previous_sinks)
            previous_sinks=sinks
    return out


def evaluate_assignment(ids, assignment, case, k: int, keep_events: bool = False,
                       validate: bool = False,
                       placements_override: list[dict] | None = None) -> dict:
    nodes, placements = build_batch_graph(ids, assignment, case,
        placements_override=placements_override)
    result = list_schedule(nodes, k, keep_events=keep_events)
    if validate:
        if not keep_events:
            result["events"] = list_schedule(nodes, k, keep_events=True)["events"]
        validate_batch_events(nodes, placements, result["events"], k)
    result["placements"] = placements
    result["cx_count"] = len(nodes)
    result["nodes"] = nodes if keep_events else None
    return result


def validate_batch_events(nodes: list[dict], placements: list[dict], events: list[dict], k: int) -> dict:
    assert len(events) == len(nodes)
    byid = {e["id"]: e for e in events}
    assert len(byid) == len(nodes)
    for node in nodes:
        ev = byid[node["id"]]
        assert all(byid[d]["end_us"] <= ev["start_us"] for d in node["depends"])
        assert ev["duration_us"] == TAU_US
        assert ev["trap"] == node["trap"]
        assert tuple(ev["ions"]) == tuple(node["ions"])
        assert all(q // CAPACITY == ev["trap"] for q in ev["ions"])
    spans_by_ion = defaultdict(list)
    for e in events:
        for ion in e["ions"]:
            spans_by_ion[ion].append((e["start_us"], e["end_us"]))
    for ion, spans in spans_by_ion.items():
        spans.sort()
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), ("ion overlap", ion)
    for trap in (0, 1):
        spans = []
        for e in events:
            if e["trap"] == trap:
                spans.extend(((e["start_us"], 1), (e["end_us"], -1)))
        active = peak = 0
        for _, delta in sorted(spans, key=lambda x: (x[0], x[1])):
            active += delta
            peak = max(peak, active)
        assert peak <= k, ("K capacity", trap, peak, k)
    # Skyline geometry must also make same physical-ion lifetimes disjoint.
    used = defaultdict(list)
    for p in placements:
        assert p["width"] <= CAPACITY and len(p["mapping"]) == p["width"]
        for ion in p["mapping"]:
            used[ion].append((p["local_start_layer"], p["local_end_layer"]))
    for ion, spans in used.items():
        spans.sort()
        assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), ("Skyline overlap", ion)
    return {"valid": True, "cx_events": len(nodes), "makespan_us": max((e["end_us"] for e in events), default=0)}


def crossing_valid(ids, case, alpha: int = ALPHA) -> bool:
    gates = [int(case["job_by_id"][jid]["cx"]) for jid in ids]
    return bool(gates) and sum(gates) >= alpha and sum(gates) - max(gates) < alpha


def terminal_valid(ids, case, alpha: int = ALPHA) -> bool:
    gates = [int(case["job_by_id"][jid]["cx"]) for jid in ids]
    return not gates or sum(gates) < alpha or sum(gates) - max(gates) < alpha

