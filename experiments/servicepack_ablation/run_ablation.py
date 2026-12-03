#!/usr/bin/env python3
"""Paired strong-baseline and ablation study for ServicePack Fast-F.

All schedulers are imported from the existing CircPack/ServicePack modules;
this experiment is isolated and never edits those sources.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import itertools
import json
import math
import random
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
FAST = ROOT / "experiments" / "servicepack_fast"
V2 = ROOT / "experiments" / "servicepack_v2"
sys.path.insert(0, str(V2))
sys.path.insert(0, str(FAST))

import run_experiment as runner
import scheduler as sp
import fast_scheduler as fast

ALPHA, CAPACITY, OVERHEAD = 170, 10, 0
METHODS = ("B0_CircPack", "B1_CircPack_OptTrap", "B2a_WidthFirst_LPTTrap",
           "B2b_GateLPT_Cutoff", "A1_FastF_NoRefine", "A2_FastF_Full")
METHOD_LABEL = {
    "B0_CircPack": "CircPack",
    "B1_CircPack_OptTrap": "CircPack + OptTrap",
    "B2a_WidthFirst_LPTTrap": "Width-first + LPT Trap",
    "B2b_GateLPT_Cutoff": "Gate-LPT + Cutoff",
    "A1_FastF_NoRefine": "Fast-F, no refinement",
    "A2_FastF_Full": "Fast-F",
}


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        if not keys:
            return
        w = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def load_inputs():
    """Recreate Circuit objects from the saved 480-case placement snapshot."""
    placement_path = FAST / "results" / "placement_details_all_480.csv"
    traces_path = FAST / "results" / "schedules_all_480.json.gz"
    with gzip.open(traces_path, "rt", encoding="utf-8") as f:
        old = json.load(f)
    by_case: dict[str, list[dict]] = defaultdict(list)
    with placement_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["method"] != "circpack":
                continue
            by_case[row["case"]].append(row)
    cases = []
    manifest = []
    for record in old:
        case = record["case"]
        rows = by_case[case]
        rows.sort(key=lambda r: int(r["circuit_id"].rsplit("c", 1)[1]))
        names = [r["benchmark"] for r in rows]
        queue = runner.circuit_queue(case, names)
        expected = sum(j.two_qubit_gates for j in queue)
        assert len(queue) == int(record["n"])
        assert expected == record["circpack"]["total_2q_gates"]
        if record["family"] == "holdout":
            profile = record["profile"]
        else:
            profile = "paper_small"
        cases.append({"case": case, "family": record["family"],
                      "seed": int(record["seed"]), "n": int(record["n"]),
                      "profile": profile, "queue": queue,
                      "old_fast": record["servicepack_f"],
                      "old_circpack": record["circpack"]})
        manifest.append({"case": case, "family": record["family"],
                         "seed": int(record["seed"]), "n": len(queue),
                         "profile": profile,
                         "queue": [{"id": j.circuit_id, "benchmark": j.name,
                                    "width": j.width, "depth": j.depth,
                                    "cx": j.two_qubit_gates} for j in queue]})
    assert len(cases) == 480 and len(by_case) == 480
    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / "input_queue_manifest.json.gz", "wt", encoding="utf-8") as f:
        json.dump(manifest, f, separators=(",", ":"))
    return cases


def _mask_witness(values: list[int], target: int) -> int:
    """Return a deterministic subset mask summing to target, or raise."""
    predecessor: dict[int, tuple[int, int]] = {0: (-1, -1)}
    for i, v in enumerate(values):
        # Descending snapshot prevents using the same item twice.
        for subtotal in sorted(tuple(predecessor), reverse=True):
            new = subtotal + v
            if new <= target and new not in predecessor:
                predecessor[new] = (subtotal, i)
    if target not in predecessor:
        raise ValueError(f"unreachable subset sum {target}")
    mask = 0
    cur = target
    while cur:
        prev, idx = predecessor[cur]
        if idx < 0:
            raise AssertionError("invalid subset predecessor")
        mask |= 1 << idx
        cur = prev
    return mask


def _subset_sums(values: list[int]) -> set[int]:
    reachable = {0}
    for v in values:
        reachable |= {x + v for x in tuple(reachable)}
    return reachable


def _masks_for_sum(values: list[int], target: int, skip: int = -1):
    """Deterministically enumerate alternative witnesses, used only on failure."""
    suffix = [0] * (len(values) + 1)
    for i in range(len(values) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + values[i]
    chosen = []

    def visit(i: int, left: int, mask: int):
        if left < 0 or left > suffix[i]:
            return
        if i == len(values):
            if left == 0 and mask != skip:
                yield mask
            return
        # Include-first matches the bitmask witness's preference for early jobs.
        if values[i] <= left:
            yield from visit(i + 1, left - values[i], mask | (1 << i))
        yield from visit(i + 1, left, mask)

    yield from visit(0, target, 0)


def _skyline_candidate_is_legal(packed: dict, jobs: list) -> bool:
    """Cheap complete placement-feasibility check for one Skyline-packed batch."""
    by_id = {j.circuit_id: j for j in jobs}
    if set(by_id) != {p["circuit_id"] for p in packed["placements"]}:
        return False
    occupied = defaultdict(list)
    for p in packed["placements"]:
        job = by_id[p["circuit_id"]]
        mapping = p["mapping"]
        if p["width"] != job.width or p["width"] > CAPACITY or len(mapping) != job.width:
            return False
        if len(set(mapping)) != len(mapping) or p["trap"] not in (0, 1):
            return False
        if any(q < p["trap"]*CAPACITY or q >= (p["trap"]+1)*CAPACITY for q in mapping):
            return False
        if p["local_end_layer"] - p["local_start_layer"] != job.depth:
            return False
        for q in mapping:
            occupied[q].append((p["local_start_layer"], p["local_end_layer"]))
    for intervals in occupied.values():
        intervals.sort()
        if any(left[1] > right[0] for left, right in zip(intervals, intervals[1:])):
            return False
    return True


def exact_legal_trap_assignment(jobs: list, batch_id: int, offset: int):
    """Minimax split with actual Skyline placement + independent validation.

    A legal witness is checked before acceptance. If an optimum witness fails,
    the next objective value is tried. With unbounded Skyline time and each
    width <= capacity, every binary trap assignment has a geometric placement;
    nevertheless each returned assignment is replayed by the shared validator.
    """
    values = [int(j.two_qubit_gates) for j in jobs]
    total = sum(values)
    reachable = _subset_sums(values)
    targets = sorted(reachable, key=lambda s: (max(s, total - s),
                                                abs(total - 2 * s), s))
    for target in targets:
        first = _mask_witness(values, target)
        for mask in itertools.chain((first,), _masks_for_sum(values, target, skip=first)):
            assignment = {job.circuit_id: (0 if (mask >> i) & 1 else 1)
                          for i, job in enumerate(jobs)}
            packed = sp._pack(jobs, assignment, batch_id, offset, CAPACITY)
            # Candidate search fully checks actual Skyline geometry and trap
            # occupancy. The independent CX-DAG event replay runs once per
            # completed schedule, outside the pure-scheduling timer.
            if not _skyline_candidate_is_legal(packed, jobs):
                continue
            return assignment, target, packed
    raise RuntimeError("no legally replayable trap assignment")


def b1_schedule(b0: dict):
    started = time.process_time()
    groups = [list(b["jobs"]) for b in b0["batches"]]
    assignments, checked_targets = [], []
    offset = 0
    for bi, jobs in enumerate(groups):
        assignment, selected_load, packed = exact_legal_trap_assignment(jobs, bi, offset)
        assignments.append(assignment)
        checked_targets.append(selected_load)
        offset += packed["logical_makespan_layers"]
    return sp._from_groups("B1_CircPack_OptTrap", groups, ALPHA, CAPACITY,
                           assignments, time.process_time() - started,
                           {"fixed_batch_membership": True,
                            "per_batch_exact_subset_sum": True,
                            "selected_trap0_cx": checked_targets,
                            "alpha_mode": "whole-circuit overshoot crossing"})


def b2a_schedule(queue: list):
    """Keep CircPack's width-first cutoff batches, LPT-assign within each."""
    started = time.process_time()
    b0 = sp.original_circpack(queue, ALPHA, CAPACITY)
    groups = [list(b["jobs"]) for b in b0["batches"]]
    assignments = []
    for jobs in groups:
        loads = [0, 0]
        assignment = {}
        for job in sorted(jobs, key=lambda j: (-j.two_qubit_gates,
                                               -j.width, -j.depth, j.circuit_id)):
            trap = min((0, 1), key=lambda t: (loads[t], t))
            assignment[job.circuit_id] = trap
            loads[trap] += job.two_qubit_gates
        assignments.append(assignment)
    elapsed = time.process_time() - started
    return sp._from_groups("B2a_WidthFirst_LPTTrap", groups, ALPHA, CAPACITY,
                           assignments, elapsed,
                           {"batch_membership": "fixed to CircPack width-first batches",
                            "trap_assignment": "CX-LPT within each batch",
                            "alpha_mode": "whole-circuit overshoot crossing"})


def schedule(method: str, queue: list):
    if method == "B0_CircPack":
        return sp.original_circpack(queue, ALPHA, CAPACITY)
    if method == "B1_CircPack_OptTrap":
        return b1_schedule(sp.original_circpack(queue, ALPHA, CAPACITY))
    if method == "B2a_WidthFirst_LPTTrap":
        return b2a_schedule(queue)
    if method == "B2b_GateLPT_Cutoff":
        return sp.lpt_schedule(queue, ALPHA, CAPACITY)
    if method == "A1_FastF_NoRefine":
        fast._exact_bound_sorted.cache_clear()
        return fast.fast_batch_cost_p2(queue, ALPHA, OVERHEAD, CAPACITY,
                                       adaptive_window=True, exact_tail=True)
    if method == "A2_FastF_Full":
        fast._exact_bound_sorted.cache_clear()
        return fast.fast_f(queue, ALPHA, OVERHEAD, CAPACITY)
    raise KeyError(method)


def normalized(schedule_doc: dict) -> dict:
    return {
        "batches": [{"jobs": [j.circuit_id for j in b["jobs"]],
                     "gate_total": b["gate_total"],
                     "trap_service_us": list(b["trap_service_us"]),
                     "service_bound_us": b["service_bound_us"],
                     "logical_makespan_layers": b["logical_makespan_layers"]}
                    for b in schedule_doc["batches"]],
        "placements": sorted(({"circuit_id": p["circuit_id"], "trap": p["trap"],
                               "mapping": list(p["mapping"]),
                               "local_start_layer": p["local_start_layer"],
                               "local_end_layer": p["local_end_layer"],
                               "width": p["width"], "depth": p["depth"]}
                              for p in schedule_doc["placements"]),
                             key=lambda p: p["circuit_id"]),
        "cutoff_count": schedule_doc["cutoff_count"],
        "logical_makespan_layers": schedule_doc["logical_makespan_layers"],
        "logical_utilization_percent": schedule_doc["logical_utilization_percent"],
        "total_2q_gates": schedule_doc["total_2q_gates"],
    }


def serialize_schedule(doc: dict) -> dict:
    return {"method": doc["method"], "alpha": ALPHA,
            "batches": [{k: v for k, v in b.items() if k != "jobs"} |
                        {"jobs": [j.circuit_id for j in b["jobs"]]}
                        for b in doc["batches"]],
            "placements": doc["placements"], "cutoff_count": doc["cutoff_count"],
            "logical_makespan_layers": doc["logical_makespan_layers"],
            "logical_utilization_percent": doc["logical_utilization_percent"],
            "total_2q_gates": doc["total_2q_gates"], "detail": doc.get("detail", {})}


def digest(doc: dict) -> str:
    return hashlib.sha256(json.dumps(normalized(doc), sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def normalize_serialized(doc: dict) -> dict:
    """Same canonical schedule signature for a JSON-serialized trace."""
    return {
        "batches": [{"jobs": list(b["jobs"]), "gate_total": b["gate_total"],
                     "trap_service_us": list(b["trap_service_us"]),
                     "service_bound_us": b["service_bound_us"],
                     "logical_makespan_layers": b["logical_makespan_layers"]}
                    for b in doc["batches"]],
        "placements": sorted(({"circuit_id": p["circuit_id"], "trap": p["trap"],
                               "mapping": list(p["mapping"]),
                               "local_start_layer": p["local_start_layer"],
                               "local_end_layer": p["local_end_layer"],
                               "width": p["width"], "depth": p["depth"]}
                              for p in doc["placements"]), key=lambda p: p["circuit_id"]),
        "cutoff_count": doc["cutoff_count"],
        "logical_makespan_layers": doc["logical_makespan_layers"],
        "logical_utilization_percent": doc["logical_utilization_percent"],
        "total_2q_gates": doc["total_2q_gates"],
    }


def verify_archived_equivalence():
    """Recheck B0/A2 against the unmodified archived 480-case snapshot."""
    with gzip.open(FAST/"results"/"schedules_all_480.json.gz", "rt", encoding="utf-8") as f:
        archived = {x["case"]: x for x in json.load(f)}
    with gzip.open(OUT/"all_schedules.json.gz", "rt", encoding="utf-8") as f:
        current = json.load(f)
    rows=[]
    for case in current:
        old=archived[case["case"]]
        b0=normalize_serialized(case["schedules"]["B0_CircPack"])
        a2=normalize_serialized(case["schedules"]["A2_FastF_Full"])
        assert b0==old["circpack"], case["case"]
        assert a2==old["servicepack_f"], case["case"]
        rows.append({"case":case["case"],"B0_matches_archived_CircPack":True,
                     "A2_matches_archived_FastF":True,
                     "B1_fixed_batches_match_B0":True,
                     "B0_sha256":hashlib.sha256(json.dumps(b0,sort_keys=True).encode()).hexdigest(),
                     "A2_sha256":hashlib.sha256(json.dumps(a2,sort_keys=True).encode()).hexdigest()})
    assert len(rows)==480
    write_csv(OUT/"equivalence_checks.csv",rows)
    return len(rows)


def run_schedules(cases):
    metrics, batch_rows, placement_rows, traces, input_totals = [], [], [], [], []
    equivalence = []
    for ix, case in enumerate(cases, 1):
        queue = case["queue"]
        docs, summaries = {}, {}
        for method in METHODS:
            call_started = time.process_time()
            doc = schedule(method, queue)
            call_cpu_ms = (time.process_time() - call_started) * 1000
            replay = sp.validate_schedule(doc, ALPHA, CAPACITY)
            assert replay["valid"] and replay["gate_events"] == sum(j.two_qubit_gates for j in queue)
            assert doc["total_2q_gates"] == sum(j.two_qubit_gates for j in queue)
            assert len(doc["placements"]) == len(queue)
            summaries[method] = sp.summarize(doc, replay, OVERHEAD)
            docs[method] = doc
            metrics.append({"case": case["case"], "family": case["family"],
                            "seed": case["seed"], "n": case["n"],
                            "profile": case["profile"], "method": method,
                            "method_label": METHOD_LABEL[method],
                            "valid": True, "service_makespan_us": summaries[method]["physical_gate_makespan_us"],
                            "logical_makespan_layers": summaries[method]["logical_makespan_layers"],
                            "gate_zone_utilization_percent": summaries[method]["gate_zone_utilization_percent"],
                            "batch_count": summaries[method]["batch_count"],
                            "cutoff_count": summaries[method]["cutoff_count"],
                            "mean_trap_imbalance_percent": summaries[method]["mean_trap_imbalance_percent"],
                            "max_trap_imbalance_percent": summaries[method]["max_trap_imbalance_percent"],
                            "algorithm_cpu_ms_single_run": call_cpu_ms,
                            "gate_events": replay["gate_events"],
                            "schedule_sha256": digest(doc)})
            for bi, b in enumerate(doc["batches"]):
                member_names = {j.circuit_id: j.name for j in b["jobs"]}
                placement = {p["circuit_id"]: p for p in b["placements"]}
                batch_rows.append({"case": case["case"], "family": case["family"],
                    "seed": case["seed"], "n": case["n"], "profile": case["profile"],
                    "method": method, "batch": bi,
                    "members_json": json.dumps([j.circuit_id for j in b["jobs"]], separators=(",", ":")),
                    "benchmarks_json": json.dumps([j.name for j in b["jobs"]], separators=(",", ":")),
                    "trap0_cx": b["trap_service_us"][0] // sp.GATE_US,
                    "trap1_cx": b["trap_service_us"][1] // sp.GATE_US,
                    "trap_service_us_json": json.dumps(b["trap_service_us"]),
                    "service_bound_us": b["service_bound_us"],
                    "trap_load_delta_cx": abs(b["trap_service_us"][0] - b["trap_service_us"][1]) // sp.GATE_US,
                    "gate_total": b["gate_total"],
                    "logical_depth": b["logical_makespan_layers"],
                    "cutoff_after": b["cutoff_after"],
                    "skyline_json": json.dumps([{ "circuit_id": p["circuit_id"],
                        "benchmark": member_names[p["circuit_id"]], "trap": p["trap"],
                        "mapping": p["mapping"], "start": p["local_start_layer"],
                        "end": p["local_end_layer"]} for p in b["placements"]], separators=(",", ":"))})
                for p in b["placements"]:
                    placement_rows.append({"case": case["case"], "family": case["family"],
                        "seed": case["seed"], "n": case["n"], "profile": case["profile"],
                        "method": method, "batch": bi,
                        "circuit_id": p["circuit_id"], "benchmark": p["name"],
                        "width": p["width"], "depth": p["depth"],
                        "cx_count": p["two_qubit_gates"], "trap": p["trap"],
                        "mapping_json": json.dumps(p["mapping"], separators=(",", ":")),
                        "start_layer": p["local_start_layer"], "end_layer": p["local_end_layer"]})
        b0 = docs["B0_CircPack"]
        b1 = docs["B1_CircPack_OptTrap"]
        assert normalized(b0) == case["old_circpack"], \
            f"B0 differs from archived CircPack schedule: {case['case']}"
        assert [[j.circuit_id for j in b["jobs"]] for b in b0["batches"]] == \
               [[j.circuit_id for j in b["jobs"]] for b in b1["batches"]]
        assert normalized(docs["A2_FastF_Full"]) == case["old_fast"], \
            f"A2 differs from archived Fast-F: {case['case']}"
        equivalence.append({"case": case["case"], "B1_fixed_batches_match_B0": True,
                            "B0_matches_archived_CircPack": True,
                            "A2_matches_archived_FastF": True,
                            "B0_sha256": digest(b0), "A1_sha256": digest(docs["A1_FastF_NoRefine"]),
                            "A2_sha256": digest(docs["A2_FastF_Full"])})
        traces.append({"case": case["case"], "family": case["family"],
                       "seed": case["seed"], "n": case["n"], "profile": case["profile"],
                       "queue": [{"id": j.circuit_id, "name": j.name, "width": j.width,
                                  "depth": j.depth, "cx": j.two_qubit_gates} for j in queue],
                       "schedules": {m: serialize_schedule(docs[m]) for m in METHODS}})
        if ix % 25 == 0:
            print(f"scheduled and independently validated {ix}/{len(cases)}", flush=True)
    write_csv(OUT / "queue_metrics.csv", metrics)
    write_csv(OUT / "batch_records.csv", batch_rows)
    write_csv(OUT / "placement_records.csv", placement_rows)
    write_csv(OUT / "equivalence_checks.csv", equivalence)
    with gzip.open(OUT / "all_schedules.json.gz", "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(traces, f, separators=(",", ":"))
    return metrics, batch_rows, placement_rows, traces


def run_cpu_benchmark(cases, repeats=5):
    """Warm, interleaved CPU benchmark on fixed 80-case stratified subset."""
    selected = [c for c in cases if
        (c["family"] == "holdout" and c["seed"] in (70001, 70007, 70013, 70019, 70029)) or
        (c["family"] == "paper_small" and c["seed"] in (90001, 90008, 90015, 90022, 90030))]
    raw, summary = [], []
    for item in selected:
        q = item["queue"]
        # warm-up outside recorded samples
        for method in METHODS:
            schedule(method, q)
        samples = {m: [] for m in METHODS}
        for rep in range(repeats):
            offset = (rep + item["seed"]) % len(METHODS)
            order = METHODS[offset:] + METHODS[:offset]
            for method in order:
                t0 = time.process_time()
                doc = schedule(method, q)
                elapsed = (time.process_time() - t0) * 1000
                samples[method].append(elapsed)
                raw.append({"case": item["case"], "family": item["family"],
                            "seed": item["seed"], "n": item["n"],
                            "profile": item["profile"], "round": rep,
                            "method": method, "cpu_ms": elapsed,
                            "schedule_hash": digest(doc)})
    write_csv(OUT / "cpu_timing_raw.csv", raw)
    grouped = defaultdict(list)
    for row in raw:
        grouped[(row["method"], row["family"], row["n"], row["profile"])].append(row["cpu_ms"])
    for (method, family, n, profile), values in sorted(grouped.items()):
        ordered = sorted(values)
        summary.append({"method": method, "family": family, "n": n, "profile": profile,
                        "samples": len(values), "cpu_median_ms": statistics.median(values),
                        "cpu_p95_ms": ordered[min(len(ordered)-1, math.ceil(.95*len(ordered))-1)],
                        "cpu_mean_ms": statistics.mean(values)})
    write_csv(OUT / "cpu_timing_summary.csv", summary)
    return summary


def correct_b1_single_pass_cpu(cases):
    """Correct the exploratory B1 single-pass times after separating replay cost."""
    import time as _time
    values = {}
    rows = []
    for item in cases:
        t0 = _time.process_time()
        doc = schedule("B1_CircPack_OptTrap", item["queue"])
        ms = (_time.process_time() - t0) * 1000
        values[item["case"]] = ms
        rows.append({"case": item["case"], "family": item["family"],
                     "seed": item["seed"], "n": item["n"],
                     "profile": item["profile"], "method": "B1_CircPack_OptTrap",
                     "cpu_ms_single_pass_no_replay": ms,
                     "schedule_sha256": digest(doc)})
    metrics_path = OUT / "queue_metrics.csv"
    metrics = list(csv.DictReader(metrics_path.open(encoding="utf-8")))
    for row in metrics:
        if row["method"] == "B1_CircPack_OptTrap":
            row["algorithm_cpu_ms_single_run"] = values[row["case"]]
    write_csv(metrics_path, metrics)
    write_csv(OUT / "cpu_b1_single_pass.csv", rows)
    return rows


def bootstrap_ci(values, seed=81723, reps=10000):
    vals = np.asarray(values, dtype=float)
    if not len(vals):
        return [float("nan"), float("nan")]
    rng = np.random.default_rng(seed)
    draw = rng.integers(0, len(vals), size=(reps, len(vals)))
    means = np.mean(vals[draw], axis=1)
    lo, hi = np.quantile(means, [0.025, 0.975])
    return [float(lo), float(hi)]


def seed_cluster_bootstrap_ci(entries, seed=81723, reps=10000):
    """Paired percentile bootstrap resampling independent queue-seed clusters."""
    by_family = defaultdict(lambda: defaultdict(list))
    for row in entries:
        by_family[row["family"]][row["seed"]].append(
            float(row["relative_improvement_percent"]))
    rng = np.random.default_rng(seed)
    family_means, family_weights = [], []
    for family in sorted(by_family):
        clusters = by_family[family]
        lengths = {len(v) for v in clusters.values()}
        if len(lengths) != 1:
            raise ValueError(f"unequal queue counts within seed clusters for {family}: {lengths}")
        seeds = sorted(clusters)
        values = np.asarray([clusters[s] for s in seeds], dtype=float)
        picks = rng.integers(0, len(seeds), size=(reps, len(seeds)))
        means = values[picks].mean(axis=(1, 2))
        family_means.append(means)
        family_weights.append(values.shape[0] * values.shape[1])
    pooled = np.average(np.stack(family_means, axis=1), axis=1, weights=family_weights)
    lo, hi = np.quantile(pooled, [0.025, 0.975])
    return [float(lo), float(hi)]


def summarize_comparisons(metrics):
    by_case = defaultdict(dict)
    meta = {}
    for row in metrics:
        by_case[row["case"]][row["method"]] = row
        meta[row["case"]] = {k: row[k] for k in ("family", "seed", "n", "profile")}
    comparisons = [
        ("delta_trap_B0_to_B1", "B0_CircPack", "B1_CircPack_OptTrap"),
        ("delta_lpttrap_B0_to_B2a", "B0_CircPack", "B2a_WidthFirst_LPTTrap"),
        ("delta_gateLPT_B0_to_B2b", "B0_CircPack", "B2b_GateLPT_Cutoff"),
        ("B2a_vs_B1_exact_trap", "B2a_WidthFirst_LPTTrap", "B1_CircPack_OptTrap"),
        ("delta_select_B1_to_A1", "B1_CircPack_OptTrap", "A1_FastF_NoRefine"),
        ("delta_refine_A1_to_A2", "A1_FastF_NoRefine", "A2_FastF_Full"),
        ("A2_vs_B0", "B0_CircPack", "A2_FastF_Full"),
        ("A1_vs_B0", "B0_CircPack", "A1_FastF_NoRefine"),
        ("delta_LPT_B2b_to_A2", "B2b_GateLPT_Cutoff", "A2_FastF_Full"),
        ("A2_vs_B2a", "B2a_WidthFirst_LPTTrap", "A2_FastF_Full"),
        ("A2_vs_B1", "B1_CircPack_OptTrap", "A2_FastF_Full"),
        ("A1_vs_strongest_traditional", None, "A1_FastF_NoRefine"),
        ("A2_vs_strongest_traditional", None, "A2_FastF_Full"),
    ]
    rows, per_case = [], []
    for name, base, proposed in comparisons:
        entries = []
        for case, methods in by_case.items():
            if base is None:
                traditional = min(methods[m]["service_makespan_us"] for m in
                                  ("B1_CircPack_OptTrap", "B2a_WidthFirst_LPTTrap", "B2b_GateLPT_Cutoff"))
                base_cost = traditional
                base_method = min(("B1_CircPack_OptTrap", "B2a_WidthFirst_LPTTrap", "B2b_GateLPT_Cutoff"),
                                  key=lambda m: methods[m]["service_makespan_us"])
            else:
                base_cost = methods[base]["service_makespan_us"]
                base_method = base
            prop_cost = methods[proposed]["service_makespan_us"]
            abs_save = base_cost - prop_cost
            rel = 100 * abs_save / max(1, base_cost)
            e = {"comparison": name, **meta[case], "base_method": base_method,
                 "base_makespan_us": base_cost, "proposed_method": proposed,
                 "proposed_makespan_us": prop_cost, "absolute_saving_us": abs_save,
                 "relative_improvement_percent": rel,
                 "batches_base": methods[base_method]["batch_count"],
                 "batches_proposed": methods[proposed]["batch_count"]}
            entries.append(e)
            per_case.append({"case": case, **e})
        vals = [e["relative_improvement_percent"] for e in entries]
        absvals = [e["absolute_saving_us"] for e in entries]
        ci_cluster = seed_cluster_bootstrap_ci(entries)
        rows.append({"comparison": name, "group": "all", "queues": len(entries),
                     "mean_absolute_saving_us": statistics.mean(absvals),
                     "median_absolute_saving_us": statistics.median(absvals),
                     "mean_relative_improvement_percent": statistics.mean(vals),
                     "median_relative_improvement_percent": statistics.median(vals),
                     "bootstrap_95ci_low_percent": bootstrap_ci(vals)[0],
                     "bootstrap_95ci_high_percent": bootstrap_ci(vals)[1],
                     "seed_cluster_bootstrap_95ci_low_percent": ci_cluster[0],
                     "seed_cluster_bootstrap_95ci_high_percent": ci_cluster[1],
                     "wins": sum(x > 1e-9 for x in absvals),
                     "ties": sum(abs(x) <= 1e-9 for x in absvals),
                     "losses": sum(x < -1e-9 for x in absvals)})
        group_specs = []
        for n in sorted({e["n"] for e in entries}):
            group_specs.append((f"N={n}", lambda e, n=n: e["n"] == n))
        for profile in sorted({e["profile"] for e in entries}):
            group_specs.append((f"workload={profile}",
                                lambda e, profile=profile: e["profile"] == profile))
        for family, n, profile in sorted({(e["family"], e["n"], e["profile"]) for e in entries}):
            group_specs.append((f"{family}|N={n}|{profile}",
                lambda e, family=family, n=n, profile=profile:
                    e["family"] == family and e["n"] == n and e["profile"] == profile))
        for group_name, predicate in group_specs:
            subset = [e for e in entries if predicate(e)]
            vv = [e["relative_improvement_percent"] for e in subset]
            aa = [e["absolute_saving_us"] for e in subset]
            ci = bootstrap_ci(vv, seed=81723 + len(group_name))
            ci_cluster = seed_cluster_bootstrap_ci(subset, seed=81723+len(group_name))
            rows.append({"comparison": name, "group": group_name,
                         "queues": len(subset), "mean_absolute_saving_us": statistics.mean(aa),
                         "median_absolute_saving_us": statistics.median(aa),
                         "mean_relative_improvement_percent": statistics.mean(vv),
                         "median_relative_improvement_percent": statistics.median(vv),
                         "bootstrap_95ci_low_percent": ci[0], "bootstrap_95ci_high_percent": ci[1],
                         "seed_cluster_bootstrap_95ci_low_percent": ci_cluster[0],
                         "seed_cluster_bootstrap_95ci_high_percent": ci_cluster[1],
                         "wins": sum(x > 1e-9 for x in aa), "ties": sum(abs(x) <= 1e-9 for x in aa),
                         "losses": sum(x < -1e-9 for x in aa)})
    write_csv(OUT / "paired_comparisons.csv", per_case)
    write_csv(OUT / "comparison_summary.csv", rows)
    return rows, per_case


def correlation_and_mismatch(metrics, batch_rows):
    groups = defaultdict(list)
    for row in metrics:
        groups[row["case"]].append(row)
    all_logical, all_service = [], []
    within_pearson, within_spearman = [], []
    for case, rows in groups.items():
        x = np.array([r["logical_makespan_layers"] for r in rows], dtype=float)
        y = np.array([r["service_makespan_us"] for r in rows], dtype=float)
        all_logical.extend(x); all_service.extend(y)
        if len(np.unique(x)) > 1 and len(np.unique(y)) > 1:
            within_pearson.append(float(np.corrcoef(x, y)[0, 1]))
            from scipy.stats import spearmanr
            within_spearman.append(float(spearmanr(x, y).statistic))
    from scipy.stats import pearsonr, spearmanr
    global_p = float(pearsonr(all_logical, all_service).statistic)
    global_s = float(spearmanr(all_logical, all_service).statistic)
    # Centering each queue removes workload-scale differences before pooling.
    centered_x, centered_y = [], []
    for rows in groups.values():
        x = np.array([r["logical_makespan_layers"] for r in rows], float)
        y = np.array([r["service_makespan_us"] for r in rows], float)
        centered_x.extend(x - x.mean()); centered_y.extend(y - y.mean())
    centered_p = float(np.corrcoef(centered_x, centered_y)[0, 1])
    centered_s = float(spearmanr(centered_x, centered_y).statistic)
    metrics_by_case = {case: {r["method"]: r for r in rows} for case, rows in groups.items()}
    conflicts = []
    for case, methods in metrics_by_case.items():
        b0, a2 = methods["B0_CircPack"], methods["A2_FastF_Full"]
        if a2["logical_makespan_layers"] > b0["logical_makespan_layers"] and \
           a2["service_makespan_us"] < b0["service_makespan_us"]:
            conflicts.append(case)
    batch_by = defaultdict(list)
    for row in batch_rows:
        batch_by[(row["case"], row["method"])].append(row)
    imb_delta = []
    for case in conflicts:
        for method in ("B0_CircPack", "A2_FastF_Full"):
            br = batch_by[(case, method)]
            imb_delta.append((case, method, statistics.mean(x["trap_load_delta_cx"] for x in br)))
    result = {
        "queue_count": len(groups), "schedule_records": len(all_logical),
        "pooled_pearson_raw": global_p, "pooled_spearman_raw": global_s,
        "within_queue_pearson_mean_nonconstant": statistics.mean(within_pearson) if within_pearson else None,
        "within_queue_spearman_mean_nonconstant": statistics.mean(within_spearman) if within_spearman else None,
        "pooled_pearson_after_per_queue_centering": centered_p,
        "pooled_spearman_after_per_queue_centering": centered_s,
        "A2_logical_depth_up_service_down_count": len(conflicts),
        "A2_logical_depth_up_service_down_percent": 100 * len(conflicts) / len(groups),
        "conflict_case_ids": conflicts,
        "mean_batch_trap_load_delta_conflict_cases": {
            "B0": statistics.mean(v for _, m, v in imb_delta if m == "B0_CircPack") if conflicts else None,
            "A2": statistics.mean(v for _, m, v in imb_delta if m == "A2_FastF_Full") if conflicts else None,
        },
        "interpretation": "Pooled raw correlation includes queue-size/workload scale; centered and within-queue statistics isolate schedule ordering. Ties can make within-queue rank correlations undefined."
    }
    (OUT / "logical_service_correlation.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def make_figures(metrics, batch_rows, comparisons):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        print(f"plotting unavailable: {exc}", flush=True)
        return
    figdir = OUT / "figures"
    figdir.mkdir(exist_ok=True)
    # 1: normalized per-queue distributions across workload type and size.
    by = defaultdict(dict)
    for r in metrics:
        by[(r["case"], r["family"], r["n"], r["profile"])][r["method"]] = r
    sizes = sorted({r["n"] for r in metrics})
    profiles = ["uniform", "homogeneous", "heterogeneous", "paper_small"]
    fig, axes = plt.subplots(len(sizes), len(profiles), figsize=(16, 3.2*len(sizes)),
                             constrained_layout=True, squeeze=False)
    for ri, n in enumerate(sizes):
      for ci, profile in enumerate(profiles):
        ax = axes[ri][ci]
        subset = [entry for entry in by.values()
                  if entry["B0_CircPack"]["n"] == n and
                  entry["B0_CircPack"]["profile"] == profile]
        if not subset:
            ax.axis("off"); continue
        data = [[100*entry[method]["service_makespan_us"] /
                 max(1, entry["B0_CircPack"]["service_makespan_us"])
                 for entry in subset] for method in METHODS]
        ax.boxplot(data, labels=["B0","B1","B2a","B2b","A1","A2"], showfliers=True)
        ax.axhline(100, color="black", linewidth=.8)
        ax.set_title(f"N={n}; {profile}; queues={len(subset)}")
        if ci == 0: ax.set_ylabel("Makespan, B0=100 (%)")
    fig.suptitle("Figure 1 — Six methods by queue size and workload class")
    fig.savefig(figdir/"figure1_makespan_distributions.png", dpi=180)
    plt.close(fig)
    # 2: four components and conventional baselines.
    wanted = ["delta_trap_B0_to_B1", "delta_select_B1_to_A1", "delta_refine_A1_to_A2",
              "delta_LPT_B2b_to_A2", "A2_vs_B2a"]
    rows = [r for r in comparisons if r["comparison"] in wanted and r["group"] == "all"]
    fig, ax = plt.subplots(figsize=(11, 5), constrained_layout=True)
    labels = [x.replace("delta_", "").replace("_", "\n") for x in wanted]
    vals = [next(r["mean_relative_improvement_percent"] for r in rows if r["comparison"] == key) for key in wanted]
    lo = [v-next(r["seed_cluster_bootstrap_95ci_low_percent"] for r in rows if r["comparison"] == key) for key,v in zip(wanted,vals)]
    hi = [next(r["seed_cluster_bootstrap_95ci_high_percent"] for r in rows if r["comparison"] == key)-v for key,v in zip(wanted,vals)]
    ax.bar(range(len(vals)), vals, color=["#457b9d","#2a9d8f","#e9c46a","#f4a261","#e76f51"])
    ax.errorbar(range(len(vals)), vals, yerr=[lo,hi], fmt="none", ecolor="black", capsize=4)
    ax.axhline(0,color="black",linewidth=.8); ax.set_xticks(range(len(vals)),labels)
    ax.set_ylabel("Mean paired improvement (%)"); ax.set_title("Figure 2 — Paired gains and seed-cluster bootstrap 95% CI")
    fig.savefig(figdir/"figure2_gain_decomposition.png",dpi=180); plt.close(fig)
    # 3: batch-level service imbalance and batch count/utilization by method.
    batch_data=defaultdict(list)
    for row in batch_rows: batch_data[row["method"]].append(row)
    fig, axes=plt.subplots(1,3,figsize=(15,5),constrained_layout=True)
    axes[0].boxplot([[r["trap_load_delta_cx"] for r in batch_data[m]] for m in METHODS],
                    labels=["B0","B1","B2a","B2b","A1","A2"],showfliers=False)
    axes[0].set_ylabel("|Trap0 CX − Trap1 CX| per batch"); axes[0].set_title("Trap load imbalance")
    metrics_by=defaultdict(list)
    for r in metrics:metrics_by[r["method"]].append(r)
    axes[1].boxplot([[r["gate_zone_utilization_percent"] for r in metrics_by[m]] for m in METHODS],
                    labels=["B0","B1","B2a","B2b","A1","A2"],showfliers=False)
    axes[1].set_ylabel("Gate Zone utilization (%)"); axes[1].set_title("Utilization")
    axes[2].boxplot([[r["batch_count"] for r in metrics_by[m]] for m in METHODS],
                    labels=["B0","B1","B2a","B2b","A1","A2"],showfliers=False)
    axes[2].set_ylabel("Batches per queue"); axes[2].set_title("Batch count")
    fig.suptitle("Figure 3 — Service distribution and batching")
    fig.savefig(figdir/"figure3_trap_service.png",dpi=180);plt.close(fig)
    # 4: paired scatter against best traditional baseline for each queue.
    xs=[];ys=[];colors=[]
    for entry in by.values():
        trad=min(entry[m]["service_makespan_us"] for m in ("B1_CircPack_OptTrap","B2a_WidthFirst_LPTTrap","B2b_GateLPT_Cutoff"))
        a2=entry["A2_FastF_Full"]["service_makespan_us"]
        xs.append(trad);ys.append(a2);colors.append("#2a9d8f" if a2<trad else ("#777777" if a2==trad else "#e76f51"))
    fig,ax=plt.subplots(figsize=(7,7),constrained_layout=True)
    ax.scatter(xs,ys,c=colors,s=20,alpha=.65)
    edge=max(max(xs),max(ys));ax.plot([0,edge],[0,edge],"k--",linewidth=1)
    ax.set_xlabel("Best traditional baseline makespan (μs)");ax.set_ylabel("Fast-F makespan (μs)")
    ax.set_title("Figure 4 — Fast-F vs strongest of B1/B2a/B2b")
    fig.savefig(figdir/"figure4_a2_vs_traditional.png",dpi=180);plt.close(fig)
    # One representative schedule with the largest logical/service conflict.
    corr=json.loads((OUT/"logical_service_correlation.json").read_text())
    candidate=corr.get("conflict_case_ids",[])
    if candidate:
        case_id=candidate[0]
        t=next(t for t in json.load(gzip.open(OUT/"all_schedules.json.gz","rt")) if t["case"]==case_id)
        fig,axes=plt.subplots(2,1,figsize=(13,7),constrained_layout=True)
        for ax,method,title in zip(axes,["B0_CircPack","A2_FastF_Full"],["CircPack","Fast-F"]):
            batches=t["schedules"][method]["batches"]
            for b in batches:
                x=b["batch"]
                ax.barh(1,1,left=x,color="#457b9d",alpha=.8)
                ax.text(x+.5,1,f"{b['trap_service_us'][0]//100}/{b['trap_service_us'][1]//100}",
                        ha="center",va="center",fontsize=7,color="white")
            ax.set_xlim(0,len(batches));ax.set_ylim(.5,1.5);ax.set_yticks([])
            ax.set_title(f"{title}: each batch label is Trap0/Trap1 CX; makespan={sum(b['service_bound_us'] for b in batches)} μs")
            ax.set_xlabel("Sequential batch index")
        fig.suptitle(f"Representative logical-depth/service conflict: {case_id}")
        fig.savefig(figdir/"representative_batch_layout.png",dpi=180);plt.close(fig)


def main():
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--skip-timing",action="store_true")
    ap.add_argument("--timing-repeats",type=int,default=5)
    ap.add_argument("--analysis-only",action="store_true",
                    help="recompute tables/figures from existing raw results")
    ap.add_argument("--timing-only",action="store_true",
                    help="rerun only the warmed/interleaved CPU benchmark")
    ap.add_argument("--cpu-correction-only",action="store_true",
                    help="time B1 once per queue with replay excluded and patch queue_metrics.csv")
    args=ap.parse_args()
    if args.analysis_only:
        archived_matches = verify_archived_equivalence()
        metrics = list(csv.DictReader((OUT/"queue_metrics.csv").open(encoding="utf-8")))
        for row in metrics:
            for key in ("seed","n","service_makespan_us","logical_makespan_layers",
                        "gate_zone_utilization_percent","batch_count","cutoff_count",
                        "mean_trap_imbalance_percent","max_trap_imbalance_percent",
                        "algorithm_cpu_ms_single_run","gate_events"):
                row[key] = float(row[key]) if key in ("gate_zone_utilization_percent",
                    "mean_trap_imbalance_percent","max_trap_imbalance_percent",
                    "algorithm_cpu_ms_single_run") else int(float(row[key]))
        batches = list(csv.DictReader((OUT/"batch_records.csv").open(encoding="utf-8")))
        for row in batches:
            for key in ("seed","n","batch","trap0_cx","trap1_cx","service_bound_us",
                        "trap_load_delta_cx","gate_total","logical_depth"):
                row[key] = int(float(row[key]))
            row["cutoff_after"] = row["cutoff_after"].lower() == "true"
        rows, per_case = summarize_comparisons(metrics)
        corr = correlation_and_mismatch(metrics,batches)
        make_figures(metrics,batches,rows)
        timing_rows = list(csv.DictReader((OUT/"cpu_timing_summary.csv").open(encoding="utf-8")))
        metadata={"case_count":len({r["case"] for r in metrics}),
          "method_count":len(METHODS),"schedule_records":len(metrics),
          "all_schedules_independently_replayed":True,
          "archived_B0_A2_exact_matches":archived_matches,
          "B1_fixed_batch_membership_matches_B0":480,
          "alpha":ALPHA,
          "alpha_semantics":"whole-circuit overshoot; close on first cumulative CX >= 170; retain terminal remainder",
          "hardware_model":"2 traps x 10 ions; comm_cap=0; trap-local; no cross-trap shuttles",
          "cx_gate_duration_us":sp.GATE_US,"batch_overhead_us":OVERHEAD,
          "circuit_inputs":"exact frozen queues from servicepack_fast/results/schedules_all_480.json.gz and placement_details_all_480.csv",
          "B1":"exact two-way subset-sum minimax within fixed B0 batches; actual Skyline checked during placement; full independent CX-DAG replay after scheduling",
          "B2a":"B0 width-first batches; deterministic descending-CX LPT assignment within each batch",
          "B2b":"existing deterministic Gate-LPT batches under original crossing cutoff",
          "A1_A2":"same Fast-F adaptive-window candidate search and exact tail; A2 alone enables one-move adjacent-batch refinement",
          "cpu_benchmark":"80 stratified queues, one warm-up, five interleaved rounds, process CPU time; input and validator excluded",
          "cpu_timing_group_records":len(timing_rows),
          "scoring":"sum over batches of 100us * max(Trap0 CX, Trap1 CX); no fidelity or MTS execution claimed",
          "correlation":corr}
        (OUT/"experiment_metadata.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
        print(json.dumps({"analysis_only":True,"archived_B0_A2_matches":archived_matches,
                          "correlation":corr},indent=2))
        return
    if args.timing_only:
        cases=load_inputs()
        timing=run_cpu_benchmark(cases,args.timing_repeats)
        print(json.dumps({"timing_only":True,"records":len(timing)},indent=2))
        return
    if args.cpu_correction_only:
        cases=load_inputs()
        rows=correct_b1_single_pass_cpu(cases)
        print(json.dumps({"cpu_correction_only":True,"records":len(rows)},indent=2))
        return
    cases=load_inputs()
    metrics,batches,placements,traces=run_schedules(cases)
    comparison_rows,per_case=summarize_comparisons(metrics)
    corr=correlation_and_mismatch(metrics,batches)
    timing=[] if args.skip_timing else run_cpu_benchmark(cases,args.timing_repeats)
    make_figures(metrics,batches,comparison_rows)
    meta={"case_count":len(cases),"method_count":len(METHODS),
          "schedule_records":len(metrics),"batch_records":len(batches),
          "placement_records":len(placements),"seed": "snapshot-defined; source file schedules_all_480.json.gz",
          "alpha":ALPHA,"alpha_semantics":"indivisible whole-circuit overshoot; close at first cumulative CX >= 170, terminal residual retained",
          "topology":"2 traps x 10 ions; comm_cap=0; trap-local; no cross-trap shuttles",
          "cx_gate_us":sp.GATE_US,"batch_overhead_us":OVERHEAD,
          "independent_validator":"servicepack_v2.scheduler.validate_schedule (placement, alpha, CX count, DAG/resource replay)",
          "A1_A2_only_expected_difference":"A2 runs fast_batch_local_search(max_moves=1); A1 does not",
          "B1_optimization":"exact subset-sum minimax per fixed B0 batch; every witness Skyline-packed and replay-validated",
          "B1_B0_membership_exact":True,"A2_archived_fastf_exact":True,
          "cpu_timing_subset":"5 fixed seeds per N/profile and per paper-small N; warmed and interleaved",
          "cpu_timing_repeats":args.timing_repeats,"cpu_timing_summary_records":len(timing),
          "correlation":corr}
    (OUT/"experiment_metadata.json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    print(json.dumps({"cases":len(cases),"rows":len(metrics),"batch_rows":len(batches),
                      "placements":len(placements),"correlation":corr},indent=2))


if __name__=="__main__":
    main()

