"""ServicePack v2: batch formation and two-Trap assignment experiments.

The primary model uses the local CircPack alpha crossing rule: a nonterminal
batch closes after an indivisible circuit crosses alpha. A legal crossing set
therefore has sum(gates) >= alpha and sum(gates)-max(gates) < alpha. The strict
cap mode is a separate sensitivity model and requires sum(gates) <= alpha.
"""
from __future__ import annotations

import itertools
import math
import time
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "pccs_gonogo"))

from circpack.model import Circuit
from circpack.schedulers import _circpack_worker
from compiler import CATALOG

GATE_US = 100
DEFAULT_CAPACITY = 10


def service_load(job: Circuit) -> int:
    return int(job.two_qubit_gates) * GATE_US


def crossing_valid(jobs: list[Circuit], alpha: int) -> bool:
    total = sum(j.two_qubit_gates for j in jobs)
    return bool(jobs) and total >= alpha and total - max(j.two_qubit_gates for j in jobs) < alpha


def exact_assignment(jobs: list[Circuit]) -> dict[str, int]:
    """Exact two-bin minimax service assignment using subset-sum witnesses."""
    total = sum(j.two_qubit_gates for j in jobs)
    reachable: dict[int, tuple[int, ...]] = {0: ()}
    for i, job in enumerate(jobs):
        for subtotal, selected in list(reachable.items()):
            reachable.setdefault(subtotal + job.two_qubit_gates, selected + (i,))
    split = min(reachable, key=lambda x: (max(x, total - x), abs(total - 2 * x), x))
    chosen = set(reachable[split])
    return {job.circuit_id: (0 if i in chosen else 1) for i, job in enumerate(jobs)}


def _pack(jobs: list[Circuit], assignment: dict[str, int], batch_id: int,
          offset: int, capacity: int) -> dict:
    skyline = [[0] * capacity for _ in range(2)]
    placements = []
    order = sorted(jobs, key=lambda c: (-c.width, -c.depth, c.circuit_id))
    for job in order:
        trap = int(assignment[job.circuit_id])
        if trap not in (0, 1) or job.width > capacity:
            raise ValueError(f"infeasible Trap-local job: {job.circuit_id}, width={job.width}, cap={capacity}")
        options = [(max(skyline[trap][q:q + job.width]), q)
                   for q in range(capacity - job.width + 1)]
        start, qstart = min(options)
        end = start + job.depth
        for q in range(qstart, qstart + job.width):
            skyline[trap][q] = end
        mapping = list(range(trap * capacity + qstart, trap * capacity + qstart + job.width))
        placements.append({"circuit_id": job.circuit_id, "name": job.name,
            "batch": batch_id, "trap": trap, "qubit_start": qstart,
            "mapping": mapping, "local_start_layer": start, "local_end_layer": end,
            "global_start_layer": offset + start, "global_end_layer": offset + end,
            "width": job.width, "depth": job.depth, "two_qubit_gates": job.two_qubit_gates})
    loads = [sum(service_load(j) for j in jobs if assignment[j.circuit_id] == t) for t in range(2)]
    depth = max((p["local_end_layer"] for p in placements), default=0)
    return {"batch": batch_id, "jobs": list(jobs), "placements": placements,
        "trap_service_us": loads, "service_bound_us": max(loads, default=0),
        "gate_total": sum(j.two_qubit_gates for j in jobs),
        "logical_makespan_layers": depth,
        "logical_utilization_percent": 100 * sum(j.width * j.depth for j in jobs) /
            max(1, 2 * capacity * depth)}


def _finish(method: str, batches: list[dict], alpha: int, capacity: int,
            elapsed: float, detail: dict | None = None) -> dict:
    offset = 0
    placements = []
    for i, b in enumerate(batches):
        b["batch"] = i
        b["cutoff_after"] = i < len(batches) - 1
        b["logical_start_layer"] = offset
        for p in b["placements"]:
            p["batch"] = i
            p["global_start_layer"] = offset + p["local_start_layer"]
            p["global_end_layer"] = offset + p["local_end_layer"]
        offset += b["logical_makespan_layers"]
        placements.extend(b["placements"])
    return {"method": method, "batches": batches, "placements": placements,
        "logical_makespan_layers": offset,
        "logical_utilization_percent": 100 * sum(p["width"] * p["depth"] for p in placements) /
            max(1, 2 * capacity * offset),
        "cutoff_count": max(0, len(batches) - 1),
        "total_2q_gates": sum(b["gate_total"] for b in batches),
        "alpha": alpha, "capacity_per_trap": capacity,
        "algorithm_cpu_s": elapsed, "detail": detail or {}}


def _from_groups(method: str, groups: list[list[Circuit]], alpha: int, capacity: int,
                 assignments: list[dict[str, int]] | None = None,
                 elapsed: float = 0.0, detail: dict | None = None) -> dict:
    batches, offset = [], 0
    for i, jobs in enumerate(groups):
        assn = assignments[i] if assignments else exact_assignment(jobs)
        b = _pack(jobs, assn, i, offset, capacity)
        batches.append(b)
        offset += b["logical_makespan_layers"]
    return _finish(method, batches, alpha, capacity, elapsed, detail)


def original_circpack(queue: list[Circuit], alpha: int = 170,
                      capacity: int = DEFAULT_CAPACITY,
                      strict: bool = False) -> dict:
    """Generalized local implementation of CircPack's width-first Skyline.

    With ``strict=True`` this keeps CircPack's width-first order and Skyline
    placement but closes before a whole tenant would exceed the alpha cap.
    This is a separate policy mode; the default preserves CircPack's original
    whole-circuit crossing semantics.
    """
    start = time.process_time()
    ordered = sorted(queue, key=lambda c: -c.width)
    groups: list[list[Circuit]] = []
    current: list[Circuit] = []
    skyline = [[0] * capacity for _ in range(2)]
    gates = 0
    for pos, job in enumerate(ordered):
        if job.width > capacity:
            raise ValueError(f"CircPack requires width <= one Trap: {job.name}")
        if strict and job.two_qubit_gates > alpha:
            raise ValueError(f"strict-alpha infeasible job: {job.name}")
        if strict and current and gates + job.two_qubit_gates > alpha:
            groups.append(current)
            current = []
            gates = 0
            skyline = [[0] * capacity for _ in range(2)]
        options = [(max(skyline[t][q:q + job.width]), t, q)
                   for t in range(2) for q in range(capacity - job.width + 1)]
        layer, trap, qstart = min(options)
        end = layer + job.depth
        for q in range(qstart, qstart + job.width):
            skyline[trap][q] = end
        current.append(job); gates += job.two_qubit_gates
        if gates >= alpha and pos < len(ordered) - 1:
            groups.append(current)
            current = []; gates = 0; skyline = [[0] * capacity for _ in range(2)]
    if current:
        groups.append(current)
    # Reconstruct CircPack's per-job Trap decision rather than repacking.
    assignments = []
    offset = 0
    for bid, jobs in enumerate(groups):
        row = sorted((j for j in ordered if j in jobs), key=lambda c: -c.width)
        local = [[0] * capacity for _ in range(2)]
        assn = {}
        for job in row:
            options = [(max(local[t][q:q + job.width]), t, q)
                       for t in range(2) for q in range(capacity - job.width + 1)]
            layer, trap, qstart = min(options); assn[job.circuit_id] = trap
            for q in range(qstart, qstart + job.width): local[trap][q] = layer + job.depth
        assignments.append(assn)
    return _from_groups("A_original_circpack_strict" if strict else "A_original_circpack",
        groups, alpha, capacity, assignments, time.process_time() - start,
        {"source": "generalized _circpack_worker Skyline",
         "alpha_mode": "strict_cap" if strict else "overshoot_crossing"})


def _lpt_groups(queue: list[Circuit], alpha: int, strict: bool = False) -> tuple[list[list[Circuit]], list[dict[str, int]]]:
    ordered = sorted(queue, key=lambda c: (-c.two_qubit_gates, -c.width, -c.depth, c.circuit_id))
    groups, assignments = [], []
    current, loads, gates = [], [0, 0], 0
    for pos, job in enumerate(ordered):
        if strict and job.two_qubit_gates > alpha:
            raise ValueError("strict-alpha infeasible job")
        trap = min(range(2), key=lambda t: (loads[t], t))
        if strict and current and gates + job.two_qubit_gates > alpha:
            groups.append(current); assignments.append({j.circuit_id: t for j, t in zip(current, current_traps)})
            current, current_traps, loads, gates = [], [], [0, 0], 0
            trap = min(range(2), key=lambda t: (loads[t], t))
        if not current:
            current_traps = []
        current.append(job); current_traps.append(trap)
        loads[trap] += job.two_qubit_gates; gates += job.two_qubit_gates
        has_rest = pos < len(ordered) - 1
        close = (gates >= alpha if not strict else False) and has_rest
        if close:
            groups.append(current); assignments.append({j.circuit_id: t for j, t in zip(current, current_traps)})
            current, current_traps, loads, gates = [], [], [0, 0], 0
    if current:
        groups.append(current); assignments.append({j.circuit_id: t for j, t in zip(current, current_traps)})
    return groups, assignments


def lpt_schedule(queue: list[Circuit], alpha: int = 170,
                 capacity: int = DEFAULT_CAPACITY, strict: bool = False) -> dict:
    start = time.process_time()
    groups, assignments = _lpt_groups(queue, alpha, strict)
    return _from_groups("B_gate_lpt_strict" if strict else "B_gate_lpt",
        groups, alpha, capacity, assignments, time.process_time() - start,
        {"ordering": "descending CX count", "alpha_mode": "strict_cap" if strict else "overshoot_crossing"})


def best_fit_decreasing(queue: list[Circuit], alpha: int = 170,
                        capacity: int = DEFAULT_CAPACITY, strict: bool = False) -> dict:
    start = time.process_time()
    remaining = sorted(queue, key=lambda c: (-c.two_qubit_gates, -c.width, c.circuit_id))
    groups = []
    while remaining:
        if strict:
            if any(j.two_qubit_gates > alpha for j in remaining):
                raise ValueError("strict-alpha infeasible job")
            group, gates = [], 0
            # Best fit: place the largest item that fits the residual gate budget.
            while remaining:
                fitting = [j for j in remaining if gates + j.two_qubit_gates <= alpha]
                if not fitting:
                    break
                chosen = max(fitting, key=lambda j: (j.two_qubit_gates, j.width, j.circuit_id))
                group.append(chosen); gates += chosen.two_qubit_gates; remaining.remove(chosen)
            groups.append(group)
            continue
        total = sum(j.two_qubit_gates for j in remaining)
        if total < alpha:
            groups.append(list(remaining)); break
        group, gates = [], 0
        while gates < alpha:
            need = alpha - gates
            fitting = [j for j in remaining if j.two_qubit_gates <= need]
            if fitting:
                chosen = max(fitting, key=lambda j: (j.two_qubit_gates, -j.width, j.circuit_id))
            else:
                crossing = [j for j in remaining if j.two_qubit_gates > need]
                chosen = min(crossing, key=lambda j: (j.two_qubit_gates - need,
                    j.two_qubit_gates, j.circuit_id))
            group.append(chosen); gates += chosen.two_qubit_gates; remaining.remove(chosen)
        groups.append(group)
    return _from_groups("C_best_fit_decreasing_strict" if strict else "C_best_fit_decreasing",
        groups, alpha, capacity, elapsed=time.process_time() - start,
        detail={"packing": "best-fit decreasing on gate target", "alpha_mode": "strict_cap" if strict else "overshoot_crossing"})


def _pool_size(n: int, remaining: list[Circuit], alpha: int,
               base: int = 8, limit: int = 12) -> int:
    window = min(base, n)
    while window < min(n, limit) and sum(j.two_qubit_gates for j in remaining[:window]) < alpha:
        window = min(n, limit, window + 4)
    return window


def _adaptive_window(remaining: list[Circuit], alpha: int) -> tuple[int,int,float]:
    """Choose a bounded candidate window from queue size and CX heterogeneity."""
    n=len(remaining);gates=[j.two_qubit_gates for j in remaining]
    if n<=12:return n,n,0.0
    mean=sum(gates)/n
    variance=sum((x-mean)**2 for x in gates)/n
    cv=math.sqrt(variance)/max(1.0,mean)
    base=6 if n<=32 else 8
    if cv>=0.65:base+=2
    if alpha>=250:base+=2
    base=min(10,base)
    limit=min(12,n)
    # Expand further only if the inspected prefix cannot reach the legal cutoff.
    window=base
    while window<limit and sum(gates[:window])<alpha:
        window=min(limit,window+2)
    return window,limit,cv


def _cross_candidates(remaining: list[Circuit], alpha: int, capacity: int,
                      base: int = 8, limit: int = 12, strict: bool = False) -> list[list[Circuit]]:
    if not remaining:
        return []
    window = min(limit, len(remaining))
    if not strict:
        window = _pool_size(len(remaining), remaining, alpha, base, limit)
    pool = remaining[:window]
    candidates = []
    n = len(pool)
    for mask in range(1, 1 << n):
        picked = [pool[i] for i in range(n) if (mask >> i) & 1]
        total = sum(j.two_qubit_gates for j in picked)
        if strict:
            if total <= alpha:
                candidates.append(picked)
        elif crossing_valid(picked, alpha):
            candidates.append(picked)
    if strict:
        # The largest legal fitting set gives a nonempty progress fallback.
        candidates.sort(key=lambda s: (-sum(j.two_qubit_gates for j in s), len(s), tuple(j.circuit_id for j in s)))
    else:
        candidates.sort(key=lambda s: (sum(j.two_qubit_gates for j in s) - alpha,
            len(s), tuple(j.circuit_id for j in s)))
    return candidates


def _remove_jobs(remaining: list[Circuit], selected: list[Circuit]) -> list[Circuit]:
    ids = {j.circuit_id for j in selected}
    return [j for j in remaining if j.circuit_id not in ids]


def _greedy_bound(jobs: list[Circuit]) -> int:
    loads = [0, 0]
    for j in sorted(jobs, key=lambda x: (-x.two_qubit_gates, x.circuit_id)):
        t = min(range(2), key=lambda i: (loads[i], i)); loads[t] += j.two_qubit_gates
    return max(loads, default=0) * GATE_US


def _exact_bound(jobs: list[Circuit]) -> int:
    """Fast exact two-bin optimum via a Python integer subset-sum bitset."""
    total=0;reachable=1
    for job in jobs:
        w=int(job.two_qubit_gates);total+=w;reachable|=reachable<<w
    left=reachable & ((1<<(total//2+1))-1)
    low=left.bit_length()-1
    return max(low,total-low)*GATE_US


def _continuation_lb(jobs: list[Circuit], alpha: int, overhead_us: int,
                     strict: bool = False) -> int:
    if not jobs:
        return 0
    gates = sum(j.two_qubit_gates for j in jobs)
    largest = max(j.two_qubit_gates for j in jobs)
    service_lb = max(largest, math.ceil(gates / 2)) * GATE_US
    max_gates_per_cross_batch = max(1, alpha if strict else alpha + largest - 1)
    batch_lb = max(1, math.ceil(gates / max_gates_per_cross_batch))
    return service_lb + batch_lb * overhead_us


def batch_cost_p2(queue: list[Circuit], alpha: int = 170,
                  overhead_us: int = 0, capacity: int = DEFAULT_CAPACITY,
                  strict: bool = False, adaptive_window: bool = False,
                  exact_tail: bool = False) -> dict:
    """One-step service/geometry/cutoff lookahead with overhead-aware scoring."""
    start = time.process_time(); remaining = list(queue); groups = []; decisions = []
    while remaining:
        total = sum(j.two_qubit_gates for j in remaining)
        if exact_tail and len(remaining)<=8:
            tail=exact_joint(remaining,alpha,overhead_us,capacity,strict,max_jobs=8)
            groups.extend([list(b["jobs"]) for b in tail["batches"]])
            decisions.append({"reason":"exact residual queue", "remaining_count":len(remaining),
                              "tail_batch_count":len(tail["batches"])})
            break
        base,limit,cv=(8,12,None)
        if adaptive_window:
            base,limit,cv=_adaptive_window(remaining,alpha)
        if strict:
            candidates = _cross_candidates(remaining, alpha, capacity, base, limit, strict=True)
            if not candidates:
                raise ValueError("strict cap has no feasible batch")
        elif total < alpha:
            groups.append(remaining); decisions.append({"reason": "sub-alpha terminal"}); break
        else:
            candidates = _cross_candidates(remaining, alpha, capacity,base,limit)
            # A full queue may be the legal terminal batch after its last item crosses alpha.
            if crossing_valid(remaining, alpha) and all(j in remaining[:12] for j in remaining):
                candidates.append(list(remaining))
        if not candidates:
            # Safe original crossing-prefix fallback.
            picked=[]; gates=0
            for job in remaining:
                picked.append(job); gates += job.two_qubit_gates
                if gates >= alpha: break
            candidates=[picked]
        scored=[]
        for picked in candidates:
            rest = _remove_jobs(remaining, picked)
            if strict:
                cost = _exact_bound(picked) + overhead_us
                future = (0 if not rest else _continuation_lb(rest, alpha, overhead_us,strict))
                overshoot = alpha - sum(j.two_qubit_gates for j in picked)
            else:
                cost = _exact_bound(picked) + overhead_us
                future = _continuation_lb(rest, alpha, overhead_us,strict)
                overshoot = sum(j.two_qubit_gates for j in picked) - alpha
            area = sum(j.width * j.depth for j in picked)
            depth_lb = max(max(j.depth for j in picked),
                           math.ceil(area / (2 * capacity)))
            # The objective is physical service plus explicit batch cost. Geometry and
            # tenant count only break ties; no arbitrary layer-to-time conversion.
            score = (cost + future, overshoot, depth_lb,
                     len(picked), tuple(sorted(j.circuit_id for j in picked)))
            scored.append((score, picked))
        chosen = min(scored, key=lambda x: x[0])[1]
        groups.append(chosen)
        decisions.append({"selected_ids": [j.circuit_id for j in chosen],
            "gate_total": sum(j.two_qubit_gates for j in chosen),
            "candidate_count": len(candidates), "overhead_us": overhead_us,
            "window_base":base,"window_limit":limit,"cx_cv":cv})
        remaining = _remove_jobs(remaining, chosen)
    name=("I_adaptive_p2_strict" if strict else "I_adaptive_p2") if adaptive_window or exact_tail else (
        "D_batch_cost_p2_strict" if strict else "D_batch_cost_p2")
    result = _from_groups(name,
        groups, alpha, capacity, elapsed=time.process_time() - start,
        detail={"lookahead": "exact current two-bin assignment plus valid service/overhead lower bound for remaining jobs",
                "decisions": decisions, "overhead_us": overhead_us,
                "adaptive_window":adaptive_window,"exact_tail":exact_tail})
    return result


def legacy_p2(queue: list[Circuit], alpha: int = 170,
              capacity: int = DEFAULT_CAPACITY, strict: bool = False) -> dict:
    """The v1 bounded-window tenant selector, generalized for cap sensitivity."""
    start = time.process_time(); remaining = list(queue); groups=[]; decisions=[]
    while remaining:
        total = sum(j.two_qubit_gates for j in remaining)
        if not strict and total < alpha:
            groups.append(list(remaining)); decisions.append({"reason":"sub-alpha terminal"}); break
        if strict:
            candidates = _cross_candidates(remaining, alpha, capacity, strict=True)
            if not candidates: raise ValueError("strict cap has no feasible group")
            chosen = min(candidates, key=lambda s:(
                -sum(j.two_qubit_gates for j in s), _greedy_bound(s), len(s),
                tuple(sorted(j.circuit_id for j in s))))
        else:
            candidates = _cross_candidates(remaining, alpha, capacity)
            if not candidates:
                chosen=[]; gates=0
                for job in remaining:
                    chosen.append(job); gates += job.two_qubit_gates
                    if gates >= alpha: break
            else:
                def score(s):
                    total_s=sum(j.two_qubit_gates for j in s)
                    area=sum(j.width*j.depth for j in s)
                    depth_lb=max(max(j.depth for j in s),math.ceil(area/(2*capacity)))
                    return (_greedy_bound(s), total_s, depth_lb, len(s),
                            tuple(sorted(j.circuit_id for j in s)))
                chosen=min(candidates,key=score)
                last=max(chosen,key=lambda j:(j.two_qubit_gates,j.circuit_id))
                chosen=[j for j in remaining if j in chosen and j is not last]+[last]
        groups.append(chosen)
        decisions.append({"selected_ids":[j.circuit_id for j in chosen],"gate_total":sum(j.two_qubit_gates for j in chosen)})
        remaining=_remove_jobs(remaining,chosen)
    return _from_groups("P2_original_strict" if strict else "P2_original_v1",
        groups, alpha, capacity, elapsed=time.process_time()-start,
        detail={"decisions":decisions})


def beam_joint(queue: list[Circuit], alpha: int = 170, overhead_us: int = 0,
               capacity: int = DEFAULT_CAPACITY, strict: bool = False,
               beam_width: int = 4, branch: int = 3) -> dict:
    """Bounded beam search over batch membership; exact Trap split per chosen batch."""
    start = time.process_time()
    states=[(0, tuple(queue), [])]  # accumulated cost, remaining jobs, groups
    complete=[]; expansions=0; max_candidates=0
    max_iter=len(queue)+1
    for _depth in range(max_iter):
        children=[]
        if not states: break
        for accumulated, remaining_tuple, groups in states:
            remaining=list(remaining_tuple)
            if not remaining:
                complete.append((accumulated,groups));continue
            total=sum(j.two_qubit_gates for j in remaining)
            if (not strict and total < alpha) or (strict and total <= alpha):
                g=groups+[remaining]
                complete.append((accumulated + _exact_bound(remaining) + overhead_us,g));continue
            if not strict and crossing_valid(remaining,alpha):
                complete.append((accumulated + _exact_bound(remaining) + overhead_us,groups+[remaining]))
            candidates=_cross_candidates(remaining,alpha,capacity,strict=strict)
            if strict:
                candidates=[s for s in candidates if sum(j.two_qubit_gates for j in s)<=alpha]
            # If first-window lookahead missed all α-valid subsets, force the shortest
            # legal crossing prefix, preserving the exact indivisible-circuit rule.
            if not candidates and not strict:
                prefix=[];gates=0
                for j in remaining:
                    prefix.append(j);gates+=j.two_qubit_gates
                    if gates>=alpha:break
                candidates=[prefix]
            # A bounded beam does not need to materialize expensive assignment
            # witnesses for every subset. Rank all subsets on the exact service
            # lower bound and overshoot, then evaluate a deterministic shortlist.
            candidates.sort(key=lambda picked: (
                max(max(j.two_qubit_gates for j in picked),
                    math.ceil(sum(j.two_qubit_gates for j in picked) / 2)),
                sum(j.two_qubit_gates for j in picked) - alpha,
                len(picked), tuple(j.circuit_id for j in picked)))
            shortlist = candidates[:64]
            scored=[]
            for picked in shortlist:
                rest=_remove_jobs(remaining,picked)
                if strict and not rest and sum(j.two_qubit_gates for j in picked)>alpha:continue
                cost=_exact_bound(picked)+overhead_us
                future=_continuation_lb(rest,alpha,overhead_us,strict)
                scored.append((cost+future, cost, picked, rest))
            max_candidates=max(max_candidates,len(scored))
            scored.sort(key=lambda x:(x[0],sum(j.two_qubit_gates for j in x[2])-alpha,
                                      tuple(j.circuit_id for j in x[2])))
            for _,cost,picked,rest in scored[:branch]:
                expansions+=1
                if not rest:
                    complete.append((accumulated+cost,groups+[picked]))
                else:
                    children.append((accumulated+cost,tuple(rest),groups+[picked]))
        if complete and not children:
            break
        children.sort(key=lambda st:(st[0]+_continuation_lb(list(st[1]),alpha,overhead_us,strict),
                                     len(st[2]),tuple(j.circuit_id for j in st[1])))
        # De-duplicate states with identical remaining tenant sets.
        best_by_remaining={}
        for state in children:
            key=tuple(sorted(j.circuit_id for j in state[1]))
            if key not in best_by_remaining or state[0]<best_by_remaining[key][0]:
                best_by_remaining[key]=state
        states=sorted(best_by_remaining.values(),key=lambda st:(
            st[0]+_continuation_lb(list(st[1]),alpha,overhead_us,strict),len(st[2])))[:beam_width]
        if complete and states:
            best_complete=min(x[0] for x in complete)
            if min(st[0]+_continuation_lb(list(st[1]),alpha,overhead_us,strict) for st in states)>=best_complete:
                break
    if not complete:
        fallback=batch_cost_p2(queue,alpha,overhead_us,capacity,strict)
        fallback["method"]="E_joint_beam_fallback"
        return fallback
    best_cost,best_groups=min(complete,key=lambda x:(x[0],len(x[1]),
        tuple(tuple(j.circuit_id for j in g) for g in x[1])))
    return _from_groups("E_joint_beam_strict" if strict else "E_joint_beam",
        best_groups,alpha,capacity,elapsed=time.process_time()-start,
        detail={"beam_width":beam_width,"branch":branch,"expanded":expansions,
                "max_batch_candidates":max_candidates,"overhead_us":overhead_us})


def batch_local_search(schedule: dict, alpha: int = 170, overhead_us: int = 0,
                       capacity: int = DEFAULT_CAPACITY, max_moves: int = 2,
                       strict: bool = False) -> dict:
    """Adjacent-batch tenant relocation/swap descent with α legality checks."""
    start=time.process_time();base_cpu=float(schedule.get("algorithm_cpu_s",0.0))
    groups=[list(b["jobs"]) for b in schedule["batches"]]
    def legal(group, final):
        if not group:return False
        total=sum(j.two_qubit_gates for j in group)
        if strict:return total<=alpha
        return total>=alpha and crossing_valid(group,alpha) if not final else (total<alpha or crossing_valid(group,alpha))
    def objective(gs):
        return sum(_exact_bound(g)+overhead_us for g in gs)
    current=objective(groups);moves=0
    for _ in range(max_moves):
        best=None
        for i in range(len(groups)-1):
            left,right=groups[i],groups[i+1]
            for job in list(left):
                a=[j for j in left if j.circuit_id!=job.circuit_id];b=right+[job]
                if legal(a,False) and legal(b,i+1==len(groups)-1):
                    trial=groups[:i]+[a,b]+groups[i+2:];score=objective(trial)
                    if score<current and (best is None or score<best[0]):best=(score,trial)
            for job in list(right):
                a=left+[job];b=[j for j in right if j.circuit_id!=job.circuit_id]
                if legal(a,False) and legal(b,i+1==len(groups)-1):
                    trial=groups[:i]+[a,b]+groups[i+2:];score=objective(trial)
                    if score<current and (best is None or score<best[0]):best=(score,trial)
            for x in left:
                for y in right:
                    a=[y if j.circuit_id==x.circuit_id else j for j in left]
                    b=[x if j.circuit_id==y.circuit_id else j for j in right]
                    if legal(a,False) and legal(b,i+1==len(groups)-1):
                        trial=groups[:i]+[a,b]+groups[i+2:];score=objective(trial)
                        if score<current and (best is None or score<best[0]):best=(score,trial)
        if best is None:break
        current,groups=best;moves+=1
    result=_from_groups("F_batch_local_search_strict" if strict else "F_batch_local_search",groups,alpha,capacity,
        elapsed=base_cpu+time.process_time()-start,
        detail={"accepted_moves":moves,"overhead_us":overhead_us,
                "base_method":schedule.get("method"),"base_search_cpu_s":base_cpu,
                "strict":strict})
    return result


def exact_joint(queue: list[Circuit], alpha: int = 170, overhead_us: int = 0,
                capacity: int = DEFAULT_CAPACITY, strict: bool = False,
                max_jobs: int = 10) -> dict:
    """Exact partition into batches and exact 2-Trap assignment for small queues."""
    if len(queue)>max_jobs:raise ValueError(f"joint exact oracle supports at most {max_jobs} jobs")
    start=time.process_time();n=len(queue);full=(1<<n)-1
    gate_sums=[0]*(1<<n);max_gate=[0]*(1<<n);assign_cost=[0]*(1<<n)
    for mask in range(1,1<<n):
        bit=mask&-mask;i=bit.bit_length()-1;rest=mask^bit
        gate_sums[mask]=gate_sums[rest]+queue[i].two_qubit_gates
        max_gate[mask]=max(max_gate[rest],queue[i].two_qubit_gates)
        assign_cost[mask]=_exact_bound([queue[i] for i in range(n) if mask>>i&1])

    @lru_cache(None)
    def solve(mask: int):
        if mask==0:return (0,())
        total=gate_sums[mask]
        if strict:
            terminal_ok=total<=alpha
            batch_ok=lambda s: gate_sums[s]<=alpha
        else:
            terminal_ok=(total<alpha) or (total>=alpha and total-max_gate[mask]<alpha)
            batch_ok=lambda s: gate_sums[s]>=alpha and gate_sums[s]-max_gate[s]<alpha
        best=(assign_cost[mask]+overhead_us,(mask,)) if terminal_ok else (10**30,())
        sub=(mask-1)&mask
        while sub:
            if sub!=mask and batch_ok(sub):
                tail=mask^sub;tail_cost,tail_groups=solve(tail)
                cand=assign_cost[sub]+overhead_us+tail_cost
                if cand<best[0]:best=(cand,(sub,)+tail_groups)
            sub=(sub-1)&mask
        return best
    cost,masks=solve(full)
    if cost>=10**30:raise ValueError("no legal joint partition for alpha/cap")
    groups=[];assignments=[]
    for mask in masks:
        jobs=[queue[i] for i in range(n) if mask>>i&1]
        assignments.append(exact_assignment(jobs))
        groups.append(jobs)
    result=_from_groups("G_joint_exact_strict" if strict else "G_joint_exact",
        groups,alpha,capacity,assignments,time.process_time()-start,
        {"oracle":"joint batch partition + exact two-bin gate service", "states":solve.cache_info().currsize,
         "overhead_us":overhead_us,"strict":strict})
    return result


def schedule_cost(schedule: dict, overhead_us: int = 0) -> int:
    return sum(b["service_bound_us"] for b in schedule["batches"]) + overhead_us*len(schedule["batches"])


def adaptive_joint(queue: list[Circuit], alpha: int = 170, overhead_us: int = 0,
                   capacity: int = DEFAULT_CAPACITY, strict: bool = False,
                   beam_width: int = 4, branch: int = 3) -> dict:
    """Cost-scored portfolio with an exact small-queue mode and LPT protection."""
    start=time.process_time()
    if len(queue)<=8:
        exact=exact_joint(queue,alpha,overhead_us,capacity,strict,max_jobs=8)
        exact["method"]="H_adaptive_joint_exact"
        exact["algorithm_cpu_s"]+=time.process_time()-start
        return exact
    candidates={
        "A_original_circpack":original_circpack(queue,alpha,capacity),
        "B_gate_lpt":lpt_schedule(queue,alpha,capacity,strict),
        "C_best_fit_decreasing":best_fit_decreasing(queue,alpha,capacity,strict),
        "P2_original_v1":legacy_p2(queue,alpha,capacity,strict),
        "D_batch_cost_p2":batch_cost_p2(queue,alpha,overhead_us,capacity,strict),
        "I_adaptive_p2":batch_cost_p2(queue,alpha,overhead_us,capacity,strict,
                                      adaptive_window=True,exact_tail=True),
        "E_joint_beam":beam_joint(queue,alpha,overhead_us,capacity,strict,beam_width,branch)}
    candidates["F_batch_local_search"]=batch_local_search(candidates["I_adaptive_p2"],
        alpha,overhead_us,capacity,max_moves=1)
    return choose_adaptive(candidates,overhead_us,time.process_time()-start,strict)


def choose_adaptive(candidates: dict[str,dict], overhead_us: int,
                    elapsed: float = 0.0, strict: bool = False) -> dict:
    """Select on the known cost model before execution; no outcome-based tuning."""
    winner=min(candidates.values(),key=lambda s:(schedule_cost(s,overhead_us),
        len(s["batches"]),sum(b["logical_makespan_layers"] for b in s["batches"]),s["method"]))
    return {**winner,"method":"H_adaptive_joint_strict" if strict else "H_adaptive_joint",
        "algorithm_cpu_s":elapsed or winner["algorithm_cpu_s"],
        "detail":{"selected_candidate":winner["method"],
            "candidate_costs_us":{name:schedule_cost(s,overhead_us) for name,s in candidates.items()},
            "overhead_us":overhead_us,"strict":strict}}


def guarded_adaptive_p2(queue: list[Circuit], alpha: int = 170,
                        overhead_us: int = 0, capacity: int = DEFAULT_CAPACITY,
                        strict: bool = False) -> dict:
    """Adaptive P2 with a cost-model LPT fallback, using only two candidates."""
    start=time.process_time()
    lpt=lpt_schedule(queue,alpha,capacity,strict)
    adaptive=batch_cost_p2(queue,alpha,overhead_us,capacity,strict,
                           adaptive_window=True,exact_tail=True)
    refined=batch_local_search(adaptive,alpha,overhead_us,capacity,
                               max_moves=1,strict=strict)
    winner=min((lpt,refined),key=lambda s:(schedule_cost(s,overhead_us),
        len(s["batches"]),s["method"]))
    return {**winner,"method":"J_guarded_adaptive_p2_strict" if strict else "J_guarded_adaptive_p2",
        "algorithm_cpu_s":time.process_time()-start,
        "detail":{"selected_candidate":winner["method"],"lpt_cost_us":schedule_cost(lpt,overhead_us),
            "adaptive_cost_us":schedule_cost(refined,overhead_us),"overhead_us":overhead_us,
            "alpha_mode":"strict_cap" if strict else "overshoot_crossing"}}


def _portfolio_cpu(candidates: dict[str,dict]) -> float:
    """Count shared base searches once when F refines the D schedule."""
    total=0.0
    for name,schedule in candidates.items():
        total+=float(schedule.get("algorithm_cpu_s",0.0))
        if name.startswith("F_batch_local_search"):
            total-=float(schedule.get("detail",{}).get("base_search_cpu_s",0.0))
    return max(0.0,total)


def build_candidates(queue: list[Circuit], alpha: int = 170, overhead_us: int = 0,
                     capacity: int = DEFAULT_CAPACITY, strict: bool = False,
                     beam_width: int = 4, branch: int = 3) -> dict[str,dict]:
    """Complete comparison portfolio used for each workload."""
    out={}
    if not strict:
        out["A_original_circpack"]=original_circpack(queue,alpha,capacity)
        out["B_gate_lpt"]=lpt_schedule(queue,alpha,capacity)
        out["B_service_lpt"]=lpt_schedule(queue,alpha,capacity)
        out["B_service_lpt"]["method"]="B_service_lpt"
        out["B_service_lpt"]["detail"]={"ordering":"descending MTS FM Gate service time; equal to CX order because all Trap-local CX durations are 100 us"}
        out["C_best_fit_decreasing"]=best_fit_decreasing(queue,alpha,capacity)
        out["P2_original_v1"]=legacy_p2(queue,alpha,capacity)
        out["D_batch_cost_p2"]=batch_cost_p2(queue,alpha,overhead_us,capacity)
        out["I_adaptive_p2"]=batch_cost_p2(queue,alpha,overhead_us,capacity,
                                          adaptive_window=True,exact_tail=True)
        out["E_joint_beam"]=beam_joint(queue,alpha,overhead_us,capacity,False,beam_width,branch)
        out["F_batch_local_search"]=batch_local_search(out["I_adaptive_p2"],alpha,overhead_us,capacity,1)
        # Use already generated candidates so portfolio ranking adds no duplicate search.
        adaptive_inputs={k:v for k,v in out.items() if k not in ("H_adaptive_joint","E_joint_beam")}
        if len(queue)<=8:
            out["G_joint_exact"]=exact_joint(queue,alpha,overhead_us,capacity,False,8)
            adaptive_inputs["G_joint_exact"]=out["G_joint_exact"]
        out["H_adaptive_joint"]=choose_adaptive(adaptive_inputs,overhead_us,
            _portfolio_cpu(adaptive_inputs),False)
        out["J_guarded_adaptive_p2"]=guarded_adaptive_p2(queue,alpha,overhead_us,capacity)
    else:
        out["A_circpack_strict_cap"]=original_circpack_strict(queue,alpha,capacity)
        out["B_gate_lpt_strict"]=lpt_schedule(queue,alpha,capacity,True)
        out["C_best_fit_decreasing_strict"]=best_fit_decreasing(queue,alpha,capacity,True)
        out["P2_original_strict"]=legacy_p2(queue,alpha,capacity,True)
        out["D_batch_cost_p2_strict"]=batch_cost_p2(queue,alpha,overhead_us,capacity,True)
        out["I_adaptive_p2_strict"]=batch_cost_p2(queue,alpha,overhead_us,capacity,True,
                                                  adaptive_window=True,exact_tail=True)
        out["E_joint_beam_strict"]=beam_joint(queue,alpha,overhead_us,capacity,True,beam_width,branch)
        out["F_batch_local_search_strict"]=batch_local_search(out["I_adaptive_p2_strict"],
                                                               alpha,overhead_us,capacity,1,True)
        adaptive_inputs={k:v for k,v in out.items() if k not in ("H_adaptive_joint_strict","E_joint_beam_strict")}
        if len(queue)<=8:
            out["G_joint_exact_strict"]=exact_joint(queue,alpha,overhead_us,capacity,True,8)
            adaptive_inputs["G_joint_exact_strict"]=out["G_joint_exact_strict"]
        out["H_adaptive_joint_strict"]=choose_adaptive(adaptive_inputs,overhead_us,
            _portfolio_cpu(adaptive_inputs),True)
        out["J_guarded_adaptive_p2_strict"]=guarded_adaptive_p2(
            queue,alpha,overhead_us,capacity,True)
    return out


def original_circpack_strict(queue: list[Circuit], alpha: int = 170,
                             capacity: int = DEFAULT_CAPACITY) -> dict:
    """Original width-first Skyline and Trap choice under a strict alpha cap."""
    result=original_circpack(queue,alpha,capacity,strict=True)
    result["method"]="A_circpack_strict_cap"
    result["detail"]={"baseline":"same width-first Skyline/Trap choice; close before strict overflow",
                      "alpha_mode":"strict_cap"}
    return result


def validate_schedule(schedule: dict, alpha: int, capacity: int,
                       strict: bool = False) -> dict:
    """Independent geometry, alpha, exact-work and CX-DAG resource replay checks."""
    all_jobs=[];batch_reports=[];event_count=0;tenant_completion={};tenant_batch={};global_offset=0
    for bi,b in enumerate(schedule["batches"]):
        jobs=b["jobs"];placements={p["circuit_id"]:p for p in b["placements"]}
        assert set(placements)=={j.circuit_id for j in jobs}
        assert len({j.circuit_id for j in jobs})==len(jobs)
        gates=sum(j.two_qubit_gates for j in jobs)
        assert gates==b["gate_total"]
        if strict: assert gates<=alpha,(schedule["method"],bi,gates,alpha)
        elif bi<len(schedule["batches"])-1 or gates>=alpha:
            assert crossing_valid(jobs,alpha),(schedule["method"],bi,gates,alpha)
        occupied=defaultdict(list)
        for p in b["placements"]:
            assert p["width"]<=capacity and p["trap"] in (0,1)
            assert len(p["mapping"])==p["width"]
            assert len(set(p["mapping"]))==p["width"]
            assert all(q//capacity==p["trap"] for q in p["mapping"])
            assert all(0<=q<2*capacity for q in p["mapping"])
            for q in p["mapping"]:occupied[q].append((p["local_start_layer"],p["local_end_layer"]))
        for q,intervals in occupied.items():
            intervals.sort()
            assert all(x[1]<=y[0] for x,y in zip(intervals,intervals[1:])),(schedule["method"],bi,q)
        loads=[sum(service_load(j) for j in jobs if placements[j.circuit_id]["trap"]==t) for t in range(2)]
        assert loads==b["trap_service_us"]
        # Reconstruct gate DAG from the authoritative compiled-CX catalog and replay it
        # on one exclusive Gate Zone per Trap. This validates every scored plan.
        gates_by_job={};prev_qubit={}
        for job in jobs:
            rec=CATALOG[job.name];mp=placements[job.circuit_id]["mapping"]
            nodes=[]
            for g in rec["cx_events"]:
                idx=g["sequence_index"]; ql=g["qubits"]; eid=f"{job.circuit_id}:g{idx}"
                deps={prev_qubit[q] for q in ql if q in prev_qubit}
                node={"id":eid,"tenant":job.circuit_id,"trap":placements[job.circuit_id]["trap"],
                      "ions":[mp[q] for q in ql],"deps":deps,"duration":GATE_US}
                nodes.append(node)
                for q in ql:prev_qubit[(job.circuit_id,q)]=eid
            gates_by_job[job.circuit_id]=nodes
        # Add physical-ion lifetime edges for Skyline time-multiplexed reuse.
        by_physical=defaultdict(list)
        for job in jobs:
            p=placements[job.circuit_id]
            for q in p["mapping"]:by_physical[q].append(job)
        for q,owners in by_physical.items():
            owners.sort(key=lambda j:(placements[j.circuit_id]["local_start_layer"],placements[j.circuit_id]["local_end_layer"]))
            for before,after in zip(owners,owners[1:]):
                sinks=[node["id"] for node in gates_by_job[before.circuit_id]
                       if not any(node["id"] in other["deps"] for other in gates_by_job[before.circuit_id])]
                roots=[node for node in gates_by_job[after.circuit_id] if not node["deps"]]
                for root in roots:root["deps"].update(sinks)
        nodes=[node for ns in gates_by_job.values() for node in ns]
        event_count+=len(nodes)
        assert len(nodes)==gates,(schedule["method"],bi,"source CX count")
        node_by={n["id"]:n for n in nodes};succ=defaultdict(list);indegree={n["id"]:len(n["deps"]) for n in nodes}
        for n in nodes:
            for d in n["deps"]:
                assert d in node_by
                succ[d].append(n["id"])
        ready=[[],[]]
        for n in nodes:
            if indegree[n["id"]]==0:ready[n["trap"]].append(n["id"])
        for t in range(2):ready[t].sort()
        running={};done={};starts={};ends={};t=0
        while len(done)<len(nodes):
            for trap in range(2):
                if trap not in running and ready[trap]:
                    eid=ready[trap].pop(0);starts[eid]=t;running[trap]=(eid,t+GATE_US)
            if not running:
                raise AssertionError((schedule["method"],bi,"DAG has no ready gate"))
            nxt=min(end for _,end in running.values());t=nxt
            finished=[trap for trap,(_,end) in running.items() if end==nxt]
            for trap in finished:
                eid,_=running.pop(trap);ends[eid]=nxt;done[eid]=nxt
                for child in succ[eid]:
                    indegree[child]-=1
                    if indegree[child]==0:ready[node_by[child]["trap"]].append(child)
                ready[trap].sort()
        makespan=max(ends.values(),default=0)
        assert makespan==max(loads,default=0),(schedule["method"],bi,makespan,loads)
        for job in jobs:
            jobends=[ends[n["id"]] for n in gates_by_job[job.circuit_id]]
            tenant_completion[job.circuit_id]=global_offset+max(jobends,default=0)
            tenant_batch[job.circuit_id]=bi
        batch_reports.append({"batch":bi,"gates":gates,"trap_service_us":loads,
            "makespan_us":makespan,"gate_events":len(nodes),"valid":True})
        global_offset+=makespan
    all_jobs=[j.circuit_id for b in schedule["batches"] for j in b["jobs"]]
    assert len(all_jobs)==len(set(all_jobs))
    return {"valid":True,"batches":batch_reports,"gate_events":event_count,
            "tenant_completion_us":tenant_completion,"tenant_batch":tenant_batch,
            "modeled_makespan_us":global_offset}


def summarize(schedule: dict, replay: dict, overhead_us: int = 0) -> dict:
    isolated={p["circuit_id"]:max(1,p["two_qubit_gates"]*GATE_US)
              for p in schedule["placements"]}
    slowdowns=sorted((replay["tenant_completion_us"][cid]+
                      overhead_us*(replay["tenant_batch"][cid]+1))/isolated[cid]
                     for cid in isolated)
    p95=slowdowns[min(len(slowdowns)-1,math.ceil(.95*len(slowdowns))-1)] if slowdowns else 0
    service=sum(b["service_bound_us"] for b in schedule["batches"])
    gates=sum(b["gate_total"] for b in schedule["batches"])
    imbalance=[100*abs(b["trap_service_us"][0]-b["trap_service_us"][1])/
               max(1,sum(b["trap_service_us"])) for b in schedule["batches"]]
    return {"method":schedule["method"],"tenant_count":len(isolated),"total_cx":gates,
        "batch_count":len(schedule["batches"]),"cutoff_count":schedule["cutoff_count"],
        "physical_gate_makespan_us":service,"batch_overhead_us":overhead_us,
        "total_cost_us":service+overhead_us*len(schedule["batches"]),
        "gate_zone_utilization_percent":100*gates*GATE_US/
            max(1,2*(service+overhead_us*len(schedule["batches"]))),
        "logical_makespan_layers":schedule["logical_makespan_layers"],
        "logical_utilization_percent":schedule["logical_utilization_percent"],
        "mean_trap_imbalance_percent":sum(imbalance)/max(1,len(imbalance)),
        "max_trap_imbalance_percent":max(imbalance,default=0),
        "mean_tenant_slowdown":sum(slowdowns)/max(1,len(slowdowns)),
        "p95_tenant_slowdown":p95,
        "algorithm_cpu_s":schedule["algorithm_cpu_s"],
        "throughput_jobs_per_second":len(isolated)*1_000_000/max(1,service+overhead_us*len(schedule["batches"])),
        "event_replay_valid":replay["valid"],"gate_events":replay["gate_events"]}


def exact_oracle_small(queue: list[Circuit], alpha_values=(80,170,250),
                       overhead_values=(0,100,500,1000,5000,10000),
                       capacity=DEFAULT_CAPACITY) -> list[dict]:
    rows=[]
    for alpha in alpha_values:
        for overhead in overhead_values:
            s=exact_joint(queue,alpha,overhead,capacity,False,max_jobs=10)
            rows.append({"alpha":alpha,"overhead_us":overhead,"cost_us":schedule_cost(s,overhead),
                         "gate_makespan_us":sum(b["service_bound_us"] for b in s["batches"]),
                         "batch_count":len(s["batches"]),"algorithm_cpu_s":s["algorithm_cpu_s"],
                         "partition":[[j.circuit_id for j in b["jobs"]] for b in s["batches"]]})
    return rows

