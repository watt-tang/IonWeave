"""Result-preserving hot-path implementation of ServicePack F.

The original ServicePack code remains untouched in ``servicepack_v2``. This
module keeps the same adaptive-window candidates, score tuple, exact tail, and
local-search traversal order, while replacing repeated Python list scans with
per-window subset tables and incremental two-batch deltas.
"""
from __future__ import annotations

import bisect
import math
import sys
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments" / "servicepack_v2"))
import scheduler as base

GATE_US = base.GATE_US


@lru_cache(maxsize=200_000)
def _exact_bound_sorted(gates: tuple[int, ...]) -> int:
    """Exact two-bin service bound, keyed by a canonical gate multiset."""
    total = 0
    reachable = 1
    for weight in gates:
        total += weight
        reachable |= reachable << weight
    low = (reachable & ((1 << (total // 2 + 1)) - 1)).bit_length() - 1
    return max(low, total - low) * GATE_US


def _exact_bound_jobs(jobs) -> int:
    return _exact_bound_sorted(tuple(sorted(int(j.two_qubit_gates) for j in jobs)))


def _adaptive_window_fast(remaining, alpha: int):
    n = len(remaining)
    gates = [int(j.two_qubit_gates) for j in remaining]
    if n <= 12:
        return n, n, 0.0, gates
    mean = sum(gates) / n
    variance = sum((x - mean) ** 2 for x in gates) / n
    cv = math.sqrt(variance) / max(1.0, mean)
    base_window = 6 if n <= 32 else 8
    if cv >= 0.65:
        base_window += 2
    if alpha >= 250:
        base_window += 2
    base_window = min(10, base_window)
    limit = min(12, n)
    window = base_window
    prefix = sum(gates[:window])
    while window < limit and prefix < alpha:
        new_window = min(limit, window + 2)
        prefix += sum(gates[window:new_window])
        window = new_window
    return window, limit, cv, gates


def _window_tables(pool):
    """Build all subset summaries once; mask order matches itertools order."""
    n = len(pool)
    size = 1 << n
    gates = np.fromiter((int(j.two_qubit_gates) for j in pool), dtype=np.int64, count=n)
    areas = np.fromiter((int(j.width) * int(j.depth) for j in pool), dtype=np.int64, count=n)
    depths = np.fromiter((int(j.depth) for j in pool), dtype=np.int64, count=n)
    ids = [j.circuit_id for j in pool]
    monotonic_ids = ids == sorted(ids)
    masks = np.arange(size, dtype=np.int64)
    sums = np.zeros(size, dtype=np.int64)
    maxima = np.zeros(size, dtype=np.int64)
    area_sums = np.zeros(size, dtype=np.int64)
    max_depths = np.zeros(size, dtype=np.int64)
    rank = np.zeros(size, dtype=np.int64)
    for idx in range(n):
        selected = (masks & (1 << idx)) != 0
        sums[selected] += gates[idx]
        maxima[selected] = np.maximum(maxima[selected], gates[idx])
        area_sums[selected] += areas[idx]
        max_depths[selected] = np.maximum(max_depths[selected], depths[idx])
        rank[selected] += 1 << (n - idx - 1)
    return {
        "n": n, "full": size - 1, "gates": gates, "sums": sums,
        "maxima": maxima, "areas": area_sums, "depths": max_depths,
        "rank": rank, "ids": ids, "monotonic_ids": monotonic_ids,
    }


def _indices(mask: int, n: int):
    """Yield chosen pool indices in the reference's ascending index order."""
    for i in range(n):
        if mask & (1 << i):
            yield i


def _tie_key(mask: int, table: dict):
    if table["monotonic_ids"]:
        # For equal cardinality, lexicographically smaller selected indices are
        # equivalent to a larger reversed-bit rank.
        return -table["rank"][mask]
    ids = table["ids"]
    return tuple(sorted(ids[i] for i in _indices(mask, table["n"])))


def _subset_exact_bound(mask: int, table: dict) -> int:
    gates = table["gates"]
    values = []
    while mask:
        bit = mask & -mask
        values.append(int(gates[bit.bit_length() - 1]))
        mask ^= bit
    return _exact_bound_sorted(tuple(sorted(values)))


def _continuation_lb_values(total_gates: int, largest_gate: int, alpha: int,
                            overhead_us: int, strict: bool) -> int:
    if total_gates <= 0:
        return 0
    service_lb = max(largest_gate, math.ceil(total_gates / 2)) * GATE_US
    max_gates = max(1, alpha if strict else alpha + largest_gate - 1)
    batch_lb = max(1, math.ceil(total_gates / max_gates))
    return service_lb + batch_lb * overhead_us


def fast_batch_cost_p2(queue, alpha: int = 170, overhead_us: int = 0,
                       capacity: int = 10, strict: bool = False,
                       adaptive_window: bool = True,
                       exact_tail: bool = True) -> dict:
    """Fast, deterministically equivalent implementation of the F batch stage."""
    started = time.process_time()
    remaining = list(queue)
    groups = []
    decisions = []

    while remaining:
        gate_values = [int(j.two_qubit_gates) for j in remaining]
        total_remaining = sum(gate_values)
        if exact_tail and len(remaining) <= 8:
            tail = base.exact_joint(remaining, alpha, overhead_us, capacity,
                                    strict, max_jobs=8)
            groups.extend([list(b["jobs"]) for b in tail["batches"]])
            decisions.append({"reason": "exact residual queue",
                              "remaining_count": len(remaining),
                              "tail_batch_count": len(tail["batches"])})
            break

        if adaptive_window:
            window, limit, cv, gate_values = _adaptive_window_fast(remaining, alpha)
        else:
            window, limit, cv = min(8, len(remaining)), min(12, len(remaining)), None
        if strict:
            # Retained for utility; production Fast-F uses original crossing semantics.
            window = min(limit, len(remaining))
        elif total_remaining < alpha:
            groups.append(remaining)
            decisions.append({"reason": "sub-alpha terminal"})
            break

        pool = remaining[:window]
        table = _window_tables(pool)
        full_mask = table["full"]
        outside_max = max(gate_values[window:], default=0)
        mask_array = np.arange(1, full_mask + 1, dtype=np.int64)
        candidate_sums = table["sums"][1:]
        candidate_maxima = table["maxima"][1:]
        if strict:
            valid = candidate_sums <= alpha
        else:
            valid = (candidate_sums >= alpha) & ((candidate_sums - candidate_maxima) < alpha)
        candidates = mask_array[valid].tolist()

        if strict:
            candidates.sort(key=lambda mask: (-table["sums"][mask],
                mask.bit_count(), _tie_key(mask, table)))

        # Preserve the original special legal terminal candidate, even when the
        # adaptive prefix is smaller than the remaining queue.
        append_full = (not strict and base.crossing_valid(remaining, alpha)
                       and len(remaining) <= 12)

        if not strict:
            candidates.sort(key=lambda mask: (table["sums"][mask] - alpha,
                mask.bit_count(), _tie_key(mask, table)))

        best_score = None
        best_jobs = None
        scored_candidate_count = len(candidates) + int(append_full)
        for mask in candidates:
            picked_gates = table["sums"][mask]
            picked_max = table["maxima"][mask]
            rest_gates = total_remaining - picked_gates
            rest_max = max(outside_max, table["maxima"][full_mask ^ mask])
            cost = _subset_exact_bound(mask, table) + overhead_us
            if strict:
                future = (0 if rest_gates == 0 else
                          _continuation_lb_values(rest_gates, rest_max, alpha, overhead_us, True))
                overshoot = alpha - picked_gates
            else:
                future = _continuation_lb_values(rest_gates, rest_max, alpha, overhead_us, False)
                overshoot = picked_gates - alpha
            area = table["areas"][mask]
            depth_lb = max(table["depths"][mask], math.ceil(area / (2 * capacity)))
            score = (cost + future, overshoot, depth_lb,
                     mask.bit_count(), _tie_key(mask, table))
            if best_score is None or score < best_score:
                best_score = score
                best_jobs = [pool[i] for i in _indices(mask, table["n"])]

        if append_full:
            picked = list(remaining)
            cost = _exact_bound_jobs(picked) + overhead_us
            area = sum(j.width * j.depth for j in picked)
            depth_lb = max(max(j.depth for j in picked), math.ceil(area / (2 * capacity)))
            if [j.circuit_id for j in remaining] == sorted(j.circuit_id for j in remaining):
                terminal_tie = -((1 << len(remaining)) - 1)
            else:
                terminal_tie = tuple(sorted(j.circuit_id for j in picked))
            score = (cost, sum(j.two_qubit_gates for j in picked) - alpha,
                     depth_lb, len(picked), terminal_tie)
            # Full terminal batch in the reference is appended after prefix subsets.
            if best_score is None or score < best_score:
                best_score, best_jobs = score, picked

        if not strict and best_jobs is None:
            picked = []
            gates = 0
            for job in remaining:
                picked.append(job)
                gates += job.two_qubit_gates
                if gates >= alpha:
                    break
            best_jobs = picked
            scored_candidate_count = 1
        if strict and best_jobs is None:
            raise ValueError("strict cap has no feasible batch")

        groups.append(best_jobs)
        decisions.append({
            "selected_ids": [j.circuit_id for j in best_jobs],
            "gate_total": sum(j.two_qubit_gates for j in best_jobs),
            "candidate_count": scored_candidate_count,
            "overhead_us": overhead_us,
            "window_base": window, "window_limit": limit, "cx_cv": cv,
        })
        selected_ids = {j.circuit_id for j in best_jobs}
        remaining = [j for j in remaining if j.circuit_id not in selected_ids]

    name = ("I_adaptive_p2_strict" if strict else "I_adaptive_p2") if adaptive_window or exact_tail else (
        "D_batch_cost_p2_strict" if strict else "D_batch_cost_p2")
    return base._from_groups(name, groups, alpha, capacity,
        elapsed=time.process_time() - started,
        detail={"lookahead": "exact current two-bin assignment plus valid service/overhead lower bound for remaining jobs",
                "decisions": decisions, "overhead_us": overhead_us,
                "adaptive_window": adaptive_window, "exact_tail": exact_tail})


def _cross_valid(total: int, largest: int, alpha: int, final: bool, strict: bool) -> bool:
    if strict:
        return total <= alpha
    if final:
        # Match batch_local_search.legal(): every batch must contain at least
        # one tenant, including the terminal residual batch.
        return total > 0 and (total < alpha or (total >= alpha and total - largest < alpha))
    return total >= alpha and total - largest < alpha


def _sorted_remove_add(values: tuple[int, ...], remove: int | None,
                       add: int | None) -> tuple[int, ...]:
    if remove is not None:
        idx = bisect.bisect_left(values, remove)
        if idx == len(values) or values[idx] != remove:
            raise AssertionError("local-search gate multiset lost a tenant")
        values = values[:idx] + values[idx + 1:]
    if add is not None:
        idx = bisect.bisect_left(values, add)
        values = values[:idx] + (add,) + values[idx:]
    return values


def _max_after_remove(values: tuple[int, ...], remove: int) -> int:
    """Maximum of a group after removing one gate count, with duplicates."""
    if len(values) <= 1:
        return 0
    if remove != values[-1] or (len(values) > 1 and values[-2] == remove):
        return values[-1]
    return values[-2]


def fast_batch_local_search(schedule: dict, alpha: int = 170,
                            overhead_us: int = 0, capacity: int = 10,
                            max_moves: int = 1, strict: bool = False) -> dict:
    """Adjacent batch descent using pair deltas instead of rebuilding the queue."""
    started = time.process_time()
    base_cpu = float(schedule.get("algorithm_cpu_s", 0.0))
    groups = [list(b["jobs"]) for b in schedule["batches"]]
    accepted = 0

    for _ in range(max_moves):
        pair_cache = []
        for group in groups:
            values = tuple(sorted(int(j.two_qubit_gates) for j in group))
            total = sum(values)
            largest = values[-1] if values else 0
            pair_cache.append((values, total, largest,
                               _exact_bound_sorted(values) + overhead_us))
        best_delta = 0
        best_move = None

        for i in range(len(groups) - 1):
            left, right = groups[i], groups[i + 1]
            lv, lsum, lmax, lcost = pair_cache[i]
            rv, rsum, rmax, rcost = pair_cache[i + 1]
            right_final = i + 1 == len(groups) - 1
            old_pair_cost = lcost + rcost

            # Move left -> right, preserving reference traversal and append order.
            for li, job in enumerate(left):
                g = int(job.two_qubit_gates)
                new_l_sum = lsum - g
                new_l_max = _max_after_remove(lv, g)
                new_r_sum = rsum + g
                new_r_max = max(rmax, g)
                if not _cross_valid(new_l_sum, new_l_max, alpha, False, strict):
                    continue
                if not _cross_valid(new_r_sum, new_r_max, alpha, right_final, strict):
                    continue
                lvalues = _sorted_remove_add(lv, g, None)
                rvalues = _sorted_remove_add(rv, None, g)
                delta = (_exact_bound_sorted(lvalues) + _exact_bound_sorted(rvalues)
                         + 2 * overhead_us - old_pair_cost)
                if delta < best_delta:
                    best_delta = delta; best_move = ("left_to_right", i, li, None)

            # Move right -> left.
            for ri, job in enumerate(right):
                g = int(job.two_qubit_gates)
                new_l_sum = lsum + g
                new_l_max = max(lmax, g)
                new_r_sum = rsum - g
                new_r_max = _max_after_remove(rv, g)
                if not _cross_valid(new_l_sum, new_l_max, alpha, False, strict):
                    continue
                if not _cross_valid(new_r_sum, new_r_max, alpha, right_final, strict):
                    continue
                lvalues = _sorted_remove_add(lv, None, g)
                rvalues = _sorted_remove_add(rv, g, None)
                delta = (_exact_bound_sorted(lvalues) + _exact_bound_sorted(rvalues)
                         + 2 * overhead_us - old_pair_cost)
                if delta < best_delta:
                    best_delta = delta; best_move = ("right_to_left", i, None, ri)

            # Swap tenants across adjacent batches.
            for li, x in enumerate(left):
                gx = int(x.two_qubit_gates)
                l_without_max = _max_after_remove(lv, gx)
                for ri, y in enumerate(right):
                    gy = int(y.two_qubit_gates)
                    new_l_sum = lsum - gx + gy
                    new_l_max = max(l_without_max, gy)
                    new_r_sum = rsum - gy + gx
                    new_r_max = max(_max_after_remove(rv, gy), gx)
                    if not _cross_valid(new_l_sum, new_l_max, alpha, False, strict):
                        continue
                    if not _cross_valid(new_r_sum, new_r_max, alpha, right_final, strict):
                        continue
                    lvalues = _sorted_remove_add(lv, gx, gy)
                    rvalues = _sorted_remove_add(rv, gy, gx)
                    delta = (_exact_bound_sorted(lvalues) + _exact_bound_sorted(rvalues)
                             + 2 * overhead_us - old_pair_cost)
                    if delta < best_delta:
                        best_delta = delta; best_move = ("swap", i, li, ri)

        if best_move is None:
            break
        kind, i, li, ri = best_move
        left, right = groups[i], groups[i + 1]
        if kind == "left_to_right":
            moved = left[li]
            groups[i] = [j for k, j in enumerate(left) if k != li]
            groups[i + 1] = right + [moved]
        elif kind == "right_to_left":
            moved = right[ri]
            groups[i] = left + [moved]
            groups[i + 1] = [j for k, j in enumerate(right) if k != ri]
        else:
            x, y = left[li], right[ri]
            groups[i] = [y if k == li else j for k, j in enumerate(left)]
            groups[i + 1] = [x if k == ri else j for k, j in enumerate(right)]
        accepted += 1

    result = base._from_groups(
        "F_batch_local_search_strict" if strict else "F_batch_local_search",
        groups, alpha, capacity, elapsed=base_cpu + time.process_time() - started,
        detail={"accepted_moves": accepted, "overhead_us": overhead_us,
                "base_method": schedule.get("method"), "base_search_cpu_s": base_cpu,
                "strict": strict})
    return result


def fast_f(queue, alpha: int = 170, overhead_us: int = 0,
           capacity: int = 10, strict: bool = False) -> dict:
    started = time.process_time()
    batch_stage = fast_batch_cost_p2(queue, alpha, overhead_us, capacity, strict,
                                     adaptive_window=True, exact_tail=True)
    final = fast_batch_local_search(batch_stage, alpha, overhead_us, capacity,
                                    max_moves=1, strict=strict)
    final["algorithm_cpu_s"] = time.process_time() - started
    final["detail"]["fast_f"] = True
    return final
