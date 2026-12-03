#!/usr/bin/env python3
"""Reproducible small-instance audit of CircPack's three decision stages.

All inputs are sampled from the eight small Table-4 RevLib/QASMBench circuits
using the published Table-3 width/depth/2Q-gate metrics. The script uses the repository's
CircPack reproduction as the executable baseline; it does not claim access to
an unpublished upstream CircPack implementation.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import platform
import random
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from circpack.benchmarks import load_small_benchmarks
from circpack.model import Circuit
from circpack.schedulers import ALPHA, TRAP_CAPACITIES, _assign_workers, _circpack_worker, schedule

OUT = Path(__file__).resolve().parent / "results"


def load_catalog(metrics_path: Path) -> list[Circuit]:
    with metrics_path.open(newline="", encoding="utf-8") as f:
        rows = {r["benchmark"]: r for r in csv.DictReader(f)}
    catalog = []
    for c in load_small_benchmarks():
        r = rows[c.name]
        catalog.append(Circuit(c.circuit_id, c.name, c.qasm_path,
                               int(r["width"]), int(r["depth"]),
                               int(r["two_qubit_gates"]), c.gates,
                               c.source_qubit_ids, c.classical_width,
                               c.source_classical_ids))
    return catalog


def sample_queue(catalog: list[Circuit], seed: int, n: int, label: str) -> list[Circuit]:
    rng = random.Random(seed)
    result = []
    for i in range(n):
        c = rng.choice(catalog)
        result.append(Circuit(f"{label}-{i:03d}", c.name, c.qasm_path,
                              c.width, c.depth, c.two_qubit_gates, c.gates,
                              c.source_qubit_ids, c.classical_width,
                              c.source_classical_ids))
    return result


def check_workers(workers) -> None:
    for worker in workers:
        assert worker.makespan == sum(worker.batch_makespans)
        for p in worker.placements:
            assert 0 < p.width <= max(TRAP_CAPACITIES)
            assert len(p.qubit_mapping) == p.width
            assert p.qubit_mapping == list(range(p.qubit_start, p.qubit_start + p.width))
            assert len(set(p.trap_ids)) == 1
            assert 0 <= p.qubit_start < 20 and p.qubit_start + p.width <= 20
        by_batch = defaultdict(list)
        for p in worker.placements:
            by_batch[p.batch].append(p)
        for batch, placements in by_batch.items():
            for a, b in itertools.combinations(placements, 2):
                time_overlap = max(a.start_layer, b.start_layer) < min(a.end_layer, b.end_layer)
                qubit_overlap = max(a.qubit_start, b.qubit_start) < min(a.qubit_start + a.width,
                                                                         b.qubit_start + b.width)
                assert not (time_overlap and qubit_overlap), (worker.worker_id, batch, a, b)


def worker_result(groups, nworkers: int):
    workers = [_circpack_worker(groups[i], i) if groups[i] else _circpack_worker([], i)
               for i in range(nworkers)]
    check_workers(workers)
    return max((w.makespan for w in workers), default=0), workers


def exact_worker_assignment(queue: list[Circuit], nworkers: int = 2):
    """Enumerate assignments; inner worker scheduler is exactly CircPack's."""
    assert nworkers == 2, "the small exact assignment oracle is intentionally 2-worker"
    best_ms = None
    best_groups = None
    # Fix job 0 to worker 0 to remove the symmetric duplicate assignments.
    for choices in itertools.product((0, 1), repeat=len(queue) - 1):
        groups = [[], []]
        groups[0].append(queue[0])
        for c, target in zip(queue[1:], choices):
            groups[target].append(c)
        ms, _ = worker_result(groups, nworkers)
        key = (ms, tuple(tuple(c.circuit_id for c in g) for g in groups))
        if best_ms is None or key < (best_ms, tuple(tuple(c.circuit_id for c in g) for g in best_groups)):
            best_ms, best_groups = ms, groups
    return best_ms, best_groups


def run_assignment(catalog: list[Circuit], seeds: int = 30, n: int = 12):
    rows = []
    traces = []
    for seed in range(20554, 20554 + seeds):
        queue = sample_queue(catalog, seed, n, f"assign-{seed}")
        baseline_start = time.perf_counter()
        baseline_groups = _assign_workers(queue, 2)
        assert sorted(c.circuit_id for g in baseline_groups for c in g) == sorted(c.circuit_id for c in queue)
        baseline_ms, baseline_workers = worker_result(baseline_groups, 2)
        baseline_seconds = time.perf_counter() - baseline_start
        oracle_start = time.perf_counter()
        oracle_ms, oracle_groups = exact_worker_assignment(queue, 2)
        oracle_seconds = time.perf_counter() - oracle_start
        total_area = sum(c.width * c.depth for c in queue)
        rows.append({"seed": seed, "queue_size": n,
                     "baseline_makespan_layers": baseline_ms,
                     "assignment_oracle_makespan_layers": oracle_ms,
                     "baseline_utilization_percent": 100 * total_area / (40 * baseline_ms),
                     "oracle_utilization_percent": 100 * total_area / (40 * oracle_ms),
                     "improvement_percent": 100 * (baseline_ms - oracle_ms) / baseline_ms,
                     "baseline_scheduler_seconds": baseline_seconds,
                     "assignment_oracle_seconds": oracle_seconds,
                     "baseline_worker_job_counts": [len(g) for g in baseline_groups],
                     "oracle_worker_job_counts": [len(g) for g in oracle_groups],
                     "baseline_worker_makespans": [w.makespan for w in baseline_workers]})
        traces.append({"seed": seed,
                       "queue": [{"id": c.circuit_id, "benchmark": c.name, "width": c.width,
                                  "depth": c.depth, "area": c.width*c.depth,
                                  "two_qubit_gates": c.two_qubit_gates} for c in queue],
                       "baseline_worker_jobs": [[c.circuit_id for c in g] for g in baseline_groups],
                       "baseline_worker_makespans": [w.makespan for w in baseline_workers],
                       "oracle_worker_jobs": [[c.circuit_id for c in g] for g in oracle_groups],
                       "oracle_makespan_layers": oracle_ms})
    return rows, traces


def exact_rect_packing(queue: list[Circuit]):
    """CP-SAT exact oracle for one batch, two traps, capacity 10 each.

    Each circuit occupies one contiguous qubit interval in one trap for its
    full depth. Integer layer timing is the same abstract timing unit as the
    CircPack reproduction. A selected placement creates an optional interval
    on every qubit it occupies; AddNoOverlap enforces the same capacity and
    non-overlap rules. The objective minimizes the last completion layer.
    """
    from ortools.sat.python import cp_model

    if not queue:
        return 0, []
    horizon = sum(c.depth for c in queue)
    model = cp_model.CpModel()
    starts, ends = [], []
    resources = [[] for _ in range(sum(TRAP_CAPACITIES))]
    options = []
    for i, c in enumerate(queue):
        if c.width > max(TRAP_CAPACITIES):
            raise ValueError(f"Oracle follows CircPack's one-trap limit: {c.name}")
        start = model.NewIntVar(0, horizon - c.depth, f"start_{i}")
        end = model.NewIntVar(c.depth, horizon, f"end_{i}")
        model.Add(end == start + c.depth)
        starts.append(start); ends.append(end)
        item_options = []
        for trap, cap in enumerate(TRAP_CAPACITIES):
            for qlocal in range(cap - c.width + 1):
                present = model.NewBoolVar(f"place_{i}_{trap}_{qlocal}")
                item_options.append(present)
                options.append((i, trap, qlocal, present))
                for q in range(trap * TRAP_CAPACITIES[0] + qlocal,
                               trap * TRAP_CAPACITIES[0] + qlocal + c.width):
                    interval = model.NewOptionalIntervalVar(
                        start, c.depth, end, present,
                        f"interval_{i}_{trap}_{qlocal}_q{q}")
                    resources[q].append(interval)
        model.AddExactlyOne(item_options)
    for intervals in resources:
        model.AddNoOverlap(intervals)
    makespan = model.NewIntVar(0, horizon, "makespan")
    model.AddMaxEquality(makespan, ends)
    model.Minimize(makespan)
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 120.0
    solver.parameters.num_search_workers = 1  # deterministic CPU run
    solver.parameters.random_seed = 0
    status = solver.Solve(model)
    if status != cp_model.OPTIMAL:
        raise RuntimeError(f"exact packing CP-SAT did not prove optimality: {solver.StatusName(status)}")
    chosen = []
    for i, trap, qlocal, present in options:
        if solver.BooleanValue(present):
            chosen.append({"job": queue[i].circuit_id, "trap": trap,
                           "qubit_start": trap * TRAP_CAPACITIES[0] + qlocal,
                           "start": solver.Value(starts[i]), "end": solver.Value(ends[i]),
                           "width": queue[i].width})
    assert len(chosen) == len(queue)
    # Independent legality check for the returned integral placement.
    for a, b in itertools.combinations(chosen, 2):
        time_overlap = max(a["start"], b["start"]) < min(a["end"], b["end"])
        a0, a1 = a["qubit_start"], a["qubit_start"] + a["width"]
        b0, b1 = b["qubit_start"], b["qubit_start"] + b["width"]
        assert not (time_overlap and max(a0, b0) < min(a1, b1))
    return solver.Value(makespan), chosen


def run_placement(catalog: list[Circuit], seeds: int = 30, n: int = 5):
    rows = []
    traces = []
    seed = 20554
    attempts = 0
    while len(rows) < seeds and attempts < seeds * 10:
        q = sample_queue(catalog, seed, n, f"place-{seed}")
        attempts += 1
        seed += 1
        if sum(c.two_qubit_gates for c in q) >= ALPHA:
            continue  # isolate one-batch placement, no cutoff transition
        start = time.perf_counter()
        baseline = _circpack_worker(q, 0, alpha=sum(c.two_qubit_gates for c in q) + 1)
        baseline_wall = time.perf_counter() - start
        oracle_start = time.perf_counter()
        oracle_ms, placement = exact_rect_packing(q)
        solver_elapsed = time.perf_counter() - oracle_start
        check_workers([baseline])
        rows.append({"seed": seed - 1, "queue_size": n,
                     "two_qubit_gates": sum(c.two_qubit_gates for c in q),
                     "baseline_makespan_layers": baseline.makespan,
                     "exact_oracle_makespan_layers": oracle_ms,
                     "baseline_utilization_percent": 100 * sum(c.width * c.depth for c in q) / (20 * baseline.makespan),
                     "oracle_utilization_percent": 100 * sum(c.width * c.depth for c in q) / (20 * oracle_ms),
                     "improvement_percent": 100 * (baseline.makespan - oracle_ms) / baseline.makespan,
                     "baseline_scheduler_seconds": baseline_wall,
                     "solver_seconds": solver_elapsed})
        traces.append({"seed": seed - 1,
                       "queue": [{"id": c.circuit_id, "benchmark": c.name, "width": c.width,
                                  "depth": c.depth, "two_qubit_gates": c.two_qubit_gates} for c in q],
                       "baseline_placements": [asdict(p) for p in baseline.placements],
                       "exact_placements": placement,
                       "exact_makespan_layers": oracle_ms})
    if len(rows) < seeds:
        raise RuntimeError(f"only found {len(rows)} one-batch workloads after {attempts} attempts")
    return rows, traces


def batch_cost(items: list[Circuit]) -> int:
    # alpha above the subtotal suppresses Algorithm 2's cutoff; the same
    # Skyline ordering/placement code is retained inside each candidate batch.
    total = sum(c.two_qubit_gates for c in items)
    worker = _circpack_worker(items, 0, alpha=total + 1)
    check_workers([worker])
    return worker.makespan


def exact_contiguous_batch_partition(queue: list[Circuit], alpha: int = ALPHA):
    """DP over legal cutoff locations in the original width-sorted job order.

    A closed batch must first reach alpha.  The crossing job can overshoot by
    at most max_job_gates-1, matching the after-placement rule.  Unlike the
    baseline, the DP may defer the cutoff while remaining within that same
    overshoot bound; it never reorders jobs or changes the alpha rule.
    """
    ordered = sorted(queue, key=lambda c: -c.width)
    n = len(ordered)
    cap = alpha + max((c.two_qubit_gates for c in ordered), default=1) - 1
    dp = [None] * (n + 1)
    dp[n] = (0, [])
    costs = {}
    for i in range(n - 1, -1, -1):
        gate_sum = 0
        best = None
        for j in range(i + 1, n + 1):
            batch = ordered[i:j]
            gate_sum += ordered[j - 1].two_qubit_gates
            if gate_sum > cap:
                break
            is_final = j == n
            if not is_final and gate_sum < alpha:
                continue
            key = tuple(c.circuit_id for c in batch)
            cost = costs.setdefault(key, batch_cost(batch))
            tail_cost, tail = dp[j]
            candidate = (cost + tail_cost, [batch] + tail)
            if best is None or candidate[0] < best[0]:
                best = candidate
        dp[i] = best
    if dp[0] is None:
        raise RuntimeError("no legal alpha partition exists")
    return dp[0][0], dp[0][1], cap


def run_batches(catalog: list[Circuit], seeds: int = 30, n: int = 20):
    rows = []
    traces = []
    for seed in range(20554, 20554 + seeds):
        queue = sample_queue(catalog, seed, n, f"batch-{seed}")
        baseline = _circpack_worker(queue, 0, alpha=ALPHA)
        check_workers([baseline])
        assert sorted(p.circuit_id for p in baseline.placements) == sorted(c.circuit_id for c in queue)
        oracle_start = time.perf_counter()
        oracle_ms, groups, cap = exact_contiguous_batch_partition(queue)
        oracle_seconds = time.perf_counter() - oracle_start
        assert oracle_ms <= baseline.makespan
        cuts = len(groups) - 1
        gate_sums = [sum(c.two_qubit_gates for c in g) for g in groups]
        assert all(ALPHA <= s <= cap for s in gate_sums[:-1])
        assert gate_sums[-1] <= cap
        baseline_gate_sums = [sum(p.two_qubit_gates for p in baseline.placements if p.batch == b)
                              for b in range(len(baseline.batch_makespans))]
        assert all(ALPHA <= s <= cap for s in baseline_gate_sums[:-1])
        assert baseline_gate_sums[-1] <= cap
        rows.append({"seed": seed, "queue_size": n,
                     "queue_2q_gates": sum(c.two_qubit_gates for c in queue),
                     "baseline_makespan_layers": baseline.makespan,
                     "boundary_oracle_makespan_layers": oracle_ms,
                     "baseline_cutoffs": baseline.cutoffs,
                     "oracle_cutoffs": cuts,
                     "baseline_utilization_percent": 100 * sum(c.width*c.depth for c in queue) / (20*baseline.makespan),
                     "oracle_utilization_percent": 100 * sum(c.width*c.depth for c in queue) / (20*oracle_ms),
                     "baseline_scheduler_seconds": baseline.scheduling_seconds,
                     "boundary_oracle_seconds": oracle_seconds,
                     "improvement_percent": 100 * (baseline.makespan-oracle_ms)/baseline.makespan,
                     "alpha": ALPHA, "soft_batch_gate_cap": cap,
                     "oracle_batch_gate_sums": gate_sums})
        traces.append({"seed": seed,
                       "queue": [{"id": c.circuit_id, "benchmark": c.name, "width": c.width,
                                  "depth": c.depth, "two_qubit_gates": c.two_qubit_gates} for c in queue],
                       "baseline_batch_makespans": baseline.batch_makespans,
                       "baseline_batch_gate_sums": baseline_gate_sums,
                       "baseline_cutoffs": baseline.cutoffs,
                       "oracle_batch_members": [[c.circuit_id for c in g] for g in groups],
                       "oracle_batch_gate_sums": gate_sums,
                       "oracle_makespan_layers": oracle_ms})
    return rows, traces


def summary(rows, fields):
    result = {"replicates": len(rows)}
    for field in fields:
        values = [float(r[field]) for r in rows]
        result[field] = {"mean": statistics.mean(values),
                         "sd": statistics.stdev(values) if len(values) > 1 else 0.0,
                         "median": statistics.median(values),
                         "min": min(values), "max": max(values)}
    if "improvement_percent" in fields:
        result["positive_improvement_replicates"] = sum(r["improvement_percent"] > 0 for r in rows)
    return result


def write_csv(path: Path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--metrics", type=Path, default=ROOT / "results/reference_table3.csv")
    ap.add_argument("--assignment-seeds", type=int, default=30)
    ap.add_argument("--placement-seeds", type=int, default=100)
    ap.add_argument("--batch-seeds", type=int, default=30)
    ap.add_argument("--batch-sizes", nargs="+", type=int, default=[20, 100, 200])
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    catalog = load_catalog(args.metrics)
    assignment, assignment_traces = run_assignment(catalog, args.assignment_seeds)
    placement, placement_traces = run_placement(catalog, args.placement_seeds, n=5)
    batch_runs = {n: run_batches(catalog, args.batch_seeds, n=n) for n in args.batch_sizes}
    batches = [row for rows, _ in batch_runs.values() for row in rows]
    write_csv(OUT / "worker_assignment_raw.csv", assignment)
    write_csv(OUT / "skyline_placement_raw.csv", placement)
    for n, (rows, traces) in batch_runs.items():
        write_csv(OUT / f"cutoff_boundary_n{n}_raw.csv", rows)
        (OUT / f"cutoff_boundary_n{n}_traces.json").write_text(json.dumps(traces, indent=2), encoding="utf-8")
    (OUT / "skyline_placement_traces.json").write_text(json.dumps(placement_traces, indent=2), encoding="utf-8")
    (OUT / "worker_assignment_traces.json").write_text(json.dumps(assignment_traces, indent=2), encoding="utf-8")
    report = {
        "metadata": {"input_metrics": str(args.metrics), "input_metrics_sha256": __import__("hashlib").sha256(args.metrics.read_bytes()).hexdigest(),
                     "audit_script_sha256": __import__("hashlib").sha256(Path(__file__).read_bytes()).hexdigest(),
                     "git_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                     "python_version": platform.python_version(),
                     "queue_sampling": "Python random.Random(seed), uniform with replacement from Table 3 entries 1-8",
                     "seed_schedule": "a fresh Random(seed) stream per workload size and experiment family",
                     "seeds": {"assignment": [20554, 20554+args.assignment_seeds-1],
                               "placement_acceptance": f"consecutive seeds from 20554; first {args.placement_seeds} queues with total 2Q<170",
                               "batch": [20554, 20554+args.batch_seeds-1]},
                     "device": {"qubits": 20, "trap_capacities": list(TRAP_CAPACITIES), "alpha_2q": ALPHA},
                     "timing_unit": "published circuit-depth layers; no physical microseconds",
                     "metric_basis": "published Table 3 width/depth/2Q gate counts (input workload dimensions); independent of the local pytket rebase pass",
                     "solver": {"name": "OR-Tools CP-SAT", "version": __import__("ortools").__version__, "num_search_workers": 1, "random_seed": 0},
                     "source_limitation": "No upstream CircPack repository/source snapshot is available in this workspace; baseline is the checked-in reproduction."},
        "worker_assignment": summary(assignment, ["baseline_makespan_layers", "assignment_oracle_makespan_layers", "improvement_percent", "baseline_utilization_percent", "oracle_utilization_percent", "baseline_scheduler_seconds", "assignment_oracle_seconds"]),
        "skyline_placement": summary(placement, ["baseline_makespan_layers", "exact_oracle_makespan_layers", "improvement_percent", "baseline_utilization_percent", "oracle_utilization_percent", "baseline_scheduler_seconds", "solver_seconds"]),
        "cutoff_boundary_by_queue_size": {
            str(n): summary(rows, ["baseline_makespan_layers", "boundary_oracle_makespan_layers", "improvement_percent", "baseline_cutoffs", "oracle_cutoffs", "baseline_utilization_percent", "oracle_utilization_percent", "baseline_scheduler_seconds", "boundary_oracle_seconds"])
            for n, (rows, _) in batch_runs.items()},
    }
    (OUT / "experiment_summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
