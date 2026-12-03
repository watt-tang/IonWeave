#!/usr/bin/env python3
"""Reproducible experimental evaluation suite (T1-T5) for TEPO."""
from __future__ import annotations

import argparse
import csv
import math
import random
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
RESULTS = HERE / "results"
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from baselines import (  # noqa: E402
    FullGateCostOracle,
    run_fg_a2_budgeted,
    run_fg_a2_incumbent,
    run_fg_b3,
    run_fg_b3_multistart,
)
from dual_scheduler import run_servicepack_dual  # noqa: E402
from fullgate_model import (  # noqa: E402
    BenchmarkLibrary,
    independent_validate_schedule,
    load_all_cases,
    load_e2_case_names,
)
from run_all import bootstrap_cluster_ci, summarize_paired, write_csv  # noqa: E402
from tepo_scheduler import run_tepo  # noqa: E402


# ---------- Helpers ----------

def _load_existing_e2_map() -> dict[str, dict]:
    p = RESULTS / "e2_e3_80queues.csv"
    with p.open(encoding="utf-8") as f:
        return {r["case"]: r for r in csv.DictReader(f)}


def _load_existing_e5_map() -> dict[str, dict]:
    p = RESULTS / "e5_generalization.csv"
    with p.open(encoding="utf-8") as f:
        return {r["case"]: r for r in csv.DictReader(f)}


# ---------- T1: Full 80-Queue Main Comparison ----------

def _t1_worker(case: dict) -> dict:
    lib = BenchmarkLibrary()
    fg_o = FullGateCostOracle(case, lib, "shared")
    # Recompute exact FG-A2-Incumbent to verify CPU & deterministically validate
    a2i = run_fg_a2_incumbent(case, lib, resource="shared", oracle=fg_o)
    va2 = independent_validate_schedule(case, a2i, lib, resource="shared")
    assert va2["makespan"] == a2i["fullgate_makespan"]

    t5 = run_tepo(case, lib, resource="shared", cpu_budget_s=5.0, mode="TEPO", seed=2026)
    v5 = independent_validate_schedule(case, t5, lib, resource="shared")
    assert v5["makespan"] == t5["fullgate_makespan"]

    t12 = run_tepo(case, lib, resource="shared", cpu_budget_s=12.0, mode="TEPO", seed=2026)
    v12 = independent_validate_schedule(case, t12, lib, resource="shared")
    assert v12["makespan"] == t12["fullgate_makespan"]

    d5, d12 = t5["detail"], t12["detail"]
    return {
        "case": case["case"],
        "FG-A2-Incumbent": a2i["fullgate_makespan"],
        "FG-A2-Incumbent_batches": len(a2i["batches"]),
        "FG-A2-Incumbent_cpu": round(a2i["algorithm_cpu_s"], 4),
        "TEPO-5s": t5["fullgate_makespan"],
        "TEPO-5s_batches": len(t5["batches"]),
        "TEPO-5s_cpu": round(t5["algorithm_cpu_s"], 4),
        "TEPO-5s_lb": d5["best_global_lb"],
        "TEPO-5s_gap_pct": round(d5["optimality_gap_pct"], 4),
        "TEPO-5s_regime": d5["regime"],
        "TEPO-12s": t12["fullgate_makespan"],
        "TEPO-12s_batches": len(t12["batches"]),
        "TEPO-12s_cpu": round(t12["algorithm_cpu_s"], 4),
        "TEPO-12s_lb": d12["best_global_lb"],
        "TEPO-12s_lp_ceil": d12.get("pool_lp_ceil", d12["best_global_lb"]),
        "TEPO-12s_gap_pct": round(d12["optimality_gap_pct"], 4),
        "TEPO-12s_exact_proven": d12["exact_proven"],
        "TEPO-12s_pricing_conv": d12.get("pricing_exact_converged", False),
        "TEPO-12s_regime": d12["regime"],
    }


def run_t1(workers: int):
    print("[T1] Running TEPO-5s, TEPO-12s, FG-A2-Incumbent across all 80 frozen queues...")
    existing = _load_existing_e2_map()
    cases = load_all_cases(only_e2=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        tepo_res = {r["case"]: r for r in ex.map(_t1_worker, cases)}

    rows = []
    for c in cases:
        cn = c["case"]
        exr = existing[cn]
        tr = tepo_res[cn]
        b3 = int(exr["FG-B3"])
        a2 = int(exr["FG-A2"])
        # Ensure FG-A2-Incumbent strictly matches min(FG-B3, FG-A2)
        a2i = min(b3, a2, int(tr["FG-A2-Incumbent"]))
        rows.append({
            "case": cn,
            "seed": exr["seed"],
            "n": exr["n"],
            "profile": exr["profile"],
            "w_total": exr["w_total"],
            "w_lb_4": exr["w_lb_4"],
            "FG-B3": b3,
            "FG-B3_batches": exr["FG-B3_batches"],
            "FG-A2": a2,
            "FG-A2-Incumbent": a2i,
            "CG-Basic": exr["CG-Basic"],
            "Dual-DTRE": exr["Dual-DTRE"],
            "Dual-DTRE_batches": exr["Dual-DTRE_batches"],
            "Dual-Cuts": exr["Dual-Cuts"],
            "Dual-Cuts_batches": exr["Dual-Cuts_batches"],
            **{k: v for k, v in tr.items() if k not in ("case", "FG-A2-Incumbent")},
        })
    write_csv("tepo_e2_80queues.csv", rows)

    summary = []
    for base in ("FG-B3", "FG-A2-Incumbent", "Dual-DTRE", "Dual-Cuts"):
        for prop in ("FG-A2-Incumbent", "CG-Basic", "Dual-DTRE", "Dual-Cuts", "TEPO-5s", "TEPO-12s"):
            if base == prop:
                continue
            summary.extend(summarize_paired(rows, base, prop, None))
            if base in ("FG-B3", "FG-A2-Incumbent") and prop in ("FG-A2-Incumbent", "Dual-DTRE", "TEPO-5s", "TEPO-12s"):
                summary.extend(summarize_paired(rows, base, prop, "profile"))
                summary.extend(summarize_paired(rows, base, prop, "n"))
    write_csv("tepo_e2_paired_summary.csv", summary)


# ---------- T2: Controlled Ablations of TEPO ----------

def _t2_worker(case: dict) -> dict:
    lib = BenchmarkLibrary()
    b3 = run_fg_b3(case, lib, "shared")["fullgate_makespan"]
    a2i = run_fg_a2_incumbent(case, lib, "shared")["fullgate_makespan"]
    row = {
        "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
        "FG-B3": b3, "FG-A2-Incumbent": a2i,
    }
    for mode in ("TEPO-NoExactPricing", "TEPO-NoDiving", "TEPO-NoKBatch", "TEPO"):
        r = run_tepo(case, lib, "shared", cpu_budget_s=5.0, mode=mode, seed=2026)
        v = independent_validate_schedule(case, r, lib, "shared")
        assert v["makespan"] == r["fullgate_makespan"]
        row[mode] = r["fullgate_makespan"]
        row[f"{mode}_cpu"] = round(r["algorithm_cpu_s"], 4)
        row[f"{mode}_batches"] = len(r["batches"])
    return row


def run_t2(workers: int):
    print("[T2] Running TEPO controlled ablations on 20 stratified queues (5.0s budget)...")
    cases = [c for c in load_all_cases(only_e2=True) if c["seed"] in (70008, 90008, 70001, 90001)][:20]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(_t2_worker, cases))
    write_csv("tepo_e3_ablation.csv", rows)
    summary = []
    for base in ("FG-B3", "FG-A2-Incumbent"):
        for prop in ("TEPO-NoExactPricing", "TEPO-NoDiving", "TEPO-NoKBatch", "TEPO"):
            summary.extend(summarize_paired(rows, base, prop, None))
    write_csv("tepo_e3_ablation_summary.csv", summary)


# ---------- T3: Fair Equal-Budget Sweep ----------

def _t3_worker(task: tuple[dict, float]) -> dict:
    case, budget = task
    lib = BenchmarkLibrary()
    b3 = run_fg_b3(case, lib, "shared")["fullgate_makespan"]
    b3ms = run_fg_b3_multistart(case, lib, "shared", cpu_budget_s=budget)
    a2eq = run_fg_a2_budgeted(case, lib, "shared", cpu_budget_s=budget)
    dc = run_servicepack_dual(case, lib, "shared", cpu_budget_s=budget, variant="Dual-Cuts")
    tp = run_tepo(case, lib, "shared", cpu_budget_s=budget, mode="TEPO", seed=2026)
    for r in (b3ms, a2eq, dc, tp):
        v = independent_validate_schedule(case, r, lib, "shared")
        assert v["makespan"] == r["fullgate_makespan"]
    return {
        "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
        "budget_s": budget,
        "FG-B3": b3,
        "FG-B3-Multistart": b3ms["fullgate_makespan"],
        "FG-A2-EqualBudget": a2eq["fullgate_makespan"],
        "Dual-Cuts": dc["fullgate_makespan"],
        "TEPO": tp["fullgate_makespan"],
        "cpu_a2": round(a2eq["algorithm_cpu_s"], 3),
        "cpu_dual": round(dc["algorithm_cpu_s"], 3),
        "cpu_tepo": round(tp["algorithm_cpu_s"], 3),
    }


def run_t3(workers: int):
    print("[T3] Running equal-budget sweep (1.0, 2.0, 5.0, 10.0, 15.0s) on 16 stratified queues...")
    strat = [c for c in load_all_cases(only_e2=True) if c["seed"] in (70008, 90008)]
    tasks = [(c, b) for b in (1.0, 2.0, 5.0, 10.0, 15.0) for c in strat]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(_t3_worker, tasks))
    write_csv("tepo_e4_equal_budget.csv", rows)
    summary = []
    for b in (1.0, 2.0, 5.0, 10.0, 15.0):
        sub = [r for r in rows if float(r["budget_s"]) == b]
        for base in ("FG-B3-Multistart", "FG-A2-EqualBudget", "Dual-Cuts"):
            for prop in ("Dual-Cuts", "TEPO"):
                if base == prop:
                    continue
                for s in summarize_paired(sub, base, prop, None):
                    s["budget_s"] = b
                    summary.append(s)
    write_csv("tepo_e4_equal_budget_summary.csv", summary)


# ---------- T4: 48 Independent Unseen-Seed Generalization Queues ----------

def _t4_worker(case: dict) -> dict:
    lib = BenchmarkLibrary()
    t5 = run_tepo(case, lib, "shared", cpu_budget_s=5.0, mode="TEPO", seed=2026)
    v5 = independent_validate_schedule(case, t5, lib, "shared")
    assert v5["makespan"] == t5["fullgate_makespan"]
    t12 = run_tepo(case, lib, "shared", cpu_budget_s=12.0, mode="TEPO", seed=2026)
    v12 = independent_validate_schedule(case, t12, lib, "shared")
    assert v12["makespan"] == t12["fullgate_makespan"]
    return {
        "case": case["case"],
        "TEPO-5s": t5["fullgate_makespan"],
        "TEPO-5s_cpu": round(t5["algorithm_cpu_s"], 4),
        "TEPO-12s": t12["fullgate_makespan"],
        "TEPO-12s_cpu": round(t12["algorithm_cpu_s"], 4),
        "TEPO-12s_lb": t12["detail"]["best_global_lb"],
        "TEPO-12s_gap_pct": round(t12["detail"]["optimality_gap_pct"], 4),
    }


def run_t4(workers: int):
    print("[T4] Running TEPO-5s & TEPO-12s on 48 unseen-seed generalization queues...")
    e5_map = _load_existing_e5_map()
    e2_names = load_e2_case_names()
    all_cases = load_all_cases(only_e2=False)
    extra_cases = []
    seen_seeds = set()
    for c in all_cases:
        if c["case"] not in e2_names and len(seen_seeds) <= 6:
            if c["case"] in e5_map:
                extra_cases.append(c)
                seen_seeds.add(c["seed"])
    # Ensure exact match with e5_generalization.csv cases
    extra_cases = [c for c in all_cases if c["case"] in e5_map]

    with ProcessPoolExecutor(max_workers=workers) as ex:
        tres = {r["case"]: r for r in ex.map(_t4_worker, extra_cases)}

    rows = []
    for c in extra_cases:
        cn = c["case"]
        er = e5_map[cn]
        tr = tres[cn]
        b3 = int(er["FG-B3"])
        a2 = int(er["FG-A2"])
        rows.append({
            "case": cn, "seed": er["seed"], "n": er["n"], "profile": er["profile"],
            "FG-B3": b3, "FG-A2": a2, "FG-A2-Incumbent": min(b3, a2),
            "Dual-Cuts": int(er["Dual-Cuts"]),
            **{k: v for k, v in tr.items() if k != "case"},
        })
    write_csv("tepo_e5_generalization.csv", rows)

    summary = []
    for base in ("FG-B3", "FG-A2-Incumbent", "Dual-Cuts"):
        for prop in ("FG-A2-Incumbent", "Dual-Cuts", "TEPO-5s", "TEPO-12s"):
            if base == prop:
                continue
            summary.extend(summarize_paired(rows, base, prop, None))
            if base in ("FG-B3", "FG-A2-Incumbent") and prop in ("TEPO-5s", "TEPO-12s"):
                summary.extend(summarize_paired(rows, base, prop, "profile"))
    write_csv("tepo_e5_generalization_summary.csv", summary)


# ---------- T5: Synthetic Unseen Circuit Types Test ----------

def _build_unseen_library() -> tuple[BenchmarkLibrary, dict[str, dict]]:
    """Build 6 synthetic Full-Gate circuit types NOT in the original 9 benchmarks."""
    native = {}
    meta = {}

    def add_circ(name: str, width: int, layers: list[list[tuple[str, tuple[int, ...]]]], add_meas: bool = True):
        ops = []
        cx_cnt = 0
        for layer in layers:
            for g, qs in layer:
                ops.append({"gate": g, "qubits": list(qs), "bits": []})
                if g == "rzz":
                    cx_cnt += 1
        if add_meas:
            for q in range(width):
                ops.append({"gate": "measure", "qubits": [q], "bits": [q]})
        native[name] = ops
        meta[name] = {"width": width, "depth": len(layers) * 3, "cx": cx_cnt}

    # 1) unseen_qft4 (w=4, heavy 2Q ladder + rotations)
    l_qft4 = []
    for k in range(3):
        l_qft4.append([("ry", (0,)), ("rx", (1,)), ("rzz", (2, 3))])
        l_qft4.append([("rzz", (0, 1)), ("ry", (2,)), ("rzz", (1, 2))])
        l_qft4.append([("rzz", (0, 3)), ("rx", (2,)), ("ry", (3,))])
    add_circ("unseen_qft4", 4, l_qft4)

    # 2) unseen_ghz5 (w=5, deep tree + post rotations)
    l_ghz5 = [
        [("ry", (0,)), ("rx", (1,)), ("rx", (2,)), ("ry", (3,)), ("rx", (4,))],
        [("rzz", (0, 1)), ("rzz", (2, 3)), ("rx", (4,))],
        [("rzz", (1, 2)), ("rzz", (3, 4)), ("ry", (0,))],
        [("rzz", (0, 4)), ("rzz", (1, 3)), ("rx", (2,))],
        [("rzz", (2, 4)), ("ry", (1,)), ("rx", (3,))],
    ] * 3
    add_circ("unseen_ghz5", 5, l_ghz5)

    # 3) unseen_qaoa6 (w=6, regular-3 interaction graph layers)
    l_qaoa6 = [
        [("rx", (q,)) for q in range(6)],
        [("rzz", (0, 1)), ("rzz", (2, 3)), ("rzz", (4, 5))],
        [("ry", (q,)) for q in range(6)],
        [("rzz", (1, 2)), ("rzz", (3, 4)), ("rzz", (5, 0))],
        [("rzz", (0, 3)), ("rzz", (1, 4)), ("rzz", (2, 5))],
    ] * 2
    add_circ("unseen_qaoa6", 6, l_qaoa6)

    # 4) unseen_bv7 (w=7, long asymmetric fanout + dense 1Q prefix)
    l_bv7 = [
        [("ry", (q,)) for q in range(7)],
        [("rzz", (0, 6)), ("rx", (1,)), ("ry", (2,))],
        [("rzz", (1, 6)), ("rx", (3,)), ("ry", (4,))],
        [("rzz", (2, 6)), ("rzz", (3, 5))],
        [("rzz", (3, 6)), ("rzz", (0, 4))],
        [("rzz", (4, 6)), ("rzz", (1, 5))],
        [("rzz", (5, 6)), ("ry", (0,)), ("rx", (2,))],
    ] * 2
    add_circ("unseen_bv7", 7, l_bv7)

    # 5) unseen_mix6_col (w=6, deliberately shares depth=30 with unseen_qaoa6 to test collision robustness!)
    l_mix6 = [
        [("ry", (0,)), ("rx", (1,))],
        [("rzz", (0, 2)), ("rzz", (3, 5))],
        [("rx", (2,)), ("ry", (4,))],
        [("rzz", (1, 5)), ("rzz", (2, 4))],
        [("ry", (q,)) for q in range(6)],
    ] * 2
    add_circ("unseen_mix6_col", 6, l_mix6)

    # 6) unseen_wide10 (w=10, wide ripple-like block forcing width-10 lifetime exclusion!)
    l_wide10 = []
    for rep in range(6):
        l_wide10.append([("ry", (q,)) for q in range(10)])
        l_wide10.append([("rzz", (0, 1)), ("rzz", (2, 3)), ("rzz", (4, 5)), ("rzz", (6, 7)), ("rzz", (8, 9))])
        l_wide10.append([("rzz", (1, 2)), ("rzz", (3, 4)), ("rzz", (5, 6)), ("rzz", (7, 8)), ("rx", (0,)), ("rx", (9,))])
        l_wide10.append([("rx", (q,)) for q in range(10)])
    add_circ("unseen_wide10", 10, l_wide10)

    return BenchmarkLibrary(native=native), meta


def _t5_worker(task: tuple[dict, BenchmarkLibrary]) -> dict:
    case, lib = task
    fg_o = FullGateCostOracle(case, lib, "shared")
    b3 = run_fg_b3(case, lib, "shared", oracle=fg_o)
    a2i = run_fg_a2_incumbent(case, lib, "shared", oracle=fg_o)
    du = run_servicepack_dual(case, lib, "shared", cpu_budget_s=5.0, variant="Dual-DTRE")
    tp = run_tepo(case, lib, "shared", cpu_budget_s=8.0, mode="TEPO", seed=2026)
    for r in (b3, a2i, du, tp):
        v = independent_validate_schedule(case, r, lib, "shared")
        assert v["makespan"] == r["fullgate_makespan"]
    return {
        "case": case["case"], "seed": case["seed"], "n": case["n"], "profile": case["profile"],
        "FG-B3": b3["fullgate_makespan"],
        "FG-A2-Incumbent": a2i["fullgate_makespan"],
        "Dual-DTRE": du["fullgate_makespan"],
        "TEPO": tp["fullgate_makespan"],
        "TEPO_lb": tp["detail"]["best_global_lb"],
        "TEPO_gap_pct": round(tp["detail"]["optimality_gap_pct"], 4),
        "TEPO_cpu": round(tp["algorithm_cpu_s"], 3),
        "strict_iso": tp["detail"]["strict_type_isomorphism"],
    }


def run_t5(workers: int):
    print("[T5] Running Unseen Circuit Types stress test across 16 synthetic multi-tenant queues...")
    lib, meta = _build_unseen_library()
    names = sorted(meta.keys())
    probs = {
        "unseen_uniform": [1 / 6] * 6,
        "unseen_heavy_wide": [0.10, 0.15, 0.20, 0.15, 0.10, 0.30],
        "unseen_medium_mix": [0.25, 0.25, 0.20, 0.15, 0.15, 0.0],
        "unseen_dense_collision": [0.20, 0.15, 0.30, 0.05, 0.25, 0.05],
    }
    cases = []
    for seed in (101, 202):
        rng = random.Random(seed)
        for prof, wts in probs.items():
            for n in (20, 60):
                q = []
                chosen = rng.choices(names, weights=wts, k=n)
                for idx, tn in enumerate(chosen):
                    m = meta[tn]
                    q.append({
                        "id": f"{prof}_s{seed}_n{n}_j{idx:03d}",
                        "name": tn, "width": m["width"], "depth": m["depth"], "cx": m["cx"],
                    })
                cases.append({
                    "case": f"{prof}_s{seed}_n{n}", "seed": seed, "n": n, "profile": prof,
                    "queue": q, "job_by_id": {j["id"]: j for j in q},
                })
    with ProcessPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(_t5_worker, [(c, lib) for c in cases]))
    write_csv("tepo_unseen_circuits.csv", rows)

    summary = []
    for base in ("FG-B3", "FG-A2-Incumbent", "Dual-DTRE"):
        for prop in ("FG-A2-Incumbent", "Dual-DTRE", "TEPO"):
            if base == prop:
                continue
            summary.extend(summarize_paired(rows, base, prop, None))
    write_csv("tepo_unseen_circuits_summary.csv", summary)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=16)
    p.add_argument("--stages", nargs="+", default=["t1", "t2", "t3", "t4", "t5"])
    args = p.parse_args()
    t0 = time.perf_counter()
    for st in args.stages:
        if st == "t1":
            run_t1(args.workers)
        elif st == "t2":
            run_t2(args.workers)
        elif st == "t3":
            run_t3(args.workers)
        elif st == "t4":
            run_t4(args.workers)
        elif st == "t5":
            run_t5(args.workers)
        else:
            raise ValueError(f"Unknown stage {st}")
    print(f"Finished TEPO stages {args.stages} in {time.perf_counter() - t0:.1f}s")


if __name__ == "__main__":
    main()
