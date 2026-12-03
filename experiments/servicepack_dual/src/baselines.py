"""Full-Gate strong baselines: FG-B0, FG-B1, FG-B2, FG-B3, FG-B3-Multistart, FG-A1, FG-A2.

All algorithms share the exact same Full-Gate compiled circuits, Skyline packing,
strict reused-ion lifetime constraints, alpha=170 crossing semantics, and
Full-Gate event-driven evaluator.
"""
from __future__ import annotations

import math
import random
import time
from typing import Callable

from fullgate_model import (
    ALPHA,
    CAPACITY,
    BenchmarkLibrary,
    crossing_valid,
    evaluate_fullgate_compact,
    pack_single_trap_skyline,
    pack_trap_skyline,
    terminal_valid,
)


def cx_count(case: dict, ids) -> int:
    job_by_id = case["job_by_id"]
    return sum(int(job_by_id[jid]["cx"]) for jid in ids)


def crossing_order(ids, case: dict) -> list[str]:
    job_by_id = case["job_by_id"]
    return sorted(ids, key=lambda jid: (int(job_by_id[jid]["cx"]), jid))


def alpha_groups_in_queue_order(order: list[str], case: dict, alpha: int = ALPHA) -> list[list[str]]:
    job_by_id = case["job_by_id"]
    groups, current, gates = [], [], 0
    for pos, jid in enumerate(order):
        current.append(jid)
        gates += int(job_by_id[jid]["cx"])
        if gates >= alpha and pos < len(order) - 1:
            assert crossing_valid(current, case, alpha)
            groups.append(crossing_order(current, case))
            current, gates = [], 0
    if current:
        assert terminal_valid(current, case, alpha)
        groups.append(crossing_order(current, case))
    return groups


class FullGateCostOracle:
    """Memoized Full-Gate ListScheduler cost oracle for one-trap tenant subsets."""

    def __init__(self, case: dict, lib: BenchmarkLibrary, resource: str = "shared"):
        self.case = case
        self.lib = lib
        self.resource = resource
        self.cache: dict[tuple[str, tuple[str, ...]], int] = {}
        self.single: dict[str, int] = {}
        self.calls = 0
        self.hits = 0
        self.queries = 0

        job_by_id = case["job_by_id"]
        self.cx: dict[str, int] = {}
        self.cp: dict[str, int] = {}
        self.w1: dict[str, int] = {}
        self.w2: dict[str, int] = {}
        self.wt: dict[str, int] = {}
        for jid, j in job_by_id.items():
            c = lib.circuits[j["name"]]
            self.cx[jid] = int(j["cx"])
            self.cp[jid] = c["cp"]
            self.w1[jid] = c["work_1q"]
            self.w2[jid] = c["work_2q"]
            self.wt[jid] = c["work_total"]

    def trap_cost(self, ids) -> int:
        self.queries += 1
        key_ids = tuple(sorted(ids))
        if not key_ids:
            return 0
        # Exact isomorphism: single-trap makespan depends only on the multiset of
        # benchmark names (all instances of a benchmark have identical width, depth,
        # CX count, and native gate DAG).
        job_by_id = self.case["job_by_id"]
        type_key = tuple(sorted(job_by_id[j]["name"] for j in key_ids))
        key = (self.resource, type_key)
        cached = self.cache.get(key)
        if cached is not None:
            self.hits += 1
            return cached
        self.calls += 1
        placements = pack_single_trap_skyline(key_ids, self.case, trap=0, capacity=CAPACITY)
        val, _, _ = evaluate_fullgate_compact(placements, self.lib, self.case, resource=self.resource, keep_spans=False)
        self.cache[key] = val
        return val

    def singleton_cost(self, jid: str) -> int:
        val = self.single.get(jid)
        if val is None:
            val = self.trap_cost((jid,))
            self.single[jid] = val
        return val

    def split_cost(self, ids, assignment: dict[str, int]) -> int:
        left = [jid for jid in ids if assignment[jid] == 0]
        right = [jid for jid in ids if assignment[jid] == 1]
        return max(self.trap_cost(left), self.trap_cost(right))

    def lower_bound_all_traps(self, ids) -> int:
        if not ids:
            return 0
        cp_lb = max(self.cp[jid] for jid in ids)
        if self.resource == "serial":
            w_lb = (sum(self.wt[jid] for jid in ids) + 1) // 2
            return max(cp_lb, w_lb)
        if self.resource == "split":
            w1_lb = (sum(self.w1[jid] for jid in ids) + 3) // 4
            w2_lb = (sum(self.w2[jid] for jid in ids) + 3) // 4
            return max(cp_lb, w1_lb, w2_lb)
        # shared (2 slots/trap, 4 slots total)
        w_lb = (sum(self.wt[jid] for jid in ids) + 3) // 4
        return max(cp_lb, w_lb)

    def proxy_lpt_cost(self, ids) -> int:
        loads = [0, 0]
        cap = 1 if self.resource == "serial" else 2
        ordered = sorted(
            ids,
            key=lambda x: (-max((self.wt[x] + cap - 1) // cap if self.resource != "split"
                                else max((self.w1[x] + 1) // 2, (self.w2[x] + 1) // 2), self.cp[x]), x),
        )
        for jid in ordered:
            if self.resource == "split":
                w_req = max((self.w1[jid] + 1) // 2, (self.w2[jid] + 1) // 2)
            else:
                w_req = (self.wt[jid] + cap - 1) // cap
            demand = max(w_req, self.cp[jid])
            trap = 0 if loads[0] <= loads[1] else 1
            loads[trap] += demand
        return max(loads)


def greedy_split(ids, oracle: FullGateCostOracle) -> dict[str, int]:
    job_by_id = oracle.case["job_by_id"]
    ordered = sorted(
        ids,
        key=lambda jid: (-oracle.singleton_cost(jid), -int(job_by_id[jid]["cx"]),
                         -int(job_by_id[jid]["width"]), jid),
    )
    bins = [[], []]
    assignment = {}
    for jid in ordered:
        scores = []
        for trap in (0, 1):
            trial = [list(bins[0]), list(bins[1])]
            trial[trap].append(jid)
            c0 = oracle.trap_cost(trial[0])
            c1 = oracle.trap_cost(trial[1])
            scores.append(((max(c0, c1), abs(c0 - c1), trap), trap))
        trap = min(scores)[1]
        bins[trap].append(jid)
        assignment[jid] = trap
    return assignment


def exact_split(ids, oracle: FullGateCostOracle) -> tuple[dict[str, int], int]:
    ids = tuple(sorted(ids))
    if not ids:
        return {}, 0
    first = ids[0]
    best = None
    for mask in range(1 << (len(ids) - 1)):
        left = [first] + [ids[i + 1] for i in range(len(ids) - 1) if (mask >> i) & 1]
        left_set = set(left)
        right = [jid for jid in ids if jid not in left_set]
        cost = max(oracle.trap_cost(left), oracle.trap_cost(right))
        key = (cost, tuple(left))
        if best is None or key < best[0]:
            best = (key, {jid: 0 for jid in left} | {jid: 1 for jid in right})
    return best[1], best[0][0]


def improve_assignment(ids, oracle: FullGateCostOracle, assignment: dict[str, int] | None = None,
                       exact_limit: int = 6, rounds: int = 2) -> tuple[dict[str, int], int]:
    ids = tuple(sorted(ids))
    if len(ids) <= exact_limit:
        return exact_split(ids, oracle)
    current = dict(assignment or greedy_split(ids, oracle))
    current_cost = oracle.split_cost(ids, current)
    for _ in range(rounds):
        best = (current_cost, None, None)
        for jid in ids:
            candidate = dict(current)
            candidate[jid] = 1 - candidate[jid]
            cost = oracle.split_cost(ids, candidate)
            tie = (cost, jid, candidate[jid])
            if cost < best[0] or (cost == best[0] and best[1] is not None and tie < best):
                best = tie
        if best[1] is None or best[0] >= current_cost:
            break
        moved = best[1]
        current[moved] = 1 - current[moved]
        current_cost = best[0]
    return current, current_cost


def make_schedule(method: str, groups: list[list[str]], assignments: list[dict[str, int]],
                  case: dict, elapsed: float, oracle: FullGateCostOracle,
                  details: dict | None = None) -> dict:
    batches = []
    all_placements = []
    logical_offset = 0
    total_fg = 0
    for bi, (ids, assn) in enumerate(zip(groups, assignments)):
        placements = pack_trap_skyline(ids, assn, case, CAPACITY)
        logical_depth = max((p["local_end_layer"] for p in placements), default=0)
        gates = cx_count(case, ids)
        fg_cost, _, _ = evaluate_fullgate_compact(placements, oracle.lib, case, resource=oracle.resource)
        total_fg += fg_cost
        batches.append({
            "batch": bi,
            "jobs": list(ids),
            "placements": placements,
            "gate_total": gates,
            "fullgate_makespan": fg_cost,
            "logical_makespan_layers": logical_depth,
            "cutoff_after": bi < len(groups) - 1,
        })
        all_placements.extend(placements)
        logical_offset += logical_depth
    return {
        "method": method,
        "batches": batches,
        "placements": all_placements,
        "total_2q_gates": sum(b["gate_total"] for b in batches),
        "cutoff_count": max(0, len(batches) - 1),
        "logical_makespan_layers": logical_offset,
        "fullgate_makespan": total_fg,
        "algorithm_cpu_s": elapsed,
        "detail": details or {},
    }


def assign_groups(groups: list[list[str]], oracle: FullGateCostOracle,
                  local: bool = False, exact_limit: int = 6, rounds: int = 3) -> tuple[list[dict[str, int]], list[int]]:
    assignments, costs = [], []
    for ids in groups:
        base = greedy_split(ids, oracle)
        if local:
            assn, cost = improve_assignment(ids, oracle, base, exact_limit=exact_limit, rounds=rounds)
        else:
            assn, cost = base, oracle.split_cost(ids, base)
        assignments.append(assn)
        costs.append(cost)
    return assignments, costs


def refine_adjacent(groups: list[list[str]], case: dict, oracle: FullGateCostOracle,
                    move_budget: int = 2) -> tuple[list[list[str]], list[dict]]:
    groups = [list(x) for x in groups]
    refinements = []
    for bi in range(len(groups) - 1):
        left, right = groups[bi], groups[bi + 1]
        base_l, cl = improve_assignment(left, oracle, greedy_split(left, oracle), exact_limit=6, rounds=2)
        base_r, cr = improve_assignment(right, oracle, greedy_split(right, oracle), exact_limit=6, rounds=2)
        baseline = cl + cr
        left_top = sorted(left, key=lambda j: (-oracle.singleton_cost(j), j))[:move_budget]
        right_top = sorted(right, key=lambda j: (-oracle.singleton_cost(j), j))[:move_budget]
        candidates = []
        for jid in left_top:
            nl, nr = [x for x in left if x != jid], right + [jid]
            right_ok = terminal_valid(nr, case) if bi + 1 == len(groups) - 1 else crossing_valid(nr, case)
            if nl and crossing_valid(nl, case) and right_ok:
                candidates.append((nl, nr, ("relocate_left_to_right", jid)))
        for jid in right_top:
            nl, nr = left + [jid], [x for x in right if x != jid]
            right_ok = terminal_valid(nr, case) if bi + 1 == len(groups) - 1 else crossing_valid(nr, case)
            if nr and crossing_valid(nl, case) and right_ok:
                candidates.append((nl, nr, ("relocate_right_to_left", jid)))
        for a in left_top:
            for b in right_top:
                nl = [b if x == a else x for x in left]
                nr = [a if x == b else x for x in right]
                right_ok = terminal_valid(nr, case) if bi + 1 == len(groups) - 1 else crossing_valid(nr, case)
                if crossing_valid(nl, case) and right_ok:
                    candidates.append((nl, nr, ("swap", a, b)))
        best = (baseline, left, right, None)
        for nl, nr, move in candidates:
            nl, nr = crossing_order(nl, case), crossing_order(nr, case)
            _, vl = improve_assignment(nl, oracle, greedy_split(nl, oracle), exact_limit=6, rounds=2)
            _, vr = improve_assignment(nr, oracle, greedy_split(nr, oracle), exact_limit=6, rounds=2)
            value = vl + vr
            if value < best[0]:
                best = (value, nl, nr, move)
        if best[3] is not None:
            groups[bi], groups[bi + 1] = best[1], best[2]
            refinements.append({"boundary": bi, "move": best[3], "before": baseline, "after": best[0]})
    return groups, refinements


def adaptive_window(remaining: list[str], case: dict, alpha: int = ALPHA) -> int:
    n = len(remaining)
    if n <= 12:
        return n
    gates = [int(case["job_by_id"][jid]["cx"]) for jid in remaining]
    mean = sum(gates) / n
    variance = sum((x - mean) ** 2 for x in gates) / n
    cv = math.sqrt(variance) / max(1.0, mean)
    base = 6 if n <= 32 else 8
    if cv >= 0.65:
        base += 2
    limit = min(12, n)
    window = min(base, n)
    while window < limit and sum(gates[:window]) < alpha:
        window = min(limit, window + 2)
    return window


def _fast_batch_choice(remaining: list[str], case: dict, oracle: FullGateCostOracle,
                       candidate_budget: int = 8) -> tuple[list[str], dict]:
    total = cx_count(case, remaining)
    if total < ALPHA:
        return crossing_order(remaining, case), {"candidate_count": 1, "evaluated_count": 1, "terminal": True}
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
        return crossing_order(prefix, case), {"candidate_count": 1, "evaluated_count": 1, "window": len(prefix)}
    candidates = []
    pool_set_full = set(remaining)
    for mask in range(1, 1 << w):
        ids = [pool[i] for i in range(w) if (mask >> i) & 1]
        total_gates = cx_count(case, ids)
        if not crossing_valid(ids, case):
            continue
        id_set = set(ids)
        rest = [jid for jid in remaining if jid not in id_set]
        rest_lb = oracle.lower_bound_all_traps(rest)
        proxy = oracle.proxy_lpt_cost(ids)
        score = (proxy + rest_lb, abs(total_gates - ALPHA), len(ids), tuple(sorted(ids)))
        candidates.append((score, ids, rest, total_gates))
    if not candidates:
        raise RuntimeError(f"No alpha-crossing candidate, remaining={len(remaining)}")
    candidates.sort(key=lambda x: x[0])
    finalists = candidates[:candidate_budget]
    best = None
    for _, ids, rest, total_gates in finalists:
        base = greedy_split(ids, oracle)
        assignment, batch_ms = improve_assignment(ids, oracle, base, exact_limit=6, rounds=2)
        future = oracle.lower_bound_all_traps(rest)
        score = (batch_ms + future, batch_ms, abs(total_gates - ALPHA), len(ids), tuple(sorted(ids)))
        if best is None or score < best[0]:
            best = (score, ids, assignment, rest)
    return crossing_order(best[1], case), {
        "candidate_count": len(candidates),
        "evaluated_count": len(finalists),
        "window": w,
        "selected_batch_ms": best[0][1],
    }


def run_fg_b0(case: dict, lib: BenchmarkLibrary, resource: str = "shared") -> dict:
    b0 = case["schedules"]["B0_CircPack"]
    batches = []
    total_fg = 0
    for b in b0["batches"]:
        fg_cost, _, _ = evaluate_fullgate_compact(b["placements"], lib, case, resource=resource)
        total_fg += fg_cost
        nb = dict(b)
        nb["fullgate_makespan"] = fg_cost
        batches.append(nb)
    return {
        "method": "FG-B0",
        "batches": batches,
        "placements": b0["placements"],
        "total_2q_gates": b0["total_2q_gates"],
        "cutoff_count": b0["cutoff_count"],
        "logical_makespan_layers": b0["logical_makespan_layers"],
        "fullgate_makespan": total_fg,
        "algorithm_cpu_s": 0.0,
        "detail": {"source": "frozen B0_CircPack"},
    }


def run_fg_b1(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
              oracle: FullGateCostOracle | None = None) -> dict:
    t0 = time.process_time()
    oracle = oracle or FullGateCostOracle(case, lib, resource)
    groups = [list(b["jobs"]) for b in case["schedules"]["B0_CircPack"]["batches"]]
    assignments, costs = assign_groups(groups, oracle, local=True, exact_limit=8, rounds=3)
    elapsed = time.process_time() - t0
    return make_schedule("FG-B1", groups, assignments, case, elapsed, oracle, {"costs": costs})


def run_fg_b2(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
              oracle: FullGateCostOracle | None = None) -> dict:
    t0 = time.process_time()
    oracle = oracle or FullGateCostOracle(case, lib, resource)
    queue = [j["id"] for j in case["queue"]]
    job_by_id = case["job_by_id"]
    order = sorted(
        queue,
        key=lambda jid: (-oracle.singleton_cost(jid), -int(job_by_id[jid]["cx"]),
                         -int(job_by_id[jid]["width"]), jid),
    )
    groups = alpha_groups_in_queue_order(order, case)
    assignments, costs = assign_groups(groups, oracle, local=False)
    elapsed = time.process_time() - t0
    return make_schedule("FG-B2", groups, assignments, case, elapsed, oracle, {"costs": costs})


def run_fg_b3(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
              oracle: FullGateCostOracle | None = None) -> dict:
    t0 = time.process_time()
    oracle = oracle or FullGateCostOracle(case, lib, resource)
    queue = [j["id"] for j in case["queue"]]
    job_by_id = case["job_by_id"]
    order = sorted(
        queue,
        key=lambda jid: (-oracle.singleton_cost(jid), -int(job_by_id[jid]["cx"]),
                         -int(job_by_id[jid]["width"]), jid),
    )
    groups = alpha_groups_in_queue_order(order, case)
    groups, moves = refine_adjacent(groups, case, oracle, move_budget=2)
    assignments, costs = assign_groups(groups, oracle, local=True, exact_limit=6, rounds=3)
    elapsed = time.process_time() - t0
    return make_schedule("FG-B3", groups, assignments, case, elapsed, oracle, {"moves": moves, "costs": costs})


def run_fg_b3_multistart(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
                         cpu_budget_s: float = 2.0) -> dict:
    """Budget-matched FG-B3 multistart baseline (perturbed LPT buckets + adjacent refinement)."""
    t0 = time.process_time()
    oracle = FullGateCostOracle(case, lib, resource)
    best = run_fg_b3(case, lib, resource, oracle=oracle)
    best_cost = best["fullgate_makespan"]
    queue = [j["id"] for j in case["queue"]]
    rng = random.Random(3819)
    attempt = 1
    while time.process_time() - t0 < cpu_budget_s and attempt <= 40:
        bucket = 10 * ((attempt % 6) + 1)
        ties = {j: rng.random() for j in queue}
        order = sorted(queue, key=lambda j: (-(oracle.singleton_cost(j) // bucket), ties[j]))
        groups = alpha_groups_in_queue_order(order, case)
        if time.process_time() - t0 >= cpu_budget_s:
            break
        groups, moves = refine_adjacent(groups, case, oracle, move_budget=2)
        assignments, costs = assign_groups(groups, oracle, local=True, exact_limit=6, rounds=3)
        cand = make_schedule("FG-B3-Multistart", groups, assignments, case,
                             time.process_time() - t0, oracle, {"attempt": attempt, "moves": moves})
        if cand["fullgate_makespan"] < best_cost:
            best = cand
            best_cost = cand["fullgate_makespan"]
        attempt += 1
    best["method"] = "FG-B3-Multistart"
    best["algorithm_cpu_s"] = time.process_time() - t0
    return best


def run_fg_a1(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
              candidate_budget: int = 8, oracle: FullGateCostOracle | None = None) -> dict:
    t0 = time.process_time()
    oracle = oracle or FullGateCostOracle(case, lib, resource)
    remaining = [j["id"] for j in case["queue"]]
    groups, assignments, decisions = [], [], []
    while remaining:
        ids, info = _fast_batch_choice(remaining, case, oracle, candidate_budget=candidate_budget)
        base = greedy_split(ids, oracle)
        assn, _ = improve_assignment(ids, oracle, base, exact_limit=6, rounds=2)
        groups.append(ids)
        assignments.append(assn)
        decisions.append(info)
        chosen = set(ids)
        remaining = [jid for jid in remaining if jid not in chosen]
    elapsed = time.process_time() - t0
    return make_schedule("FG-A1", groups, assignments, case, elapsed, oracle,
                         {"candidate_budget": candidate_budget, "oracle_calls": oracle.calls})


def run_fg_a2(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
              candidate_budget: int = 8, oracle: FullGateCostOracle | None = None) -> dict:
    t0 = time.process_time()
    oracle = oracle or FullGateCostOracle(case, lib, resource)
    a1 = run_fg_a1(case, lib, resource=resource, candidate_budget=candidate_budget, oracle=oracle)
    groups = [list(b["jobs"]) for b in a1["batches"]]
    groups, moves = refine_adjacent(groups, case, oracle, move_budget=2)
    assignments, costs = assign_groups(groups, oracle, local=True, exact_limit=6, rounds=2)
    elapsed = time.process_time() - t0
    return make_schedule("FG-A2", groups, assignments, case, elapsed, oracle,
                         {"candidate_budget": candidate_budget, "moves": moves, "oracle_calls": oracle.calls})


def run_fg_a2_budgeted(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
                       cpu_budget_s: float = 2.0) -> dict:
    """Anytime FG-A2 starting from FG-B3 incumbent and widening candidate_budget."""
    t0 = time.process_time()
    oracle = FullGateCostOracle(case, lib, resource)
    best = run_fg_b3(case, lib, resource, oracle=oracle)
    best_cost = best["fullgate_makespan"]
    for width in (4, 8, 12, 16, 24):
        if time.process_time() - t0 >= cpu_budget_s:
            break
        cand = run_fg_a2(case, lib, resource=resource, candidate_budget=width, oracle=oracle)
        if cand["fullgate_makespan"] < best_cost:
            best = cand
            best_cost = cand["fullgate_makespan"]
    best["method"] = "FG-A2-EqualBudget"
    best["algorithm_cpu_s"] = time.process_time() - t0
    return best


def run_fg_a2_incumbent(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
                        candidate_budget: int = 8, oracle: FullGateCostOracle | None = None) -> dict:
    """Fair FG-A2 with FG-B3 incumbent protection (same starting guarantee as Dual/TEPO)."""
    t0 = time.process_time()
    oracle = oracle or FullGateCostOracle(case, lib, resource)
    b3 = run_fg_b3(case, lib, resource=resource, oracle=oracle)
    a2 = run_fg_a2(case, lib, resource=resource, candidate_budget=candidate_budget, oracle=oracle)
    best = a2 if a2["fullgate_makespan"] < b3["fullgate_makespan"] else dict(b3)
    best["method"] = "FG-A2-Incumbent"
    best["algorithm_cpu_s"] = time.process_time() - t0
    return best
