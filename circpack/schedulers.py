from __future__ import annotations

import time
from collections import defaultdict
from math import inf

from .model import Circuit, MethodResult, Placement, WorkerSchedule

DEVICE_QUBITS = 20
TRAP_CAPACITIES = (10, 10)
ALPHA = 170


def _placement(c: Circuit, worker: int, batch: int, local_start: int, offset: int, qstart: int) -> Placement:
    mapping = list(range(qstart, qstart + c.width))
    traps = [q // 10 for q in mapping]
    return Placement(c.circuit_id, c.name, worker, batch, local_start, local_start + c.depth,
                     offset + local_start, offset + local_start + c.depth, qstart,
                     list(c.source_qubit_ids or range(c.width)), mapping, traps,
                     c.two_qubit_gates, c.width, c.depth, str(c.qasm_path))


def _circpack_worker(circuits: list[Circuit], worker: int, alpha: int = ALPHA) -> WorkerSchedule:
    start = time.perf_counter()
    ordered = sorted(circuits, key=lambda c: -c.width)
    skyline = [[0] * cap for cap in TRAP_CAPACITIES]
    placements: list[Placement] = []
    batch = batch_depth = batch_gates = offset = cutoffs = 0
    batch_makespans: list[int] = []
    for pos, c in enumerate(ordered):
        if c.width > max(TRAP_CAPACITIES):
            raise ValueError(f"CircPack requires a circuit to fit in one trap: {c.name} has {c.width} qubits")
        best: tuple[int, int, int] | None = None
        for trap_id, row in enumerate(skyline):
            for qlocal in range(len(row) - c.width + 1):
                t = max(row[qlocal:qlocal + c.width])
                cand = (t, trap_id, qlocal)
                if best is None or cand < best:
                    best = cand
        assert best is not None
        t, trap_id, qlocal = best
        qstart = trap_id * 10 + qlocal
        p = _placement(c, worker, batch, t, offset, qstart)
        placements.append(p)
        end = t + c.depth
        for q in range(qlocal, qlocal + c.width):
            skyline[trap_id][q] = end
        batch_depth = max(batch_depth, end)
        batch_gates += c.two_qubit_gates
        if batch_gates >= alpha and pos < len(ordered) - 1:
            batch_makespans.append(batch_depth)
            offset += batch_depth
            batch += 1
            cutoffs += 1
            skyline = [[0] * cap for cap in TRAP_CAPACITIES]
            batch_depth = batch_gates = 0
    batch_makespans.append(batch_depth)
    elapsed = time.perf_counter() - start
    return WorkerSchedule(worker, placements, sum(batch_makespans), batch_makespans, cutoffs, elapsed)


def _fifo_worker(circuits: list[Circuit], worker: int) -> WorkerSchedule:
    start = time.perf_counter()
    skyline = [0] * DEVICE_QUBITS
    placements: list[Placement] = []
    for c in circuits:
        if c.width > DEVICE_QUBITS:
            raise ValueError(f"Circuit wider than device: {c.name}")
        best: tuple[int, int] | None = None
        for qstart in range(DEVICE_QUBITS - c.width + 1):
            t = max(skyline[qstart:qstart + c.width])
            if best is None or (t, qstart) < best:
                best = (t, qstart)
        assert best is not None
        t, qstart = best
        p = _placement(c, worker, 0, t, 0, qstart)
        placements.append(p)
        for q in range(qstart, qstart + c.width):
            skyline[q] = t + c.depth
    makespan = max((p.end_layer for p in placements), default=0)
    elapsed = time.perf_counter() - start
    return WorkerSchedule(worker, placements, makespan, [makespan], 0, elapsed)


def _maxrects_worker(circuits: list[Circuit], worker: int) -> WorkerSchedule:
    """MaxRects BSSF in a fixed-height strip with width=sum(depths)."""
    start = time.perf_counter()
    strip_width = max(1, sum(c.depth for c in circuits))
    free = [(0, 0, strip_width, DEVICE_QUBITS)]
    placements: list[Placement] = []
    for c in sorted(circuits, key=lambda x: -(x.depth * x.width)):
        candidates = []
        for idx, (x, y, w, h) in enumerate(free):
            if c.depth <= w and c.width <= h:
                dw, dh = w - c.depth, h - c.width
                candidates.append((min(dw, dh), max(dw, dh), y, x, idx))
        if not candidates:
            raise RuntimeError(f"MaxRects failed to fit {c.name} in guaranteed strip")
        _, _, y, x, _ = min(candidates)
        placements.append(_placement(c, worker, 0, x, 0, y))
        used = (x, y, c.depth, c.width)
        new_free = []
        for fx, fy, fw, fh in free:
            if used[0] >= fx + fw or used[0] + used[2] <= fx or used[1] >= fy + fh or used[1] + used[3] <= fy:
                new_free.append((fx, fy, fw, fh))
                continue
            if used[0] > fx: new_free.append((fx, fy, used[0] - fx, fh))
            if used[0] + used[2] < fx + fw: new_free.append((used[0] + used[2], fy, fx + fw - used[0] - used[2], fh))
            if used[1] > fy: new_free.append((fx, fy, fw, used[1] - fy))
            if used[1] + used[3] < fy + fh: new_free.append((fx, used[1] + used[3], fw, fy + fh - used[1] - used[3]))
        pruned = []
        for i, r in enumerate(new_free):
            x1, y1, w1, h1 = r
            if any(i != j and x1 >= x2 and y1 >= y2 and x1 + w1 <= x2 + w2 and y1 + h1 <= y2 + h2
                   for j, (x2, y2, w2, h2) in enumerate(new_free)):
                continue
            pruned.append(r)
        free = pruned
    makespan = max((p.end_layer for p in placements), default=0)
    elapsed = time.perf_counter() - start
    return WorkerSchedule(worker, placements, makespan, [makespan], 0, elapsed)


def _assign_workers(circuits: list[Circuit], workers: int) -> list[list[Circuit]]:
    assigned: list[list[Circuit]] = [[] for _ in range(workers)]
    loads = [0] * workers
    for c in circuits:
        idx = min(range(workers), key=lambda i: (loads[i], i))
        assigned[idx].append(c)
        loads[idx] += c.width * c.depth
    return assigned


def schedule(circuits: list[Circuit], method: str, workers: int = 1) -> MethodResult:
    if not circuits:
        raise ValueError("Cannot schedule an empty queue")
    schedule_start = time.perf_counter()
    serial_depth = sum(c.depth for c in circuits)
    assignments = _assign_workers(circuits, workers)
    if method == "serial":
        result_workers = []
        for worker_id, cs in enumerate(assignments):
            t0 = time.perf_counter()
            pls = []
            offset = 0
            for batch, c in enumerate(cs):
                pls.append(_placement(c, worker_id, batch, 0, offset, 0))
                offset += c.depth
            result_workers.append(WorkerSchedule(worker_id, pls, offset, [c.depth for c in cs], len(cs), time.perf_counter() - t0))
    elif method == "circpack":
        result_workers = [_circpack_worker(cs, i) for i, cs in enumerate(assignments)]
    elif method == "fifo":
        result_workers = [_fifo_worker(cs, i) for i, cs in enumerate(assignments)]
    elif method == "rectpack":
        result_workers = [_maxrects_worker(cs, i) for i, cs in enumerate(assignments)]
    else:
        raise ValueError(f"Unknown method: {method}")
    makespan = max((w.makespan for w in result_workers), default=0)
    total_qubits = DEVICE_QUBITS * workers
    total_area = sum(c.width * c.depth for c in circuits)
    util = total_area / (total_qubits * makespan) if makespan else 0.0
    lrf = None if method == "serial" and workers == 1 else (100 * (serial_depth - makespan) / serial_depth if serial_depth else 0.0)
    return MethodResult(method, result_workers, serial_depth, makespan, util, lrf,
                        sum(w.cutoffs for w in result_workers), time.perf_counter() - schedule_start)

