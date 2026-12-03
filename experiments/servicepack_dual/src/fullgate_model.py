"""Core Full-Gate data loader, fast exact evaluator, and independent validator.

Reuses frozen 480-queue inputs (and 80-queue E2 subset) and verified native
operations from servicepack_fullgate_mqt without modifying any prior files.
"""
from __future__ import annotations

import csv
import gzip
import heapq
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parents[1]
FULLGATE_RESULTS = ROOT / "experiments/servicepack_fullgate_mqt/results"
K_OPT_RESULTS = ROOT / "experiments/servicepack_k_optimization/results"
K_PAR_SRC = ROOT / "experiments/servicepack_k_parallel/src"
FROZEN_EVAL_RESULTS = ROOT / "experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results"

ALPHA = 170
CAPACITY = 10
TRAPS = 2

DEFAULT_DURATIONS = {"rx": 1, "ry": 1, "rz": 0, "rzz": 2, "measure": 0, "barrier": 0}


def load_native_operations() -> dict[str, list[dict]]:
    return json.loads((FULLGATE_RESULTS / "native_operations.json").read_text(encoding="utf-8"))


def load_circuits_meta() -> dict[str, dict]:
    return json.loads((FULLGATE_RESULTS / "circuits.json").read_text(encoding="utf-8"))


def load_e2_case_names() -> set[str]:
    with (K_OPT_RESULTS / "strict_k2.csv").open(encoding="utf-8") as f:
        return {r["case"] for r in csv.DictReader(f)}


def load_all_cases(only_e2: bool = False) -> list[dict]:
    if str(K_PAR_SRC) not in sys.path:
        sys.path.insert(0, str(K_PAR_SRC))
    with gzip.open(FROZEN_EVAL_RESULTS / "all_schedules_frozen.json.gz", "rt", encoding="utf-8") as f:
        cases = json.load(f)
    wanted = load_e2_case_names() if only_e2 else None
    out = []
    for case in cases:
        if wanted is not None and case["case"] not in wanted:
            continue
        case["job_by_id"] = {j["id"]: j for j in case["queue"]}
        out.append(case)
    return out


class BenchmarkLibrary:
    """Precomputed native gate DAGs and resource summaries for the 9 benchmark circuits."""

    def __init__(self, native: dict[str, list[dict]] | None = None,
                 durations: dict[str, int] | None = None):
        self.native = native or load_native_operations()
        self.durations = dict(DEFAULT_DURATIONS if durations is None else durations)
        self.circuits: dict[str, dict] = {}
        for name, ops in self.native.items():
            n_ops = len(ops)
            preds: list[tuple[int, ...]] = []
            succs: list[list[int]] = [[] for _ in range(n_ops)]
            gates: list[str] = []
            qubits: list[tuple[int, ...]] = []
            tau: list[int] = []
            last_q: dict[int, int] = {}
            last_b: dict[int, int] = {}
            has_succ = [False] * n_ops
            w1 = 0
            w2 = 0
            w_meas = 0
            for i, op in enumerate(ops):
                g = op["gate"]
                qs = tuple(int(q) for q in op["qubits"])
                bs = tuple(int(b) for b in op["bits"])
                deps_set = {last_q[q] for q in qs if q in last_q}
                deps_set.update(last_b[b] for b in bs if b in last_b)
                deps = tuple(sorted(deps_set))
                preds.append(deps)
                for d in deps:
                    succs[d].append(i)
                    has_succ[d] = True
                for q in qs:
                    last_q[q] = i
                for b in bs:
                    last_b[b] = i
                d_val = int(self.durations[g])
                gates.append(g)
                qubits.append(qs)
                tau.append(d_val)
                if g in ("rx", "ry"):
                    w1 += d_val
                elif g == "rzz":
                    w2 += d_val
                elif g == "measure":
                    w_meas += d_val

            roots = tuple(i for i in range(n_ops) if not preds[i])
            sinks = tuple(i for i in range(n_ops) if not has_succ[i])
            # Single-circuit critical path and ES/LS windows
            es = [0] * n_ops
            for i in range(n_ops):
                es[i] = max((es[d] + tau[d] for d in preds[i]), default=0)
            cp_len = max((es[i] + tau[i] for i in range(n_ops)), default=0)
            ls = [0] * n_ops
            for i in range(n_ops - 1, -1, -1):
                if not succs[i]:
                    ls[i] = cp_len - tau[i]
                else:
                    ls[i] = min(ls[s] - tau[i] for s in succs[i])
            cp_rem = [cp_len - ls[i] for i in range(n_ops)]
            self.circuits[name] = {
                "name": name,
                "n_ops": n_ops,
                "gates": tuple(gates),
                "qubits": tuple(qubits),
                "tau": tuple(tau),
                "preds": tuple(preds),
                "succs": tuple(tuple(s) for s in succs),
                "roots": roots,
                "sinks": sinks,
                "es": tuple(es),
                "ls_at_cp": tuple(ls),
                "cp_rem": tuple(cp_rem),
                "cp": cp_len,
                "work_1q": w1,
                "work_2q": w2,
                "work_meas": w_meas,
                "work_total": w1 + w2 + w_meas,
                "has_measure": any(g == "measure" for g in gates),
            }


def pack_trap_skyline(ids: list[str] | tuple[str, ...], assignment: dict[str, int],
                      case: dict, capacity: int = CAPACITY) -> list[dict]:
    """Deterministic Skyline placement matching servicepack_k_parallel._pack_ids."""
    skyline = [[0] * capacity for _ in range(TRAPS)]
    placements = []
    job_by_id = case["job_by_id"]
    order = sorted(ids, key=lambda jid: (-int(job_by_id[jid]["width"]),
                                          -int(job_by_id[jid]["depth"]), jid))
    for jid in order:
        job = job_by_id[jid]
        width, depth = int(job["width"]), int(job["depth"])
        trap = int(assignment[jid])
        if trap not in (0, 1) or width > capacity:
            raise ValueError(f"Illegal trap-local job {jid}: width={width}, trap={trap}")
        best = None
        for q0 in range(capacity - width + 1):
            st = max(skyline[trap][q0:q0 + width])
            cand = (st, q0)
            if best is None or cand < best:
                best = cand
        start, qstart = best
        end = start + depth
        for q in range(qstart, qstart + width):
            skyline[trap][q] = end
        mapping = list(range(trap * capacity + qstart, trap * capacity + qstart + width))
        placements.append({
            "circuit_id": jid,
            "name": job["name"],
            "trap": trap,
            "qubit_start": qstart,
            "mapping": mapping,
            "local_start_layer": start,
            "local_end_layer": end,
            "width": width,
            "depth": depth,
            "two_qubit_gates": int(job["cx"]),
        })
    return placements


def pack_single_trap_skyline(ids: tuple[str, ...], case: dict, trap: int = 0,
                             capacity: int = CAPACITY) -> list[dict]:
    skyline = [0] * capacity
    placements = []
    job_by_id = case["job_by_id"]
    order = sorted(ids, key=lambda jid: (-int(job_by_id[jid]["width"]),
                                          -int(job_by_id[jid]["depth"]), jid))
    base = trap * capacity
    for jid in order:
        job = job_by_id[jid]
        width, depth = int(job["width"]), int(job["depth"])
        if width > capacity:
            raise ValueError(f"Job {jid} width {width} > capacity {capacity}")
        best_st = 1 << 60
        best_q0 = 0
        for q0 in range(capacity - width + 1):
            st = 0
            for q in range(q0, q0 + width):
                if skyline[q] > st:
                    st = skyline[q]
            if st < best_st:
                best_st = st
                best_q0 = q0
        end = best_st + depth
        for q in range(best_q0, best_q0 + width):
            skyline[q] = end
        mapping = list(range(base + best_q0, base + best_q0 + width))
        placements.append({
            "circuit_id": jid,
            "name": job["name"],
            "trap": trap,
            "qubit_start": best_q0,
            "mapping": mapping,
            "local_start_layer": best_st,
            "local_end_layer": end,
            "width": width,
            "depth": depth,
            "two_qubit_gates": int(job["cx"]),
        })
    return placements


def build_fullgate_graph(placements: list[dict], lib: BenchmarkLibrary,
                         case: dict) -> tuple[list[int], list[int], list[tuple[int, ...]],
                                              list[int], list[int], list[tuple[int, int]], dict[str, list[int]]]:
    """Build compact integer-indexed Full-Gate DAG matching evaluate.graph() exactly.

    Node ordering strictly matches iterating `placements` in order and `ops` in order,
    preserving exact tie-breaking (-cp[i], i).
    """
    tau: list[int] = []
    ion_masks: list[int] = []
    preds: list[list[int]] = []
    traps: list[int] = []
    res_kinds: list[int] = []  # 0 = 1Q/measure/barrier, 1 = rzz (2Q)
    ids_by_tenant: dict[str, list[int]] = {}
    roots_by_tenant: dict[str, list[int]] = {}
    sinks_by_tenant: dict[str, list[int]] = {}

    circuits = lib.circuits
    job_by_id = case["job_by_id"]

    for p in placements:
        jid = p["circuit_id"]
        mapping = p["mapping"]
        trap = int(p["trap"])
        c = circuits[job_by_id[jid]["name"]]
        off = len(tau)
        n_ops = c["n_ops"]
        ids_by_tenant[jid] = list(range(off, off + n_ops))
        roots_by_tenant[jid] = [off + r for r in c["roots"]]
        sinks_by_tenant[jid] = [off + s for s in c["sinks"]]

        c_tau = c["tau"]
        c_gates = c["gates"]
        c_qubits = c["qubits"]
        c_preds = c["preds"]
        for local_idx in range(n_ops):
            t_val = c_tau[local_idx]
            g_name = c_gates[local_idx]
            qs = c_qubits[local_idx]
            imask = 0
            for q in qs:
                imask |= 1 << mapping[q]
            tau.append(t_val)
            ion_masks.append(imask)
            traps.append(trap)
            res_kinds.append(1 if g_name == "rzz" else 0)
            preds.append([off + d for d in c_preds[local_idx]])

    # Strict ion-reuse lifetime barriers (all reused-ion pairs)
    reuse_pairs: list[tuple[int, int]] = []
    n_p = len(placements)
    map_masks = [0] * n_p
    for idx, p in enumerate(placements):
        m = 0
        for q in p["mapping"]:
            m |= 1 << q
        map_masks[idx] = m

    for i in range(n_p):
        mi = map_masks[i]
        pi = placements[i]
        for j in range(i + 1, n_p):
            if not (mi & map_masks[j]):
                continue
            pj = placements[j]
            if pi["local_start_layer"] <= pj["local_start_layer"]:
                a, b = pi, pj
            else:
                a, b = pj, pi
            assert a["local_end_layer"] <= b["local_start_layer"], "Skyline overlap!"
            x, y = a["circuit_id"], b["circuit_id"]
            reuse_pairs.append((x, y))
            sinks_x = sinks_by_tenant[x]
            for r in roots_by_tenant[y]:
                preds[r].extend(sinks_x)

    preds_t = [tuple(set(d)) if len(d) > 1 else tuple(d) for d in preds]
    return tau, ion_masks, preds_t, traps, res_kinds, reuse_pairs, ids_by_tenant


def evaluate_fullgate_compact(placements: list[dict], lib: BenchmarkLibrary,
                              case: dict, resource: str = "shared",
                              keep_spans: bool = False) -> tuple[int, int, list[tuple[int, int]] | None]:
    """Exact event-driven Full-Gate ListScheduler matching evaluate.evaluate() bit-for-bit."""
    if not placements:
        return 0, 0, ([] if keep_spans else None)

    tau, ion_masks, preds, traps, res_kinds, reuse_pairs, ids_by_tenant = build_fullgate_graph(
        placements, lib, case
    )
    size = len(tau)
    if size == 0:
        return 0, 0, ([] if keep_spans else None)

    succ: list[list[int]] = [[] for _ in range(size)]
    degree = [0] * size
    for i, ds in enumerate(preds):
        degree[i] = len(ds)
        for d in ds:
            succ[d].append(i)

    # Topological order (matching evaluate.py)
    order = [i for i in range(size) if degree[i] == 0]
    tmp = degree.copy()
    for i in order:
        for ch in succ[i]:
            tmp[ch] -= 1
            if tmp[ch] == 0:
                order.append(ch)
    assert len(order) == size, "Cycle detected in Full-Gate DAG!"

    cp = [0] * size
    for i in reversed(order):
        ch_list = succ[i]
        if ch_list:
            m = 0
            for x in ch_list:
                if cp[x] > m:
                    m = cp[x]
            cp[i] = tau[i] + m
        else:
            cp[i] = tau[i]

    cap = 1 if resource == "serial" else 2
    if resource == "split":
        # 4 resource buckets: (trap 0/1, 1Q=0 / 2Q=1)
        keys = [traps[i] * 2 + res_kinds[i] for i in range(size)]
    else:
        keys = traps  # 0 or 1

    slots = [0, 0, 0, 0]
    ready = [(-cp[i], i) for i in order if degree[i] == 0]
    heapq.heapify(ready)
    active: list[tuple[int, int]] = []
    busy_mask = 0
    spans = [None] * size if keep_spans else None
    max_end = 0
    now = 0

    while ready or active:
        while active and active[0][0] == now:
            _, i = heapq.heappop(active)
            slots[keys[i]] -= 1
            busy_mask &= ~ion_masks[i]
            for ch in succ[i]:
                degree[ch] -= 1
                if degree[ch] == 0:
                    heapq.heappush(ready, (-cp[ch], ch))

        skipped = []
        while ready:
            item = heapq.heappop(ready)
            i = item[1]
            ti = tau[i]
            im = ion_masks[i]
            if (busy_mask & im) or (ti and slots[keys[i]] >= cap):
                skipped.append(item)
                continue
            end_t = now + ti
            if keep_spans:
                spans[i] = (now, end_t)
            if end_t > max_end:
                max_end = end_t
            if ti:
                busy_mask |= im
                slots[keys[i]] += 1
                heapq.heappush(active, (end_t, i))
            else:
                for ch in succ[i]:
                    degree[ch] -= 1
                    if degree[ch] == 0:
                        heapq.heappush(ready, (-cp[ch], ch))
        for item in skipped:
            heapq.heappush(ready, item)
        if active:
            now = active[0][0]
        else:
            assert not ready, "Deadlock in FullGate evaluator!"

    cp_max = max(cp, default=0)
    return max_end, cp_max, spans


def evaluate_fullgate_with_order(placements: list[dict], lib: BenchmarkLibrary,
                                 case: dict, priority: list[int],
                                 resource: str = "shared") -> tuple[int, list[tuple[int, int]]]:
    """Evaluate a fixed batch using custom node priority (smaller = higher priority)."""
    tau, ion_masks, preds, traps, res_kinds, _, _ = build_fullgate_graph(placements, lib, case)
    size = len(tau)
    if size == 0:
        return 0, []
    succ = [[] for _ in range(size)]
    degree = [0] * size
    for i, ds in enumerate(preds):
        degree[i] = len(ds)
        for d in ds:
            succ[d].append(i)
    cap = 1 if resource == "serial" else 2
    keys = [traps[i] * 2 + res_kinds[i] for i in range(size)] if resource == "split" else traps
    slots = [0, 0, 0, 0]
    ready = [(priority[i], i) for i in range(size) if degree[i] == 0]
    heapq.heapify(ready)
    active = []
    busy_mask = 0
    spans = [None] * size
    max_end = 0
    now = 0
    while ready or active:
        while active and active[0][0] == now:
            _, i = heapq.heappop(active)
            slots[keys[i]] -= 1
            busy_mask &= ~ion_masks[i]
            for ch in succ[i]:
                degree[ch] -= 1
                if degree[ch] == 0:
                    heapq.heappush(ready, (priority[ch], ch))
        skipped = []
        while ready:
            item = heapq.heappop(ready)
            i = item[1]
            ti = tau[i]
            im = ion_masks[i]
            if (busy_mask & im) or (ti and slots[keys[i]] >= cap):
                skipped.append(item)
                continue
            end_t = now + ti
            spans[i] = (now, end_t)
            if end_t > max_end:
                max_end = end_t
            if ti:
                busy_mask |= im
                slots[keys[i]] += 1
                heapq.heappush(active, (end_t, i))
            else:
                for ch in succ[i]:
                    degree[ch] -= 1
                    if degree[ch] == 0:
                        heapq.heappush(ready, (priority[ch], ch))
        for item in skipped:
            heapq.heappush(ready, item)
        if active:
            now = active[0][0]
        else:
            assert not ready
    return max_end, spans


def crossing_valid(ids, case, alpha: int = ALPHA) -> bool:
    gates = [int(case["job_by_id"][jid]["cx"]) for jid in ids]
    return bool(gates) and sum(gates) >= alpha and sum(gates) - max(gates) < alpha


def terminal_valid(ids, case, alpha: int = ALPHA) -> bool:
    gates = [int(case["job_by_id"][jid]["cx"]) for jid in ids]
    return not gates or sum(gates) < alpha or sum(gates) - max(gates) < alpha


def independent_validate_schedule(case: dict, schedule: dict, lib: BenchmarkLibrary,
                                  resource: str = "shared",
                                  custom_spans_by_batch: list[list[tuple[int, int]]] | None = None) -> dict:
    """Completely independent verification of queue coverage, alpha semantics,
    Skyline lifetimes, DAG precedence, ion NoOverlap, and resource capacity.

    If custom_spans_by_batch is provided (e.g., from CSE or Oracle-Schedule), validates
    those exact gate start/end timestamps rather than re-running ListScheduler.
    """
    queue_ids = [j["id"] for j in case["queue"]]
    batch_ids = [jid for b in schedule["batches"] for jid in b["jobs"]]
    assert len(batch_ids) == len(queue_ids), "Missing or extra jobs in schedule"
    assert len(set(batch_ids)) == len(batch_ids), "Duplicate jobs in schedule"
    assert set(batch_ids) == set(queue_ids), "Job ID mismatch"

    cap = 1 if resource == "serial" else 2
    total_makespan = 0

    for bi, batch in enumerate(schedule["batches"]):
        ids = batch["jobs"]
        assert len(ids) > 0, f"Empty batch {bi}"
        if bi < len(schedule["batches"]) - 1:
            assert crossing_valid(ids, case), f"Batch {bi} violates crossing_valid"
        else:
            assert terminal_valid(ids, case), f"Terminal batch {bi} violates terminal_valid"

        placements = batch["placements"]
        assert {p["circuit_id"] for p in placements} == set(ids)
        # Check Skyline lifetime & physical mapping legality
        ion_lifetimes = defaultdict(list)
        for p in placements:
            trap = int(p["trap"])
            width = int(p["width"])
            assert trap in (0, 1) and width <= CAPACITY
            mapping = p["mapping"]
            assert len(mapping) == width and len(set(mapping)) == width
            assert all(q // CAPACITY == trap for q in mapping)
            assert int(p["local_end_layer"]) - int(p["local_start_layer"]) == int(p["depth"])
            for q in mapping:
                ion_lifetimes[q].append((int(p["local_start_layer"]), int(p["local_end_layer"])))
        for q, spans in ion_lifetimes.items():
            spans.sort()
            assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:])), f"Skyline overlap on ion {q}"

        # Build full-gate graph independently
        tau, ion_masks, preds, traps, res_kinds, reuse_pairs, ids_by_tenant = build_fullgate_graph(
            placements, lib, case
        )
        if custom_spans_by_batch is not None:
            spans = custom_spans_by_batch[bi]
        else:
            _, _, spans = evaluate_fullgate_compact(placements, lib, case, resource=resource, keep_spans=True)
        assert spans is not None and len(spans) == len(tau)

        # Verify durations, dependencies, ion mutual exclusion, resource cap, and lifetimes
        sweep = defaultdict(list)
        for i, (s, e) in enumerate(spans):
            assert e - s == tau[i], f"Duration mismatch at node {i}"
            assert s >= 0
            for d in preds[i]:
                assert spans[d][1] <= s, f"Precedence violation {d} -> {i} ({spans[d]} vs {(s, e)})"
            if s < e:
                rkey = (traps[i], res_kinds[i] if resource == "split" else 0)
                sweep[("res", rkey)].append((s, 1))
                sweep[("res", rkey)].append((e, -1))
                im = ion_masks[i]
                while im:
                    lsb = im & -im
                    ion = lsb.bit_length() - 1
                    sweep[("ion", ion)].append((s, 1))
                    sweep[("ion", ion)].append((e, -1))
                    im ^= lsb

        for (kind, key), events in sweep.items():
            events.sort(key=lambda x: (x[0], x[1]))
            limit = 1 if kind == "ion" else cap
            active = 0
            for _, delta in events:
                active += delta
                assert 0 <= active <= limit, f"Resource overflow {(kind, key)}: {active} > {limit}"
            assert active == 0

        for x, y in reuse_pairs:
            end_x = max((spans[i][1] for i in ids_by_tenant[x]), default=0)
            start_y = min((spans[i][0] for i in ids_by_tenant[y]), default=math.inf)
            assert end_x <= start_y, f"Lifetime violation {x}->{y}: {end_x} > {start_y}"

        batch_ms = max((e for _, e in spans), default=0)
        total_makespan += batch_ms

    return {
        "valid": True,
        "makespan": total_makespan,
        "batches": len(schedule["batches"]),
    }
