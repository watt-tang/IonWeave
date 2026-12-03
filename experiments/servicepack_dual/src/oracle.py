"""Exact Full-Gate Oracles for E0 optimization-headroom decomposition:

1. Oracle-Schedule: Fixed batch & Trap placement, exact gate-level scheduling via
   time-indexed MILP (SciPy HiGHS) with zero-duration contraction and exact ES/LS
   time-window pruning.
2. Oracle-Packing: Fixed Full-Gate ListScheduler evaluator, exact batch partitioning
   and Trap splitting via subset DP over alpha-crossing / terminal subsets.
3. Oracle-Joint: Exact joint batch partitioning + Trap splitting + exact gate-level
   MILP scheduling per Trap.
"""
from __future__ import annotations

import math
import time
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from baselines import FullGateCostOracle, crossing_order, cx_count
from fullgate_model import (
    ALPHA,
    CAPACITY,
    BenchmarkLibrary,
    build_fullgate_graph,
    crossing_valid,
    evaluate_fullgate_compact,
    pack_single_trap_skyline,
    pack_trap_skyline,
    terminal_valid,
)


def _contract_zero_duration_nodes(tau: list[int], preds: list[tuple[int, ...]]):
    """Exact contraction of zero-duration nodes (tau == 0) via DAG reachability.

    If u -> z_1 -> ... -> z_k -> v where tau[z_*] == 0, then in any valid integer
    schedule S_v >= S_u + tau[u] is necessary and sufficient for S_z existence.
    """
    n = len(tau)
    pos_nodes = [i for i in range(n) if tau[i] > 0]
    pos_idx = {i: idx for idx, i in enumerate(pos_nodes)}
    # Memoized set of closest positive-duration ancestors for each node
    anc_memo: dict[int, frozenset[int]] = {}

    def get_pos_ancestors(u: int) -> frozenset[int]:
        res = anc_memo.get(u)
        if res is not None:
            return res
        out: set[int] = set()
        for p in preds[u]:
            if tau[p] > 0:
                out.add(pos_idx[p])
            else:
                out.update(get_pos_ancestors(p))
        res = frozenset(out)
        anc_memo[u] = res
        return res

    pos_preds = [tuple(sorted(get_pos_ancestors(u))) for u in pos_nodes]
    return pos_nodes, pos_idx, pos_preds


def _reconstruct_zero_duration_spans(tau: list[int], preds: list[tuple[int, ...]],
                                     pos_nodes: list[int], pos_starts: list[int]) -> list[tuple[int, int]]:
    """Assign earliest valid start times to zero-duration nodes given positive-node starts."""
    n = len(tau)
    starts = [-1] * n
    for idx, orig_i in enumerate(pos_nodes):
        starts[orig_i] = pos_starts[idx]
    # Nodes are already topologically ordered by circuit + lifetime construction,
    # but compute via memoization to be order-independent.
    def resolve(u: int) -> int:
        if starts[u] >= 0:
            return starts[u]
        s = max((resolve(p) + tau[p] for p in preds[u]), default=0)
        starts[u] = s
        return s

    for i in range(n):
        resolve(i)
    return [(starts[i], starts[i] + tau[i]) for i in range(n)]


def exact_trap_gate_schedule(placements_trap: list[dict], lib: BenchmarkLibrary,
                             case: dict, resource: str = "shared",
                             time_limit_s: float = 10.0) -> dict:
    """Solve exact optimal gate schedule for a single Trap's fixed placements."""
    t0 = time.process_time()
    if not placements_trap:
        return {"status": "OPTIMAL", "makespan": 0, "lb": 0, "ub": 0, "spans": [], "cpu_s": 0.0, "solver": "empty"}

    # First run ListScheduler to get tight UB and spans
    ub_ms, cp_lb, ub_spans = evaluate_fullgate_compact(
        placements_trap, lib, case, resource=resource, keep_spans=True
    )
    tau, ion_masks, preds, traps, res_kinds, _, _ = build_fullgate_graph(placements_trap, lib, case)
    cap = 1 if resource == "serial" else 2
    if resource == "split":
        w1 = sum(tau[i] for i in range(len(tau)) if res_kinds[i] == 0)
        w2 = sum(tau[i] for i in range(len(tau)) if res_kinds[i] == 1)
        work_lb = max((w1 + cap - 1) // cap, (w2 + cap - 1) // cap)
    else:
        w_tot = sum(tau)
        work_lb = (w_tot + cap - 1) // cap
    lb_basic = max(cp_lb, work_lb)

    if ub_ms == lb_basic or len(tau) == 0:
        return {
            "status": "OPTIMAL",
            "makespan": ub_ms,
            "lb": ub_ms,
            "ub": ub_ms,
            "spans": ub_spans,
            "cpu_s": time.process_time() - t0,
            "solver": "lower_bound_certificate",
        }

    # Contract zero-duration nodes exactly
    pos_nodes, _, pos_preds = _contract_zero_duration_nodes(tau, preds)
    m = len(pos_nodes)
    if m == 0:
        return {
            "status": "OPTIMAL",
            "makespan": 0,
            "lb": 0,
            "ub": 0,
            "spans": [(0, 0)] * len(tau),
            "cpu_s": time.process_time() - t0,
            "solver": "zero_dur",
        }

    pos_tau = [tau[u] for u in pos_nodes]
    pos_ions = [ion_masks[u] for u in pos_nodes]
    pos_rkind = [res_kinds[u] for u in pos_nodes]
    pos_succs: list[list[int]] = [[] for _ in range(m)]
    for j, ps in enumerate(pos_preds):
        for p in ps:
            pos_succs[p].append(j)

    # Topological order among positive nodes
    indeg = [len(ps) for ps in pos_preds]
    topo = [i for i in range(m) if indeg[i] == 0]
    tmp_deg = indeg.copy()
    for u in topo:
        for v in pos_succs[u]:
            tmp_deg[v] -= 1
            if tmp_deg[v] == 0:
                topo.append(v)
    assert len(topo) == m

    # Compute tight ES and LS(H) with H = ub_ms (we want to find if < ub_ms exists, or minimize T <= ub_ms)
    H = ub_ms
    if m * H > 20000:
        return {
            "status": "TOO_LARGE",
            "makespan": None,
            "lb": lb_basic,
            "ub": ub_ms,
            "spans": ub_spans,
            "cpu_s": time.process_time() - t0,
            "solver": "skipped_size_guard",
        }
    es = [0] * m
    for u in topo:
        es[u] = max((es[p] + pos_tau[p] for p in pos_preds[u]), default=0)
    ls = [0] * m
    for u in reversed(topo):
        if not pos_succs[u]:
            ls[u] = H - pos_tau[u]
        else:
            ls[u] = min(ls[v] - pos_tau[u] for v in pos_succs[u])

    # Variable layout: only allocate x[u, t] for t in [es[u], ls[u]]
    var_offsets = []
    var_map: list[dict[int, int]] = []
    n_x = 0
    for u in range(m):
        var_offsets.append(n_x)
        mp = {}
        for t in range(es[u], ls[u] + 1):
            mp[t] = n_x
            n_x += 1
        var_map.append(mp)
    t_var = n_x
    nvars = n_x + 1

    rows: list[dict[int, float]] = []
    lows: list[float] = []
    highs: list[float] = []

    # 1. Each operation starts exactly once
    for u in range(m):
        rows.append({idx: 1.0 for idx in var_map[u].values()})
        lows.append(1.0)
        highs.append(1.0)

    # 2. Precedence: S_v - S_u >= tau_u AND disaggregated step cuts
    for v in range(m):
        for u in pos_preds[v]:
            # S_v - S_u >= tau_u
            if es[v] < ls[u] + pos_tau[u]:
                row = {idx: float(t) for t, idx in var_map[v].items()}
                for t, idx in var_map[u].items():
                    row[idx] = row.get(idx, 0.0) - float(t)
                rows.append(row)
                lows.append(float(pos_tau[u]))
                highs.append(math.inf)

    # 3. Ion NoOverlap at every timestep t in [0, H-1]
    all_ions = sorted({
        ion for im in pos_ions for ion in range(20) if (im >> ion) & 1
    })
    for ion in all_ions:
        bit = 1 << ion
        users = [u for u in range(m) if pos_ions[u] & bit]
        if len(users) <= 1:
            continue
        for t in range(H):
            row = {}
            for u in users:
                for s in range(max(es[u], t - pos_tau[u] + 1), min(ls[u], t) + 1):
                    row[var_map[u][s]] = 1.0
            if len(row) > 1:
                rows.append(row)
                lows.append(-math.inf)
                highs.append(1.0)

    # 4. Resource Cumulative capacity at every timestep t in [0, H-1]
    res_groups = [0, 1] if resource == "split" else [0]
    for rg in res_groups:
        users = [u for u in range(m) if (pos_rkind[u] == rg if resource == "split" else True)]
        if not users:
            continue
        for t in range(H):
            row = {}
            for u in users:
                for s in range(max(es[u], t - pos_tau[u] + 1), min(ls[u], t) + 1):
                    row[var_map[u][s]] = 1.0
            if len(row) > cap:
                rows.append(row)
                lows.append(-math.inf)
                highs.append(float(cap))

    # 5. Makespan T >= S_u + tau_u for sinks (or all u with ls[u] + tau_u > lb_basic)
    sinks = [u for u in range(m) if not pos_succs[u]]
    for u in sinks:
        row = {t_var: 1.0}
        for t, idx in var_map[u].items():
            row[idx] = -float(t)
        rows.append(row)
        lows.append(float(pos_tau[u]))
        highs.append(math.inf)

    A = lil_matrix((len(rows), nvars), dtype=float)
    for ri, row in enumerate(rows):
        for col, val in row.items():
            A[ri, col] = val

    lb_b = [0.0] * n_x + [float(lb_basic)]
    ub_b = [1.0] * n_x + [float(ub_ms)]
    c = np.zeros(nvars, dtype=float)
    c[t_var] = 1.0
    integrality = np.ones(nvars, dtype=int)

    rem = max(0.1, float(time_limit_s) - (time.process_time() - t0))
    res = milp(
        c=c,
        integrality=integrality,
        bounds=Bounds(lb_b, ub_b),
        constraints=LinearConstraint(A.tocsr(), lows, highs),
        options={"time_limit": rem, "mip_rel_gap": 0.0},
    )
    elapsed = time.process_time() - t0

    if res.status == 0 and res.success:
        opt_ms = int(round(float(res.x[t_var])))
        pos_starts = []
        for u in range(m):
            best_t = max(var_map[u].keys(), key=lambda t: res.x[var_map[u][t]])
            pos_starts.append(best_t)
        spans = _reconstruct_zero_duration_spans(tau, preds, pos_nodes, pos_starts)
        return {
            "status": "OPTIMAL",
            "makespan": opt_ms,
            "lb": opt_ms,
            "ub": opt_ms,
            "spans": spans,
            "cpu_s": elapsed,
            "solver": "HiGHS_MILP",
        }

    # Not proven optimal: extract best bound & fallback UB
    best_lb = lb_basic
    if hasattr(res, "mip_dual_bound") and res.mip_dual_bound is not None and math.isfinite(res.mip_dual_bound):
        best_lb = max(best_lb, int(math.ceil(float(res.mip_dual_bound) - 1e-6)))
    best_ub = ub_ms
    best_spans = ub_spans
    if res.x is not None and len(res.x) == nvars:
        cand_ms = int(round(float(res.x[t_var])))
        if cand_ms < best_ub:
            try:
                pos_starts = [max(var_map[u].keys(), key=lambda t: res.x[var_map[u][t]]) for u in range(m)]
                best_spans = _reconstruct_zero_duration_spans(tau, preds, pos_nodes, pos_starts)
                best_ub = cand_ms
            except Exception:
                pass
    return {
        "status": "TIME_LIMIT" if res.status == 1 else f"STATUS_{res.status}",
        "makespan": None,
        "lb": best_lb,
        "ub": best_ub,
        "spans": best_spans,
        "cpu_s": elapsed,
        "solver": "HiGHS_MILP",
    }


def oracle_schedule_for_schedule(case: dict, schedule: dict, lib: BenchmarkLibrary,
                                 resource: str = "shared", time_limit_per_trap_s: float = 10.0) -> dict:
    """Oracle-Schedule (E0-B): Fix batches & Trap assignments, optimize gate execution order."""
    t0 = time.process_time()
    total_ub = 0
    total_lb = 0
    all_optimal = True
    spans_by_batch = []

    for b in schedule["batches"]:
        placements = b["placements"]
        p0 = [p for p in placements if int(p["trap"]) == 0]
        p1 = [p for p in placements if int(p["trap"]) == 1]
        r0 = exact_trap_gate_schedule(p0, lib, case, resource=resource, time_limit_s=time_limit_per_trap_s)
        r1 = exact_trap_gate_schedule(p1, lib, case, resource=resource, time_limit_s=time_limit_per_trap_s)
        if r0["status"] != "OPTIMAL" or r1["status"] != "OPTIMAL":
            all_optimal = False
        b_ub = max(r0["ub"], r1["ub"])
        b_lb = max(r0["lb"], r1["lb"])
        total_ub += b_ub
        total_lb += b_lb

        # Merge per-trap spans back into full batch placement node order
        # Recall build_fullgate_graph iterates placements in b["placements"] order!
        spans_t0 = iter(r0["spans"])
        spans_t1 = iter(r1["spans"])
        merged = []
        for p in placements:
            n_ops = lib.circuits[case["job_by_id"][p["circuit_id"]]["name"]]["n_ops"]
            it = spans_t0 if int(p["trap"]) == 0 else spans_t1
            for _ in range(n_ops):
                merged.append(next(it))
        spans_by_batch.append(merged)

    return {
        "status": "OPTIMAL" if all_optimal else "NOT_PROVEN",
        "ub": total_ub,
        "lb": total_lb,
        "spans_by_batch": spans_by_batch,
        "cpu_s": time.process_time() - t0,
    }


def _enumerate_subset_dp(case: dict, ids_list: list[str], subset_cost_fn,
                        oracle_lb_fn=None) -> dict:
    """Exact subset DP over alpha-crossing and terminal-valid batches on ids_list."""
    n = len(ids_list)
    cx_vals = [int(case["job_by_id"][jid]["cx"]) for jid in ids_list]
    full_mask = (1 << n) - 1

    # Precompute valid crossing and terminal subsets
    valid_crossing = []
    valid_terminal = []
    for mask in range(1, 1 << n):
        g_sum = 0
        g_max = 0
        for i in range(n):
            if (mask >> i) & 1:
                v = cx_vals[i]
                g_sum += v
                if v > g_max:
                    g_max = v
        if g_sum >= ALPHA and g_sum - g_max < ALPHA:
            valid_crossing.append(mask)
        if g_sum < ALPHA or g_sum - g_max < ALPHA:
            valid_terminal.append(mask)

    # DP[rem_mask] = (opt_cost, first_batch_mask, cost_first, assn_first, proven_optimal)
    # Solve bottom-up by popcount or top-down with memoization
    memo: dict[int, tuple[int, int, int, dict[str, int], bool]] = {}
    terminal_set = set(valid_terminal)

    def solve(rem: int) -> tuple[int, int, int, dict[str, int], bool]:
        if rem == 0:
            return (0, 0, 0, {}, True)
        if rem in memo:
            return memo[rem]
        if rem in terminal_set:
            sub_ids = tuple(ids_list[i] for i in range(n) if (rem >> i) & 1)
            cost, assn, opt = subset_cost_fn(sub_ids, best_known=None)
            res = (cost, rem, cost, assn, opt)
            memo[rem] = res
            return res

        best_cost = 1 << 60
        best_choice = None
        all_opt = True
        for sub in valid_crossing:
            if (sub & rem) != sub:
                continue
            nxt = rem ^ sub
            if nxt == 0:
                continue
            sub_ids = tuple(ids_list[i] for i in range(n) if (sub >> i) & 1)
            if oracle_lb_fn is not None:
                rem_ids = tuple(ids_list[i] for i in range(n) if (nxt >> i) & 1)
                if oracle_lb_fn(sub_ids) + oracle_lb_fn(rem_ids) >= best_cost:
                    continue
            c_sub, assn_sub, opt_sub = subset_cost_fn(sub_ids, best_known=best_cost)
            if c_sub >= best_cost:
                if not opt_sub:
                    all_opt = False
                continue
            c_rest, _, _, _, opt_rest = solve(nxt)
            tot = c_sub + c_rest
            if not (opt_sub and opt_rest):
                all_opt = False
            if tot < best_cost:
                best_cost = tot
                best_choice = (tot, sub, c_sub, assn_sub, opt_sub and opt_rest)
        if best_choice is None:
            raise RuntimeError(f"No valid batching for mask {rem}")
        res = (best_choice[0], best_choice[1], best_choice[2], best_choice[3], all_opt)
        memo[rem] = res
        return res

    total_cost, _, _, _, proven = solve(full_mask)
    groups, assignments = [], []
    rem = full_mask
    while rem:
        _, sub, _, assn, _ = memo[rem]
        sub_ids = crossing_order([ids_list[i] for i in range(n) if (sub >> i) & 1], case)
        groups.append(sub_ids)
        assignments.append(assn)
        rem ^= sub
    return {"cost": total_cost, "groups": groups, "assignments": assignments, "proven": proven}


def oracle_packing(case: dict, lib: BenchmarkLibrary, resource: str = "shared") -> dict:
    """Oracle-Packing (E0-C): Exact batching & Trap split under ListScheduler."""
    t0 = time.process_time()
    oracle = FullGateCostOracle(case, lib, resource=resource)
    ids_list = [j["id"] for j in case["queue"]]
    sub_cache: dict[tuple[str, ...], tuple[int, dict[str, int], bool]] = {}

    def eval_subset(sub_ids: tuple[str, ...], best_known=None):
        key = tuple(sorted(sub_ids))
        if key in sub_cache:
            return sub_cache[key]
        first = key[0]
        m = len(key)
        # Rank splits by LPT / basic lower bound so tight UB prunes expensive evals
        splits = []
        for mask in range(1 << (m - 1)):
            left = [first] + [key[i + 1] for i in range(m - 1) if (mask >> i) & 1]
            left_set = set(left)
            right = [j for j in key if j not in left_set]
            lb_s = max(oracle.lower_bound_all_traps(left), oracle.lower_bound_all_traps(right))
            splits.append((lb_s, tuple(left), tuple(right)))
        splits.sort(key=lambda x: (x[0], x[1]))

        best = None
        for lb_s, left, right in splits:
            if best is not None and lb_s >= best[0][0]:
                break
            c_l = oracle.trap_cost(left)
            if best is not None and c_l >= best[0][0]:
                continue
            c_r = oracle.trap_cost(right)
            c = c_l if c_l >= c_r else c_r
            cand_key = (c, left)
            if best is None or cand_key < best[0]:
                best = (cand_key, {j: 0 for j in left} | {j: 1 for j in right})
        res = (best[0][0], best[1], True)
        sub_cache[key] = res
        return res

    dp = _enumerate_subset_dp(case, ids_list, eval_subset, oracle_lb_fn=oracle.lower_bound_all_traps)
    from baselines import make_schedule
    sched = make_schedule("Oracle-Packing", dp["groups"], dp["assignments"], case,
                          time.process_time() - t0, oracle, {"proven": dp["proven"]})
    sched["status"] = "OPTIMAL" if dp["proven"] else "NOT_PROVEN"
    return sched


def oracle_joint(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
                 milp_time_limit_s: float = 5.0, overall_time_limit_s: float = 60.0) -> dict:
    """Oracle-Joint (E0-D): Exact batching + Trap split + exact gate MILP per Trap."""
    t0 = time.process_time()
    fg_oracle = FullGateCostOracle(case, lib, resource=resource)
    ids_list = [j["id"] for j in case["queue"]]
    trap_milp_cache: dict[tuple[str, ...], dict] = {}
    sub_cache: dict[tuple[str, ...], tuple[int, dict[str, int], bool]] = {}

    def trap_exact(trap_ids: tuple[str, ...]) -> dict:
        key = tuple(sorted(trap_ids))
        if key in trap_milp_cache:
            return trap_milp_cache[key]
        if not key:
            res = {"status": "OPTIMAL", "lb": 0, "ub": 0, "spans": []}
            trap_milp_cache[key] = res
            return res
        ps = pack_single_trap_skyline(key, case, trap=0, capacity=CAPACITY)
        rem = max(0.1, min(milp_time_limit_s, overall_time_limit_s - (time.process_time() - t0)))
        res = exact_trap_gate_schedule(ps, lib, case, resource=resource, time_limit_s=rem)
        trap_milp_cache[key] = res
        return res

    def eval_subset_joint(sub_ids: tuple[str, ...], best_known=None):
        key = tuple(sorted(sub_ids))
        if key in sub_cache:
            return sub_cache[key]
        first = key[0]
        m = len(key)
        # First rank Trap splits by ListScheduler cost for tight UB pruning
        splits = []
        for mask in range(1 << (m - 1)):
            left = tuple([first] + [key[i + 1] for i in range(m - 1) if (mask >> i) & 1])
            left_set = set(left)
            right = tuple(j for j in key if j not in left_set)
            ls_c = max(fg_oracle.trap_cost(left), fg_oracle.trap_cost(right))
            lb_c = max(fg_oracle.lower_bound_all_traps(left), fg_oracle.lower_bound_all_traps(right))
            splits.append((ls_c, lb_c, left, right))
        splits.sort(key=lambda x: (x[0], x[1]))

        best_ub = splits[0][0]
        best_assn = {j: 0 for j in splits[0][2]} | {j: 1 for j in splits[0][3]}
        proven = True
        for ls_c, lb_c, left, right in splits:
            if lb_c >= best_ub:
                continue
            if time.process_time() - t0 > overall_time_limit_s:
                proven = False
                break
            r_l = trap_exact(left)
            if r_l["lb"] >= best_ub:
                if r_l["status"] != "OPTIMAL":
                    proven = False
                continue
            r_r = trap_exact(right)
            if r_l["status"] != "OPTIMAL" or r_r["status"] != "OPTIMAL":
                proven = False
            ub = max(r_l["ub"], r_r["ub"])
            if ub < best_ub:
                best_ub = ub
                best_assn = {j: 0 for j in left} | {j: 1 for j in right}
        res = (best_ub, best_assn, proven)
        sub_cache[key] = res
        return res

    dp = _enumerate_subset_dp(case, ids_list, eval_subset_joint, oracle_lb_fn=fg_oracle.lower_bound_all_traps)
    from baselines import make_schedule
    sched = make_schedule("Oracle-Joint-Base", dp["groups"], dp["assignments"], case,
                          time.process_time() - t0, fg_oracle)
    # Apply exact gate schedules to the optimal batches
    exact_sched = oracle_schedule_for_schedule(case, sched, lib, resource=resource,
                                               time_limit_per_trap_s=milp_time_limit_s)
    return {
        "method": "Oracle-Joint",
        "status": "OPTIMAL" if (dp["proven"] and exact_sched["status"] == "OPTIMAL") else "NOT_PROVEN",
        "batches": sched["batches"],
        "ub": exact_sched["ub"],
        "lb": exact_sched["lb"],
        "spans_by_batch": exact_sched["spans_by_batch"],
        "cpu_s": time.process_time() - t0,
    }
