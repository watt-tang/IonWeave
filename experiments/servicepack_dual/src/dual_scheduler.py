"""ServicePack-K-Dual: Symmetry-Reduced Dual-Guided Column Generation (SR-DGC).

Mathematical foundation:
Because all jobs of the same benchmark type t in {0,...,T-1} (T <= 9) share
identical width, depth, CX count, and native gate DAG, the Set Partitioning
master problem admits an EXACT symmetry reduction to T <= 9 type-multiplicity
covering constraints with general integer multiplicity variables y_omega >= 0:

  min  sum_{omega} c_omega * y_omega
  s.t. sum_{omega} m_{omega, t} * y_omega = n_t   for all t in {0,...,T-1}   (dual pi_t)
       sum_{omega in TERM} y_omega <= 1                                      (dual mu <= 0)
       y_omega in Z_{>= 0}

This eliminates job-symmetry dual degeneracy, enables O(ms) LP/MILP solves even at
N=200, and lets any discovered high-complementarity batch composition be tiled
across the entire queue without job-ID contention.

Supports controlled ablation variants:
- CG-Basic: Type-space CG with basic workload/CP bounds (no DTRE, no conflict cuts)
- Dual-DTRE: Stabilized dual pricing + DTRE bounds + horizon beam pairing + rollouts
- Dual-Cuts: Dual-DTRE + high-order energetic conflict cuts
- DTRE-NoDual: DTRE/HTC + Type-space MILP WITHOUT LP dual pricing
- Global-Recomb-NoDual: Perturbed LPT/LNS pool + Type-space MILP without duals/DTRE
"""
from __future__ import annotations

import math
import random
import time
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import csc_matrix

from baselines import (
    FullGateCostOracle,
    adaptive_window,
    alpha_groups_in_queue_order,
    assign_groups,
    crossing_order,
    cx_count,
    greedy_split,
    improve_assignment,
    refine_adjacent,
    run_fg_b3,
)
from fullgate_model import (
    ALPHA,
    CAPACITY,
    BenchmarkLibrary,
    crossing_valid,
    evaluate_fullgate_compact,
    independent_validate_schedule,
    pack_single_trap_skyline,
    pack_trap_skyline,
    terminal_valid,
)
from temporal_envelope import compute_dtre_bound, dtre_feasible_at_horizon


class TypePatternOracle:
    """Type-canonicalized Full-Gate & DTRE oracle."""

    def __init__(self, case: dict, lib: BenchmarkLibrary, resource: str = "shared",
                 use_dtre: bool = True, use_conflicts: bool = True):
        self.case = case
        self.lib = lib
        self.resource = resource
        self.use_dtre = use_dtre
        self.use_conflicts = use_conflicts

        self.job_by_id = case["job_by_id"]
        self.types = sorted({j["name"] for j in case["queue"]})
        self.type_idx = {t: idx for idx, t in enumerate(self.types)}
        self.n_types = len(self.types)

        self.jobs_by_type: dict[str, list[str]] = defaultdict(list)
        for j in case["queue"]:
            self.jobs_by_type[j["name"]].append(j["id"])
        for t in self.types:
            self.jobs_by_type[t].sort()
        self.type_counts = tuple(len(self.jobs_by_type[t]) for t in self.types)

        self.type_cx = tuple(
            int(next(j["cx"] for j in case["queue"] if j["name"] == t)) for t in self.types
        )
        self.type_width = tuple(
            int(next(j["width"] for j in case["queue"] if j["name"] == t)) for t in self.types
        )
        self.type_depth = tuple(
            int(next(j["depth"] for j in case["queue"] if j["name"] == t)) for t in self.types
        )
        self.type_cp = tuple(lib.circuits[t]["cp"] for t in self.types)
        self.type_w1 = tuple(lib.circuits[t]["work_1q"] for t in self.types)
        self.type_w2 = tuple(lib.circuits[t]["work_2q"] for t in self.types)
        self.type_wt = tuple(lib.circuits[t]["work_total"] for t in self.types)

        self.fg_cache: dict[tuple[int, ...], int] = {tuple([0] * self.n_types): 0}
        self.dtre_cache: dict[tuple[int, ...], tuple[int, float]] = {tuple([0] * self.n_types): (0, 0.0)}
        self.fg_calls = 0
        self.dtre_calls = 0
        self.dtre_prunes = 0
        self.conflict_prunes = 0
        self.conflicts: dict[tuple[int, ...], int] = {}

    def _vec_to_ids(self, vec: tuple[int, ...]) -> tuple[str, ...]:
        ids = []
        for ti, cnt in enumerate(vec):
            if cnt:
                ids.extend(self.jobs_by_type[self.types[ti]][:cnt])
        return tuple(ids)

    def ids_to_vec(self, ids) -> tuple[int, ...]:
        arr = [0] * self.n_types
        for jid in ids:
            arr[self.type_idx[self.job_by_id[jid]["name"]]] += 1
        return tuple(arr)

    def vec_cx(self, vec: tuple[int, ...]) -> int:
        return sum(c * cx for c, cx in zip(vec, self.type_cx))

    def vec_wt(self, vec: tuple[int, ...]) -> int:
        return sum(c * w for c, w in zip(vec, self.type_wt))

    def vec_crossing_valid(self, vec: tuple[int, ...]) -> bool:
        tot = 0
        mx = 0
        for c, cx in zip(vec, self.type_cx):
            if c:
                tot += c * cx
                if cx > mx:
                    mx = cx
        return tot >= ALPHA and (tot - mx) < ALPHA

    def vec_terminal_valid(self, vec: tuple[int, ...]) -> bool:
        tot = 0
        mx = 0
        for c, cx in zip(vec, self.type_cx):
            if c:
                tot += c * cx
                if cx > mx:
                    mx = cx
        return tot > 0 and (tot < ALPHA or (tot - mx) < ALPHA)

    def vec_basic_lb(self, vec: tuple[int, ...]) -> int:
        cp_lb = 0
        w1 = w2 = wt = 0
        for ti, c in enumerate(vec):
            if c:
                if self.type_cp[ti] > cp_lb:
                    cp_lb = self.type_cp[ti]
                w1 += c * self.type_w1[ti]
                w2 += c * self.type_w2[ti]
                wt += c * self.type_wt[ti]
        if self.resource == "serial":
            return max(cp_lb, wt)
        if self.resource == "split":
            return max(cp_lb, (w1 + 1) // 2, (w2 + 1) // 2)
        return max(cp_lb, (wt + 1) // 2)

    def check_conflict_lb(self, vec: tuple[int, ...]) -> int:
        if not self.use_conflicts or not self.conflicts:
            return 0
        best_lb = 0
        for u_vec, lb_val in self.conflicts.items():
            if all(vec[i] >= u_vec[i] for i in range(self.n_types)):
                if lb_val > best_lb:
                    best_lb = lb_val
        return best_lb

    def trap_fg(self, vec: tuple[int, ...]) -> int:
        val = self.fg_cache.get(vec)
        if val is not None:
            return val
        self.fg_calls += 1
        ids = self._vec_to_ids(vec)
        ps = pack_single_trap_skyline(ids, self.case, trap=0, capacity=CAPACITY)
        val, _, _ = evaluate_fullgate_compact(ps, self.lib, self.case, resource=self.resource, keep_spans=False)
        self.fg_cache[vec] = val
        return val

    def trap_dtre(self, vec: tuple[int, ...], ub_hint: int | None = None) -> tuple[int, float]:
        if vec in self.dtre_cache:
            return self.dtre_cache[vec]
        lb_b = self.vec_basic_lb(vec)
        if not self.use_dtre:
            self.dtre_cache[vec] = (lb_b, 1.0)
            return lb_b, 1.0
        if ub_hint is None and vec in self.fg_cache:
            ub_hint = self.fg_cache[vec]
        if ub_hint is not None and ub_hint <= lb_b:
            self.dtre_cache[vec] = (lb_b, 1.0)
            return lb_b, 1.0
        self.dtre_calls += 1
        ids = self._vec_to_ids(vec)
        ps = pack_single_trap_skyline(ids, self.case, trap=0, capacity=CAPACITY)
        res = compute_dtre_bound(
            ps, self.lib, self.case, resource=self.resource,
            lifetime_propagate=True, ub_hint=ub_hint,
        )
        lb = res["lb_dtre"]
        rho = res["max_rho"]
        self.dtre_cache[vec] = (lb, rho)
        if self.use_conflicts and lb > lb_b and sum(vec) <= 8:
            prev = self.conflicts.get(vec, 0)
            if lb > prev:
                self.conflicts[vec] = lb
        return lb, rho

    def vec_efficiency(self, vec: tuple[int, ...]) -> float:
        cost = self.trap_fg(vec)
        if cost == 0:
            return 0.0
        cap = 1 if self.resource == "serial" else 2
        return self.vec_wt(vec) / (cap * cost)


class TypeColumnPool:
    """Symmetry-reduced batch column pool in benchmark-type multiplicity space."""

    def __init__(self, pat_oracle: TypePatternOracle):
        self.pat_oracle = pat_oracle
        self.n_types = pat_oracle.n_types
        self.type_counts = pat_oracle.type_counts
        self.columns: list[dict] = []
        # Keyed by (total_type_vec, is_terminal)
        self._seen: dict[tuple[tuple[int, ...], bool], int] = {}

    def add(self, vec0: tuple[int, ...], vec1: tuple[int, ...],
            is_terminal: bool, cost: int, lb_dtre: int = 0) -> bool:
        comb = tuple(vec0[i] + vec1[i] for i in range(self.n_types))
        if sum(comb) == 0:
            return False
        if any(comb[i] > self.type_counts[i] for i in range(self.n_types)):
            return False
        key = (comb, bool(is_terminal))
        existing = self._seen.get(key)
        if existing is not None:
            col = self.columns[existing]
            if cost < col["cost"]:
                col["cost"] = int(cost)
                col["vec0"] = vec0
                col["vec1"] = vec1
                col["lb_dtre"] = max(col["lb_dtre"], int(lb_dtre))
                return True
            return False
        # Compute upper bound on multiplicity y_omega
        if is_terminal:
            ub_y = 1
        else:
            ub_y = min(self.type_counts[i] // comb[i] for i in range(self.n_types) if comb[i] > 0)
        self._seen[key] = len(self.columns)
        self.columns.append({
            "comb": comb,
            "vec0": vec0,
            "vec1": vec1,
            "is_terminal": bool(is_terminal),
            "cost": int(cost),
            "lb_dtre": int(lb_dtre),
            "ub_y": int(ub_y),
        })
        return True

    def add_job_batch(self, jobs: list[str], assn: dict[str, int], cost: int,
                      is_terminal: bool, lb_dtre: int = 0) -> bool:
        v0 = self.pat_oracle.ids_to_vec([j for j in jobs if assn[j] == 0])
        v1 = self.pat_oracle.ids_to_vec([j for j in jobs if assn[j] == 1])
        added = self.add(v0, v1, is_terminal, cost, lb_dtre)
        comb = tuple(v0[i] + v1[i] for i in range(self.n_types))
        if is_terminal and self.pat_oracle.vec_crossing_valid(comb):
            added = self.add(v0, v1, False, cost, lb_dtre) or added
        elif not is_terminal and self.pat_oracle.vec_terminal_valid(comb):
            added = self.add(v0, v1, True, cost, lb_dtre) or added
        return added

    def solve_lp(self) -> tuple[np.ndarray | None, float, float, np.ndarray | None]:
        n_cols = len(self.columns)
        A_eq = np.zeros((self.n_types, n_cols), dtype=float)
        c = np.empty(n_cols, dtype=float)
        bounds = []
        term_cols = []
        for ci, col in enumerate(self.columns):
            c[ci] = float(col["cost"])
            A_eq[:, ci] = col["comb"]
            bounds.append((0.0, float(col["ub_y"])))
            if col["is_terminal"]:
                term_cols.append(ci)
        b_eq = np.asarray(self.type_counts, dtype=float)
        if term_cols:
            A_ub = np.zeros((1, n_cols), dtype=float)
            A_ub[0, term_cols] = 1.0
            b_ub = np.array([1.0], dtype=float)
        else:
            A_ub = None
            b_ub = None

        res = linprog(c=c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
        if not res.success:
            return None, 0.0, math.inf, None
        pi = np.asarray(res.eqlin.marginals, dtype=float)
        mu = float(res.ineqlin.marginals[0]) if (term_cols and res.ineqlin is not None) else 0.0
        return pi, mu, float(res.fun), np.asarray(res.x, dtype=float)

    def solve_integer(self, time_limit_s: float = 1.0, upper_bound: int | None = None,
                      pi_lp: np.ndarray | None = None, mu_lp: float = 0.0,
                      keep_keys: set[tuple[tuple[int, ...], bool]] | None = None) -> tuple[list[tuple[dict, int]] | None, int | None]:
        # Filter to incumbent columns + lowest reduced-cost columns (max 150) for fast MILP
        if len(self.columns) > 150 and pi_lp is not None:
            scored = []
            for ci, col in enumerate(self.columns):
                key = (col["comb"], col["is_terminal"])
                in_inc = keep_keys is not None and key in keep_keys
                rc = col["cost"] - float(np.dot(pi_lp, col["comb"])) - (mu_lp if col["is_terminal"] else 0.0)
                scored.append((0 if in_inc else 1, rc, ci))
            scored.sort()
            active_idxs = [x[2] for x in scored[:150]]
        else:
            active_idxs = list(range(len(self.columns)))

        n_cols = len(active_idxs)
        A = np.zeros((self.n_types + 1, n_cols), dtype=float)
        c = np.empty(n_cols, dtype=float)
        ubs = np.empty(n_cols, dtype=float)
        for local_i, ci in enumerate(active_idxs):
            col = self.columns[ci]
            c[local_i] = float(col["cost"])
            A[:self.n_types, local_i] = col["comb"]
            if col["is_terminal"]:
                A[self.n_types, local_i] = 1.0
            ubs[local_i] = float(col["ub_y"])
        b_eq = np.asarray(self.type_counts, dtype=float)
        lb = np.concatenate([b_eq, [-math.inf]])
        ub = np.concatenate([b_eq, [1.0]])

        res = milp(
            c=c,
            integrality=np.ones(n_cols, dtype=int),
            bounds=Bounds(np.zeros(n_cols), ubs),
            constraints=LinearConstraint(A, lb, ub),
            options={"time_limit": max(0.05, float(time_limit_s)), "mip_rel_gap": 0.0},
        )
        if res.x is None:
            return None, None
        chosen = []
        tot_counts = [0] * self.n_types
        term_cnt = 0
        total_cost = 0
        for local_i, val in enumerate(res.x):
            mult = int(round(float(val)))
            if mult > 0:
                col = self.columns[active_idxs[local_i]]
                chosen.append((col, mult))
                total_cost += mult * col["cost"]
                if col["is_terminal"]:
                    term_cnt += mult
                for ti in range(self.n_types):
                    tot_counts[ti] += mult * col["comb"][ti]
        if tuple(tot_counts) != self.type_counts or term_cnt > 1:
            return None, None
        if upper_bound is not None and total_cost >= upper_bound:
            return None, total_cost
        return chosen, total_cost


def _instantiate_from_type_solution(chosen_mults: list[tuple[dict, int]], pat_oracle: TypePatternOracle,
                                    case: dict, lib: BenchmarkLibrary, resource: str,
                                    elapsed: float, method: str, details: dict | None = None) -> dict:
    """Reconstruct a concrete legal schedule from integer type-space multiplicities."""
    # Expand (col, mult) into concrete batch list, crossing batches first, terminal batch last
    expanded = []
    for col, mult in chosen_mults:
        for _ in range(mult):
            expanded.append(col)
    expanded.sort(key=lambda c: (1 if c["is_terminal"] else 0, -sum(c["comb"]), c["cost"]))

    cursors = [0] * pat_oracle.n_types
    batches = []
    all_placements = []
    logical_offset = 0
    total_fg = 0
    for bi, col in enumerate(expanded):
        jobs = []
        assn = {}
        v0 = col["vec0"]
        v1 = col["vec1"]
        for ti in range(pat_oracle.n_types):
            pool_ids = pat_oracle.jobs_by_type[pat_oracle.types[ti]]
            c0 = v0[ti]
            c1 = v1[ti]
            cur = cursors[ti]
            for k in range(cur, cur + c0):
                jid = pool_ids[k]
                jobs.append(jid)
                assn[jid] = 0
            for k in range(cur + c0, cur + c0 + c1):
                jid = pool_ids[k]
                jobs.append(jid)
                assn[jid] = 1
            cursors[ti] = cur + c0 + c1
        ids = crossing_order(jobs, case)
        placements = pack_trap_skyline(ids, assn, case, CAPACITY)
        logical_depth = max((p["local_end_layer"] for p in placements), default=0)
        fg_cost, _, _ = evaluate_fullgate_compact(placements, lib, case, resource=resource)
        total_fg += fg_cost
        batches.append({
            "batch": bi,
            "jobs": list(ids),
            "placements": placements,
            "gate_total": cx_count(case, ids),
            "fullgate_makespan": fg_cost,
            "logical_makespan_layers": logical_depth,
            "cutoff_after": bi < len(expanded) - 1,
        })
        all_placements.extend(placements)
        logical_offset += logical_depth

    assert tuple(cursors) == pat_oracle.type_counts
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


def _beam_price_partners(pat_oracle: TypePatternOracle, anchor_vec: tuple[int, ...],
                         anchor_cost: int, pi_types: np.ndarray,
                         dual_weight: float = 1.0, beam_w: int = 12) -> list[tuple[int, ...]]:
    """Beam search over circuit types to construct a complementary Trap-1 partner P1."""
    n_t = pat_oracle.n_types
    rem_cap = [pat_oracle.type_counts[i] - anchor_vec[i] for i in range(n_t)]
    cx_0 = pat_oracle.vec_cx(anchor_vec)
    cx_need = max(0, ALPHA - cx_0)
    max_cx_type = max(pat_oracle.type_cx)

    beam = [tuple([0] * n_t)]
    completed = []
    seen = {beam[0]}
    for _step in range(12):
        nxt_cands = []
        for p1 in beam:
            cx1 = pat_oracle.vec_cx(p1)
            if cx1 >= cx_need:
                comb = tuple(anchor_vec[i] + p1[i] for i in range(n_t))
                if pat_oracle.vec_crossing_valid(comb):
                    completed.append(p1)
            if cx_0 + cx1 >= ALPHA + max_cx_type - 1:
                continue
            for ti in range(n_t):
                if p1[ti] + 1 > rem_cap[ti]:
                    continue
                nxt = list(p1)
                nxt[ti] += 1
                nxt_t = tuple(nxt)
                if nxt_t in seen:
                    continue
                comb = tuple(anchor_vec[i] + nxt_t[i] for i in range(n_t))
                if pat_oracle.vec_cx(comb) >= ALPHA and not pat_oracle.vec_crossing_valid(comb):
                    continue
                seen.add(nxt_t)
                lb_b = pat_oracle.vec_basic_lb(nxt_t)
                if pat_oracle.use_conflicts and pat_oracle.check_conflict_lb(nxt_t) > anchor_cost + 50:
                    pat_oracle.conflict_prunes += 1
                    continue
                d_val = sum(float(pi_types[tj]) * nxt_t[tj] for tj in range(n_t))
                overshoot = max(0, lb_b - anchor_cost)
                sc = dual_weight * d_val - 1.5 * overshoot - 0.1 * lb_b
                nxt_cands.append((-sc, nxt_t))
        if not nxt_cands:
            break
        nxt_cands.sort(key=lambda x: x[0])
        beam = [x[1] for x in nxt_cands[:beam_w]]

    for p1 in beam:
        comb = tuple(anchor_vec[i] + p1[i] for i in range(n_t))
        if pat_oracle.vec_crossing_valid(comb):
            completed.append(p1)

    uniq = list(dict.fromkeys(completed))[:18]
    kept = []
    for p1 in uniq:
        if pat_oracle.use_conflicts and pat_oracle.check_conflict_lb(p1) > anchor_cost + 40:
            pat_oracle.conflict_prunes += 1
            continue
        if pat_oracle.use_dtre and p1 not in pat_oracle.fg_cache:
            lb_b = pat_oracle.vec_basic_lb(p1)
            if lb_b <= anchor_cost + 40:
                ok_h = dtre_feasible_at_horizon(
                    pat_oracle._vec_to_ids(p1), pat_oracle.case, pat_oracle.lib,
                    anchor_cost + 40, resource=pat_oracle.resource,
                )
                if not ok_h:
                    pat_oracle.dtre_prunes += 1
                    if pat_oracle.use_conflicts and sum(p1) <= 8:
                        prev = pat_oracle.conflicts.get(p1, 0)
                        if anchor_cost + 41 > prev:
                            pat_oracle.conflicts[p1] = anchor_cost + 41
                    continue
        pat_oracle.trap_fg(p1)
        kept.append(p1)
    return kept[:12]


def _build_initial_trap_patterns(pat_oracle: TypePatternOracle, t_start: float,
                                 init_budget_s: float, max_patterns: int = 180,
                                 seed_rng: random.Random | None = None) -> list[tuple[int, ...]]:
    n_t = pat_oracle.n_types
    max_counts = pat_oracle.type_counts
    rng = seed_rng or random.Random(2026)
    seen: set[tuple[int, ...]] = set()
    patterns: list[tuple[int, ...]] = []

    def add_pat(vec: tuple[int, ...]):
        if sum(vec) == 0 or vec in seen:
            return False
        if any(vec[i] > max_counts[i] for i in range(n_t)):
            return False
        if pat_oracle.vec_cx(vec) > ALPHA + 50:
            return False
        seen.add(vec)
        patterns.append(vec)
        return True

    for i in range(n_t):
        v = [0] * n_t
        v[i] = 1
        add_pat(tuple(v))
        for j in range(i, n_t):
            v2 = list(v)
            v2[j] += 1
            add_pat(tuple(v2))

    frontier = list(patterns)
    for _depth in range(8):
        if len(patterns) >= max_patterns or time.process_time() - t_start >= init_budget_s:
            break
        candidates = []
        for vec in frontier:
            if pat_oracle.vec_cx(vec) >= ALPHA + 10:
                continue
            for ti in range(n_t):
                if vec[ti] + 1 > max_counts[ti]:
                    continue
                nxt = list(vec)
                nxt[ti] += 1
                nxt_t = tuple(nxt)
                if nxt_t in seen or pat_oracle.vec_cx(nxt_t) > ALPHA + 35:
                    continue
                lb_b = pat_oracle.vec_basic_lb(nxt_t)
                eff = pat_oracle.vec_wt(nxt_t) / max(1, 2 * lb_b)
                candidates.append((-eff, lb_b, nxt_t))
        candidates.sort()
        new_frontier = []
        for _, _, nxt_t in candidates[:25]:
            if time.process_time() - t_start >= init_budget_s:
                break
            if add_pat(nxt_t):
                pat_oracle.trap_fg(nxt_t)
                new_frontier.append(nxt_t)
            if len(patterns) >= max_patterns:
                break
        if len(candidates) > 25 and len(patterns) < max_patterns:
            for _, _, nxt_t in rng.sample(candidates[25:], min(10, len(candidates) - 25)):
                if time.process_time() - t_start >= init_budget_s:
                    break
                if add_pat(nxt_t):
                    pat_oracle.trap_fg(nxt_t)
                    new_frontier.append(nxt_t)
        frontier = new_frontier
        if not frontier:
            break

    for p in patterns:
        if time.process_time() - t_start >= init_budget_s:
            break
        pat_oracle.trap_fg(p)
    return patterns


def _fast_dual_window_rollout(rem_jobs: list[str], case: dict, pat_oracle: TypePatternOracle,
                              fg_oracle: FullGateCostOracle, pool: TypeColumnPool,
                              pi_types: np.ndarray, mode: str, rng: random.Random,
                              use_duals: bool = True, max_w: int = 10,
                              return_batches: bool = False):
    """Fast O(1)-tail dual-guided window rollout over rem_jobs."""
    job_by_id = case["job_by_id"]
    type_idx = pat_oracle.type_idx
    if mode == "queue_order":
        rem = list(rem_jobs)
    elif mode == "dual_density":
        rem = sorted(
            rem_jobs,
            key=lambda j: (-(float(pi_types[type_idx[job_by_id[j]["name"]]]) / max(1, fg_oracle.wt[j])),
                           -fg_oracle.cp[j], j),
        )
    elif mode == "dual_surplus":
        rem = sorted(
            rem_jobs,
            key=lambda j: (-(float(pi_types[type_idx[job_by_id[j]["name"]]]) - 0.25 * fg_oracle.wt[j]),
                           -fg_oracle.cp[j], j),
        )
    elif mode == "cp_first":
        rem = sorted(
            rem_jobs,
            key=lambda j: (-fg_oracle.cp[j], -float(pi_types[type_idx[job_by_id[j]["name"]]]), j),
        )
    elif mode == "lpt_perturbed":
        bucket = 10 * ((int(rng.random() * 5)) + 1)
        ties = {j: rng.random() for j in rem_jobs}
        rem = sorted(rem_jobs, key=lambda j: (-(fg_oracle.singleton_cost(j) // bucket), ties[j]))
        # Directly form alpha-crossing groups in perturbed LPT order & refine
        grps = alpha_groups_in_queue_order(rem, case)
        assns, costs = assign_groups(grps, fg_oracle, local=True, exact_limit=6, rounds=2)
        added_cnt = 0
        built_batches = [] if return_batches else None
        for bi, (g, a, c_b) in enumerate(zip(grps, assns, costs)):
            is_t = (bi == len(grps) - 1)
            if pool.add_job_batch(g, a, c_b, is_terminal=is_t):
                added_cnt += 1
            if return_batches:
                built_batches.append((list(g), a, c_b, is_t))
        return (added_cnt, built_batches) if return_batches else added_cnt
    else:
        rem = sorted(rem_jobs, key=lambda j: (-fg_oracle.singleton_cost(j) + rng.uniform(-8, 8), j))

    # Maintain O(1) remaining work, dual sum, and type counts
    rem_wt = sum(fg_oracle.wt[j] for j in rem)
    rem_w1 = sum(fg_oracle.w1[j] for j in rem)
    rem_w2 = sum(fg_oracle.w2[j] for j in rem)
    rem_dual = sum(float(pi_types[type_idx[job_by_id[j]["name"]]]) for j in rem)
    rem_cp_counts = [0] * pat_oracle.n_types
    for j in rem:
        rem_cp_counts[type_idx[job_by_id[j]["name"]]] += 1

    added_cnt = 0
    built_batches = [] if return_batches else None
    while rem:
        tot = cx_count(case, rem)
        if tot < ALPHA or (tot - max(int(job_by_id[j]["cx"]) for j in rem)) < ALPHA:
            base = greedy_split(rem, fg_oracle)
            assn, cost = improve_assignment(rem, fg_oracle, base, exact_limit=6, rounds=2)
            if pool.add_job_batch(rem, assn, cost, is_terminal=True):
                added_cnt += 1
            if return_batches:
                built_batches.append((list(rem), assn, cost, True))
            break

        w = min(adaptive_window(rem, case), max_w, len(rem))
        pool_w = rem[:w]
        if cx_count(case, pool_w) < ALPHA:
            grp, gs = [], 0
            for j in rem:
                grp.append(j)
                gs += int(job_by_id[j]["cx"])
                if gs >= ALPHA:
                    break
            base = greedy_split(grp, fg_oracle)
            assn, cost = improve_assignment(grp, fg_oracle, base, exact_limit=6, rounds=2)
            if pool.add_job_batch(grp, assn, cost, is_terminal=False):
                added_cnt += 1
            if return_batches:
                built_batches.append((list(grp), assn, cost, False))
            gset = set(grp)
            for j in grp:
                ti = type_idx[job_by_id[j]["name"]]
                rem_wt -= fg_oracle.wt[j]
                rem_w1 -= fg_oracle.w1[j]
                rem_w2 -= fg_oracle.w2[j]
                rem_dual -= float(pi_types[ti])
                rem_cp_counts[ti] -= 1
            rem = [j for j in rem if j not in gset]
            continue

        # Precompute bitmask subset tables for pool_w in O(2^w)
        n_sub = 1 << w
        w_cx = [int(job_by_id[j]["cx"]) for j in pool_w]
        w_wt = [fg_oracle.wt[j] for j in pool_w]
        w_w1 = [fg_oracle.w1[j] for j in pool_w]
        w_w2 = [fg_oracle.w2[j] for j in pool_w]
        w_ti = [type_idx[job_by_id[j]["name"]] for j in pool_w]
        w_du = [float(pi_types[ti]) for ti in w_ti]

        sum_cx = [0] * n_sub
        max_cx = [0] * n_sub
        sum_wt = [0] * n_sub
        sum_w1 = [0] * n_sub
        sum_w2 = [0] * n_sub
        sum_du = [0.0] * n_sub
        cnt_sub = [0] * n_sub
        for mask in range(1, n_sub):
            lsb = mask & -mask
            b = lsb.bit_length() - 1
            prev = mask ^ lsb
            sum_cx[mask] = sum_cx[prev] + w_cx[b]
            max_cx[mask] = max(max_cx[prev], w_cx[b])
            sum_wt[mask] = sum_wt[prev] + w_wt[b]
            sum_w1[mask] = sum_w1[prev] + w_w1[b]
            sum_w2[mask] = sum_w2[prev] + w_w2[b]
            sum_du[mask] = sum_du[prev] + w_du[b]
            cnt_sub[mask] = cnt_sub[prev] + 1

        max_rem_cp_approx = max((pat_oracle.type_cp[ti] for ti in range(pat_oracle.n_types) if rem_cp_counts[ti] > 0), default=0)

        cands = []
        for mask in range(1, n_sub):
            scx = sum_cx[mask]
            if scx < ALPHA or scx - max_cx[mask] >= ALPHA:
                continue
            ids = [pool_w[i] for i in range(w) if (mask >> i) & 1]
            if fg_oracle.resource == "serial":
                r_wlb = (rem_wt - sum_wt[mask] + 1) // 2
            elif fg_oracle.resource == "split":
                r_wlb = max((rem_w1 - sum_w1[mask] + 3) // 4, (rem_w2 - sum_w2[mask] + 3) // 4)
            else:
                r_wlb = (rem_wt - sum_wt[mask] + 3) // 4
            rest_lb = max(r_wlb, max_rem_cp_approx)
            if use_duals and mode in ("dual_density", "dual_surplus"):
                tail_est = max(float(rest_lb), rem_dual - sum_du[mask])
            else:
                tail_est = float(rest_lb)
            proxy = fg_oracle.proxy_lpt_cost(ids)
            cands.append((proxy + tail_est, abs(scx - ALPHA), cnt_sub[mask], mask, ids))
        cands.sort(key=lambda x: (x[0], x[1], x[2]))

        best_score = math.inf
        best_grp = None
        best_assn = None
        for _, _, _, mask, ids in cands[:8]:
            base = greedy_split(ids, fg_oracle)
            assn, b_ms = improve_assignment(ids, fg_oracle, base, exact_limit=6, rounds=2)
            id_set = set(ids)
            rest_cp = max((fg_oracle.cp[j] for j in rem if j not in id_set), default=0)
            if fg_oracle.resource == "serial":
                r_wlb = (rem_wt - sum_wt[mask] + 1) // 2
            elif fg_oracle.resource == "split":
                r_wlb = max((rem_w1 - sum_w1[mask] + 3) // 4, (rem_w2 - sum_w2[mask] + 3) // 4)
            else:
                r_wlb = (rem_wt - sum_wt[mask] + 3) // 4
            rest_lb = max(r_wlb, rest_cp)
            if use_duals and mode in ("dual_density", "dual_surplus"):
                tail_est = max(float(rest_lb), rem_dual - sum_du[mask])
            else:
                tail_est = float(rest_lb)
            sc = b_ms + tail_est
            if sc < best_score:
                best_score = sc
                best_grp = ids
                best_assn = assn

        if best_grp is None:
            break
        cost_b = fg_oracle.split_cost(best_grp, best_assn)
        if pool.add_job_batch(best_grp, best_assn, cost_b, is_terminal=False):
            added_cnt += 1
        if return_batches:
            built_batches.append((list(best_grp), best_assn, cost_b, False))
        gset = set(best_grp)
        for j in best_grp:
            ti = type_idx[job_by_id[j]["name"]]
            rem_wt -= fg_oracle.wt[j]
            rem_w1 -= fg_oracle.w1[j]
            rem_w2 -= fg_oracle.w2[j]
            rem_dual -= float(pi_types[ti])
            rem_cp_counts[ti] -= 1
        rem = [j for j in rem if j not in gset]
    return (added_cnt, built_batches) if return_batches else added_cnt


def run_servicepack_dual(case: dict, lib: BenchmarkLibrary, resource: str = "shared",
                         cpu_budget_s: float = 5.0,
                         variant: str = "Dual-Cuts",
                         seed: int = 2026) -> dict:
    """Run ServicePack-K-Dual (SR-DGC) or controlled ablation variant."""
    t0 = time.process_time()
    rng = random.Random(seed)
    use_dtre = variant in ("Dual-DTRE", "Dual-Cuts", "DTRE-NoDual")
    use_conflicts = variant == "Dual-Cuts"
    use_duals = variant in ("CG-Basic", "Dual-DTRE", "Dual-Cuts")

    fg_oracle = FullGateCostOracle(case, lib, resource=resource)
    pat_oracle = TypePatternOracle(case, lib, resource=resource,
                                   use_dtre=use_dtre, use_conflicts=use_conflicts)

    # 1. Start strictly from FG-B3 initial valid incumbent
    incumbent = run_fg_b3(case, lib, resource=resource, oracle=fg_oracle)
    best_cost = incumbent["fullgate_makespan"]

    pool = TypeColumnPool(pat_oracle)
    n_t = pat_oracle.n_types
    trap_patterns: set[tuple[int, ...]] = set()

    def register_schedule_to_pool(sched: dict):
        for bi, b in enumerate(sched["batches"]):
            is_term = (bi == len(sched["batches"]) - 1) and not b.get("cutoff_after", False)
            jobs = list(b["jobs"])
            assn = {p["circuit_id"]: int(p["trap"]) for p in b["placements"]}
            v0 = pat_oracle.ids_to_vec([j for j in jobs if assn[j] == 0])
            v1 = pat_oracle.ids_to_vec([j for j in jobs if assn[j] == 1])
            trap_patterns.add(v0); trap_patterns.add(v1)
            pool.add_job_batch(jobs, assn, b["fullgate_makespan"], is_terminal=is_term)

    register_schedule_to_pool(incumbent)

    init_budget = min(0.4, cpu_budget_s * 0.10)
    init_pats = _build_initial_trap_patterns(
        pat_oracle, t_start=t0, init_budget_s=(time.process_time() - t0) + init_budget,
        max_patterns=min(180, 50 + 14 * n_t), seed_rng=rng,
    )
    trap_patterns.update(init_pats)

    # Initial type-level stability center pi_hat from incumbent proportional work share
    pi_hat = np.zeros(n_t, dtype=float)
    type_sum_wt = np.zeros(n_t, dtype=float)
    for b in incumbent["batches"]:
        b_cost = float(b["fullgate_makespan"])
        tot_wt = max(1.0, sum(float(fg_oracle.wt[j]) for j in b["jobs"]))
        for j in b["jobs"]:
            ti = pat_oracle.type_idx[case["job_by_id"][j]["name"]]
            pi_hat[ti] += b_cost * float(fg_oracle.wt[j]) / tot_wt
            type_sum_wt[ti] += 1.0
    for ti in range(n_t):
        if type_sum_wt[ti] > 0:
            pi_hat[ti] /= type_sum_wt[ti]

    job_ids = [j["id"] for j in case["queue"]]
    lp_history = []
    outer_iter = 0
    stagnant = 0

    while time.process_time() - t0 < cpu_budget_s * 0.92:
        outer_iter += 1
        if use_duals:
            pi_lp, mu_lp, lp_obj, _ = pool.solve_lp()
            if pi_lp is None:
                break
            lp_history.append(lp_obj)
            beta = 0.0 if (outer_iter % 2 == 1) else 0.35
            pi_stab = beta * pi_hat + (1.0 - beta) * pi_lp
            pi_hat = 0.5 * pi_hat + 0.5 * pi_lp
        else:
            pi_lp = pi_hat.copy()
            pi_stab = pi_hat.copy()
            mu_lp = 0.0
            lp_obj = float(best_cost)

        added_cols = 0

        if variant == "Global-Recomb-NoDual":
            for attempt in range(4):
                if time.process_time() - t0 >= cpu_budget_s * 0.78:
                    break
                ties = {j: rng.random() for j in job_ids}
                bucket = 10 * (attempt + 1)
                order = sorted(job_ids, key=lambda j: (-(fg_oracle.singleton_cost(j) // bucket), ties[j]))
                grps = alpha_groups_in_queue_order(order, case)
                assns, _ = assign_groups(grps, fg_oracle, local=True, exact_limit=6, rounds=2)
                for bi, (g, a) in enumerate(zip(grps, assns)):
                    cost_b = fg_oracle.split_cost(g, a)
                    if pool.add_job_batch(g, a, cost_b, is_terminal=(bi == len(grps) - 1)):
                        added_cols += 1
        else:
            # A) Horizon-Targeted Beam Pricing (fast, synthesizes complementary Trap-1 partners)
            if use_dtre and time.process_time() - t0 < cpu_budget_s * 0.55:
                anchors = []
                for p in trap_patterns:
                    if sum(p) == 0:
                        continue
                    c_p = pat_oracle.trap_fg(p)
                    d_p = float(sum(pi_stab[ti] * p[ti] for ti in range(n_t)))
                    anchors.append((d_p - c_p, c_p, p))
                anchors.sort(reverse=True)
                anchor_vecs = [x[2] for x in anchors[:4]]
                for ti in range(n_t):
                    sv = tuple(1 if j == ti else 0 for j in range(n_t))
                    if sv not in anchor_vecs:
                        anchor_vecs.append(sv)
                for p0 in anchor_vecs[:min(6, len(anchor_vecs))]:
                    if time.process_time() - t0 >= cpu_budget_s * 0.55:
                        break
                    c0 = pat_oracle.trap_fg(p0)
                    partners = _beam_price_partners(
                        pat_oracle, p0, c0, pi_stab,
                        dual_weight=(1.0 if use_duals else 0.0), beam_w=10,
                    )
                    trap_patterns.update(partners)

            # B) Two-Trap Pattern Pairing Pricing in Type Space
            pat_list = [p for p in trap_patterns if sum(p) > 0]
            scored_pats = []
            for p in pat_list:
                c_p = pat_oracle.trap_fg(p)
                lb_d = pat_oracle.dtre_cache[p][0] if p in pat_oracle.dtre_cache else pat_oracle.vec_basic_lb(p)
                d_p = float(sum(pi_stab[ti] * p[ti] for ti in range(n_t)))
                scored_pats.append((d_p - c_p, d_p, c_p, lb_d, p))
            scored_pats.sort(reverse=True)
            top_a = scored_pats[:65]
            by_eff = sorted(scored_pats, key=lambda x: (-pat_oracle.vec_efficiency(x[4]), -x[0]))[:35]
            partner_pool = list({id(x): x for x in (top_a + by_eff)}.values())

            neg_rc = []
            max_cnt = pat_oracle.type_counts
            for _, d0, c0, lb0, p0 in top_a:
                for _, d1, c1, lb1, p1 in partner_pool:
                    comb = tuple(p0[i] + p1[i] for i in range(n_t))
                    if any(comb[i] > max_cnt[i] for i in range(n_t)):
                        continue
                    if use_dtre:
                        rc_lb = max(lb0, lb1) - (d0 + d1)
                        if rc_lb >= 10.0 and not pat_oracle.vec_terminal_valid(comb):
                            pat_oracle.dtre_prunes += 1
                            continue
                    c_b = c0 if c0 >= c1 else c1
                    if pat_oracle.vec_crossing_valid(comb):
                        rc = c_b - (d0 + d1)
                        if rc < 8.0:
                            neg_rc.append((rc, False, p0, p1, c_b, max(lb0, lb1)))
                    if pat_oracle.vec_terminal_valid(comb):
                        rc_t = c_b - (d0 + d1) - mu_lp
                        if rc_t < 8.0:
                            neg_rc.append((rc_t, True, p0, p1, c_b, max(lb0, lb1)))

            neg_rc.sort(key=lambda x: x[0])
            for rc, is_term, p0, p1, c_b, lb_b in neg_rc[:80]:
                if pool.add(p0, p1, is_term, c_b, lb_b):
                    added_cols += 1
                # Complement terminal completion: if type_counts - k*comb is terminal_valid,
                # evaluate its optimal Trap split and register it so Integer Master can pair them!
                if not is_term:
                    comb = tuple(p0[i] + p1[i] for i in range(n_t))
                    ub_k = min(max_cnt[i] // comb[i] for i in range(n_t) if comb[i] > 0)
                    rem_v = tuple(max_cnt[i] - ub_k * comb[i] for i in range(n_t))
                    if sum(rem_v) > 0 and pat_oracle.vec_terminal_valid(rem_v):
                        if (rem_v, True) not in pool._seen:
                            r_ids = list(pat_oracle._vec_to_ids(rem_v))
                            r_base = greedy_split(r_ids, fg_oracle)
                            r_assn, r_cost = improve_assignment(r_ids, fg_oracle, r_base, exact_limit=6, rounds=2)
                            if pool.add_job_batch(r_ids, r_assn, r_cost, is_terminal=True):
                                added_cols += 1

            # C) Fast Dual-Guided Rollouts (and directly capture improved complete rollouts!)
            if time.process_time() - t0 < cpu_budget_s * 0.80:
                modes = (
                    ("queue_order", "lpt_perturbed", "dual_density", "dual_surplus", "cp_first", "lpt_perturbed")
                    if use_duals else ("queue_order", "lpt_perturbed", "cp_first", "perturbed")
                )
                mode = modes[(outer_iter - 1) % len(modes)]
                max_w = 11 if (outer_iter == 1 and mode == "queue_order") else 8
                add_r, built_r = _fast_dual_window_rollout(
                    job_ids, case, pat_oracle, fg_oracle, pool, pi_lp, mode, rng,
                    use_duals=use_duals, max_w=max_w, return_batches=True,
                )
                added_cols += add_r
                roll_cost = sum(x[2] for x in built_r)
                if roll_cost < best_cost:
                    # Polish directly with refine_adjacent and update incumbent!
                    r_groups = [x[0] for x in built_r]
                    if time.process_time() - t0 < cpu_budget_s * 0.85:
                        r_groups, _ = refine_adjacent(r_groups, case, fg_oracle, move_budget=2)
                    r_assns, r_costs = assign_groups(r_groups, fg_oracle, local=True, exact_limit=6, rounds=2)
                    mults_r = []
                    for bi_r, (rg, ra, rc) in enumerate(zip(r_groups, r_assns, r_costs)):
                        is_t = (bi_r == len(r_groups) - 1)
                        pool.add_job_batch(rg, ra, rc, is_terminal=is_t)
                        key_r = (pat_oracle.ids_to_vec(rg), is_t)
                        mults_r.append((pool.columns[pool._seen[key_r]], 1))
                    if sum(r_costs) < best_cost:
                        r_sched = _instantiate_from_type_solution(
                            mults_r, pat_oracle, case, lib, resource,
                            time.process_time() - t0, variant,
                        )
                        val = independent_validate_schedule(case, r_sched, lib, resource=resource)
                        assert val["makespan"] == r_sched["fullgate_makespan"]
                        if r_sched["fullgate_makespan"] < best_cost:
                            incumbent = r_sched
                            best_cost = r_sched["fullgate_makespan"]

                # Multi-batch LNS (destroy 2 or 3 critical/imbalanced batches of incumbent)
                cur_batches = incumbent["batches"]
                if len(cur_batches) >= 2 and time.process_time() - t0 < cpu_budget_s * 0.82:
                    batch_gaps = []
                    for bi, b in enumerate(cur_batches):
                        wt_b = sum(fg_oracle.wt[j] for j in b["jobs"])
                        gap = b["fullgate_makespan"] - max((wt_b + 3) // 4, max(fg_oracle.cp[j] for j in b["jobs"]))
                        batch_gaps.append((gap, bi))
                    batch_gaps.sort(reverse=True)
                    n_lns = 1 if len(job_ids) >= 150 else 2
                    for trial in range(min(n_lns, len(cur_batches))):
                        if time.process_time() - t0 >= cpu_budget_s * 0.84:
                            break
                        b_anchor = batch_gaps[trial % len(batch_gaps)][1]
                        others = [bi for bi in range(len(cur_batches)) if bi != b_anchor]
                        pick_k = min(2 if len(cur_batches) >= 3 and trial == 0 else 1, len(others))
                        picked = [b_anchor] + rng.sample(others, pick_k)
                        sub_jobs = [j for bi in picked for j in cur_batches[bi]["jobs"]]
                        sub_mode = ("dual_density" if trial % 2 == 0 else "dual_surplus") if use_duals else "cp_first"
                        added_cols += _fast_dual_window_rollout(
                            sub_jobs, case, pat_oracle, fg_oracle, pool, pi_lp, sub_mode, rng,
                            use_duals=use_duals, max_w=8,
                        )

        # --- INTEGER MASTER PHASE (in O(ms) Type Space!) ---
        rem_t = max(0.10, cpu_budget_s - (time.process_time() - t0))
        inc_keys = {
            (pat_oracle.ids_to_vec(b["jobs"]), (bi == len(incumbent["batches"]) - 1) and not b.get("cutoff_after", False))
            for bi, b in enumerate(incumbent["batches"])
        }
        chosen_mults, cand_cost = pool.solve_integer(
            time_limit_s=min(0.6, rem_t), upper_bound=best_cost,
            pi_lp=pi_lp, mu_lp=mu_lp, keep_keys=inc_keys,
        )
        improved = False
        if chosen_mults is not None and cand_cost is not None and cand_cost < best_cost:
            cand_sched = _instantiate_from_type_solution(
                chosen_mults, pat_oracle, case, lib, resource,
                time.process_time() - t0, variant,
                details={"outer_iter": outer_iter, "pool_size": len(pool.columns)},
            )
            val = independent_validate_schedule(case, cand_sched, lib, resource=resource)
            assert val["makespan"] == cand_sched["fullgate_makespan"]
            if cand_sched["fullgate_makespan"] < best_cost:
                incumbent = cand_sched
                best_cost = cand_sched["fullgate_makespan"]
                improved = True
                # Polish new integer incumbent with adjacent batch refinement & re-register
                if time.process_time() - t0 < cpu_budget_s * 0.90:
                    r_groups, _ = refine_adjacent(
                        [list(b["jobs"]) for b in incumbent["batches"]], case, fg_oracle, move_budget=2
                    )
                    r_assns, _ = assign_groups(r_groups, fg_oracle, local=True, exact_limit=6, rounds=2)
                    r_cost = 0
                    for bi_r, (rg, ra) in enumerate(zip(r_groups, r_assns)):
                        cb = fg_oracle.split_cost(rg, ra)
                        r_cost += cb
                        pool.add_job_batch(rg, ra, cb, is_terminal=(bi_r == len(r_groups) - 1))
                    if r_cost < best_cost:
                        r_sched = _instantiate_from_type_solution(
                            [(pool.columns[pool._seen[(pat_oracle.ids_to_vec(rg), bi_r == len(r_groups) - 1)]], 1)
                             for bi_r, rg in enumerate(r_groups)],
                            pat_oracle, case, lib, resource, time.process_time() - t0, variant,
                        )
                        r_val = independent_validate_schedule(case, r_sched, lib, resource=resource)
                        assert r_val["makespan"] == r_sched["fullgate_makespan"]
                        if r_sched["fullgate_makespan"] < best_cost:
                            incumbent = r_sched
                            best_cost = r_sched["fullgate_makespan"]

        if not improved and added_cols == 0:
            stagnant += 1
            if stagnant >= 3:
                break
        else:
            stagnant = 0

    incumbent["method"] = variant
    incumbent["algorithm_cpu_s"] = time.process_time() - t0
    incumbent["detail"] = {
        **(incumbent.get("detail") or {}),
        "outer_iters": outer_iter,
        "pool_size": len(pool.columns),
        "fg_pattern_evals": pat_oracle.fg_calls,
        "dtre_evals": pat_oracle.dtre_calls,
        "dtre_prunes": pat_oracle.dtre_prunes,
        "conflict_prunes": pat_oracle.conflict_prunes,
        "conflicts_learned": len(pat_oracle.conflicts),
        "lp_history": lp_history,
    }
    return incumbent
