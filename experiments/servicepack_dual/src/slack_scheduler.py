"""CSE (Cross-Tenant Slack Exchange) and Gate-Level Scheduling Variants.

Compares alternative gate-level priority rules and Lagrangian resource-price
coordination on fixed batches/placements:
- ListScheduler (remaining critical path, default)
- LeastSlackScheduler (least slack LS - ES at UB horizon)
- ResourceAwareScheduler (prioritizes high-demand 2Q / ion-bottleneck nodes)
- LagrangianSlackExchange (subgradient update of time-window resource prices
  lambda_{r,t} >= 0, generating priority adjustments and validating feasible recovery)
"""
from __future__ import annotations

import heapq

from fullgate_model import (
    BenchmarkLibrary,
    build_fullgate_graph,
    evaluate_fullgate_compact,
    evaluate_fullgate_with_order,
)


def _compute_dag_stats(placements: list[dict], lib: BenchmarkLibrary, case: dict):
    tau, ion_masks, preds, traps, res_kinds, reuse_pairs, ids_by_tenant = build_fullgate_graph(
        placements, lib, case
    )
    n = len(tau)
    if n == 0:
        return None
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
    es = [0] * n
    for u in topo:
        es[u] = max((es[p] + tau[p] for p in preds[u]), default=0)
    cp_len = max((es[i] + tau[i] for i in range(n)), default=0)
    ls = [0] * n
    for u in reversed(topo):
        ls[u] = (cp_len - tau[u]) if not succ[u] else min(ls[v] - tau[u] for v in succ[u])
    cp_rem = [cp_len - ls[i] for i in range(n)]
    slack = [ls[i] - es[i] for i in range(n)]
    return {
        "n": n, "tau": tau, "ion_masks": ion_masks, "preds": preds,
        "succ": succ, "traps": traps, "res_kinds": res_kinds,
        "es": es, "ls": ls, "cp_rem": cp_rem, "slack": slack,
    }


def schedule_gate_variants_for_batch(placements: list[dict], lib: BenchmarkLibrary,
                                     case: dict, resource: str = "shared") -> dict:
    """Run ListScheduler, LeastSlack, ResourceAware, and Lagrangian CSE on a batch."""
    base_ms, _, base_spans = evaluate_fullgate_compact(
        placements, lib, case, resource=resource, keep_spans=True
    )
    stats = _compute_dag_stats(placements, lib, case)
    if stats is None:
        return {
            "list": base_ms, "least_slack": base_ms,
            "resource_aware": base_ms, "cse_lagrangian": base_ms,
            "best_ms": base_ms, "best_spans": base_spans,
        }

    n = stats["n"]
    # Build integer rank priorities (smaller = higher priority)
    def rank_order(key_fn) -> list[int]:
        order = sorted(range(n), key=key_fn)
        prio = [0] * n
        for r, idx in enumerate(order):
            prio[idx] = r
        return prio

    # 1. Least-Slack priority: smaller (slack, -cp_rem, idx)
    p_ls = rank_order(lambda i: (stats["slack"][i], -stats["cp_rem"][i], i))
    ms_ls, spans_ls = evaluate_fullgate_with_order(placements, lib, case, p_ls, resource=resource)

    # 2. Resource-Aware priority: prioritize 2Q (rzz) & high ion-degree bottlenecks on CP
    ion_deg = [0] * 20
    for i in range(n):
        im = stats["ion_masks"][i]
        for q in range(20):
            if (im >> q) & 1:
                ion_deg[q] += stats["tau"][i]
    node_ion_load = [
        sum(ion_deg[q] for q in range(20) if (stats["ion_masks"][i] >> q) & 1)
        for i in range(n)
    ]
    p_ra = rank_order(lambda i: (-stats["cp_rem"][i] - (2 if stats["res_kinds"][i] == 1 else 0),
                                 -node_ion_load[i], i))
    ms_ra, spans_ra = evaluate_fullgate_with_order(placements, lib, case, p_ra, resource=resource)

    # 3. Lagrangian Slack Exchange (CSE):
    # Maintain time-window resource multipliers lambda[r, t] >= 0 measuring congestion
    # around overloaded intervals of the relaxed earliest-start demand profile,
    # then solve relaxed penalized priority and recover valid schedule via list decoding.
    best_ms = base_ms
    best_spans = base_spans
    for name_ms, sp in ((ms_ls, spans_ls), (ms_ra, spans_ra)):
        if name_ms < best_ms:
            best_ms = name_ms
            best_spans = sp

    cap = 1 if resource == "serial" else 2
    H = max(1, best_ms)
    # Initial resource prices from relaxed ES/LS demand minus capacity
    n_res = 4 if resource == "split" else 2
    lam = [[0.0] * (H + 2) for _ in range(n_res)]

    # Initialize relaxed demand on [es, es+tau) (infeasible relaxed subproblem solution!)
    cur_spans = base_spans
    for it in range(6):
        # Compute relaxed ES-based demand vs capacity to identify congestion intervals
        demand = [[0.0] * (H + 2) for _ in range(n_res)]
        for i in range(n):
            ti = stats["tau"][i]
            if ti == 0:
                continue
            rk = stats["traps"][i] * 2 + stats["res_kinds"][i] if resource == "split" else stats["traps"][i]
            # Relaxed subproblem places node i at best dual-penalized start in [es, ls]
            best_s = stats["es"][i]
            best_pen = 1e18
            s_hi = min(H - ti, stats["ls"][i])
            for s in range(stats["es"][i], max(stats["es"][i], s_hi) + 1):
                pen = sum(lam[rk][t] for t in range(s, s + ti))
                if pen < best_pen:
                    best_pen = pen
                    best_s = s
            for t in range(best_s, min(H + 1, best_s + ti)):
                demand[rk][t] += 1.0

        # Subgradient price update: lambda_{r,t}^{k+1} = [lambda_{r,t}^k + eta * (D_{r,t} - C_r)]_+
        eta = 0.5 / (it + 1)
        for rk in range(n_res):
            for t in range(H):
                lam[rk][t] = max(0.0, lam[rk][t] + eta * (demand[rk][t] - cap))

        # Recover legal schedule using price-adjusted remaining critical path + slack priority
        node_price = []
        for i in range(n):
            ti = stats["tau"][i]
            rk = stats["traps"][i] * 2 + stats["res_kinds"][i] if resource == "split" else stats["traps"][i]
            s0 = cur_spans[i][0]
            p_val = sum(lam[rk][t] for t in range(s0, min(H, s0 + ti)))
            node_price.append(p_val)

        p_cse = rank_order(lambda i: (-stats["cp_rem"][i] - node_price[i], stats["slack"][i], i))
        ms_cse, spans_cse = evaluate_fullgate_with_order(placements, lib, case, p_cse, resource=resource)
        cur_spans = spans_cse
        if ms_cse < best_ms:
            best_ms = ms_cse
            best_spans = spans_cse

    return {
        "list": base_ms,
        "least_slack": ms_ls,
        "resource_aware": ms_ra,
        "cse_lagrangian": best_ms,
        "best_ms": best_ms,
        "best_spans": best_spans,
    }


def improve_schedule_cse(case: dict, schedule: dict, lib: BenchmarkLibrary,
                         resource: str = "shared") -> tuple[dict, list[list[tuple[int, int]]]]:
    """Apply CSE gate-level scheduling across all batches of a legal schedule."""
    new_batches = []
    spans_by_batch = []
    total_fg = 0
    for b in schedule["batches"]:
        res = schedule_gate_variants_for_batch(b["placements"], lib, case, resource=resource)
        nb = dict(b)
        nb["fullgate_makespan"] = res["best_ms"]
        new_batches.append(nb)
        spans_by_batch.append(res["best_spans"])
        total_fg += res["best_ms"]
    out = dict(schedule)
    out["batches"] = new_batches
    out["fullgate_makespan"] = total_fg
    return out, spans_by_batch
