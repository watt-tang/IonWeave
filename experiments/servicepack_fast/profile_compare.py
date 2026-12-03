#!/usr/bin/env python3
"""Profile original F and Fast-F on the same fixed queue for each N."""
from __future__ import annotations

import cProfile
import csv
import pstats
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "servicepack_v2")); sys.path.insert(0, str(HERE))
import run_experiment as runner
import scheduler as sp
import fast_scheduler as fast

OUT = HERE / "results" / "profile"


def old_f(queue):
    s = sp.batch_cost_p2(queue, 170, 0, 10, adaptive_window=True, exact_tail=True)
    return sp.batch_local_search(s, 170, 0, 10, max_moves=1)


def new_f(queue):
    fast._exact_bound_sorted.cache_clear()
    return fast.fast_f(queue, 170, 0, 10)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for n in (20, 50, 100, 200):
        q = runner.circuit_queue(f"profile_compare_s70001_n{n}_uniform",
                                 runner.make_holdout(70001, n, "uniform"))
        for method, fn in (("original_f", old_f), ("fast_f", new_f)):
            profiler = cProfile.Profile(); profiler.enable(); schedule = fn(q); profiler.disable()
            path = OUT / f"{method}_n{n}.prof"; profiler.dump_stats(path)
            stats = pstats.Stats(profiler)
            for (filename, lineno, func), (cc, nc, tt, ct, callers) in stats.stats.items():
                if filename.startswith("~"):
                    continue
                rows.append({"n": n, "method": method, "file": Path(filename).name,
                    "line": lineno, "function": func, "primitive_calls": cc,
                    "calls": nc, "self_cpu_s": tt, "cumulative_cpu_s": ct,
                    "makespan_us": sp.schedule_cost(schedule),
                    "batch_count": len(schedule["batches"])})
            with (OUT / f"{method}_n{n}_top.txt").open("w", encoding="utf-8") as f:
                pstats.Stats(profiler, stream=f).strip_dirs().sort_stats("cumulative").print_stats(45)
            print(f"profiled {method} N={n}", flush=True)
    out = OUT / "function_profiles.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)


if __name__ == "__main__":
    main()
