#!/usr/bin/env python3
"""K-aware batching and trap assignment heuristics for ServicePack-K."""
from __future__ import annotations

import itertools
import math
import time
import copy
from collections import defaultdict

from common import (ALPHA, CAPACITY, TAU_US, _pack_ids, build_batch_graph,
                    circuit_critical_path, crossing_valid, cx_count,
                    evaluate_assignment, list_schedule, terminal_valid)


def crossing_order(ids, case):
    """Place a largest whole circuit last, witnessing the alpha overshoot."""
    return sorted(ids, key=lambda jid: (int(case["job_by_id"][jid]["cx"]), jid))


def alpha_groups_in_queue_order(order, case, alpha=ALPHA):
    groups, current, gates = [], [], 0
    for pos, jid in enumerate(order):
        current.append(jid)
        gates += int(case["job_by_id"][jid]["cx"])
        if gates >= alpha and pos < len(order) - 1:
            assert crossing_valid(current, case, alpha)
            groups.append(crossing_order(current, case))
            current, gates = [], 0
    if current:
        assert terminal_valid(current, case, alpha)
        groups.append(crossing_order(current, case))
    return groups


class KCostOracle:
    """Memoized actual ListScheduler(K) cost for one-trap tenant subsets."""
    def __init__(self, case):
        self.case = case
        self.cache = {}
        self.cp = {jid: circuit_critical_path(case, jid) for jid in case["job_by_id"]}
        self.single = {}
        self.calls = 0
        self.hits = 0

    def trap_cost(self, ids, k):
        key = (int(k), tuple(sorted(ids)))
        if not key[1]:
            return 0
        if key in self.cache:
            self.hits += 1
            return self.cache[key]
        self.calls += 1
        assignment = {jid: 0 for jid in key[1]}
        nodes, _ = build_batch_graph(key[1], assignment, self.case)
        value = list_schedule(nodes, k, keep_events=False)["makespan_us"]
        self.cache[key] = value
        return value

    def singleton_cost(self, jid, k):
        key = (jid, int(k))
        if key not in self.single:
            self.single[key] = self.trap_cost([jid], k)
        return self.single[key]

    def split_cost(self, ids, assignment, k):
        left = [jid for jid in ids if assignment[jid] == 0]
        right = [jid for jid in ids if assignment[jid] == 1]
        return max(self.trap_cost(left, k), self.trap_cost(right, k))

    def lower_bound_all_traps(self, ids, k):
        if not ids:
            return 0
        work = math.ceil(cx_count(self.case, ids) / (2 * k))
        critical = max(self.cp[jid] for jid in ids)
        return max(work, critical) * TAU_US

    def proxy_lpt_cost(self, ids, k):
        """Cheap ranking proxy only; finalists are always evaluated by ListScheduler."""
        loads = [0, 0]
        for jid in sorted(ids, key=lambda x: (-max(math.ceil(int(self.case["job_by_id"][x]["cx"]) / k), self.cp[x]), x)):
            demand = max(math.ceil(int(self.case["job_by_id"][jid]["cx"]) / k), self.cp[jid]) * TAU_US
            trap = min((0, 1), key=lambda t: (loads[t], t))
            loads[trap] += demand
        return max(loads)


def greedy_split(ids, case, k, oracle: KCostOracle):
    ids = list(ids)
    ordered = sorted(ids, key=lambda jid: (-oracle.singleton_cost(jid, k),
        -int(case["job_by_id"][jid]["cx"]), -int(case["job_by_id"][jid]["width"]), jid))
    bins = [[], []]
    assignment = {}
    for jid in ordered:
        scores = []
        for trap in (0, 1):
            trial = [list(bins[0]), list(bins[1])]
            trial[trap].append(jid)
            c0 = oracle.trap_cost(trial[0], k)
            c1 = oracle.trap_cost(trial[1], k)
            scores.append(((max(c0, c1), abs(c0-c1), trap), trap))
        trap = min(scores)[1]
        bins[trap].append(jid)
        assignment[jid] = trap
    return assignment


def exact_split(ids, case, k, oracle: KCostOracle):
    ids = tuple(sorted(ids))
    if not ids:
        return {}, 0
    first = ids[0]
    best = None
    # Trap labels are symmetric; require the lexically first tenant on Trap 0.
    for mask in range(1 << (len(ids) - 1)):
        left = [first] + [ids[i+1] for i in range(len(ids)-1) if (mask >> i) & 1]
        right = [jid for jid in ids if jid not in set(left)]
        cost = max(oracle.trap_cost(left, k), oracle.trap_cost(right, k))
        key = (cost, tuple(left))
        if best is None or key < best[0]:
            best = (key, {jid: 0 for jid in left} | {jid: 1 for jid in right})
    return best[1], best[0][0]


def improve_assignment(ids, case, k, oracle: KCostOracle, assignment=None,
                       exact_limit=6, rounds=2):
    ids = tuple(sorted(ids))
    if len(ids) <= exact_limit:
        return exact_split(ids, case, k, oracle)
    current = dict(assignment or greedy_split(ids, case, k, oracle))
    current_cost = oracle.split_cost(ids, current, k)
    for _ in range(rounds):
        best = (current_cost, None, None)
        for jid in ids:
            candidate = dict(current)
            candidate[jid] = 1 - candidate[jid]
            cost = oracle.split_cost(ids, candidate, k)
            tie = (cost, jid, candidate[jid])
            if cost < best[0] or (cost == best[0] and best[1] is not None and tie < best):
                best = tie
        if best[1] is None or best[0] >= current_cost:
            break
        moved = best[1]
        current[moved] = 1 - current[moved]
        current_cost = best[0]
    return current, current_cost


def batch_proxy(ids, case, k, oracle):
    return oracle.proxy_lpt_cost(ids, k)


def adaptive_window(remaining, case, alpha=ALPHA):
    n = len(remaining)
    gates = [int(case["job_by_id"][jid]["cx"]) for jid in remaining]
    if n <= 12:
        return n
    mean = sum(gates) / n
    variance = sum((x-mean)**2 for x in gates) / n
    cv = math.sqrt(variance) / max(1.0, mean)
    base = 6 if n <= 32 else 8
    if cv >= .65:
        base += 2
    limit = min(12, n)
    window = min(base, n)
    while window < limit and sum(gates[:window]) < alpha:
        window = min(limit, window + 2)
    return window


def make_schedule(method, groups, assignments, case, elapsed, details=None):
    batches, all_placements = [], []
    logical_offset = 0
    for bi, (ids, assignment) in enumerate(zip(groups, assignments)):
        placements = _pack_ids(ids, assignment, case, CAPACITY, bi)
        logical_depth = max((p["local_end_layer"] for p in placements), default=0)
        gates = cx_count(case, ids)
        batch = {"batch": bi, "jobs": list(ids), "placements": placements,
                 "gate_total": gates, "logical_makespan_layers": logical_depth,
                 "cutoff_after": bi < len(groups)-1,
                 "trap_cx": [sum(int(case["job_by_id"][j]["cx"]) for j in ids if assignment[j] == t)
                             for t in (0, 1)]}
        batches.append(batch)
        all_placements.extend(placements)
        logical_offset += logical_depth
    return {"method": method, "batches": batches, "placements": all_placements,
            "total_2q_gates": sum(b["gate_total"] for b in batches),
            "cutoff_count": max(0, len(batches)-1),
            "logical_makespan_layers": logical_offset,
            "algorithm_cpu_s": elapsed, "detail": details or {}}


def from_frozen(case, method):
    frozen = case["schedules"][method]
    out = copy.deepcopy(frozen)
    out["method"] = method
    out["detail"] = dict(out.get("detail", {}), compatibility="frozen prior schedule")
    out["algorithm_cpu_s"] = 0.0
    return out


def optimize_fixed_batches(case, k, oracle, source="B0_CircPack"):
    started = time.process_time()
    src = case["schedules"][source]
    groups = [list(b["jobs"]) for b in src["batches"]]
    assignments, costs, exact_flags = [], [], []
    for ids in groups:
        base = greedy_split(ids, case, k, oracle)
        assn, cost = improve_assignment(ids, case, k, oracle, base,
                                        exact_limit=6, rounds=3)
        assignments.append(assn); costs.append(cost); exact_flags.append(len(ids) <= 6)
    return make_schedule("B1-K", groups, assignments, case,
        time.process_time()-started, {"batch_membership": "B0 frozen",
        "assignment": "exact for <=6 tenants, otherwise K-aware greedy + best one-tenant relocation local search",
        "exact_batches": sum(exact_flags), "batch_count": len(groups),
        "batch_costs_us": costs})


def make_k_lpt_groups(case, k, oracle):
    queue = [j["id"] for j in case["queue"]]
    order = sorted(queue, key=lambda jid: (-oracle.singleton_cost(jid, k),
        -int(case["job_by_id"][jid]["cx"]), -int(case["job_by_id"][jid]["width"]), jid))
    return alpha_groups_in_queue_order(order, case)


def assign_groups(groups, case, k, oracle, local=False):
    assignments, costs = [], []
    for ids in groups:
        base = greedy_split(ids, case, k, oracle)
        if local:
            assn, cost = improve_assignment(ids, case, k, oracle, base, exact_limit=6, rounds=3)
        else:
            assn, cost = base, oracle.split_cost(ids, base, k)
        assignments.append(assn); costs.append(cost)
    return assignments, costs


def _fast_batch_choice(remaining, case, k, oracle, candidate_budget=8):
    total = cx_count(case, remaining)
    if total < ALPHA:
        return crossing_order(remaining, case), {"candidate_count": 1, "evaluated_count": 1,
                                                  "terminal": True}
    w = adaptive_window(remaining, case)
    pool = remaining[:w]
    if cx_count(case, pool) < ALPHA:
        prefix, gates = [], 0
        for jid in remaining:
            prefix.append(jid)
            gates += int(case["job_by_id"][jid]["cx"])
            if gates >= ALPHA:
                break
        assert crossing_valid(prefix, case)
        return crossing_order(prefix, case), {"candidate_count": 1,
            "evaluated_count": 1, "window": len(prefix),
            "fallback": "adaptive prefix could not reach alpha"}
    candidates = []
    for mask in range(1, 1 << w):
        ids = [pool[i] for i in range(w) if (mask >> i) & 1]
        total_gates = cx_count(case, ids)
        if not crossing_valid(ids, case):
            continue
        rest = [jid for jid in remaining if jid not in set(ids)]
        rest_lb = oracle.lower_bound_all_traps(rest, k)
        proxy = batch_proxy(ids, case, k, oracle)
        score = (proxy + rest_lb, abs(total_gates-ALPHA), len(ids), tuple(sorted(ids)))
        candidates.append((score, ids, rest, total_gates))
    if not candidates:
        raise RuntimeError(f"no alpha-crossing candidate, remaining={len(remaining)}")
    candidates.sort(key=lambda x: x[0])
    finalists = candidates[:candidate_budget]
    best = None
    for _, ids, rest, total_gates in finalists:
        base = greedy_split(ids, case, k, oracle)
        assignment, batch_ms = improve_assignment(ids, case, k, oracle, base,
                                                  exact_limit=6, rounds=2)
        future = oracle.lower_bound_all_traps(rest, k)
        score = (batch_ms + future, batch_ms, abs(total_gates-ALPHA),
                 len(ids), tuple(sorted(ids)))
        if best is None or score < best[0]:
            best = (score, ids, assignment, rest)
    return crossing_order(best[1], case), {"candidate_count": len(candidates),
        "evaluated_count": len(finalists), "window": w,
        "selected_batch_ms": best[0][1], "selected_cx": cx_count(case, best[1]),
        "future_lb_us": best[0][0]-best[0][1]}


def fast_f_k(case, k, candidate_budget=8):
    started = time.process_time()
    oracle = KCostOracle(case)
    remaining = [j["id"] for j in case["queue"]]
    groups, assignments, decisions = [], [], []
    while remaining:
        ids, info = _fast_batch_choice(remaining, case, k, oracle, candidate_budget)
        # Terminal remainder uses the selected order; other batches are alpha crossing witnesses.
        if len(ids) == len(remaining):
            assert terminal_valid(ids, case)
        else:
            assert crossing_valid(ids, case)
        base = greedy_split(ids, case, k, oracle)
        assn, _ = improve_assignment(ids, case, k, oracle, base,
                                     exact_limit=6, rounds=2)
        groups.append(ids); assignments.append(assn); decisions.append(info)
        chosen = set(ids)
        remaining = [jid for jid in remaining if jid not in chosen]
    return make_schedule("A1-K", groups, assignments, case,
        time.process_time()-started, {"algorithm": "adaptive window + actual ListScheduler finalists",
        "candidate_budget": candidate_budget, "decisions": decisions,
        "candidate_count_total": sum(int(x.get("candidate_count",0)) for x in decisions),
        "candidate_evaluations_total": sum(int(x.get("evaluated_count",0)) for x in decisions),
        "candidate_ranked_out_total": sum(max(0,int(x.get("candidate_count",0))-int(x.get("evaluated_count",0))) for x in decisions),
        "lower_bound_prunes": 0,
        "cost_cache_calls": oracle.calls, "cost_cache_hits": oracle.hits,
        "list_scheduler_calls": oracle.calls,
        "cache_hit_rate": oracle.hits/max(1,oracle.calls+oracle.hits)})


def _batch_eval(ids, case, k, oracle):
    base = greedy_split(ids, case, k, oracle)
    return improve_assignment(ids, case, k, oracle, base, exact_limit=6, rounds=2)


def refine_adjacent(groups, case, k, oracle, move_budget=2):
    groups = [list(x) for x in groups]
    refinements = []
    for bi in range(len(groups)-1):
        left, right = groups[bi], groups[bi+1]
        baseline_left, _ = _batch_eval(left, case, k, oracle)
        baseline_right, _ = _batch_eval(right, case, k, oracle)
        baseline = oracle.split_cost(left, baseline_left, k) + oracle.split_cost(right, baseline_right, k)
        left_top = sorted(left, key=lambda j: (-oracle.singleton_cost(j, k), j))[:move_budget]
        right_top = sorted(right, key=lambda j: (-oracle.singleton_cost(j, k), j))[:move_budget]
        candidates = []
        for jid in left_top:
            nl, nr = [x for x in left if x != jid], right + [jid]
            right_ok = terminal_valid(nr, case) if bi+1 == len(groups)-1 else crossing_valid(nr, case)
            if nl and crossing_valid(nl, case) and right_ok:
                candidates.append((nl, nr, ("relocate_left_to_right", jid)))
        for jid in right_top:
            nl, nr = left + [jid], [x for x in right if x != jid]
            right_ok = terminal_valid(nr, case) if bi+1 == len(groups)-1 else crossing_valid(nr, case)
            if nr and crossing_valid(nl, case) and right_ok:
                candidates.append((nl, nr, ("relocate_right_to_left", jid)))
        for a in left_top:
            for b in right_top:
                nl = [b if x == a else x for x in left]
                nr = [a if x == b else x for x in right]
                right_ok = terminal_valid(nr, case) if bi+1 == len(groups)-1 else crossing_valid(nr, case)
                if crossing_valid(nl, case) and right_ok:
                    candidates.append((nl, nr, ("swap", a, b)))
        best = (baseline, left, right, None)
        for nl, nr, move in candidates:
            # Preserve the alpha crossing witness as the final inserted circuit.
            nl, nr = crossing_order(nl, case), crossing_order(nr, case)
            al, _ = _batch_eval(nl, case, k, oracle)
            ar, _ = _batch_eval(nr, case, k, oracle)
            value = oracle.split_cost(nl, al, k) + oracle.split_cost(nr, ar, k)
            if value < best[0]:
                best = (value, nl, nr, move)
        if best[3] is not None:
            groups[bi], groups[bi+1] = best[1], best[2]
            refinements.append({"boundary": bi, "move": best[3],
                                "before_us": baseline, "after_us": best[0]})
    return groups, refinements


def build_k_methods(case, k):
    """Return all K-aware methods; K=1 intentionally reuses exact old schedules."""
    if k == 1:
        return {
            "B0-K": from_frozen(case, "B0_CircPack"),
            "B1-K": from_frozen(case, "B1_CircPack_OptTrap"),
            "B2-K": from_frozen(case, "B2b_GateLPT_Cutoff"),
            "B3-K": from_frozen(case, "B2b_GateLPT_Cutoff"),
            "A1-K": from_frozen(case, "A1_FastF_NoRefine"),
            "A2-K": from_frozen(case, "A2_FastF_Full"),
        }
    oracle = KCostOracle(case)
    out = {"B0-K": from_frozen(case, "B0_CircPack"),
           "Legacy-Gate-LPT": from_frozen(case, "B2b_GateLPT_Cutoff"),
           "Legacy-Fast-F": from_frozen(case, "A2_FastF_Full")}
    start = time.process_time()
    groups_b0 = [list(b["jobs"]) for b in case["schedules"]["B0_CircPack"]["batches"]]
    asgn_b1, cost_b1 = [], []
    for ids in groups_b0:
        base = greedy_split(ids, case, k, oracle)
        assn, value = improve_assignment(ids, case, k, oracle, base, exact_limit=8, rounds=3)
        asgn_b1.append(assn); cost_b1.append(value)
    out["B1-K"] = make_schedule("B1-K", groups_b0, asgn_b1, case, time.process_time()-start,
        {"batch_membership": "B0 fixed", "exact_split_for_batch_size_le_8": sum(len(ids)<=8 for ids in groups_b0),
         "heuristic_batches_over_8": sum(len(ids)>8 for ids in groups_b0),
         "assignment_cost_us": cost_b1})

    start = time.process_time()
    groups_b2 = make_k_lpt_groups(case, k, oracle)
    asgn_b2, costs_b2 = assign_groups(groups_b2, case, k, oracle, local=False)
    out["B2-K"] = make_schedule("B2-K", groups_b2, asgn_b2, case, time.process_time()-start,
        {"ordering": "descending singleton ListScheduler(K) service", "trap_assignment": "incremental K-LPT"})

    start = time.process_time()
    groups_b3, b3_moves = refine_adjacent(groups_b2, case, k, oracle, move_budget=2)
    asgn_b3, costs_b3 = assign_groups(groups_b3, case, k, oracle, local=True)
    out["B3-K"] = make_schedule("B3-K", groups_b3, asgn_b3, case, time.process_time()-start,
        {"base": "K-aware LPT", "within_batch": "K-aware local trap flips",
         "adjacent_batch_moves": b3_moves})

    a1 = fast_f_k(case, k, candidate_budget=8)
    out["A1-K"] = a1
    start = time.process_time()
    a2_groups, a2_moves = refine_adjacent([b["jobs"] for b in a1["batches"]], case, k, oracle, move_budget=2)
    a2_assign, a2_cost = assign_groups(a2_groups, case, k, oracle, local=True)
    a2_refine_cpu = time.process_time()-start
    out["A2-K"] = make_schedule("A2-K", a2_groups, a2_assign, case,
        float(a1.get("algorithm_cpu_s",0.0))+a2_refine_cpu,
        {"base": "A1-K", "adjacent_relocation_swap": a2_moves,
         "batch_costs_us": a2_cost,
         "base_a1_cpu_s": float(a1.get("algorithm_cpu_s",0.0)),
         "refinement_cpu_s": a2_refine_cpu})
    for schedule in out.values():
        validate_schedule(case, schedule)
    out["_diagnostics"] = {"cost_cache_calls": oracle.calls, "cost_cache_hits": oracle.hits,
                            "unique_subset_costs": len(oracle.cache)}
    return out


def validate_schedule(case, schedule):
    queue_ids = [j["id"] for j in case["queue"]]
    batch_ids = [jid for b in schedule["batches"] for jid in b["jobs"]]
    assert len(batch_ids) == len(queue_ids) and set(batch_ids) == set(queue_ids)
    assert len(set(batch_ids)) == len(batch_ids)
    assert schedule["total_2q_gates"] == sum(int(j["cx"]) for j in case["queue"])
    assert schedule["cutoff_count"] == max(0,len(schedule["batches"])-1)
    for bi, batch in enumerate(schedule["batches"]):
        ids = batch["jobs"]
        assert batch["gate_total"] == cx_count(case, ids)
        if bi < len(schedule["batches"])-1:
            assert crossing_valid(ids, case)
        else:
            assert terminal_valid(ids, case)
        pmap = {p["circuit_id"]: p for p in batch["placements"]}
        assert set(pmap) == set(ids)
        used = defaultdict(list)
        for jid, p in pmap.items():
            assert p["width"] <= CAPACITY and len(p["mapping"]) == p["width"]
            assert len(set(p["mapping"])) == p["width"]
            assert all(q // CAPACITY == p["trap"] for q in p["mapping"])
            for q in p["mapping"]:
                used[q].append((p["local_start_layer"],p["local_end_layer"]))
        for q,spans in used.items():
            spans.sort()
            assert all(a[1] <= b[0] for a,b in zip(spans,spans[1:])),("Skyline lifetime",q)
    return True

