#!/usr/bin/env python3
"""cProfile the unchanged ServicePack F implementation on fixed queues."""
from __future__ import annotations

import cProfile
import json
import pstats
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "servicepack_v2"))
import run_experiment as runner
import scheduler as sp

OUT = HERE / "results" / "profile"


def run_f(queue):
    seed = sp.batch_cost_p2(queue, 170, 0, 10, adaptive_window=True, exact_tail=True)
    return sp.batch_local_search(seed, 170, 0, 10, max_moves=1)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    # Warm imports, catalogs, and interpreter paths before measurement.
    run_f(runner.circuit_queue("warm", runner.make_holdout(70001, 20, "uniform")))
    rows = []
    for n in (20, 50, 100, 200):
        queue = runner.circuit_queue(f"profile_s70001_n{n}_uniform",
                                     runner.make_holdout(70001, n, "uniform"))
        profiler = cProfile.Profile()
        wall0 = time.perf_counter(); cpu0 = time.process_time()
        profiler.enable(); schedule = run_f(queue); profiler.disable()
        row = {"n": n, "seed": 70001, "profile": "uniform",
               "wall_s": time.perf_counter() - wall0,
               "cpu_s": time.process_time() - cpu0,
               "makespan_us": sp.schedule_cost(schedule),
               "batch_count": len(schedule["batches"]),
               "profile_file": f"n{n}.prof",
               "text_file": f"n{n}_top.txt"}
        profiler.dump_stats(OUT / row["profile_file"])
        with (OUT / row["text_file"]).open("w", encoding="utf-8") as f:
            pstats.Stats(profiler, stream=f).strip_dirs().sort_stats("cumulative").print_stats(50)
        rows.append(row)
    (OUT / "baseline_profile.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
