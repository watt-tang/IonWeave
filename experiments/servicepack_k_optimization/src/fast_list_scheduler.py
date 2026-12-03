#!/usr/bin/env python3
"""Exact-output event-driven kernel for equal-duration CX nodes.

The routine preserves ServicePack-K's remaining-critical-path priority, event-ID
tie break, per-Trap K capacity, and physical-ion exclusion. It deliberately
falls back to the reference scheduler for nonuniform operation durations.
"""
from __future__ import annotations
import heapq
from collections import defaultdict, deque


def fast_list_schedule(nodes: list[dict], k: int, keep_events: bool = True) -> dict:
    if k < 1:
        raise ValueError("K must be >= 1")
    if not nodes:
        return {"makespan_us": 0, "events": [], "work_lb_us": 0,
                "critical_path_lb_us": 0, "lower_bound_us": 0,
                "idle_slots_us": {"0": 0, "1": 0},
                "idle_reason_slots_us": {"0": {}, "1": {}},
                "peak_by_trap": {"0": 0, "1": 0},
                "avg_parallelism_by_trap": {"0": 0.0, "1": 0.0}}
    duration = int(nodes[0]["duration_us"])
    if any(int(n["duration_us"]) != duration for n in nodes):
        from common import list_schedule
        return list_schedule(nodes, k, keep_events=keep_events)

    by_id = {n["id"]: n for n in nodes}
    succ = defaultdict(list)
    indeg = {}
    for n in nodes:
        eid = n["id"]
        deps = n["depends"]
        indeg[eid] = len(deps)
        for parent in deps:
            succ[parent].append(eid)

    # Topological order and remaining critical path. Event-ID order stabilizes
    # all ties, matching common._topological_cp/list_schedule.
    ready_topo = deque(sorted(eid for eid, d in indeg.items() if d == 0))
    tmp_indeg = dict(indeg)
    topo = []
    while ready_topo:
        eid = ready_topo.popleft()
        topo.append(eid)
        for child in succ[eid]:
            tmp_indeg[child] -= 1
            if tmp_indeg[child] == 0:
                ready_topo.append(child)
    if len(topo) != len(nodes):
        raise RuntimeError("DAG cycle in fast ListScheduler")
    cp = {}
    for eid in reversed(topo):
        cp[eid] = duration + max((cp[ch] for ch in succ[eid]), default=0)

    ready = [(-cp[eid], eid) for eid, d in indeg.items() if d == 0]
    heapq.heapify(ready)
    pending = len(nodes)
    now = 0
    events = [] if keep_events else None
    peak = {0: 0, 1: 0}
    trap_gates = {0: 0, 1: 0}
    while pending:
        selected = []
        blocked = []
        selected_per_trap = {0: 0, 1: 0}
        selected_ions = set()
        while ready:
            pri = heapq.heappop(ready)
            eid = pri[1]
            node = by_id[eid]
            trap = int(node["trap"])
            ions = node["ions"]
            if selected_per_trap[trap] >= k or ions[0] in selected_ions or ions[1] in selected_ions:
                blocked.append(pri)
                continue
            selected.append(eid)
            selected_per_trap[trap] += 1
            selected_ions.add(ions[0]); selected_ions.add(ions[1])
            if selected_per_trap[0] == k and selected_per_trap[1] == k:
                break
        for item in blocked:
            heapq.heappush(ready, item)
        if not selected:
            raise RuntimeError("DAG deadlock / physical-ion conflict in fast ListScheduler")

        for eid in selected:
            node = by_id[eid]
            trap = int(node["trap"])
            trap_gates[trap] += 1
            peak[trap] = max(peak[trap], selected_per_trap[trap])
            if keep_events:
                events.append({"id": eid, "tenant": node["tenant"],
                    "benchmark": node.get("benchmark", ""), "sequence_index": node["sequence_index"],
                    "trap": trap, "ions": list(node["ions"]), "start_us": now,
                    "end_us": now + duration, "duration_us": duration,
                    "depends": sorted(node["depends"]), "remaining_cp_us": cp[eid],
                    "resources": [f"trap:{trap}", f"gate_slot:{trap}"]})
        # Same-duration operations selected in one decision wave finish
        # together. Releasing their dependencies only after the whole wave is
        # exactly equivalent to the reference event loop for CX-only traces.
        for eid in selected:
            pending -= 1
            for child in succ[eid]:
                indeg[child] -= 1
                if indeg[child] == 0:
                    heapq.heappush(ready, (-cp[child], child))
        now += duration

    work_lb = max(((g + k - 1) // k * duration for g in trap_gates.values()), default=0)
    critical_lb = max((max((cp[eid] for eid in trap_gates_for(nodes, t)), default=0)
                       for t in (0, 1)), default=0)
    lower_bound = max(work_lb, critical_lb)
    makespan = now
    if lower_bound > makespan:
        raise AssertionError(("invalid lower bound", lower_bound, makespan))
    idle_slots = {str(t): max(0, k * makespan - trap_gates[t] * duration) for t in (0, 1)}
    return {"makespan_us": makespan, "events": events if keep_events else [],
            "work_lb_us": work_lb, "critical_path_lb_us": critical_lb,
            "lower_bound_us": lower_bound,
            "optimality_gap_percent": 100*(makespan-lower_bound)/lower_bound if lower_bound else 0.0,
            "idle_slots_us": idle_slots,
            "idle_reason_slots_us": {"0": {}, "1": {}},
            "peak_by_trap": {str(t): peak[t] for t in (0, 1)},
            "avg_parallelism_by_trap": {str(t): trap_gates[t]*duration/makespan if makespan else 0.0
                                         for t in (0, 1)}}


def trap_gates_for(nodes, trap):
    return [n["id"] for n in nodes if int(n["trap"]) == trap]


def compact_cx_cost(predecessor_masks: list[int], ion_masks: list[int],
                    tie_ranks: list[int], k: int, tau_us: int = 100) -> int:
    """Makespan for a one-Trap compact DAG without constructing event dicts."""
    n=len(predecessor_masks)
    if n==0:return 0
    succ=[[] for _ in range(n)]
    indeg=[p.bit_count() for p in predecessor_masks]
    for child,mask0 in enumerate(predecessor_masks):
        mask=mask0
        while mask:
            bit=mask&-mask;parent=bit.bit_length()-1
            succ[parent].append(child);mask^=bit
    # Topological traversal is required for remaining-path priorities.
    q=deque(sorted((i for i,d in enumerate(indeg) if d==0),key=lambda i:tie_ranks[i]))
    tmp=indeg.copy(); topo=[]
    while q:
        i=q.popleft();topo.append(i)
        for child in succ[i]:
            tmp[child]-=1
            if tmp[child]==0:q.append(child)
    if len(topo)!=n:raise RuntimeError("cycle in compact CX DAG")
    cp=[0]*n
    for i in reversed(topo):cp[i]=tau_us+max((cp[ch] for ch in succ[i]),default=0)
    ready=[(-cp[i],tie_ranks[i],i) for i,d in enumerate(indeg) if d==0]
    heapq.heapify(ready)
    finished=0; waves=0
    while finished<n:
        chosen=[];deferred=[];ion_mask=0
        while ready:
            item=heapq.heappop(ready);i=item[2]
            mask=ion_masks[i]
            if len(chosen)>=k:
                deferred.append(item);break
            if ion_mask&mask:
                deferred.append(item);continue
            chosen.append(i);ion_mask|=mask
        for item in deferred:heapq.heappush(ready,item)
        if not chosen:raise RuntimeError("deadlock in compact CX DAG")
        for i in chosen:
            finished+=1
            for child in succ[i]:
                indeg[child]-=1
                if indeg[child]==0:heapq.heappush(ready,(-cp[child],tie_ranks[child],child))
        waves+=1
    return waves*tau_us

