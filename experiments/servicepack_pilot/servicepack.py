#!/usr/bin/env python3
"""Trap-local ServicePack schedulers for the CircPack reproduction."""
from __future__ import annotations

import itertools
import time
from collections import defaultdict

from circpack.model import Circuit
from circpack.schedulers import _circpack_worker

TRAP_CAPACITY = 10
TRAP_COUNT = 2
DEVICE_QUBITS = TRAP_CAPACITY * TRAP_COUNT
ALPHA = 170
# MTS machine.py: FM gate=max(100, 13.33*trap_capacity - 54); capacity 10 => 100.
FM_GATE_US = 100


def job_weight(job: Circuit, use_service: bool = False) -> int:
    """CX-only native workload; local FM 2Q gates have a uniform service time."""
    return int(job.two_qubit_gates) * (FM_GATE_US if use_service else 1)


def placement_order(jobs: list[Circuit]) -> list[Circuit]:
    return sorted(jobs, key=lambda c: (-c.width, -c.depth, c.circuit_id))


def pack_fixed_assignment(jobs: list[Circuit], assignment: dict[str, int], batch: int,
                          global_offset: int, order: list[Circuit] | None = None) -> dict:
    """Pack whole circuits into per-Trap skylines; overlapping cells are forbidden."""
    skyline = [[0] * TRAP_CAPACITY for _ in range(TRAP_COUNT)]
    placements = []
    for job in (order or placement_order(jobs)):
        trap = int(assignment[job.circuit_id])
        if trap not in (0, 1) or job.width > TRAP_CAPACITY:
            raise ValueError(f"illegal trap-local placement for {job.circuit_id}")
        row = skyline[trap]
        options = []
        for qlocal in range(TRAP_CAPACITY - job.width + 1):
            start = max(row[qlocal:qlocal + job.width])
            options.append((start, qlocal))
        local_start, qlocal = min(options)
        local_end = local_start + job.depth
        for q in range(qlocal, qlocal + job.width):
            row[q] = local_end
        mapping = list(range(trap * TRAP_CAPACITY + qlocal,
                             trap * TRAP_CAPACITY + qlocal + job.width))
        placements.append({
            "circuit_id": job.circuit_id, "name": job.name, "batch": batch,
            "trap": trap, "qubit_start": qlocal, "mapping": mapping,
            "local_start_layer": local_start, "local_end_layer": local_end,
            "global_start_layer": global_offset + local_start,
            "global_end_layer": global_offset + local_end,
            "width": job.width, "depth": job.depth,
            "two_qubit_gates": job.two_qubit_gates,
        })
    loads = [sum(job_weight(j, use_service=True) for j in jobs if assignment[j.circuit_id] == t)
             for t in range(TRAP_COUNT)]
    depth = max((p["local_end_layer"] for p in placements), default=0)
    area = sum(j.width * j.depth for j in jobs)
    return {"batch": batch, "jobs": jobs, "placements": placements,
            "trap_service_us": loads, "gate_total": sum(j.two_qubit_gates for j in jobs),
            "logical_makespan_layers": depth,
            "logical_utilization_percent": 100.0 * area / (DEVICE_QUBITS * depth) if depth else 0.0,
            "service_bound_us": max(loads, default=0)}


def pack_auto_skyline(jobs: list[Circuit], batch: int, global_offset: int) -> dict:
    """CircPack's earliest skyline placement, interpreted trap-locally."""
    skyline = [[0] * TRAP_CAPACITY for _ in range(TRAP_COUNT)]
    assignments = {}
    placements = []
    for job in placement_order(jobs):
        best = None
        for trap, row in enumerate(skyline):
            for qlocal in range(TRAP_CAPACITY - job.width + 1):
                cand = (max(row[qlocal:qlocal + job.width]), trap, qlocal)
                if best is None or cand < best:
                    best = cand
        start, trap, qlocal = best
        assignments[job.circuit_id] = trap
        end = start + job.depth
        for q in range(qlocal, qlocal + job.width):
            skyline[trap][q] = end
        mapping = list(range(trap * TRAP_CAPACITY + qlocal,
                             trap * TRAP_CAPACITY + qlocal + job.width))
        placements.append({"circuit_id": job.circuit_id, "name": job.name, "batch": batch,
            "trap": trap, "qubit_start": qlocal, "mapping": mapping,
            "local_start_layer": start, "local_end_layer": end,
            "global_start_layer": global_offset + start, "global_end_layer": global_offset + end,
            "width": job.width, "depth": job.depth, "two_qubit_gates": job.two_qubit_gates})
    loads = [sum(job_weight(j, use_service=True) for j in jobs if assignments[j.circuit_id] == t)
             for t in range(2)]
    depth = max((p["local_end_layer"] for p in placements), default=0)
    area = sum(j.width * j.depth for j in jobs)
    return {"batch": batch, "jobs": jobs, "placements": placements,
        "trap_service_us": loads, "gate_total": sum(j.two_qubit_gates for j in jobs),
        "logical_makespan_layers": depth,
        "logical_utilization_percent": 100.0 * area / (DEVICE_QUBITS * depth) if depth else 0.0,
        "service_bound_us": max(loads)}


def original_schedule(queue: list[Circuit], alpha: int = ALPHA) -> dict:
    worker = _circpack_worker(queue, 0, alpha)
    by_id = {j.circuit_id: j for j in queue}
    batches = []
    offset = 0
    for batch_id in range(len(worker.batch_makespans)):
        rows = [p for p in worker.placements if p.batch == batch_id]
        jobs = [by_id[p.circuit_id] for p in rows]
        assignments = {p.circuit_id: p.qubit_mapping[0] // TRAP_CAPACITY for p in rows}
        b = pack_fixed_assignment(jobs, assignments, batch_id, offset,
                                  order=sorted(jobs, key=lambda c: (-c.width, c.circuit_id)))
        b["original_placements"] = [p.__dict__ for p in rows]
        b["cutoff_after"] = batch_id < worker.cutoffs
        batches.append(b)
        offset += b["logical_makespan_layers"]
    return finish_schedule("A_original_circpack", batches, worker.scheduling_seconds,
                           {"source": "circpack.schedulers._circpack_worker", "cutoffs": worker.cutoffs})


def finish_schedule(method: str, batches: list[dict], cpu_s: float = 0.0,
                    detail: dict | None = None) -> dict:
    offset = 0
    all_placements = []
    total_gates = 0
    for index, batch in enumerate(batches):
        batch["batch"] = index
        batch["logical_start_layer"] = offset
        for p in batch["placements"]:
            p["batch"] = index
            p["global_start_layer"] = offset + p["local_start_layer"]
            p["global_end_layer"] = offset + p["local_end_layer"]
        offset += batch["logical_makespan_layers"]
        all_placements.extend(batch["placements"])
        total_gates += batch["gate_total"]
    queue_area = sum(p["width"] * p["depth"] for p in all_placements)
    return {"method": method, "batches": batches, "placements": all_placements,
            "logical_makespan_layers": offset,
            "logical_utilization_percent": 100.0 * queue_area / (DEVICE_QUBITS * offset) if offset else 0.0,
            "cutoff_count": max(0, len(batches) - 1), "total_2q_gates": total_gates,
            "algorithm_cpu_s": cpu_s, "detail": detail or {}}


def _scheduled_from_order(queue: list[Circuit], order: list[Circuit], method: str) -> dict:
    batches, current, loads, gate_total = [], [], [0, 0], 0
    offset = 0
    for position, job in enumerate(order):
        # Standard LPT: assign to the currently least loaded feasible Trap.
        trap = min(range(2), key=lambda t: (loads[t], t))
        current.append((job, trap))
        weight = job_weight(job, use_service=(method == "B_service_lpt"))
        loads[trap] += weight
        gate_total += job.two_qubit_gates
        remaining = position < len(order) - 1
        if gate_total >= ALPHA and remaining:
            spec = {j.circuit_id: t for j, t in current}
            jobs = [j for j, _ in current]
            b = pack_fixed_assignment(jobs, spec, len(batches), offset)
            b["cutoff_after"] = True
            batches.append(b);offset += b["logical_makespan_layers"]
            current, loads, gate_total = [], [0, 0], 0
    if current:
        spec = {j.circuit_id: t for j, t in current}
        jobs = [j for j, _ in current]
        b = pack_fixed_assignment(jobs, spec, len(batches), offset)
        b["cutoff_after"] = False
        batches.append(b)
    return finish_schedule(method, batches, detail={"order": "descending service workload; LPT trap assignment"})


def lpt_schedule(queue: list[Circuit], use_service: bool = False) -> dict:
    method = "B_service_lpt" if use_service else "B_gate_lpt"
    start = time.process_time()
    order = sorted(queue, key=lambda c: (-job_weight(c, use_service), -c.width, -c.depth, c.circuit_id))
    result = _scheduled_from_order(queue, order, method)
    result["algorithm_cpu_s"] = time.process_time() - start
    result["detail"]["service_estimator"] = "MTS local FM Gate event duration" if use_service else "CX count"
    return result


def exact_service_assignment(jobs: list[Circuit], use_service: bool = True) -> dict[str, int]:
    """Exact two-Trap partition via pseudo-polynomial subset-sum DP."""
    n = len(jobs)
    weights = [job_weight(j, use_service) for j in jobs]
    total = sum(weights)
    # Keep one deterministic witness per reachable load. The state space is bounded
    # by total service, not 2**number_of_tenants.
    reachable: dict[int, tuple[int, ...]] = {0: ()}
    for i, weight in enumerate(weights):
        old = list(reachable.items())
        for subtotal, bits in old:
            candidate = subtotal + weight
            if candidate not in reachable:
                reachable[candidate] = bits + (i,)
    best_sum = min(reachable, key=lambda x: (max(x, total - x), abs(2 * x - total), x))
    selected = set(reachable[best_sum])
    return {job.circuit_id: (0 if i in selected else 1) for i, job in enumerate(jobs)}


def _a_batches(schedule: dict) -> list[list[Circuit]]:
    return [[job for job in b["jobs"]] for b in schedule["batches"]]


def exact_batch_schedule(queue: list[Circuit], anchor: dict | None = None) -> dict:
    start = time.process_time()
    anchor = anchor or original_schedule(queue)
    batches, offset = [], 0
    for i, jobs in enumerate(_a_batches(anchor)):
        assignment = exact_service_assignment(jobs)
        b = pack_fixed_assignment(jobs, assignment, i, offset)
        b["cutoff_after"] = i < len(anchor["batches"]) - 1
        batches.append(b);offset += b["logical_makespan_layers"]
    result = finish_schedule("C_exact_batch_balance", batches,
        detail={"scope": "exact minimum max-Trap CX service inside Original CircPack batches"})
    result["algorithm_cpu_s"] = time.process_time() - start
    return result


def _batch_score(jobs: list[Circuit], assignment: dict[str, int]) -> tuple:
    b = pack_fixed_assignment(jobs, assignment, 0, 0)
    # Service lower bound is primary; the skyline completion and residual shape
    # are deterministic tie-breaks, never added to microseconds with an arbitrary weight.
    loads = b["trap_service_us"]
    row_ends = [max((p["local_end_layer"] for p in b["placements"] if p["trap"] == t), default=0)
                for t in range(2)]
    return (max(loads), b["logical_makespan_layers"], abs(loads[0] - loads[1]),
            max(row_ends), tuple(sorted((cid, t) for cid, t in assignment.items())))


def service_bound_assignment(jobs: list[Circuit], seed_assignment: dict[str, int] | None = None,
                             max_steps: int = 30, max_evaluations: int = 5000) -> tuple[dict[str, int], dict]:
    """Greedy bound-guided relocation/swap descent, then skyline tie-breaking."""
    start = time.process_time()
    assignment = dict(seed_assignment or {**exact_service_assignment(jobs)})
    # A is useful as a starting point when supplied; otherwise use service LPT.
    if seed_assignment is None:
        loads = [0, 0]
        for job in sorted(jobs, key=lambda c: (-job_weight(c, True), -c.width, c.circuit_id)):
            t = min(range(2), key=lambda x: (loads[x], x))
            assignment[job.circuit_id] = t
            loads[t] += job_weight(job, True)
    current = _batch_score(jobs, assignment)
    evaluations = 0
    for _ in range(max_steps):
        best = None
        for job in jobs:
            trial = dict(assignment);trial[job.circuit_id] = 1 - trial[job.circuit_id]
            score = _batch_score(jobs, trial);evaluations += 1
            if score < current and (best is None or score < best[0]):
                best = (score, trial)
            if evaluations >= max_evaluations:break
        # Swap Trap membership of pairs; this explores geometry tie-breaks while
        # preserving the two-bin job set and the exact alpha batch boundary.
        for a, b in itertools.combinations(jobs, 2):
            if assignment[a.circuit_id] == assignment[b.circuit_id]:
                continue
            trial = dict(assignment);trial[a.circuit_id], trial[b.circuit_id] = trial[b.circuit_id], trial[a.circuit_id]
            score = _batch_score(jobs, trial);evaluations += 1
            if score < current and (best is None or score < best[0]):
                best = (score, trial)
            if evaluations >= max_evaluations:
                break
        if evaluations >= max_evaluations:
            break
        if best is None:
            break
        current, assignment = best
    return assignment, {"objective": "lexicographic (max trap service, skyline makespan, service imbalance)",
        "candidate_evaluations": evaluations, "search_cpu_s": time.process_time() - start,
        "service_bound_us": current[0], "skyline_depth_layers": current[1]}


def service_bound_schedule(queue: list[Circuit], anchor: dict | None = None) -> dict:
    start = time.process_time()
    anchor = anchor or original_schedule(queue)
    batches, offset, details = [], 0, []
    for i, jobs in enumerate(_a_batches(anchor)):
        a_assign = {p["circuit_id"]: p["trap"] for p in anchor["batches"][i]["placements"]}
        assignment, detail = service_bound_assignment(jobs, a_assign)
        b = pack_fixed_assignment(jobs, assignment, i, offset)
        b["cutoff_after"] = i < len(anchor["batches"]) - 1
        batches.append(b);offset += b["logical_makespan_layers"];details.append(detail)
    result = finish_schedule("P1_service_bound", batches,
        detail={"base_batches": "Original CircPack", "batch_search": details})
    result["algorithm_cpu_s"] = time.process_time() - start
    return result


def _greedy_partition_bound(jobs: list[Circuit]) -> int:
    loads = [0, 0]
    for job in sorted(jobs, key=lambda c: (-job_weight(c, True), c.circuit_id)):
        t = min(range(2), key=lambda x: (loads[x], x))
        loads[t] += job_weight(job, True)
    return max(loads)


def _choose_batch(remaining: list[Circuit], alpha: int = ALPHA, max_window: int = 8) -> tuple[list[Circuit], dict]:
    total = sum(j.two_qubit_gates for j in remaining)
    if total < alpha:
        return list(remaining), {"reason": "final sub-alpha remainder", "window": len(remaining)}
    window = min(max_window, len(remaining))
    while window < min(len(remaining), 12) and sum(j.two_qubit_gates for j in remaining[:window]) < alpha:
        window = min(len(remaining), 12, window + 4)
    if sum(j.two_qubit_gates for j in remaining[:window]) < alpha:
        chosen=[];gates=0
        for job in remaining:
            chosen.append(job);gates+=job.two_qubit_gates
            if gates>=alpha:break
        return chosen,{"reason":"long-prefix fallback; candidate window below alpha","window":window,"gate_total":gates}
    pool = remaining[:window]
    n = len(pool)
    candidates = []
    for mask in range(1, 1 << n):
        chosen = [pool[i] for i in range(n) if mask >> i & 1]
        gates = sum(j.two_qubit_gates for j in chosen)
        if gates < alpha:
            continue
        # Place a largest workload last; this exactly crosses alpha at the final
        # tenant, retaining CircPack's after-the-circuit cutoff semantics.
        last = max(chosen, key=lambda j: (j.two_qubit_gates, j.circuit_id))
        if gates - last.two_qubit_gates >= alpha:
            continue
        service_lb_greedy = _greedy_partition_bound(chosen)
        area = sum(j.width * j.depth for j in chosen)
        depth_lb = max((j.depth for j in chosen), default=0)
        candidates.append(((service_lb_greedy, gates, max(depth_lb, (area + 19) // 20),
                            len(chosen), tuple(sorted(j.circuit_id for j in chosen))), chosen, last))
    if not candidates:
        # A sorted prefix always crosses when pool total >= alpha; this is a
        # fail-safe for unusual zero-gate inputs, not the normal path.
        chosen = []
        gates = 0
        for job in pool:
            chosen.append(job);gates += job.two_qubit_gates
            if gates >= alpha:break
        last = chosen[-1]
        return chosen, {"reason": "prefix fallback", "window": window, "gate_total": gates}
    _, chosen, last = min(candidates, key=lambda x: x[0])
    order = [j for j in remaining if j in chosen and j is not last] + [last]
    return order, {"reason": "windowed co-tenant selection", "window": window,
        "candidate_batches": len(candidates), "gate_total": sum(j.two_qubit_gates for j in order),
        "crossing_tenant": last.circuit_id}


def cotenant_schedule(queue: list[Circuit], alpha: int = ALPHA) -> dict:
    start = time.process_time()
    remaining = list(queue);batches=[];offset=0;select_log=[]
    while remaining:
        chosen, detail = _choose_batch(remaining, alpha)
        chosen_ids = {j.circuit_id for j in chosen}
        # Reorder chosen jobs for geometric packing but record selection order
        # separately. The last selected job is merely the alpha crossing marker.
        jobs = placement_order(chosen)
        assignment = exact_service_assignment(jobs)
        b = pack_fixed_assignment(jobs, assignment, len(batches), offset)
        has_rest = len(chosen_ids) < len(remaining)
        b["cutoff_after"] = bool(has_rest and b["gate_total"] >= alpha)
        b["selection"] = detail
        batches.append(b);offset += b["logical_makespan_layers"]
        select_log.append(detail)
        remaining = [j for j in remaining if j.circuit_id not in chosen_ids]
    result = finish_schedule("P2_cotenant_service_aware", batches,
        detail={"window_policy": "bounded first 8 remaining jobs, expands to at most 12; minimize greedy service bound then overshoot and area bound",
                "batch_selection": select_log})
    result["algorithm_cpu_s"] = time.process_time() - start
    return result


def candidate_assignments(jobs: list[Circuit]) -> list[tuple[str, dict[str, int], dict]]:
    """Cheap candidate portfolio; duplicates are removed by assignment signature."""
    out = []
    def add(name, assignment, detail=None):
        signature = tuple(sorted(assignment.items()))
        if all(tuple(sorted(a.items())) != signature for _, a, _ in out):
            out.append((name, assignment, detail or {}))
    # A-like earliest Trap tie-break.
    probe = pack_auto_skyline(jobs, 0, 0)
    add("skyline", {p["circuit_id"]: p["trap"] for p in probe["placements"]}, {"source": "earliest finish skyline"})
    for key_name, key in [
        ("lpt_width_tie", lambda c: (-job_weight(c), -c.width, -c.depth, c.circuit_id)),
        ("lpt_depth_tie", lambda c: (-job_weight(c), -c.depth, -c.width, c.circuit_id)),
        ("lpt_input_tie", lambda c: (-job_weight(c), c.circuit_id)),
    ]:
        loads = [0, 0];assignment={}
        for job in sorted(jobs,key=key):
            t=min(range(2),key=lambda x:(loads[x],x));assignment[job.circuit_id]=t;loads[t]+=job_weight(job,True)
        add(key_name,assignment,{"trap_service_us":loads})
    exact = exact_service_assignment(jobs)
    add("exact_service",exact,{"objective":"exact minimum max-trap service"})
    # P1 local search from Skyline, preserving whole circuits in one Trap.
    skyline_assignment={p["circuit_id"]:p["trap"] for p in probe["placements"]}
    p1, detail=service_bound_assignment(jobs,skyline_assignment,max_steps=4,max_evaluations=600)
    add("service_bound",p1,detail)
    return out


def compiler_guided_batch(jobs: list[Circuit], batch_id: int, offset: int,
                          budget: int, evaluator) -> tuple[dict, dict]:
    """Rank cheap candidates, ask MTS for at most budget measured scores."""
    search_start=time.process_time()
    candidates = candidate_assignments(jobs)
    ranked=[]
    for name, assignment, detail in candidates:
        packed=pack_fixed_assignment(jobs,assignment,batch_id,offset)
        cheap=(packed["service_bound_us"],packed["logical_makespan_layers"],
               abs(packed["trap_service_us"][0]-packed["trap_service_us"][1]),name)
        ranked.append((cheap,name,assignment,detail,packed))
    ranked.sort(key=lambda x:x[0])
    chosen=ranked[:max(1,budget)]
    search_cpu=time.process_time()-search_start
    measured=[]
    for cheap,name,assignment,detail,packed in chosen:
        physical=evaluator(jobs,packed["placements"],f"candidate_{name}")
        measured.append((physical["physical_makespan_us"],cheap,name,packed,physical,detail))
    best=min(measured,key=lambda x:(x[0],x[1],x[2]))
    result=best[3]
    result["cutoff_after"] = False
    result["compiler_feedback"]={"candidate_budget":budget,"candidate_portfolio_size":len(candidates),
        "search_cpu_s":search_cpu,
        "measured_candidates":[{"name":r[2],"predicted_service_bound_us":r[1][0],
            "logical_depth_layers":r[1][1],"physical_makespan_us":r[0],"trace_tag":r[4].get("trace_tag"),
            "compile_cpu_s":r[4].get("compile_cpu_s",0.0)} for r in measured],
        "selected_candidate":best[2]}
    return result, {"candidate_count":len(candidates),"compiled_candidates":len(measured),
                    "search_cpu_s":search_cpu,
                    "selected":best[2],"physical_makespan_us":best[0]}


def compiler_guided_schedule(queue: list[Circuit], batcher: dict, budget: int,
                             evaluator, method_name: str) -> dict:
    batches=[];offset=0;details=[]
    for i, base in enumerate(batcher["batches"]):
        jobs=base["jobs"]
        b,detail=compiler_guided_batch(jobs,i,offset,budget,evaluator)
        b["cutoff_after"]=i<len(batcher["batches"])-1
        batches.append(b);offset+=b["logical_makespan_layers"];details.append(detail)
    result=finish_schedule(method_name,batches,
        detail={"candidate_budget_per_batch":budget,"batch_feedback":details})
    result["algorithm_cpu_s"]=sum(d["search_cpu_s"] for d in details)
    return result


def schedule_invariants(schedule: dict) -> dict:
    """Logical geometry, capacity, gate cutoff and placement map checks."""
    per_batch=[];all_ids=[]
    for b in schedule["batches"]:
        ids=[j.circuit_id for j in b["jobs"]]
        if len(ids)!=len(set(ids)):raise AssertionError("duplicate tenant in batch")
        used=defaultdict(list)
        gate_total=sum(j.two_qubit_gates for j in b["jobs"])
        if gate_total!=b["gate_total"]:raise AssertionError("gate total mismatch")
        placements={p["circuit_id"]:p for p in b["placements"]}
        if set(placements)!=set(ids):raise AssertionError("missing placement")
        for p in b["placements"]:
            if p["width"]>TRAP_CAPACITY or p["trap"] not in (0,1):raise AssertionError("trap capacity")
            if p["mapping"]!=list(range(p["trap"]*TRAP_CAPACITY+p["qubit_start"],
                                           p["trap"]*TRAP_CAPACITY+p["qubit_start"]+p["width"])):
                raise AssertionError("non-contiguous physical qubits")
            if any(q//TRAP_CAPACITY!=p["trap"] for q in p["mapping"]):raise AssertionError("cross-trap job")
            for q in p["mapping"]:
                used[q].append((p["local_start_layer"],p["local_end_layer"],p["circuit_id"]))
            all_ids.append(p["circuit_id"])
        for q,intervals in used.items():
            intervals.sort()
            for a,b2 in zip(intervals,intervals[1:]):
                if a[1]>b2[0]:raise AssertionError(f"overlap on physical ion {q}: {a} / {b2}")
        cutoff_after=bool(b.get("cutoff_after",False))
        if cutoff_after and gate_total<ALPHA:raise AssertionError("cutoff below alpha")
        if cutoff_after and b is schedule["batches"][-1]:raise AssertionError("cutoff after final batch")
        per_batch.append({"jobs":len(ids),"gates":gate_total,"trap_service_us":b["trap_service_us"],
            "bound_us":b["service_bound_us"],"depth":b["logical_makespan_layers"],
            "cutoff_after":cutoff_after})
    if len(all_ids)!=len(set(all_ids)):raise AssertionError("tenant lost or duplicated across batches")
    return {"valid":True,"tenant_count":len(all_ids),"batch_count":len(per_batch),"batches":per_batch}
