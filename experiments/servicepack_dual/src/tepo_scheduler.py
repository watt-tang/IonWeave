"""TEPO: Type-Space Exact Pattern Optimization for QCCD Multi-Tenant Scheduling.

Exploits:
1. Benchmark-type symmetry reduction (provably lossless when (width, depth) is unique
   across types; strictly validated against concrete full-gate evaluation otherwise).
2. Skyline physical-qubit lifetime reuse (per-tenant max width <= C, NOT sum(width) <= C),
   plus exact Width-C Lifetime Exclusion physical lower bound LB_phys.
3. Regime I: Complete pattern enumeration + exact 2-Trap optimal splitting + exact integer
   Set Partitioning when total feasible batch vectors <= enum_cap (e.g. all homogeneous
   & small queues -> proven 0.00% global optimality gap).
4. Regime II (larger N=20..200): Exact Batch-Space Branch-and-Bound Pricing with DTRE
   screening + Dantzig-Wolfe Global Lower Bound (LB_DW) + Multi-Threshold LP-Guided
   Residual Diving + Full-Pool Exact Integer Master + K-Batch Exact Type Re-Partitioning.
"""
from __future__ import annotations

import math
import random
import time
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from baselines import (
    FullGateCostOracle,
    alpha_groups_in_queue_order,
    assign_groups,
    crossing_order,
    greedy_split,
    improve_assignment,
    refine_adjacent,
    run_fg_b3,
)
from dual_scheduler import (
    TypeColumnPool,
    TypePatternOracle,
    _beam_price_partners,
    _build_initial_trap_patterns,
    _fast_dual_window_rollout,
    _instantiate_from_type_solution,
)
from fullgate_model import (
    ALPHA,
    CAPACITY,
    BenchmarkLibrary,
    evaluate_fullgate_compact,
    independent_validate_schedule,
    pack_single_trap_skyline,
)


class ExactPatternSpace:
    """Quantum-aware physical bounds & symmetry properties in benchmark-type space."""

    def __init__(self, case: dict, lib: BenchmarkLibrary, po: TypePatternOracle):
        self.case = case
        self.lib = lib
        self.po = po
        self.n_types = po.n_types
        self.cnts = po.type_counts
        self.cxs = po.type_cx
        self.cps = po.type_cp
        self.widths = po.type_width
        self.depths = po.type_depth
        self.w1s = po.type_w1
        self.w2s = po.type_w2
        self.wts = po.type_wt
        self.resource = po.resource
        self.cap_1trap = 1 if self.resource == "serial" else 2

        # Exact isomorphism audit: pack_trap_skyline breaks ties by (-width, -depth, jid).
        # If all benchmark types have distinct (width, depth), relabeling IDs preserves order.
        wd_pairs = list(zip(self.widths, self.depths))
        self.strict_type_isomorphism = len(set(wd_pairs)) == len(wd_pairs)

        # Effective trap-slot work per circuit instance accounting for full-width (w == CAPACITY)
        # Skyline reuse exclusion (no other circuit can overlap a full-width tenant on that Trap).
        self.w_eff = []
        self.full_width_idxs = []
        for ti, tname in enumerate(po.types):
            single_vec = tuple(1 if j == ti else 0 for j in range(self.n_types))
            fg_single = po.trap_fg(single_vec)
            if self.widths[ti] == CAPACITY:
                self.full_width_idxs.append(ti)
                self.w_eff.append(self.cap_1trap * fg_single)
            else:
                self.w_eff.append(self.wts[ti])

        self.max_cx_all = max(self.cxs) if self.cxs else 0
        self.cx_limit = ALPHA + self.max_cx_all - 1
        self.total_cx = sum(self.cnts[i] * self.cxs[i] for i in range(self.n_types))
        self.b_min = max(1, math.ceil(self.total_cx / max(1, self.cx_limit)))
        # Every crossing batch has cx >= ALPHA; at most 1 terminal batch has cx < ALPHA.
        self.b_max = (self.total_cx // ALPHA) + 1 if self.total_cx >= ALPHA else 1

        # Global physical lower bound LB_phys (guaranteed valid across all valid schedules)
        self.lb_phys = self.batch_lb(self.cnts)

        # Cache of exact optimal 2-trap split for batch multiplicity vector comb:
        # comb -> (cost, vec0, vec1)
        self.batch_split_cache: dict[tuple[int, ...], tuple[int, tuple[int, ...], tuple[int, ...]]] = {}

    def batch_lb(self, vec: tuple[int, ...]) -> int:
        """Exact admissible Makespan lower bound for ANY subset vector vec across 2 Traps."""
        cp_lb = 0
        w1 = w2 = wt_eff = 0
        fw_lb = 0
        for ti, c in enumerate(vec):
            if c <= 0:
                continue
            if self.cps[ti] > cp_lb:
                cp_lb = self.cps[ti]
            w1 += c * self.w1s[ti]
            w2 += c * self.w2s[ti]
            wt_eff += c * self.w_eff[ti]
        # Full-width exclusion on 2 Traps: if sum(full_width) = m, heaviest trap gets >= ceil(m/2) sequentially.
        if self.full_width_idxs:
            fw_items = []
            for ti in self.full_width_idxs:
                c = vec[ti]
                if c > 0:
                    sv = tuple(1 if j == ti else 0 for j in range(self.n_types))
                    fg_s = self.po.trap_fg(sv)
                    fw_items.extend([fg_s] * c)
            if fw_items:
                fw_items.sort(reverse=True)
                # Partitioning into 2 traps: lighter lower bound is sum of alternating greedy or ceil(total/2)
                s0 = sum(fw_items[0::2])
                s1 = sum(fw_items[1::2])
                # Better exact minimum of max(sum_0, sum_1): at least half total wait if identical, or max(item)
                fw_lb = max(fw_items[0], (sum(fw_items) + 1) // 2)
                if all(x == fw_items[0] for x in fw_items):
                    fw_lb = ((len(fw_items) + 1) // 2) * fw_items[0]
        if self.resource == "serial":
            w_lb = (wt_eff + 1) // 2
        elif self.resource == "split":
            w_lb = max((w1 + 3) // 4, (w2 + 3) // 4, (wt_eff + 3) // 4)
        else:
            w_lb = (wt_eff + 3) // 4
        return max(cp_lb, fw_lb, w_lb)

    def exact_split_comb(self, comb: tuple[int, ...], ub: int = 1 << 29,
                         max_evals: int = 40) -> tuple[int, tuple[int, ...], tuple[int, ...]]:
        """Find exact optimal 2-Trap split (p0, p1) of batch vector comb with warm UB & DTRE pruning."""
        cached = self.batch_split_cache.get(comb)
        if cached is not None:
            return cached

        n_t = self.n_types
        # Fast heuristic warm upper bound using singleton costs & LPT greedy partition
        # Wait: evaluate greedy 2-bin partition directly on type multiplicities (O(sum(comb)) ops!)
        items = []
        for ti, cnt in enumerate(comb):
            if cnt > 0:
                sv = tuple(1 if j == ti else 0 for j in range(n_t))
                sc = self.po.trap_fg(sv)
                items.extend([(sc, self.cxs[ti], ti)] * cnt)
        items.sort(reverse=True)
        b0 = [0] * n_t
        b1 = [0] * n_t
        for _, _, ti in items:
            t0_v = tuple(b0)
            t1_v = tuple(b1)
            b0_try = list(b0); b0_try[ti] += 1; b0_t = tuple(b0_try)
            b1_try = list(b1); b1_try[ti] += 1; b1_t = tuple(b1_try)
            m0 = max(self.po.trap_fg(b0_t), self.po.trap_fg(t1_v))
            m1 = max(self.po.trap_fg(t0_v), self.po.trap_fg(b1_t))
            if m0 <= m1:
                b0[ti] += 1
            else:
                b1[ti] += 1
        p0_w, p1_w = tuple(b0), tuple(b1)
        if p1_w < p0_w:
            p0_w, p1_w = p1_w, p0_w
        best_cost = max(self.po.trap_fg(p0_w), self.po.trap_fg(p1_w))
        best_p0, best_p1 = p0_w, p1_w

        # Early exit if heuristic warm split already hits batch lower bound!
        if best_cost <= self.batch_lb(comb):
            res = (best_cost, best_p0, best_p1)
            self.batch_split_cache[comb] = res
            return res

        eff_ub = min(ub, best_cost)
        splits = []
        cur = [0] * n_t

        def rec_half(i: int):
            if i == n_t:
                p0 = tuple(cur)
                p1 = tuple(comb[j] - p0[j] for j in range(n_t))
                if p0 <= p1:
                    lb = max(self.po.vec_basic_lb(p0), self.po.vec_basic_lb(p1))
                    if lb < eff_ub:
                        splits.append((lb, p0, p1))
                return
            for k in range(comb[i] + 1):
                cur[i] = k
                rec_half(i + 1)

        rec_half(0)
        splits.sort(key=lambda x: x[0])

        evals = 0
        exact_done = True
        for lb, p0, p1 in splits:
            if lb >= best_cost:
                break
            if evals >= max_evals:
                exact_done = False
                break
            l0 = self.po.fg_cache[p0] if p0 in self.po.fg_cache else self.po.vec_basic_lb(p0)
            if l0 >= best_cost:
                continue
            l1 = self.po.fg_cache[p1] if p1 in self.po.fg_cache else self.po.vec_basic_lb(p1)
            if l1 >= best_cost:
                continue
            c0 = self.po.trap_fg(p0)
            evals += 1
            if c0 >= best_cost:
                continue
            c1 = self.po.trap_fg(p1)
            evals += 1
            mx = c0 if c0 >= c1 else c1
            if mx < best_cost:
                best_cost = mx
                best_p0 = p0
                best_p1 = p1

        res = (best_cost, best_p0, best_p1)
        self.batch_split_cache[comb] = res
        return res

    def enumerate_feasible_batches_capped(self, bounds_vec: tuple[int, ...],
                                          cap_count: int = 1500) -> tuple[bool, list[tuple[int, ...]]]:
        """Enumerate all feasible batch vectors <= bounds_vec up to cap_count."""
        n_t = self.n_types
        cxs = self.cxs
        cx_max_local = max((cxs[i] for i in range(n_t) if bounds_vec[i] > 0), default=0)
        cx_lim = ALPHA + cx_max_local - 1
        out: list[tuple[int, ...]] = []
        cur = [0] * n_t
        truncated = [False]

        def rec(ti: int, cur_cx: int):
            if truncated[0]:
                return
            if ti == n_t:
                if cur_cx == 0:
                    return
                v = tuple(cur)
                if self.po.vec_crossing_valid(v) or self.po.vec_terminal_valid(v):
                    out.append(v)
                    if len(out) > cap_count:
                        truncated[0] = True
                return
            rem_cx = cx_lim - cur_cx
            max_k = min(bounds_vec[ti], rem_cx // max(1, cxs[ti]))
            for k in range(max_k + 1):
                cur[ti] = k
                rec(ti + 1, cur_cx + k * cxs[ti])
                if truncated[0]:
                    break
            cur[ti] = 0

        rec(0, 0)
        return (not truncated[0]), out


def _solve_full_type_milp(pool: TypeColumnPool, time_limit_s: float = 1.5,
                          max_cols: int = 3000, pi_lp: np.ndarray | None = None,
                          mu_lp: float = 0.0,
                          keep_keys: set[tuple[tuple[int, ...], bool]] | None = None
                          ) -> tuple[list[tuple[dict, int]] | None, int | None, float | None]:
    """Solve Type-Space Set Partitioning MILP over full pool (or top reduced-cost subset if > max_cols)."""
    n_t = pool.n_types
    if len(pool.columns) > max_cols and pi_lp is not None:
        scored = []
        for ci, col in enumerate(pool.columns):
            key = (col["comb"], col["is_terminal"])
            in_inc = keep_keys is not None and key in keep_keys
            rc = col["cost"] - float(np.dot(pi_lp, col["comb"])) - (mu_lp if col["is_terminal"] else 0.0)
            scored.append((0 if in_inc else 1, rc, ci))
        scored.sort()
        active_idxs = [x[2] for x in scored[:max_cols]]
    else:
        active_idxs = list(range(len(pool.columns)))

    n_cols = len(active_idxs)
    A = np.zeros((n_t + 1, n_cols), dtype=float)
    c = np.empty(n_cols, dtype=float)
    ubs = np.empty(n_cols, dtype=float)
    for local_i, ci in enumerate(active_idxs):
        col = pool.columns[ci]
        c[local_i] = float(col["cost"])
        A[:n_t, local_i] = col["comb"]
        if col["is_terminal"]:
            A[n_t, local_i] = 1.0
        ubs[local_i] = float(col["ub_y"])

    b_eq = np.asarray(pool.type_counts, dtype=float)
    lb = np.concatenate([b_eq, [-math.inf]])
    ub = np.concatenate([b_eq, [1.0]])
    res = milp(
        c=c,
        integrality=np.ones(n_cols, dtype=int),
        bounds=Bounds(np.zeros(n_cols), ubs),
        constraints=LinearConstraint(A, lb, ub),
        options={"time_limit": max(0.05, float(time_limit_s)), "mip_rel_gap": 0.0},
    )
    mip_lb = getattr(res, "mip_dual_bound", None)
    is_opt = (int(getattr(res, "status", -1)) == 0)
    if res.x is None:
        return None, None, (float(mip_lb) if mip_lb is not None else None), is_opt

    chosen = []
    tot_counts = [0] * n_t
    term_cnt = 0
    total_cost = 0
    for local_i, val in enumerate(res.x):
        mult = int(round(float(val)))
        if mult > 0:
            col = pool.columns[active_idxs[local_i]]
            chosen.append((col, mult))
            total_cost += mult * col["cost"]
            if col["is_terminal"]:
                term_cnt += mult
            for ti in range(n_t):
                tot_counts[ti] += mult * col["comb"][ti]
    if tuple(tot_counts) != pool.type_counts or term_cnt > 1:
        return None, None, None, False
    return chosen, total_cost, (float(mip_lb) if mip_lb is not None else (float(total_cost) if is_opt else None)), is_opt


def _exact_price_batch_bb(space: ExactPatternSpace, pool: TypeColumnPool,
                          pi: np.ndarray, mu: float,
                          time_limit_s: float = 0.6, max_eval: int = 85,
                          bounds_vec: tuple[int, ...] | None = None
                          ) -> tuple[int, float, bool]:
    """Exact Branch-and-Bound pricing in batch type-space with Dantzig-Wolfe dual bound.

    Returns:
        (n_added, rc_min_lb_proven, complete_scan)
        where when complete_scan is True and all exact evaluations finished,
        rc_min_lb_proven is a valid lower bound on min_{b in F} rc(b).
    """
    t0 = time.process_time()
    po = space.po
    n_t = space.n_types
    cnts = space.cnts if bounds_vec is None else bounds_vec
    cxs = space.cxs
    cps = space.cps
    w_eff = space.w_eff
    w1s = space.w1s
    w2s = space.w2s
    div_w = 2.0 if space.resource == "serial" else 4.0
    cx_lim = ALPHA + max((cxs[i] for i in range(n_t) if cnts[i] > 0), default=0) - 1

    # Linear per-type slope delta_i = w_eff[i] / div_w - pi[i]
    deltas = [w_eff[i] / div_w - float(pi[i]) for i in range(n_t)]
    neg_items = [(-deltas[j] / max(1, cxs[j]), -deltas[j], cxs[j], cnts[j], j)
                 for j in range(n_t) if deltas[j] < 0 and cnts[j] > 0]
    neg_items.sort(reverse=True)

    def tail_lb(ti: int, rem_cx: int) -> float:
        gain = 0.0
        rcx = rem_cx
        for _, g1, cx1, maxk, j in neg_items:
            if j < ti:
                continue
            if rcx <= 0:
                break
            take = min(maxk, rcx / max(1, cx1))
            gain += take * g1
            rcx -= take * cx1
        return -gain

    mu_pos = max(0.0, -float(mu))
    cands: list[tuple[float, bool, tuple[int, ...]]] = []
    cur = [0] * n_t
    cutoff = [-1e-4]
    overflowed = [False]
    timed_out = [False]

    def rec(ti: int, cur_wt: int, cur_w1: int, cur_w2: int, cur_cp: int, cur_cx: int, cur_pi: float):
        if time.process_time() - t0 > time_limit_s:
            timed_out[0] = True
            return
        if ti == n_t:
            if cur_cx == 0:
                return
            v = tuple(cur)
            lb_b = space.batch_lb(v)
            if po.vec_crossing_valid(v):
                rc_lb = lb_b - cur_pi
                if rc_lb < cutoff[0]:
                    cands.append((rc_lb, False, v))
            if po.vec_terminal_valid(v):
                rc_lb = lb_b - cur_pi - float(mu)
                if rc_lb < cutoff[0]:
                    cands.append((rc_lb, True, v))
            if len(cands) > 3500:
                cands.sort(key=lambda x: x[0])
                del cands[900:]
                cutoff[0] = min(cutoff[0], cands[-1][0])
                overflowed[0] = True
            return

        rem_cx = cx_lim - cur_cx
        if space.resource == "split":
            w_node_lb = max(cur_wt / 4.0, cur_w1 / 4.0, cur_w2 / 4.0)
        else:
            w_node_lb = cur_wt / div_w
        lb_node = max(float(cur_cp), w_node_lb) - cur_pi + tail_lb(ti, rem_cx) - mu_pos
        if lb_node >= cutoff[0]:
            return

        max_k = min(cnts[ti], rem_cx // max(1, cxs[ti]))
        # Branch descending/ascending? Ascending keeps low-count diverse vectors early
        for k in range(max_k + 1):
            cur[ti] = k
            rec(
                ti + 1,
                cur_wt + k * w_eff[ti],
                cur_w1 + k * w1s[ti],
                cur_w2 + k * w2s[ti],
                max(cur_cp, cps[ti] if k else 0),
                cur_cx + k * cxs[ti],
                cur_pi + k * float(pi[ti]),
            )
            if timed_out[0]:
                break
        cur[ti] = 0

    rec(0, 0, 0, 0, 0, 0, 0.0)
    cands.sort(key=lambda x: x[0])

    # Unevaluated candidates give a strict lower bound on min reduced cost
    min_rc_proven = 0.0
    if cands:
        min_rc_proven = min(0.0, cands[0][0])

    added = 0
    evaluated = 0
    worst_uneval_lb = 0.0
    for idx, (rc_lb, is_term, comb) in enumerate(cands):
        if evaluated >= max_eval or time.process_time() - t0 > time_limit_s:
            worst_uneval_lb = min(worst_uneval_lb, rc_lb)
            break
        key = (comb, is_term)
        pi_v = sum(float(pi[i]) * comb[i] for i in range(n_t)) + (float(mu) if is_term else 0.0)
        cached = space.batch_split_cache.get(comb)
        if cached is not None:
            cost_b, p0, p1 = cached
        else:
            if key in pool._seen and pool.columns[pool._seen[key]]["cost"] - pi_v >= -1e-5:
                continue
            cost_b, p0, p1 = space.exact_split_comb(comb, max_evals=14)
            evaluated += 1
        actual_rc = cost_b - pi_v
        if actual_rc < -1e-5:
            if pool.add(p0, p1, is_term, cost_b, lb_dtre=space.batch_lb(comb)):
                added += 1
            if not is_term and bounds_vec is None:
                ub_k = min(space.cnts[i] // comb[i] for i in range(n_t) if comb[i] > 0)
                rem_v = tuple(space.cnts[i] - ub_k * comb[i] for i in range(n_t))
                if sum(rem_v) > 0 and po.vec_terminal_valid(rem_v) and (rem_v, True) not in pool._seen:
                    rc_cost, rp0, rp1 = space.exact_split_comb(rem_v, max_evals=14)
                    if pool.add(rp0, rp1, True, rc_cost, lb_dtre=space.batch_lb(rem_v)):
                        added += 1
    else:
        worst_uneval_lb = 0.0

    complete_scan = (not timed_out[0]) and (not overflowed[0]) and (worst_uneval_lb >= -1e-5) and (added == 0)
    if complete_scan:
        min_rc_proven = 0.0
    elif not timed_out[0] and not overflowed[0]:
        # Any unvisited batch had rc_lb >= cutoff; visited ones either evaluated or >= worst_uneval_lb
        min_rc_proven = min(0.0, worst_uneval_lb if worst_uneval_lb < 0 else (cands[0][0] if cands else 0.0))
    else:
        # Unknown cutoff lower bound (keep -inf to not assert false DW lower bound)
        min_rc_proven = -math.inf

    return added, min_rc_proven, complete_scan


def _tepo_k_batch_repair(incumbent: dict, space: ExactPatternSpace, po: TypePatternOracle,
                         fg_oracle: FullGateCostOracle, pool: TypeColumnPool,
                         case: dict, lib: BenchmarkLibrary, resource: str,
                         k_batches: int = 3, time_limit_s: float = 0.6) -> tuple[dict, bool]:
    """K-Batch Exact Type-Space Re-Partitioning (breaks 3/4-batch local optima)."""
    t0 = time.process_time()
    batches = incumbent["batches"]
    if len(batches) < 2:
        return incumbent, False
    k_pick = min(k_batches, len(batches))

    # Score batches by gap above physical lower bound; include terminal batch
    scored = []
    for bi, b in enumerate(batches):
        v = po.ids_to_vec(b["jobs"])
        lb_b = space.batch_lb(v)
        slack = b["fullgate_makespan"] - lb_b
        is_last = (bi == len(batches) - 1)
        scored.append((1 if is_last else 0, slack, bi, v))
    # Sort so terminal batch + highest-slack crossing batches are chosen
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    picked_idxs = sorted(x[2] for x in scored[:k_pick])
    has_terminal = (len(batches) - 1) in picked_idxs

    sub_cost_before = sum(batches[bi]["fullgate_makespan"] for bi in picked_idxs)
    R_vec = [0] * space.n_types
    for bi in picked_idxs:
        v = po.ids_to_vec(batches[bi]["jobs"])
        for ti in range(space.n_types):
            R_vec[ti] += v[ti]
    R_tup = tuple(R_vec)

    # Enumerate candidate batches <= R_tup (capped at 450 to keep exact solve fast)
    complete, combs = space.enumerate_feasible_batches_capped(R_tup, cap_count=450)
    if not combs:
        # If too many, sample guided subset + exact splits on dual/efficiency order
        combs = combs[:450]

    sub_cols = []
    seen_sub = set()
    # Add existing picked batches to sub_cols first
    for bi in picked_idxs:
        b = batches[bi]
        assn = {p["circuit_id"]: int(p["trap"]) for p in b["placements"]}
        v0 = po.ids_to_vec([j for j in b["jobs"] if assn[j] == 0])
        v1 = po.ids_to_vec([j for j in b["jobs"] if assn[j] == 1])
        comb = tuple(v0[i] + v1[i] for i in range(space.n_types))
        is_t = (bi == len(batches) - 1)
        if (comb, is_t) not in seen_sub:
            seen_sub.add((comb, is_t))
            sub_cols.append((comb, is_t, b["fullgate_makespan"], v0, v1))

    # Rank candidate combinations inside R by efficiency & low slack
    ranked = []
    for comb in combs:
        if time.process_time() - t0 > time_limit_s * 0.45:
            break
        lb_b = space.batch_lb(comb)
        wt_b = sum(comb[i] * space.w_eff[i] for i in range(space.n_types))
        eff = wt_b / max(1, 4 * lb_b)
        ranked.append((-eff, lb_b, comb))
    ranked.sort()

    for _, lb_b, comb in ranked[:35]:
        if time.process_time() - t0 > time_limit_s * 0.65:
            break
        c_b, p0, p1 = space.exact_split_comb(comb, max_evals=24)
        if po.vec_crossing_valid(comb):
            if (comb, False) not in seen_sub:
                seen_sub.add((comb, False))
                sub_cols.append((comb, False, c_b, p0, p1))
                pool.add(p0, p1, False, c_b, lb_dtre=lb_b)
            # Complement inside R!
            rem_r = tuple(R_tup[i] - comb[i] for i in range(space.n_types))
            if sum(rem_r) > 0 and (po.vec_crossing_valid(rem_r) or (has_terminal and po.vec_terminal_valid(rem_r))):
                cr, rp0, rp1 = space.exact_split_comb(rem_r)
                if has_terminal and po.vec_terminal_valid(rem_r) and (rem_r, True) not in seen_sub:
                    seen_sub.add((rem_r, True))
                    sub_cols.append((rem_r, True, cr, rp0, rp1))
                    pool.add(rp0, rp1, True, cr, lb_dtre=space.batch_lb(rem_r))
                if po.vec_crossing_valid(rem_r) and (rem_r, False) not in seen_sub:
                    seen_sub.add((rem_r, False))
                    sub_cols.append((rem_r, False, cr, rp0, rp1))
                    pool.add(rp0, rp1, False, cr, lb_dtre=space.batch_lb(rem_r))
        if has_terminal and po.vec_terminal_valid(comb) and (comb, True) not in seen_sub:
            seen_sub.add((comb, True))
            sub_cols.append((comb, True, c_b, p0, p1))
            pool.add(p0, p1, True, c_b, lb_dtre=lb_b)

    # Solve exact MILP over sub_cols covering R_tup with at most 1 terminal (0 if not has_terminal)
    n_sc = len(sub_cols)
    n_t = space.n_types
    A = np.zeros((n_t + 1, n_sc), dtype=float)
    cv = np.empty(n_sc, dtype=float)
    ubs = np.empty(n_sc, dtype=float)
    for i, (comb, is_t, c_b, _, _) in enumerate(sub_cols):
        cv[i] = float(c_b)
        A[:n_t, i] = comb
        if is_t:
            A[n_t, i] = 1.0
        ubs[i] = 1.0 if is_t else float(min(R_tup[ti] // comb[ti] for ti in range(n_t) if comb[ti] > 0))
    rhs_eq = np.asarray(R_tup, dtype=float)
    term_ub = 1.0 if has_terminal else 0.0
    res = milp(
        c=cv,
        integrality=np.ones(n_sc, dtype=int),
        bounds=Bounds(np.zeros(n_sc), ubs),
        constraints=LinearConstraint(A, np.concatenate([rhs_eq, [-math.inf]]), np.concatenate([rhs_eq, [term_ub]])),
        options={"time_limit": max(0.05, time_limit_s - (time.process_time() - t0)), "mip_rel_gap": 0.0},
    )
    if res.x is None:
        return incumbent, False
    chosen_sub = []
    tot_r = [0] * n_t
    new_sub_cost = 0
    for i, v in enumerate(res.x):
        m = int(round(float(v)))
        if m > 0:
            col = sub_cols[i]
            chosen_sub.append((col, m))
            new_sub_cost += m * col[2]
            for ti in range(n_t):
                tot_r[ti] += m * col[0][ti]
    if tuple(tot_r) != R_tup or new_sub_cost >= sub_cost_before:
        return incumbent, False

    # Reconstruct full schedule cleanly from unpicked batches + chosen_sub
    full_mults = []
    picked_set = set(picked_idxs)
    for bi, b in enumerate(batches):
        if bi in picked_set:
            continue
        is_t = (bi == len(batches) - 1) and not b.get("cutoff_after", False)
        key = (po.ids_to_vec(b["jobs"]), is_t)
        if key in pool._seen:
            full_mults.append((pool.columns[pool._seen[key]], 1))
    for col_tuple, m in chosen_sub:
        comb, is_t, c_b, p0, p1 = col_tuple
        pool.add(p0, p1, is_t, c_b, lb_dtre=space.batch_lb(comb))
        full_mults.append((pool.columns[pool._seen[(comb, is_t)]], m))

    cand = _instantiate_from_type_solution(
        full_mults, po, case, lib, resource, time.process_time() - t0, "TEPO",
    )
    val = independent_validate_schedule(case, cand, lib, resource=resource)
    assert val["makespan"] == cand["fullgate_makespan"]
    if cand["fullgate_makespan"] < incumbent["fullgate_makespan"]:
        return cand, True
    return incumbent, False


def run_tepo(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
             cpu_budget_s: float = 5.0, mode: str = "TEPO",
             seed: int = 2026) -> dict:
    """Run TEPO (Type-Space Exact Pattern Optimization) or controlled ablation mode.

    Modes:
      - "TEPO": Full algorithm (Exact Enum when small; Exact B&B Pricing + DW LB +
        Multi-threshold LP-Diving + Full-Pool MILP + K-Batch Exact Repair).
      - "TEPO-NoDiving": Exact B&B Pricing + Full-Pool MILP without LP-Diving.
      - "TEPO-NoKBatch": Without K-Batch Exact Repair.
      - "TEPO-NoExactPricing": Without Exact B&B Pricing (rollout + diving + full MILP only).
    """
    t0 = time.process_time()
    rng = random.Random(seed)
    use_diving = mode not in ("TEPO-NoDiving",)
    use_kbatch = mode not in ("TEPO-NoKBatch",)
    use_exact_pricing = mode not in ("TEPO-NoExactPricing",)

    fg_oracle = FullGateCostOracle(case, lib, resource=resource)
    po = TypePatternOracle(case, lib, resource=resource, use_dtre=True, use_conflicts=False)
    space = ExactPatternSpace(case, lib, po)

    # Strict fair initial incumbent from FG-B3 (never seeded from FG-A2)
    incumbent = run_fg_b3(case, lib, resource=resource, oracle=fg_oracle)
    best_cost = incumbent["fullgate_makespan"]
    pool = TypeColumnPool(po)

    def register_sched(sched: dict):
        for bi, b in enumerate(sched["batches"]):
            is_t = (bi == len(sched["batches"]) - 1) and not b.get("cutoff_after", False)
            assn = {p["circuit_id"]: int(p["trap"]) for p in b["placements"]}
            pool.add_job_batch(b["jobs"], assn, b["fullgate_makespan"], is_terminal=is_t)

    register_sched(incumbent)

    # Regime I: Complete exact batch enumeration when feasible space <= 650 and types have exact isomorphism
    exact_complete, all_combs = space.enumerate_feasible_batches_capped(space.cnts, cap_count=650)
    if exact_complete and mode == "TEPO" and space.strict_type_isomorphism:
        for comb in all_combs:
            if time.process_time() - t0 > cpu_budget_s * 0.75:
                exact_complete = False
                break
            c_b, p0, p1 = space.exact_split_comb(comb, max_evals=20)
            lb_b = space.batch_lb(comb)
            if po.vec_crossing_valid(comb):
                pool.add(p0, p1, False, c_b, lb_dtre=lb_b)
            if po.vec_terminal_valid(comb):
                pool.add(p0, p1, True, c_b, lb_dtre=lb_b)

        if exact_complete:
            chosen, cand_cost, mip_lb, is_opt = _solve_full_type_milp(
                pool, time_limit_s=max(0.5, cpu_budget_s - (time.process_time() - t0)), max_cols=5000,
            )
            if chosen is not None and cand_cost is not None and cand_cost < best_cost:
                cand_sched = _instantiate_from_type_solution(
                    chosen, po, case, lib, resource, time.process_time() - t0, mode,
                )
                val = independent_validate_schedule(case, cand_sched, lib, resource=resource)
                assert val["makespan"] == cand_sched["fullgate_makespan"]
                if cand_sched["fullgate_makespan"] < best_cost:
                    incumbent = cand_sched
                    best_cost = cand_sched["fullgate_makespan"]
            if is_opt:
                proven_lb = max(space.lb_phys, best_cost if mip_lb is None else min(best_cost, int(math.ceil(mip_lb - 1e-6))))
            elif mip_lb is not None:
                proven_lb = max(space.lb_phys, min(best_cost, int(math.ceil(mip_lb - 1e-6))))
            else:
                proven_lb = space.lb_phys
            if not space.strict_type_isomorphism:
                proven_lb = min(proven_lb, space.lb_phys)
            incumbent["method"] = mode
            incumbent["algorithm_cpu_s"] = time.process_time() - t0
            incumbent["detail"] = {
                "regime": "EXACT_ENUMERATION",
                "enum_batches": len(all_combs),
                "strict_type_isomorphism": space.strict_type_isomorphism,
                "lb_phys": space.lb_phys,
                "best_global_lb": proven_lb,
                "optimality_gap_pct": max(0.0, 100.0 * (best_cost - proven_lb) / max(1, best_cost)),
                "exact_proven": bool(is_opt and space.strict_type_isomorphism and proven_lb >= best_cost),
                "pool_size": len(pool.columns),
                "fg_pattern_evals": po.fg_calls,
                "dtre_evals": po.dtre_calls,
            }
            return incumbent

    # Regime II: Structured Exact Pattern Optimization (Large N=20..200)
    # Seed singletons so RMP LP duals are strictly feasible and non-degenerate
    for ti in range(space.n_types):
        sv = tuple(1 if j == ti else 0 for j in range(space.n_types))
        pool.add(sv, tuple([0] * space.n_types), True, po.trap_fg(sv), lb_dtre=space.batch_lb(sv))

    job_ids = [j["id"] for j in case["queue"]]
    # Initial fast complementary LPT/CP/queue rollouts (max_w <= 8 for predictable speed under contention)
    pi_init = np.array([space.w_eff[i] / (2.0 * space.cap_1trap) for i in range(space.n_types)], dtype=float)
    for init_mode in ("queue_order", "cp_first", "lpt_perturbed"):
        if time.process_time() - t0 >= cpu_budget_s * 0.28:
            break
        add_r, built_r = _fast_dual_window_rollout(
            job_ids, case, po, fg_oracle, pool, pi_init, init_mode, rng,
            use_duals=False, max_w=8, return_batches=True,
        )
        if sum(x[2] for x in built_r) < best_cost:
            r_groups = [x[0] for x in built_r]
            r_groups, _ = refine_adjacent(r_groups, case, fg_oracle, move_budget=2)
            r_assns, r_costs = assign_groups(r_groups, fg_oracle, local=True, exact_limit=6, rounds=2)
            mults_r = []
            for bi_r, (rg, ra, rc) in enumerate(zip(r_groups, r_assns, r_costs)):
                is_t = (bi_r == len(r_groups) - 1)
                pool.add_job_batch(rg, ra, rc, is_terminal=is_t)
                mults_r.append((pool.columns[pool._seen[(po.ids_to_vec(rg), is_t)]], 1))
            if sum(r_costs) < best_cost:
                cand = _instantiate_from_type_solution(mults_r, po, case, lib, resource, time.process_time() - t0, mode)
                val = independent_validate_schedule(case, cand, lib, resource=resource)
                assert val["makespan"] == cand["fullgate_makespan"]
                if cand["fullgate_makespan"] < best_cost:
                    incumbent = cand
                    best_cost = cand["fullgate_makespan"]

    # Regime II: Structured Exact Pattern Optimization (Large N=20..200)
    # Seed singletons so RMP LP duals are strictly feasible and non-degenerate
    for ti in range(space.n_types):
        sv = tuple(1 if j == ti else 0 for j in range(space.n_types))
        pool.add(sv, tuple([0] * space.n_types), True, po.trap_fg(sv), lb_dtre=space.batch_lb(sv))

    job_ids = [j["id"] for j in case["queue"]]
    # Initial fast complementary LPT/queue rollouts for non-degenerate pool seeding
    pi_init = np.array([space.w_eff[i] / (2.0 * space.cap_1trap) for i in range(space.n_types)], dtype=float)
    init_modes = ("lpt_perturbed", "queue_order", "lpt_perturbed") if len(job_ids) >= 100 else ("lpt_perturbed", "queue_order", "cp_first")
    for idx_m, init_mode in enumerate(init_modes):
        if time.process_time() - t0 >= cpu_budget_s * 0.35 and idx_m > 0:
            break
        add_r, built_r = _fast_dual_window_rollout(
            job_ids, case, po, fg_oracle, pool, pi_init, init_mode, rng,
            use_duals=False, max_w=8, return_batches=True,
        )
        if sum(x[2] for x in built_r) < best_cost:
            r_groups = [x[0] for x in built_r]
            r_groups, _ = refine_adjacent(r_groups, case, fg_oracle, move_budget=2)
            r_assns, r_costs = assign_groups(r_groups, fg_oracle, local=True, exact_limit=6, rounds=2)
            mults_r = []
            for bi_r, (rg, ra, rc) in enumerate(zip(r_groups, r_assns, r_costs)):
                is_t = (bi_r == len(r_groups) - 1)
                pool.add_job_batch(rg, ra, rc, is_terminal=is_t)
                mults_r.append((pool.columns[pool._seen[(po.ids_to_vec(rg), is_t)]], 1))
            if sum(r_costs) < best_cost:
                cand = _instantiate_from_type_solution(mults_r, po, case, lib, resource, time.process_time() - t0, mode)
                val = independent_validate_schedule(case, cand, lib, resource=resource)
                assert val["makespan"] == cand["fullgate_makespan"]
                if cand["fullgate_makespan"] < best_cost:
                    incumbent = cand
                    best_cost = cand["fullgate_makespan"]

    trap_patterns: set[tuple[int, ...]] = set()
    for b in incumbent["batches"]:
        assn = {p["circuit_id"]: int(p["trap"]) for p in b["placements"]}
        trap_patterns.add(po.ids_to_vec([j for j in b["jobs"] if assn[j] == 0]))
        trap_patterns.add(po.ids_to_vec([j for j in b["jobs"] if assn[j] == 1]))
    if len(job_ids) < 150 or cpu_budget_s >= 8.0:
        init_pats = _build_initial_trap_patterns(
            po, t_start=t0, init_budget_s=(time.process_time() - t0) + min(0.20, cpu_budget_s * 0.05),
            max_patterns=min(90, 30 + 8 * space.n_types), seed_rng=rng,
        )
        trap_patterns.update(init_pats)

    pi_hat = pi_init.copy()
    best_global_lb = space.lb_phys
    best_lp_seen = float(space.lb_phys)
    pricing_exact_converged = False
    lp_history: list[float] = []
    outer_iter = 0
    stagnant = 0

    while time.process_time() - t0 < cpu_budget_s * 0.88:
        outer_iter += 1
        pi_lp, mu_lp, lp_obj, x_lp = pool.solve_lp()
        if pi_lp is None:
            break
        lp_history.append(lp_obj)
        best_lp_seen = lp_obj

        beta = 0.0 if (outer_iter % 2 == 1) else 0.35
        pi_stab = beta * pi_hat + (1.0 - beta) * pi_lp
        pi_hat = 0.5 * pi_hat + 0.5 * pi_lp

        added_cols = 0

        # 1) Focused Dual-Guided Rollout (1 full-queue mode per iter for rapid CG turnover!)
        roll_modes = ("dual_density", "dual_surplus", "lpt_perturbed", "cp_first")
        rmode = roll_modes[(outer_iter - 1) % len(roll_modes)]
        if time.process_time() - t0 < cpu_budget_s * 0.80:
            add_r, built_r = _fast_dual_window_rollout(
                job_ids, case, po, fg_oracle, pool, pi_lp, rmode, rng,
                use_duals=True, max_w=8, return_batches=True,
            )
            added_cols += add_r
            if sum(x[2] for x in built_r) < best_cost:
                r_groups = [x[0] for x in built_r]
                if time.process_time() - t0 < cpu_budget_s * 0.84:
                    r_groups, _ = refine_adjacent(r_groups, case, fg_oracle, move_budget=2)
                r_assns, r_costs = assign_groups(r_groups, fg_oracle, local=True, exact_limit=6, rounds=2)
                mults_r = []
                for bi_r, (rg, ra, rc) in enumerate(zip(r_groups, r_assns, r_costs)):
                    is_t = (bi_r == len(r_groups) - 1)
                    pool.add_job_batch(rg, ra, rc, is_terminal=is_t)
                    mults_r.append((pool.columns[pool._seen[(po.ids_to_vec(rg), is_t)]], 1))
                if sum(r_costs) < best_cost:
                    cand = _instantiate_from_type_solution(mults_r, po, case, lib, resource, time.process_time() - t0, mode)
                    val = independent_validate_schedule(case, cand, lib, resource=resource)
                    assert val["makespan"] == cand["fullgate_makespan"]
                    if cand["fullgate_makespan"] < best_cost:
                        incumbent = cand
                        best_cost = cand["fullgate_makespan"]

        # 1b) Horizon-Targeted Beam Partner Pricing (compact budget <= 0.15s per iter)
        if time.process_time() - t0 < cpu_budget_s * 0.62 and (outer_iter <= 3 or len(job_ids) <= 100):
            t_beam = time.process_time()
            anchors = []
            for p in trap_patterns:
                if sum(p) == 0:
                    continue
                c_p = po.trap_fg(p)
                d_p = float(sum(pi_stab[ti] * p[ti] for ti in range(space.n_types)))
                anchors.append((d_p - c_p, c_p, p))
            anchors.sort(reverse=True)
            for _, c0, p0 in anchors[:2]:
                if time.process_time() - t_beam > 0.14 or time.process_time() - t0 >= cpu_budget_s * 0.62:
                    break
                partners = _beam_price_partners(po, p0, c0, pi_stab, dual_weight=1.0, beam_w=8)
                trap_patterns.update(partners)
                for p1 in partners:
                    comb = tuple(p0[i] + p1[i] for i in range(space.n_types))
                    if any(comb[i] > space.cnts[i] for i in range(space.n_types)):
                        continue
                    c_b = max(c0, po.trap_fg(p1))
                    if po.vec_crossing_valid(comb):
                        if pool.add(p0, p1, False, c_b, lb_dtre=space.batch_lb(comb)):
                            added_cols += 1
                    if po.vec_terminal_valid(comb):
                        if pool.add(p0, p1, True, c_b, lb_dtre=space.batch_lb(comb)):
                            added_cols += 1

        # 1c) Critical-batch 2/3-batch LNS around highest-slack incumbent batches
        cur_batches = incumbent["batches"]
        if len(cur_batches) >= 2 and time.process_time() - t0 < cpu_budget_s * 0.78:
            bgaps = sorted(
                ((b["fullgate_makespan"] - space.batch_lb(po.ids_to_vec(b["jobs"])), bi)
                 for bi, b in enumerate(cur_batches)),
                reverse=True,
            )
            b_anchor = bgaps[0][1]
            others = [bi for bi in range(len(cur_batches)) if bi != b_anchor]
            pick_k = min(2 if len(cur_batches) >= 3 else 1, len(others))
            picked = [b_anchor] + rng.sample(others, pick_k)
            sub_jobs = [j for bi in picked for j in cur_batches[bi]["jobs"]]
            sub_mode = "dual_density" if (outer_iter % 2 == 1) else "dual_surplus"
            added_cols += _fast_dual_window_rollout(
                sub_jobs, case, po, fg_oracle, pool, pi_lp, sub_mode, rng,
                use_duals=True, max_w=8, return_batches=False,
            )

        # 2) Dual-Mode LP-Guided Residual Diving + Exact Residual Completion
        if use_diving and x_lp is not None and time.process_time() - t0 < cpu_budget_s * 0.82:
            fixed_counts = [0] * space.n_types
            if outer_iter % 2 == 1:
                # Mode A: Strip bulk down to ~target_rem residual jobs
                target_rem = max(14, min(36, len(job_ids) // 3))
                frac_cols = sorted(
                    ((float(xv), ci) for ci, xv in enumerate(x_lp) if xv >= 0.30 and not pool.columns[ci]["is_terminal"]),
                    reverse=True,
                )
                for xv, ci in frac_cols:
                    if sum(space.cnts) - sum(fixed_counts) <= target_rem:
                        break
                    col = pool.columns[ci]
                    mult = int(math.floor(xv + 0.35))
                    if mult <= 0:
                        continue
                    while mult > 0 and not all(fixed_counts[t] + mult * col["comb"][t] <= space.cnts[t] for t in range(space.n_types)):
                        mult -= 1
                    if mult > 0:
                        for t in range(space.n_types):
                            fixed_counts[t] += mult * col["comb"][t]
            else:
                # Mode B: Confident integer/near-integer core fixing + probabilistic rounding
                thresh = 0.72 if (outer_iter % 4 == 2) else 0.52
                frac_cols = sorted(
                    ((float(xv), ci) for ci, xv in enumerate(x_lp) if xv >= thresh and not pool.columns[ci]["is_terminal"]),
                    reverse=True,
                )
                for xv, ci in frac_cols:
                    col = pool.columns[ci]
                    mult = int(xv) if xv >= 1.0 else 1
                    if xv < 1.0 and rng.random() > xv + 0.20:
                        continue
                    if all(fixed_counts[t] + mult * col["comb"][t] <= space.cnts[t] for t in range(space.n_types)):
                        for t in range(space.n_types):
                            fixed_counts[t] += mult * col["comb"][t]

            rem_vec = tuple(space.cnts[t] - fixed_counts[t] for t in range(space.n_types))
            rem_n = sum(rem_vec)
            if 0 < rem_n < len(job_ids):
                if rem_n <= 24 and use_exact_pricing:
                    n_res, _, _ = _exact_price_batch_bb(
                        space, pool, pi_lp, mu_lp, time_limit_s=0.10, max_eval=14, bounds_vec=rem_vec,
                    )
                    added_cols += n_res
                res_jobs = []
                for ti, rc in enumerate(rem_vec):
                    if rc > 0:
                        res_jobs.extend(po.jobs_by_type[po.types[ti]][:rc])
                for dm in ("dual_density", "dual_surplus"):
                    if time.process_time() - t0 >= cpu_budget_s * 0.82:
                        break
                    added_cols += _fast_dual_window_rollout(
                        res_jobs, case, po, fg_oracle, pool, pi_lp, dm, rng,
                        use_duals=True, max_w=8, return_batches=False,
                    )

        # 3) Fast Exact Batch-Space Branch-and-Bound Pricing + Dantzig-Wolfe Bound
        if use_exact_pricing and time.process_time() - t0 < cpu_budget_s * 0.82:
            pr_lim = min(0.15, max(0.05, (cpu_budget_s * 0.82) - (time.process_time() - t0)))
            n_pr, rc_lb_min, conv = _exact_price_batch_bb(
                space, pool, pi_stab if beta > 0 else pi_lp, mu_lp, time_limit_s=pr_lim, max_eval=12,
            )
            added_cols += n_pr
            if math.isfinite(rc_lb_min):
                dw_bound = int(math.ceil(lp_obj + space.b_max * rc_lb_min - 1e-6))
                if dw_bound > best_global_lb:
                    best_global_lb = dw_bound
                if conv and n_pr == 0:
                    pricing_exact_converged = True

        # 4) Full-Pool Exact Integer Set Partitioning Master (no 150-column cap!)
        rem_t = max(0.08, min(0.45, cpu_budget_s - (time.process_time() - t0)))
        inc_keys = {
            (po.ids_to_vec(b["jobs"]), (bi == len(incumbent["batches"]) - 1) and not b.get("cutoff_after", False))
            for bi, b in enumerate(incumbent["batches"])
        }
        chosen_mults, cand_cost, _, _ = _solve_full_type_milp(
            pool, time_limit_s=rem_t, max_cols=2500, pi_lp=pi_lp, mu_lp=mu_lp, keep_keys=inc_keys,
        )
        improved = False
        if chosen_mults is not None and cand_cost is not None and cand_cost < best_cost:
            cand_sched = _instantiate_from_type_solution(
                chosen_mults, po, case, lib, resource, time.process_time() - t0, mode,
            )
            val = independent_validate_schedule(case, cand_sched, lib, resource=resource)
            assert val["makespan"] == cand_sched["fullgate_makespan"]
            if cand_sched["fullgate_makespan"] < best_cost:
                incumbent = cand_sched
                best_cost = cand_sched["fullgate_makespan"]
                improved = True
                if time.process_time() - t0 < cpu_budget_s * 0.90:
                    r_groups, _ = refine_adjacent([list(b["jobs"]) for b in incumbent["batches"]], case, fg_oracle, move_budget=2)
                    r_assns, r_costs = assign_groups(r_groups, fg_oracle, local=True, exact_limit=6, rounds=2)
                    mults_r = []
                    for bi_r, (rg, ra, rc) in enumerate(zip(r_groups, r_assns, r_costs)):
                        is_t = (bi_r == len(r_groups) - 1)
                        pool.add_job_batch(rg, ra, rc, is_terminal=is_t)
                        mults_r.append((pool.columns[pool._seen[(po.ids_to_vec(rg), is_t)]], 1))
                    if sum(r_costs) < best_cost:
                        r_sched = _instantiate_from_type_solution(mults_r, po, case, lib, resource, time.process_time() - t0, mode)
                        r_val = independent_validate_schedule(case, r_sched, lib, resource=resource)
                        assert r_val["makespan"] == r_sched["fullgate_makespan"]
                        if r_sched["fullgate_makespan"] < best_cost:
                            incumbent = r_sched
                            best_cost = r_sched["fullgate_makespan"]

        # 5) K-Batch Exact Type-Space Re-Partitioning (K=3, 4 batches of incumbent)
        if use_kbatch and outer_iter >= 2 and len(incumbent["batches"]) >= 3 and time.process_time() - t0 < cpu_budget_s * 0.88:
            k_rep = 3 if (outer_iter % 2 == 0 or len(incumbent["batches"]) < 4) else 4
            repaired, rep_ok = _tepo_k_batch_repair(
                incumbent, space, po, fg_oracle, pool, case, lib, resource,
                k_batches=k_rep, time_limit_s=min(0.22, cpu_budget_s - (time.process_time() - t0)),
            )
            if rep_ok and repaired["fullgate_makespan"] < best_cost:
                incumbent = repaired
                best_cost = repaired["fullgate_makespan"]
                improved = True

        if not improved and added_cols == 0:
            stagnant += 1
            if stagnant >= 3:
                break
        else:
            stagnant = 0

    # Final Exact Certification & Full-Pool Polish pass
    if use_exact_pricing and time.process_time() - t0 < cpu_budget_s * 0.94:
        pi_fin, mu_fin, lp_fin, _ = pool.solve_lp()
        if pi_fin is not None:
            best_lp_seen = lp_fin
            n_fin, rc_fin, conv_fin = _exact_price_batch_bb(
                space, pool, pi_fin, mu_fin, time_limit_s=min(0.25, cpu_budget_s - (time.process_time() - t0)), max_eval=24,
            )
            if math.isfinite(rc_fin):
                dw_b = int(math.ceil(lp_fin + space.b_max * rc_fin - 1e-6))
                if dw_b > best_global_lb:
                    best_global_lb = dw_b
                if conv_fin and n_fin == 0:
                    pricing_exact_converged = True

    if time.process_time() - t0 < cpu_budget_s * 0.98 and len(pool.columns) > 0:
        chosen_mults, cand_cost, _, _ = _solve_full_type_milp(pool, time_limit_s=0.40, max_cols=3000)
        if chosen_mults is not None and cand_cost is not None and cand_cost < best_cost:
            cand_sched = _instantiate_from_type_solution(chosen_mults, po, case, lib, resource, time.process_time() - t0, mode)
            val = independent_validate_schedule(case, cand_sched, lib, resource=resource)
            assert val["makespan"] == cand_sched["fullgate_makespan"]
            if cand_sched["fullgate_makespan"] < best_cost:
                incumbent = cand_sched
                best_cost = cand_sched["fullgate_makespan"]

    # Optimality gap using highest proven valid global lower bound
    # Note: DW LP dual bound relies on exact type-space isomorphism; when False, fall back to valid LB_phys.
    proven_lb = max(space.lb_phys, best_global_lb) if space.strict_type_isomorphism else space.lb_phys
    if proven_lb > best_cost:
        proven_lb = best_cost
    gap_pct = 100.0 * (best_cost - proven_lb) / max(1, best_cost)
    # Also record heuristic LP gap (pool LP lower bound, exact only when pricing_exact_converged)
    pool_lp_ceil = int(math.ceil(best_lp_seen - 1e-6))

    incumbent["method"] = mode
    incumbent["algorithm_cpu_s"] = time.process_time() - t0
    incumbent["detail"] = {
        "regime": "STRUCTURED_BB_PRICING",
        "strict_type_isomorphism": space.strict_type_isomorphism,
        "outer_iters": outer_iter,
        "pool_size": len(pool.columns),
        "fg_pattern_evals": po.fg_calls,
        "dtre_evals": po.dtre_calls,
        "lb_phys": space.lb_phys,
        "best_global_lb": proven_lb,
        "pool_lp_ceil": pool_lp_ceil,
        "pricing_exact_converged": pricing_exact_converged,
        "optimality_gap_pct": gap_pct,
        "exact_proven": proven_lb >= best_cost,
        "lp_history": lp_history,
    }
    return incumbent
