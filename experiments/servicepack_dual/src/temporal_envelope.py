"""DTRE (DAG Temporal Resource Envelope) & HTC (Higher-order Temporal Complementarity).

Vectorized NumPy implementation of closed-form Energetic Reasoning (Baptiste &
Le Pape) on Full-Gate DAGs with strict Skyline reused-ion lifetime barriers, plus
Quantum-specific Tenant-Lifetime Prefix/Suffix Energetic Propagation (LP-DTRE).
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from fullgate_model import CAPACITY, BenchmarkLibrary, build_fullgate_graph, pack_single_trap_skyline


def _prepare_trap_dag(placements_trap: list[dict], lib: BenchmarkLibrary, case: dict,
                      resource: str = "shared") -> dict:
    if not placements_trap:
        return {"empty": True, "lb_basic": 0}

    tau, ion_masks, preds, traps, res_kinds, reuse_pairs, ids_by_tenant = build_fullgate_graph(
        placements_trap, lib, case
    )
    n = len(tau)
    succ: list[list[int]] = [[] for _ in range(n)]
    deg = [0] * n
    for i, ps in enumerate(preds):
        deg[i] = len(ps)
        for p in ps:
            succ[p].append(i)
    topo = [i for i in range(n) if deg[i] == 0]
    tmp = deg.copy()
    for u in topo:
        for v in succ[u]:
            tmp[v] -= 1
            if tmp[v] == 0:
                topo.append(v)
    assert len(topo) == n

    es = [0] * n
    for u in topo:
        es[u] = max((es[p] + tau[p] for p in preds[u]), default=0)
    cp_len = max((es[i] + tau[i] for i in range(n)), default=0)
    ls0 = [0] * n
    for u in reversed(topo):
        if not succ[u]:
            ls0[u] = -tau[u]
        else:
            ls0[u] = min(ls0[v] - tau[u] for v in succ[u])

    cap = 1 if resource == "serial" else 2
    if resource == "split":
        w1 = sum(tau[i] for i in range(n) if res_kinds[i] == 0)
        w2 = sum(tau[i] for i in range(n) if res_kinds[i] == 1)
        work_lb = max((w1 + cap - 1) // cap, (w2 + cap - 1) // cap)
    else:
        work_lb = (sum(tau) + cap - 1) // cap
    lb_basic = max(cp_len, work_lb)

    pos_idx = [i for i in range(n) if tau[i] > 0]
    return {
        "empty": False,
        "n": n,
        "tau": tau,
        "preds": preds,
        "succ": succ,
        "topo": topo,
        "res_kinds": res_kinds,
        "es": es,
        "ls0": ls0,
        "cp_len": cp_len,
        "work_lb": work_lb,
        "lb_basic": lb_basic,
        "cap": cap,
        "resource": resource,
        "pos_idx": pos_idx,
        "reuse_pairs": reuse_pairs,
        "ids_by_tenant": ids_by_tenant,
        "placements": placements_trap,
    }


def _check_dtre_horizon(dag: dict, H: int, es_override: list[int] | None = None,
                        ls0_override: list[int] | None = None) -> tuple[bool, float, tuple[int, int, int] | None]:
    """Vectorized Energetic Reasoning capacity check across canonical windows at horizon H."""
    if dag["empty"]:
        return True, 0.0, None
    if H < dag["lb_basic"]:
        return False, 2.0, (0, 0, max(1, H))

    es = dag["es"] if es_override is None else es_override
    ls0 = dag["ls0"] if ls0_override is None else ls0_override
    tau = dag["tau"]
    res_kinds = dag["res_kinds"]
    cap = dag["cap"]
    resource = dag["resource"]
    pos_idx = dag["pos_idx"]

    ls = [ls0[i] + H for i in range(dag["n"])]
    for i in pos_idx:
        if es[i] > ls[i]:
            return False, 2.0, (0, es[i], es[i] + tau[i])

    # Collect canonical endpoints
    pts_set = {0, H}
    for i in pos_idx:
        e_i = es[i]
        l_i = ls[i]
        d_i = tau[i]
        pts_set.add(e_i)
        pts_set.add(e_i + d_i)
        pts_set.add(l_i)
        pts_set.add(l_i + d_i)
    pts = sorted(p for p in pts_set if 0 <= p <= H)
    if len(pts) > 48:
        step = max(1, len(pts) // 44)
        pts = sorted({pts[0], pts[-1], *pts[::step]})

    pts_arr = np.asarray(pts, dtype=np.int32)
    n_pts = len(pts_arr)
    # Build all (a, b) pairs with a < b
    idx_a, idx_b = np.triu_indices(n_pts, k=1)
    a_col = pts_arr[idx_a][:, None]  # (K, 1)
    b_col = pts_arr[idx_b][:, None]  # (K, 1)
    len_col = b_col - a_col          # (K, 1)
    limits = (cap * len_col[:, 0]).astype(np.float64)

    r_groups = (0, 1) if resource == "split" else (0,)
    max_rho = 0.0
    worst = None

    for rg in r_groups:
        sel = [i for i in pos_idx if (res_kinds[i] == rg if resource == "split" else True)]
        if not sel:
            continue
        e_arr = np.asarray([es[i] for i in sel], dtype=np.int32)[None, :]
        l_arr = np.asarray([ls[i] for i in sel], dtype=np.int32)[None, :]
        d_arr = np.asarray([tau[i] for i in sel], dtype=np.int32)[None, :]
        ed_arr = e_arr + d_arr

        # Closed-form overlap: max(0, min(b-a, d, es+d-a, b-ls))
        ov = np.minimum(np.minimum(len_col, d_arr), np.minimum(ed_arr - a_col, b_col - l_arr))
        np.maximum(ov, 0, out=ov)
        energies = ov.sum(axis=1)
        rhos = energies / limits
        peak_idx = int(np.argmax(rhos))
        rho = float(rhos[peak_idx])
        if rho > max_rho:
            max_rho = rho
            worst = (rg, int(pts_arr[idx_a[peak_idx]]), int(pts_arr[idx_b[peak_idx]]))
        if rho > 1.0 + 1e-12:
            return False, rho, worst

    return True, max_rho, worst


def compute_dtre_bound(placements_trap: list[dict], lib: BenchmarkLibrary, case: dict,
                       resource: str = "shared", lifetime_propagate: bool = True,
                       ub_hint: int | None = None) -> dict:
    """Compute DTRE lower bound on a single Trap's fixed placement."""
    dag = _prepare_trap_dag(placements_trap, lib, case, resource=resource)
    if dag["empty"]:
        return {"lb_basic": 0, "lb_dtre": 0, "lb_plain_dtre": 0, "max_rho": 0.0, "worst_window": None}

    lb_basic = dag["lb_basic"]
    if ub_hint is not None and ub_hint <= lb_basic:
        return {"lb_basic": lb_basic, "lb_plain_dtre": lb_basic, "lb_dtre": lb_basic, "max_rho": 1.0, "worst_window": None}

    es_prop = dag["es"]
    ls0_prop = dag["ls0"]
    max_work_ub = max(lb_basic, sum(dag["tau"]))
    ub = max_work_ub
    if ub_hint is not None and ub_hint < max_work_ub:
        ok_hint, _, _ = _check_dtre_horizon(dag, ub_hint)
        if ok_hint:
            ub = ub_hint

    ok_lb, _, _ = _check_dtre_horizon(dag, lb_basic)
    if ok_lb:
        lb_plain = lb_basic
    else:
        lo, hi = lb_basic, ub
        while lo < hi:
            mid = (lo + hi) // 2
            ok, _, _ = _check_dtre_horizon(dag, mid)
            if ok:
                hi = mid
            else:
                lo = mid + 1
        lb_plain = lo

    lb_final = lb_plain
    if lifetime_propagate and dag["reuse_pairs"] and lb_plain < max_work_ub and len(placements_trap) <= 10:
        t_preds: dict[str, set[str]] = defaultdict(set)
        t_succs: dict[str, set[str]] = defaultdict(set)
        tenants = [p["circuit_id"] for p in placements_trap]
        p_by_t = {p["circuit_id"]: p for p in placements_trap}
        for x, y in dag["reuse_pairs"]:
            t_preds[y].add(x)
            t_succs[x].add(y)

        anc: dict[str, set[str]] = {}
        desc: dict[str, set[str]] = {}

        def get_anc(t: str) -> set[str]:
            if t not in anc:
                s = set(t_preds[t])
                for p in list(s):
                    s.update(get_anc(p))
                anc[t] = s
            return anc[t]

        def get_desc(t: str) -> set[str]:
            if t not in desc:
                s = set(t_succs[t])
                for ch in list(s):
                    s.update(get_desc(ch))
                desc[t] = s
            return desc[t]

        for t in tenants:
            get_anc(t)
            get_desc(t)

        sub_lb_cache: dict[tuple[str, ...], int] = {}

        def sub_dtre(t_set: set[str]) -> int:
            if not t_set:
                return 0
            key = tuple(sorted(t_set))
            if key in sub_lb_cache:
                return sub_lb_cache[key]
            sub_ps = [p_by_t[t] for t in key]
            sub_res = compute_dtre_bound(sub_ps, lib, case, resource=resource, lifetime_propagate=False)
            val = sub_res["lb_dtre"]
            sub_lb_cache[key] = val
            return val

        es_tight = dag["es"].copy()
        ls0_tight = dag["ls0"].copy()
        ids_by_t = dag["ids_by_tenant"]
        for t in tenants:
            a_set = anc[t]
            if a_set:
                min_start_t = sub_dtre(a_set)
                for node_i in ids_by_t[t]:
                    if es_tight[node_i] < min_start_t:
                        es_tight[node_i] = min_start_t
            d_set = desc[t]
            if d_set:
                min_tail_t = sub_dtre(d_set)
                for node_i in ids_by_t[t]:
                    cand_ls0 = -min_tail_t - dag["tau"][node_i]
                    if cand_ls0 < ls0_tight[node_i]:
                        ls0_tight[node_i] = cand_ls0

        tau = dag["tau"]
        preds = dag["preds"]
        succ = dag["succ"]
        topo = dag["topo"]
        for u in topo:
            p_es = max((es_tight[p] + tau[p] for p in preds[u]), default=0)
            if p_es > es_tight[u]:
                es_tight[u] = p_es
        for u in reversed(topo):
            if succ[u]:
                s_ls0 = min(ls0_tight[v] - tau[u] for v in succ[u])
                if s_ls0 < ls0_tight[u]:
                    ls0_tight[u] = s_ls0

        cp_tight = max((es_tight[i] + tau[i] for i in range(dag["n"])), default=0)
        span_tight = max((es_tight[i] - ls0_tight[i] for i in range(dag["n"])), default=0)
        lb_start = max(lb_plain, cp_tight, span_tight)

        hi_lp = max_work_ub
        if ub_hint is not None and ub_hint < max_work_ub:
            ok_hint_lp, _, _ = _check_dtre_horizon(dag, ub_hint, es_override=es_tight, ls0_override=ls0_tight)
            if ok_hint_lp:
                hi_lp = ub_hint
        lo, hi = lb_start, max(lb_start, hi_lp)
        ok0, _, _ = _check_dtre_horizon(dag, lo, es_override=es_tight, ls0_override=ls0_tight)
        if not ok0:
            while lo < hi:
                mid = (lo + hi) // 2
                ok, _, _ = _check_dtre_horizon(dag, mid, es_override=es_tight, ls0_override=ls0_tight)
                if ok:
                    hi = mid
                else:
                    lo = mid + 1
        lb_final = lo
        es_prop, ls0_prop = es_tight, ls0_tight

    _, final_rho, worst_w = _check_dtre_horizon(dag, lb_final, es_override=es_prop, ls0_override=ls0_prop)
    return {
        "lb_basic": lb_basic,
        "lb_plain_dtre": lb_plain,
        "lb_dtre": lb_final,
        "max_rho": final_rho,
        "worst_window": worst_w,
    }


def dtre_feasible_at_horizon(ids: tuple[str, ...] | list[str], case: dict, lib: BenchmarkLibrary,
                             H: int, resource: str = "shared") -> bool:
    """Fast single-horizon feasibility check (no binary search) for Beam/Conflict pruning."""
    if not ids:
        return True
    ps = pack_single_trap_skyline(tuple(sorted(ids)), case, trap=0, capacity=CAPACITY)
    dag = _prepare_trap_dag(ps, lib, case, resource=resource)
    if dag["empty"]:
        return True
    if H < dag["lb_basic"]:
        return False
    ok, _, _ = _check_dtre_horizon(dag, H)
    return ok


def trap_dtre_bound(ids: tuple[str, ...] | list[str], case: dict, lib: BenchmarkLibrary,
                    resource: str = "shared", lifetime_propagate: bool = True) -> int:
    if not ids:
        return 0
    ps = pack_single_trap_skyline(tuple(sorted(ids)), case, trap=0, capacity=CAPACITY)
    return compute_dtre_bound(ps, lib, case, resource=resource, lifetime_propagate=lifetime_propagate)["lb_dtre"]


def htc_congestion_and_marginal(subset_ids: list[str], candidate_id: str, case: dict,
                                lib: BenchmarkLibrary, resource: str = "shared") -> dict:
    ps_before = pack_single_trap_skyline(tuple(sorted(subset_ids)), case, trap=0, capacity=CAPACITY)
    ps_after = pack_single_trap_skyline(tuple(sorted([*subset_ids, candidate_id])), case, trap=0, capacity=CAPACITY)
    b0 = compute_dtre_bound(ps_before, lib, case, resource=resource, lifetime_propagate=True)
    b1 = compute_dtre_bound(ps_after, lib, case, resource=resource, lifetime_propagate=True)
    return {
        "lb_before": b0["lb_dtre"],
        "lb_after": b1["lb_dtre"],
        "marginal_dtre": b1["lb_dtre"] - b0["lb_dtre"],
        "rho_after": b1["max_rho"],
    }
