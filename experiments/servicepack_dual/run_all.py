#!/usr/bin/env python3
"""Complete reproducible experiment suite (E0-E7) for ServicePack-K-Dual."""
from __future__ import annotations

import argparse
import copy
import csv
import json
import math
import random
import statistics
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from baselines import (  # noqa: E402
    FullGateCostOracle,
    run_fg_a1,
    run_fg_a2,
    run_fg_a2_budgeted,
    run_fg_b0,
    run_fg_b1,
    run_fg_b2,
    run_fg_b3,
    run_fg_b3_multistart,
)
from dual_scheduler import run_servicepack_dual  # noqa: E402
from fullgate_model import (  # noqa: E402
    BenchmarkLibrary,
    evaluate_fullgate_compact,
    independent_validate_schedule,
    load_all_cases,
    pack_single_trap_skyline,
)
from oracle import (  # noqa: E402
    exact_trap_gate_schedule,
    oracle_joint,
    oracle_packing,
    oracle_schedule_for_schedule,
)
from slack_scheduler import improve_schedule_cse, schedule_gate_variants_for_batch  # noqa: E402
from temporal_envelope import compute_dtre_bound  # noqa: E402

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"


def write_csv(name: str, rows: list[dict]):
    if not rows:
        return
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / name
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def bootstrap_cluster_ci(items: list[tuple[str, float]], boots: int = 4000, seed: int = 82513) -> tuple[float, float]:
    """Seed-cluster paired bootstrap 95% CI."""
    by_seed = defaultdict(list)
    for s, val in items:
        by_seed[s].append(val)
    seeds = sorted(by_seed)
    if not seeds:
        return math.nan, math.nan
    rng = random.Random(seed)
    totals = [(sum(by_seed[s]), len(by_seed[s])) for s in seeds]
    draws = []
    for _ in range(boots):
        pick = rng.choices(totals, k=len(totals))
        draws.append(sum(x for x, _ in pick) / sum(n for _, n in pick))
    draws.sort()
    lo = draws[int(0.025 * (boots - 1))]
    hi = draws[int(0.975 * (boots - 1))]
    return lo, hi


def summarize_paired(rows: list[dict], baseline_col: str, proposed_col: str,
                     group_col: str | None = None) -> list[dict]:
    groups = defaultdict(list)
    for r in rows:
        g = r[group_col] if group_col else "all"
        groups[g].append(r)
    out = []
    for g, grp in sorted(groups.items(), key=lambda x: str(x[0])):
        rels = [(int(r[baseline_col]) - int(r[proposed_col])) / int(r[baseline_col]) for r in grp]
        abss = [int(r[baseline_col]) - int(r[proposed_col]) for r in grp]
        pairs = [(str(r["seed"]), rel) for r, rel in zip(grp, rels)]
        lo, hi = bootstrap_cluster_ci(pairs)
        out.append({
            "baseline": baseline_col,
            "proposed": proposed_col,
            "group_by": group_col or "all",
            "group_val": g,
            "queues": len(grp),
            "seed_clusters": len({str(r["seed"]) for r in grp}),
            "mean_pct": round(100.0 * statistics.mean(rels), 4),
            "median_pct": round(100.0 * statistics.median(rels), 4),
            "ci95_lo_pct": round(100.0 * lo, 4),
            "ci95_hi_pct": round(100.0 * hi, 4),
            "mean_abs_saved": round(statistics.mean(abss), 3),
            "wins": sum(x > 0 for x in rels),
            "ties": sum(x == 0 for x in rels),
            "losses": sum(x < 0 for x in rels),
        })
    return out


# ---------------- E0: Exact Oracles & CSE Headroom ----------------
def _prefix_case(case: dict, k: int) -> dict:
    c = copy.deepcopy(case)
    c["queue"] = c["queue"][:k]
    c["n"] = k
    c["job_by_id"] = {j["id"]: j for j in c["queue"]}
    return c


def _run_e0_prefix_one(task: tuple[int, dict]) -> dict:
    n_sub, orig = task
    lib = BenchmarkLibrary()
    sub = _prefix_case(orig, n_sub)
    b3 = run_fg_b3(sub, lib)
    a2 = run_fg_a2(sub, lib)
    dual = run_servicepack_dual(sub, lib, cpu_budget_s=2.0, variant="Dual-Cuts")
    e0_b = oracle_schedule_for_schedule(sub, b3, lib, time_limit_per_trap_s=2.0)
    e0_c = oracle_packing(sub, lib)
    independent_validate_schedule(sub, b3, lib, custom_spans_by_batch=e0_b["spans_by_batch"])
    independent_validate_schedule(sub, e0_c, lib)
    independent_validate_schedule(sub, dual, lib)

    e0_d_ub = e0_d_lb = None
    e0_d_st = "SKIPPED"
    if n_sub == 8:
        e0_d = oracle_joint(sub, lib, milp_time_limit_s=2.0, overall_time_limit_s=10.0)
        independent_validate_schedule(sub, e0_d, lib, custom_spans_by_batch=e0_d["spans_by_batch"])
        e0_d_ub, e0_d_lb, e0_d_st = e0_d["ub"], e0_d["lb"], e0_d["status"]

    t_b3 = b3["fullgate_makespan"]
    return {
        "case": orig["case"], "profile": orig["profile"], "n_prefix": n_sub,
        "fg_b3": t_b3, "fg_a2": a2["fullgate_makespan"], "dual": dual["fullgate_makespan"],
        "e0_b_sched_ub": e0_b["ub"], "e0_b_sched_lb": e0_b["lb"], "e0_b_status": e0_b["status"],
        "e0_c_pack_opt": e0_c["fullgate_makespan"], "e0_c_status": e0_c["status"],
        "e0_d_joint_ub": e0_d_ub, "e0_d_joint_lb": e0_d_lb, "e0_d_status": e0_d_st,
        "pack_ceiling_pct": round(100.0 * (t_b3 - e0_c["fullgate_makespan"]) / t_b3, 3),
        "dual_achieved_pct": round(100.0 * (t_b3 - dual["fullgate_makespan"]) / t_b3, 3),
    }


def _run_e0_cse_one(task: tuple[dict, str]) -> dict:
    c, res_mode = task
    lib = BenchmarkLibrary()
    b3 = run_fg_b3(c, lib, resource=res_mode)
    e0_b = oracle_schedule_for_schedule(c, b3, lib, resource=res_mode, time_limit_per_trap_s=1.0)
    independent_validate_schedule(c, b3, lib, resource=res_mode, custom_spans_by_batch=e0_b["spans_by_batch"])
    cse_sched, cse_spans = improve_schedule_cse(c, b3, lib, resource=res_mode)
    independent_validate_schedule(c, cse_sched, lib, resource=res_mode, custom_spans_by_batch=cse_spans)
    sums = {"list": 0, "least_slack": 0, "resource_aware": 0, "cse_lagrangian": 0}
    for b in b3["batches"]:
        vr = schedule_gate_variants_for_batch(b["placements"], lib, c, resource=res_mode)
        for k in sums:
            sums[k] += vr[k]
    return {
        "case": c["case"], "profile": c["profile"], "n": c["n"], "resource": res_mode,
        "fg_b3_list": b3["fullgate_makespan"],
        "least_slack": sums["least_slack"], "resource_aware": sums["resource_aware"],
        "cse_lagrangian": cse_sched["fullgate_makespan"],
        "oracle_sched_ub": e0_b["ub"], "oracle_sched_lb": e0_b["lb"],
        "oracle_sched_status": e0_b["status"],
        "oracle_sched_gap_pct": round(100.0 * (b3["fullgate_makespan"] - e0_b["ub"]) / b3["fullgate_makespan"], 4),
    }


def run_e0(workers: int = 16):
    print("[E0] Running exact Oracle decomposition & CSE gate-level checks...", flush=True)
    strat_cases = [c for c in load_all_cases(only_e2=True) if c["seed"] in (70008, 90008)]
    n20_cases = [c for c in strat_cases if c["n"] == 20]

    prefix_tasks = [(n_sub, orig) for n_sub in (8, 10, 12) for orig in n20_cases]
    cse_tasks = [(c, res_mode) for res_mode in ("shared", "split") for c in strat_cases]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        oracle_rows = list(pool.map(_run_e0_prefix_one, prefix_tasks))
        print(f"[E0] Prefix Oracles done ({len(oracle_rows)} rows).", flush=True)
        cse_rows = list(pool.map(_run_e0_cse_one, cse_tasks))
        print(f"[E0] CSE & Oracle-Schedule done ({len(cse_rows)} rows).", flush=True)

    write_csv("e0_oracle.csv", oracle_rows)
    write_csv("e0_cse_gate_variants.csv", cse_rows)


# ---------------- E1: DTRE Mechanism & Counterexample ----------------
def run_e1():
    print("[E1] Running DTRE tightness, correlation, and local-opt break verification...", flush=True)
    lib = BenchmarkLibrary()
    strat_cases = [c for c in load_all_cases(only_e2=True) if c["seed"] in (70008, 90008)]
    rows = []
    for c in strat_cases:
        if c["n"] not in (20, 50):
            continue
        q = [j["id"] for j in c["queue"]]
        for k in (2, 3, 4, 5, 6):
            for start in range(0, min(len(q) - k + 1, 8), 2):
                sub = tuple(sorted(q[start:start + k]))
                ps = pack_single_trap_skyline(sub, c, trap=0)
                fg, cp, _ = evaluate_fullgate_compact(ps, lib, c, resource="shared")
                dtre_plain = compute_dtre_bound(ps, lib, c, resource="shared", lifetime_propagate=False)
                dtre_lp = compute_dtre_bound(ps, lib, c, resource="shared", lifetime_propagate=True)
                wt = sum(lib.circuits[c["job_by_id"][j]["name"]]["work_total"] for j in sub)
                assert dtre_lp["lb_basic"] <= dtre_plain["lb_dtre"] <= dtre_lp["lb_dtre"] <= fg
                rows.append({
                    "case": c["case"], "profile": c["profile"], "k": k, "start": start,
                    "work_total": wt, "work_lb": (wt + 1) // 2, "cp_lb": cp,
                    "lb_basic": dtre_lp["lb_basic"], "lb_plain_dtre": dtre_plain["lb_dtre"],
                    "lb_lp_dtre": dtre_lp["lb_dtre"], "fg_makespan": fg,
                    "max_rho": round(dtre_lp["max_rho"], 4),
                    "tighter_plain": dtre_plain["lb_dtre"] > dtre_lp["lb_basic"],
                    "tighter_lp": dtre_lp["lb_dtre"] > dtre_plain["lb_dtre"],
                })
    write_csv("e1_dtre_mechanism.csv", rows)

    # Verify breaking local optima on paper_small_s90008_n20 (where FG-A2 lost to B3,
    # and check single adjacent move from B3 cannot beat Dual)
    ps_case = next(c for c in strat_cases if c["case"] == "paper_small_s90008_n20")
    b3 = run_fg_b3(ps_case, lib)
    dual = run_servicepack_dual(ps_case, lib, cpu_budget_s=4.0, variant="Dual-Cuts")
    independent_validate_schedule(ps_case, dual, lib)
    # Check all single 1-relocation and 1-swap moves from FG-B3
    from baselines import assign_groups, crossing_valid, terminal_valid
    fg_oracle = FullGateCostOracle(ps_case, lib, resource="shared")
    g0, g1 = list(b3["batches"][0]["jobs"]), list(b3["batches"][1]["jobs"])
    best_single_move = b3["fullgate_makespan"]
    for j in g0:
        nl, nr = [x for x in g0 if x != j], g1 + [j]
        if nl and crossing_valid(nl, ps_case) and terminal_valid(nr, ps_case):
            _, cs = assign_groups([nl, nr], fg_oracle, local=True, exact_limit=8, rounds=3)
            best_single_move = min(best_single_move, sum(cs))
    for j in g1:
        nl, nr = g0 + [j], [x for x in g1 if x != j]
        if nr and crossing_valid(nl, ps_case) and terminal_valid(nr, ps_case):
            _, cs = assign_groups([nl, nr], fg_oracle, local=True, exact_limit=8, rounds=3)
            best_single_move = min(best_single_move, sum(cs))
    for a in g0:
        for b in g1:
            nl = [b if x == a else x for x in g0]
            nr = [a if x == b else x for x in g1]
            if crossing_valid(nl, ps_case) and terminal_valid(nr, ps_case):
                _, cs = assign_groups([nl, nr], fg_oracle, local=True, exact_limit=8, rounds=3)
                best_single_move = min(best_single_move, sum(cs))
    (RESULTS / "e1_break_local_opt.json").write_text(json.dumps({
        "case": ps_case["case"],
        "fg_b3": b3["fullgate_makespan"],
        "best_1_swap_or_relocate_from_b3": best_single_move,
        "dual_cuts": dual["fullgate_makespan"],
        "dual_batches": [b["jobs"] for b in dual["batches"]],
        "b3_batches": [b["jobs"] for b in b3["batches"]],
    }, indent=2))


# ---------------- E2 & E3: 80-Queue Main Comparison & Ablations ----------------
def _run_e2_e3_one(case: dict) -> list[dict]:
    lib = BenchmarkLibrary()
    w_tot = sum(lib.circuits[j["name"]]["work_total"] for j in case["queue"])
    w_lb = (w_tot + 3) // 4
    methods = [
        ("FG-B0", run_fg_b0(case, lib)),
        ("FG-B1", run_fg_b1(case, lib)),
        ("FG-B2", run_fg_b2(case, lib)),
        ("FG-B3", run_fg_b3(case, lib)),
        ("FG-A1", run_fg_a1(case, lib)),
        ("FG-A2", run_fg_a2(case, lib)),
        ("Global-Recomb-NoDual", run_servicepack_dual(case, lib, cpu_budget_s=5.0, variant="Global-Recomb-NoDual")),
        ("DTRE-NoDual", run_servicepack_dual(case, lib, cpu_budget_s=5.0, variant="DTRE-NoDual")),
        ("CG-Basic", run_servicepack_dual(case, lib, cpu_budget_s=5.0, variant="CG-Basic")),
        ("Dual-DTRE", run_servicepack_dual(case, lib, cpu_budget_s=5.0, variant="Dual-DTRE")),
        ("Dual-Cuts", run_servicepack_dual(case, lib, cpu_budget_s=5.0, variant="Dual-Cuts")),
    ]
    row = {
        "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
        "w_total": w_tot, "w_lb_4": w_lb,
    }
    for mname, res in methods:
        v = independent_validate_schedule(case, res, lib, resource="shared")
        assert v["makespan"] == res["fullgate_makespan"], (case["case"], mname)
        row[mname] = res["fullgate_makespan"]
        row[f"{mname}_batches"] = len(res["batches"])
        row[f"{mname}_cpu"] = round(res["algorithm_cpu_s"], 4)
    return [row]


def run_e2_e3(workers: int = 16):
    print("[E2/E3] Running all 11 methods/ablations on 80 frozen queues...", flush=True)
    cases = load_all_cases(only_e2=True)
    assert len(cases) == 80
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for res_list in pool.map(_run_e2_e3_one, cases):
            rows.extend(res_list)
    write_csv("e2_e3_80queues.csv", rows)

    summary = []
    for base in ("FG-B0", "FG-B3", "FG-A2"):
        for prop in ("FG-B1", "FG-B2", "FG-B3", "FG-A1", "FG-A2",
                     "Global-Recomb-NoDual", "DTRE-NoDual", "CG-Basic", "Dual-DTRE", "Dual-Cuts"):
            if base == prop:
                continue
            summary.extend(summarize_paired(rows, base, prop, None))
            if base == "FG-B3" and prop in ("FG-A2", "CG-Basic", "Dual-DTRE", "Dual-Cuts"):
                summary.extend(summarize_paired(rows, base, prop, "profile"))
                summary.extend(summarize_paired(rows, base, prop, "n"))
    write_csv("e2_e3_paired_summary.csv", summary)


# ---------------- E4: Fair Equal-Budget Comparison ----------------
def _run_e4_one(task: tuple[dict, float]) -> dict:
    case, budget = task
    lib = BenchmarkLibrary()
    b3_base = run_fg_b3(case, lib)
    b3_ms = run_fg_b3_multistart(case, lib, cpu_budget_s=budget)
    a2_eq = run_fg_a2_budgeted(case, lib, cpu_budget_s=budget)
    cg = run_servicepack_dual(case, lib, cpu_budget_s=budget, variant="CG-Basic")
    dual = run_servicepack_dual(case, lib, cpu_budget_s=budget, variant="Dual-Cuts")
    for r in (b3_base, b3_ms, a2_eq, cg, dual):
        independent_validate_schedule(case, r, lib)
    return {
        "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
        "budget_s": budget,
        "FG-B3": b3_base["fullgate_makespan"],
        "FG-B3-Multistart": b3_ms["fullgate_makespan"],
        "FG-A2-EqualBudget": a2_eq["fullgate_makespan"],
        "CG-Basic": cg["fullgate_makespan"],
        "Dual-Cuts": dual["fullgate_makespan"],
        "cpu_b3_ms": round(b3_ms["algorithm_cpu_s"], 3),
        "cpu_a2_eq": round(a2_eq["algorithm_cpu_s"], 3),
        "cpu_dual": round(dual["algorithm_cpu_s"], 3),
    }


def run_e4(workers: int = 16):
    print("[E4] Running fair equal-budget comparison (0.5, 1.0, 2.0, 5.0, 10.0s)...", flush=True)
    strat_cases = [c for c in load_all_cases(only_e2=True) if c["seed"] in (70008, 90008)]
    tasks = [(c, b) for b in (0.5, 1.0, 2.0, 5.0, 10.0) for c in strat_cases]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(_run_e4_one, tasks))
    write_csv("e4_equal_budget.csv", rows)

    summary = []
    for b in (0.5, 1.0, 2.0, 5.0, 10.0):
        sub = [r for r in rows if r["budget_s"] == b]
        for base in ("FG-B3-Multistart", "FG-A2-EqualBudget"):
            for prop in ("CG-Basic", "Dual-Cuts"):
                for s in summarize_paired(sub, base, prop, None):
                    s["budget_s"] = b
                    summary.append(s)
    write_csv("e4_equal_budget_summary.csv", summary)


# ---------------- E5: Unseen Seed Generalization ----------------
def _run_e5_one(case: dict) -> dict:
    lib = BenchmarkLibrary()
    b3 = run_fg_b3(case, lib)
    a2 = run_fg_a2(case, lib)
    dual = run_servicepack_dual(case, lib, cpu_budget_s=5.0, variant="Dual-Cuts")
    for r in (b3, a2, dual):
        independent_validate_schedule(case, r, lib)
    return {
        "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
        "FG-B3": b3["fullgate_makespan"], "FG-A2": a2["fullgate_makespan"],
        "Dual-Cuts": dual["fullgate_makespan"],
    }


def run_e5(workers: int = 16):
    print("[E5] Running unseen-seed generalization on 48 independent frozen queues...", flush=True)
    e2_names = {c["case"] for c in load_all_cases(only_e2=True)}
    all_cases = load_all_cases(only_e2=False)
    # Pick 3 completely unseen seeds per family across all N & profiles (excluding E2 dev/eval set)
    unseen = [
        c for c in all_cases
        if c["case"] not in e2_names and c["seed"] in (70003, 70011, 70027, 90003, 90011, 90027)
    ]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(_run_e5_one, unseen))
    write_csv("e5_generalization.csv", rows)
    summary = []
    for prop in ("FG-A2", "Dual-Cuts"):
        summary.extend(summarize_paired(rows, "FG-B3", prop, None))
        summary.extend(summarize_paired(rows, "FG-B3", prop, "profile"))
    write_csv("e5_generalization_summary.csv", summary)


# ---------------- E6: Hardware Sensitivity ----------------
def _run_e6_one(case: dict) -> list[dict]:
    out = []
    for res_mode in ("split", "serial"):
        lib = BenchmarkLibrary()
        b3 = run_fg_b3(case, lib, resource=res_mode)
        a2 = run_fg_a2(case, lib, resource=res_mode)
        dual = run_servicepack_dual(case, lib, resource=res_mode, cpu_budget_s=4.0, variant="Dual-Cuts")
        for r in (b3, a2, dual):
            independent_validate_schedule(case, r, lib, resource=res_mode)
        out.append({
            "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
            "config": f"resource={res_mode}",
            "FG-B3": b3["fullgate_makespan"], "FG-A2": a2["fullgate_makespan"],
            "Dual-Cuts": dual["fullgate_makespan"],
            "b3_batches": len(b3["batches"]), "dual_batches": len(dual["batches"]),
        })
    # Measurement duration sensitivity (shared 2-slot)
    for m_dur in (2, 10):
        durs = {"rx": 1, "ry": 1, "rz": 0, "rzz": 2, "measure": m_dur, "barrier": 0}
        lib_m = BenchmarkLibrary(durations=durs)
        b3 = run_fg_b3(case, lib_m, resource="shared")
        a2 = run_fg_a2(case, lib_m, resource="shared")
        dual = run_servicepack_dual(case, lib_m, resource="shared", cpu_budget_s=4.0, variant="Dual-Cuts")
        for r in (b3, a2, dual):
            independent_validate_schedule(case, r, lib_m, resource="shared")
        out.append({
            "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
            "config": f"measure={m_dur}",
            "FG-B3": b3["fullgate_makespan"], "FG-A2": a2["fullgate_makespan"],
            "Dual-Cuts": dual["fullgate_makespan"],
            "b3_batches": len(b3["batches"]), "dual_batches": len(dual["batches"]),
        })
    return out


def run_e6(workers: int = 16):
    print("[E6] Running hardware & measurement sensitivity on 16 stratified queues...", flush=True)
    strat_cases = [c for c in load_all_cases(only_e2=True) if c["seed"] in (70008, 90008)]
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for lst in pool.map(_run_e6_one, strat_cases):
            rows.extend(lst)
    write_csv("e6_hardware_sensitivity.csv", rows)

    summary = []
    for cfg in ("resource=split", "resource=serial", "measure=2", "measure=10"):
        sub = [r for r in rows if r["config"] == cfg]
        for prop in ("FG-A2", "Dual-Cuts"):
            for s in summarize_paired(sub, "FG-B3", prop, None):
                s["config"] = cfg
                summary.append(s)
    # Also compute batch handoff sensitivity h in {0, 1, 5, 10} * tau_rzz(2) on shared 80 queues
    e2_path = RESULTS / "e2_e3_80queues.csv"
    if e2_path.exists():
        with e2_path.open() as f:
            e2_rows = list(csv.DictReader(f))
        for h in (0, 1, 5, 10):
            h_rows = []
            for r in e2_rows:
                h_rows.append({
                    "seed": r["seed"],
                    "FG-B3": int(r["FG-B3"]) + (int(r["FG-B3_batches"]) - 1) * h * 2,
                    "FG-A2": int(r["FG-A2"]) + (int(r["FG-A2_batches"]) - 1) * h * 2,
                    "Dual-Cuts": int(r["Dual-Cuts"]) + (int(r["Dual-Cuts_batches"]) - 1) * h * 2,
                })
            for prop in ("FG-A2", "Dual-Cuts"):
                for s in summarize_paired(h_rows, "FG-B3", prop, None):
                    s["config"] = f"handoff_h={h}(80q)"
                    summary.append(s)
    write_csv("e6_hardware_sensitivity_summary.csv", summary)


# ---------------- E7: Case-Study Attribution ----------------
def run_e7():
    print("[E7] Generating detailed case-study attribution...", flush=True)
    lib = BenchmarkLibrary()
    cases = {c["case"]: c for c in load_all_cases(only_e2=True)}
    targets = ["holdout_s70008_n20_uniform", "holdout_s70008_n50_heterogeneous", "paper_small_s90008_n100"]
    studies = []
    for nm in targets:
        c = cases[nm]
        b3 = run_fg_b3(c, lib)
        a2 = run_fg_a2(c, lib)
        dual = run_servicepack_dual(c, lib, cpu_budget_s=5.0, variant="Dual-Cuts")
        independent_validate_schedule(c, dual, lib)

        def summarize_batches(sched):
            out = []
            for b in sched["batches"]:
                t0_jobs = [p["name"] for p in b["placements"] if p["trap"] == 0]
                t1_jobs = [p["name"] for p in b["placements"] if p["trap"] == 1]
                p0 = [p for p in b["placements"] if p["trap"] == 0]
                p1 = [p for p in b["placements"] if p["trap"] == 1]
                ms0 = evaluate_fullgate_compact(p0, lib, c)[0]
                ms1 = evaluate_fullgate_compact(p1, lib, c)[0]
                out.append({
                    "batch": b["batch"], "cx": b["gate_total"],
                    "makespan": b["fullgate_makespan"], "trap0_ms": ms0, "trap1_ms": ms1,
                    "trap0_types": dict(sorted((x, t0_jobs.count(x)) for x in set(t0_jobs))),
                    "trap1_types": dict(sorted((x, t1_jobs.count(x)) for x in set(t1_jobs))),
                })
            return out

        studies.append({
            "case": nm,
            "FG-B3": b3["fullgate_makespan"],
            "FG-A2": a2["fullgate_makespan"],
            "Dual-Cuts": dual["fullgate_makespan"],
            "b3_batches": summarize_batches(b3),
            "dual_batches": summarize_batches(dual),
        })
    (RESULTS / "e7_case_studies.json").write_text(json.dumps(studies, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--stages", nargs="+", default=["e0", "e1", "e2e3", "e4", "e5", "e6", "e7"])
    args = parser.parse_args()
    t0 = time.time()
    if "e0" in args.stages:
        run_e0(workers=args.workers)
    if "e1" in args.stages:
        run_e1()
    if "e2e3" in args.stages:
        run_e2_e3(workers=args.workers)
    if "e4" in args.stages:
        run_e4(workers=args.workers)
    if "e5" in args.stages:
        run_e5(workers=args.workers)
    if "e6" in args.stages:
        run_e6(workers=args.workers)
    if "e7" in args.stages:
        run_e7()
    print(f"All selected stages finished in {time.time() - t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
