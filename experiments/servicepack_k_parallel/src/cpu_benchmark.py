#!/usr/bin/env python3
"""Repeated, interleaved CPU timing on a fixed representative frozen subset."""
from __future__ import annotations

import csv
import json
import random
import statistics
import time
from collections import defaultdict
from pathlib import Path
import os

from common import RESULTS, load_cases
from k_schedulers import build_k_methods


CASES = (
    "holdout_s70008_n20_uniform",
    "holdout_s70008_n50_heterogeneous",
    "holdout_s70008_n100_heterogeneous",
    "holdout_s70008_n200_heterogeneous",
)
K_VALUES = (2, 3, 4)
REPEATS = 3
RNG_SEED = 8642026


def write_csv(name, rows):
    rows = list(rows)
    with (RESULTS / name).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    cases = {c["case"]: c for c in load_cases()}
    missing = sorted(set(CASES) - set(cases))
    if missing:
        raise ValueError(f"CPU benchmark cases absent from frozen input: {missing}")
    workloads = [(cases[cid], k) for cid in CASES for k in K_VALUES]
    rng = random.Random(RNG_SEED)
    warmup_order = list(workloads)
    rng.shuffle(warmup_order)
    raw_path = RESULTS / "e2_cpu_benchmark_repeats.csv"
    summary_path = RESULTS / "e2_cpu_benchmark_summary.csv"
    metadata_path = RESULTS / "e2_cpu_benchmark_metadata.json"
    config = {"case_ids": list(CASES), "k_values": list(K_VALUES),
              "timed_repetitions_per_queue_k": REPEATS, "warmups_per_queue_k": 1,
              "interleaving_seed": RNG_SEED,
              "timer": "time.process_time inside method construction; perf_counter for full bundle wall time",
              "cache_policy": "fresh per queue/K build; B1/B2/B3 share only the normal within-build KCostOracle cache",
              "method_order": "fixed inside build_k_methods; queue/K bundles are interleaved",
              "limitations": "4 fixed representative queues; CPU timing does not include event export or MTS compilation"}
    resumable = False
    if raw_path.is_file() and metadata_path.is_file():
        try:
            old_meta = json.loads(metadata_path.read_text(encoding="utf-8"))
            resumable = all(old_meta.get(key) == value for key, value in config.items())
        except (OSError, ValueError):
            resumable = False
    if not resumable:
        raw_path.unlink(missing_ok=True)
        summary_path.unlink(missing_ok=True)
    metadata_path.write_text(json.dumps({**config, "status": "RUNNING"}, indent=2),
                             encoding="utf-8")

    fields = ["case", "n", "profile", "seed", "k", "method", "repeat", "warmup",
              "algorithm_cpu_ms", "bundle_wall_ms", "bundle_cost_cache_calls",
              "bundle_cost_cache_hits"]
    if not raw_path.exists():
        with raw_path.open("w", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, fieldnames=fields).writeheader()

    def completed_keys():
        found = set()
        with raw_path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                found.add((row["case"], int(row["k"]), row["repeat"]))
        return found

    done = completed_keys()

    def run_bundle(case, k, rep, warmup):
        t0 = time.perf_counter()
        schedules = build_k_methods(case, k)
        wall = time.perf_counter() - t0
        diagnostics = schedules.pop("_diagnostics")
        records = []
        for method, schedule in schedules.items():
            records.append({"case": case["case"], "n": case["n"], "profile": case["profile"],
                "seed": case["seed"], "k": k, "method": method, "repeat": rep,
                "warmup": warmup, "algorithm_cpu_ms": 1000 * float(schedule.get("algorithm_cpu_s", 0)),
                "bundle_wall_ms": 1000 * wall, "bundle_cost_cache_calls": diagnostics["cost_cache_calls"],
                "bundle_cost_cache_hits": diagnostics["cost_cache_hits"]})
        with raw_path.open("a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writerows(records)
            f.flush()
            os.fsync(f.fileno())
        done.add((case["case"], int(k), str(rep)))

    # One untimed warmup per frozen queue/K pair, with the same full K-aware
    # method bundle used for each timed repetition.
    for wi, (case, k) in enumerate(warmup_order):
        if (case["case"], k, "0") not in done:
            run_bundle(case, k, 0, True)

    timed = [(case, k, rep) for rep in range(1, REPEATS + 1)
             for case, k in workloads]
    rng.shuffle(timed)
    for run_index, (case, k, rep) in enumerate(timed, 1):
        if (case["case"], k, str(rep)) not in done:
            run_bundle(case, k, rep, False)
        if run_index % 5 == 0:
            print(f"checked {run_index}/{len(timed)} interleaved timing bundles; durable completed={len(done)}", flush=True)

    with raw_path.open(encoding="utf-8", newline="") as f:
        raw = list(csv.DictReader(f))
    groups = defaultdict(list)
    for row in raw:
        if row["warmup"] == "True":
            continue
        groups[(row["k"], row["n"], row["profile"], row["method"])].append(
            float(row["algorithm_cpu_ms"]))
    summary = []
    for (k, n, profile, method), values in sorted(groups.items()):
        ordered = sorted(values)
        p95 = ordered[max(0, int((.95 * len(ordered) + .999999)) - 1)]
        summary.append({"k": k, "n": n, "profile": profile, "method": method,
            "timed_runs": len(values), "median_cpu_ms": statistics.median(values),
            "p95_cpu_ms": p95, "mean_cpu_ms": statistics.mean(values),
            "min_cpu_ms": min(values), "max_cpu_ms": max(values)})
    write_csv("e2_cpu_benchmark_summary.csv", summary)
    metadata_path.write_text(json.dumps({**config, "status": "COMPLETE"}, indent=2), encoding="utf-8")
    print(json.dumps({"timed_bundles": len(timed), "methods_per_bundle": 8,
                      "rows": len(raw), "summary_groups": len(summary)}, indent=2))


if __name__ == "__main__":
    main()
