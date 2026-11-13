#!/usr/bin/env python3
"""Compile CircPack batches with the unmodified MTS-QCCD compiler.

The adapter emits a CX-only shadow QASM from the pinned pytket compilation
records. MTS/QCCDSim's InputParse handles CX dependencies and transport, but
does not model single-qubit gates, measurement, reset, or cooling. Consequently
the emitted shuttle/event trace is a real MTS compile of the 2Q interaction
graph, while its QCCDSim fidelity is explicitly a legacy 2Q-plus-transport
score, not full-circuit fidelity or H2 PST.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import importlib.util
import io
import csv
import json
import os
import random
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MTS = Path("/root/projects/external/MTS-QCCD-Compiler/mts")
sys.path.insert(0, str(ROOT))


def import_mts(mts_path: Path):
    sys.path.insert(0, str(mts_path.resolve()))
    import networkx as nx
    from analyzer import Analyzer
    from ejf_schedule import EJFSchedule
    from machine import MachineParams
    from parse import InputParse
    from schedule import Schedule
    from test_machines import make_linear_machine
    return nx, Analyzer, EJFSchedule, MachineParams, InputParse, Schedule, make_linear_machine


def _paper_reference() -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    with (ROOT / "results" / "reference_table4.csv").open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            size = int(row["size"])
            out.setdefault(size, {})[row["method"]] = row
    return out


def _build_batch_qasm(placements: list[dict], compiled: dict[str, dict], out: Path) -> tuple[list[tuple[int, str, int]], int]:
    """Translate local pytket CX indices through saved physical placements."""
    cx_count = 0
    for p in placements:
        record = compiled[p["circuit_name"]]
        mapping = p["qubit_mapping"]
        if len(mapping) != record["width"]:
            raise ValueError(f"Width/mapping mismatch in {p['circuit_name']}: {len(mapping)} != {record['width']}")
        for event in record["cx_events"]:
            logical = event["qubits"]
            if any(q < 0 or q >= len(mapping) for q in logical):
                raise ValueError(f"Compiled CX index out of mapping range: {p['circuit_name']} {logical}")
            physical = [mapping[q] for q in logical]
            if physical[0] // 10 != p["trap_ids"][logical[0]] or physical[1] // 10 != p["trap_ids"][logical[1]]:
                raise ValueError(f"Trap map disagrees with physical qubit ids for {p['circuit_name']}")
            cx_count += 1
    # Reconstruct per-circuit CX order without altering the exact CNOT list.
    cx_lines: list[tuple[int, str, int, int, int]] = []
    for p in placements:
        rec = compiled[p["circuit_name"]]
        for seq, event in enumerate(rec["cx_events"]):
            q0, q1 = event["qubits"]
            px0, px1 = p["qubit_mapping"][q0], p["qubit_mapping"][q1]
            # Any equal physical qubit reuse must respect rectangle start order.
            cx_lines.append((p["start_layer"], p["circuit_id"], seq, px0, px1))
    cx_lines.sort(key=lambda x: (x[0], x[1], x[2]))
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[20];"]
    lines.extend(f"cx q[{q0}],q[{q1}];" for _, _, _, q0, q1 in cx_lines)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cx_lines, cx_count


def _make_machine(MachineParams, make_linear_machine):
    params = MachineParams()
    params.alpha = 0.003680029
    params.beta = 39.996319971
    params.split_merge_time = 80
    params.shuttle_time = 5
    params.junction2_cross_time = 5
    params.junction3_cross_time = 100
    params.junction4_cross_time = 120
    params.gate_type = "FM"
    params.swap_type = "GateSwap"
    params.ion_swap_time = 42
    return make_linear_machine(2, 10, params)


def _junction_for_move(machine, source_segment: int, dest_segment: int) -> int | None:
    segs = {seg.id: seg for seg in machine.segments}
    endpoints: dict[int, set[int]] = {}
    for seg_id, seg in segs.items():
        ends = set()
        for u, v, data in machine.graph.edges(data=True):
            if data.get("seg") is seg:
                if hasattr(u, "id") and type(u).__name__ == "Junction": ends.add(u.id)
                if hasattr(v, "id") and type(v).__name__ == "Junction": ends.add(v.id)
        endpoints[seg_id] = ends
    common = endpoints.get(source_segment, set()) & endpoints.get(dest_segment, set())
    return min(common) if common else None


def _physical_events(schedule, machine, Schedule) -> list[dict[str, Any]]:
    kind = {Schedule.Gate: "Gate", Schedule.Split: "Split", Schedule.Merge: "Merge", Schedule.Move: "Move"}
    events = []
    for event_id, event_type, start, end, info in schedule.events:
        etype = kind[event_type]
        row: dict[str, Any] = {"event_id": event_id, "operation": etype, "start": start, "end": end,
                               "duration": end - start, "ions": list(info["ions"]), "depends_on": [], "resources": []}
        if etype == "Gate":
            row.update({"trap": info["trap"], "resources": [f"trap:{info['trap']}", f"trap:{info['trap']}:gate_zone"]})
        elif etype in ("Split", "Merge"):
            row.update({"trap": info["trap"], "segment": info["seg"],
                        "resources": [f"trap:{info['trap']}", f"segment:{info['seg']}"]})
        else:
            src, dst = info["source_seg"], info["dest_seg"]
            junction = _junction_for_move(machine, src, dst)
            row.update({"source_segment": src, "destination_segment": dst, "junction": junction,
                        "resources": [f"segment:{src}", f"segment:{dst}"] + ([f"junction:{junction}"] if junction is not None else [])})
        events.append(row)
    return sorted(events, key=lambda e: (e["start"], e["event_id"]))


def _validate_physical_trace(events: list[dict], capacity: int = 12, segment_capacity: int = 16) -> dict:
    """Check ion dependencies, shared resources, trap/segment occupancy and CX locations."""
    by_ion: dict[int, list[dict]] = defaultdict(list)
    by_resource: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        for ion in event["ions"]: by_ion[ion].append(event)
        for resource in event["resources"]: by_resource[resource].append(event)
    for ion, trace in by_ion.items():
        trace.sort(key=lambda e: (e["start"], e["event_id"]))
        for prev, nxt in zip(trace, trace[1:]):
            if prev["end"] > nxt["start"]:
                raise AssertionError(f"Ion {ion} has overlapping operations {prev['event_id']} and {nxt['event_id']}")
            nxt["depends_on"].append(prev["event_id"])
    for resource, trace in by_resource.items():
        trace.sort(key=lambda e: (e["start"], e["event_id"]))
        for prev, nxt in zip(trace, trace[1:]):
            if prev["end"] > nxt["start"]:
                raise AssertionError(f"Resource {resource} has overlapping operations {prev['event_id']} and {nxt['event_id']}")
    traps = {0: list(range(10)), 1: list(range(10, 20))}
    segments: dict[int, list[int]] = defaultdict(list)
    peak_traps = {0: 10, 1: 10}
    peak_segments: dict[int, int] = defaultdict(int)
    for event in events:
        op = event["operation"]
        ions = event["ions"]
        if op == "Gate":
            if any(ion not in traps[event["trap"]] for ion in ions):
                raise AssertionError(f"Gate {event['event_id']} has an ion outside its trap")
            continue
        if op == "Split":
            ion, trap, seg = ions[0], event["trap"], event["segment"]
            if ion not in traps[trap]: raise AssertionError(f"Split {event['event_id']} ion not in source trap")
            traps[trap].remove(ion); segments[seg].append(ion)
        elif op == "Move":
            ion, src, dst = ions[0], event["source_segment"], event["destination_segment"]
            if ion not in segments[src]: raise AssertionError(f"Move {event['event_id']} ion not in source segment")
            segments[src].remove(ion); segments[dst].append(ion)
        else:
            ion, trap, seg = ions[0], event["trap"], event["segment"]
            if ion not in segments[seg]: raise AssertionError(f"Merge {event['event_id']} ion not in source segment")
            segments[seg].remove(ion); traps[trap].append(ion)
        for tid, members in traps.items():
            if len(members) > capacity: raise AssertionError(f"Trap {tid} exceeds MTS operational capacity {capacity}")
            peak_traps[tid] = max(peak_traps[tid], len(members))
        for sid, members in segments.items():
            if len(members) > segment_capacity: raise AssertionError(f"Segment {sid} exceeds capacity {segment_capacity}")
            peak_segments[sid] = max(peak_segments[sid], len(members))
    # Event replay must return all 20 ions to physical trap regions.
    if sorted(traps[0] + traps[1]) != list(range(20)) or any(segments.values()):
        raise AssertionError("Physical replay did not conserve/return all ions")
    return {"valid": True, "peak_trap_occupancy": peak_traps, "peak_segment_occupancy": dict(peak_segments),
            "trap_capacity_checked": capacity, "segment_capacity_checked": segment_capacity}


def compile_one_batch(qasm_path: Path, output_dir: Path, mts_path: Path, label: str) -> dict:
    nx, Analyzer, EJFSchedule, MachineParams, InputParse, Schedule, make_linear_machine = import_mts(mts_path)
    output_dir.mkdir(parents=True, exist_ok=True)
    ip = InputParse()
    ip.parse_ir(str(qasm_path))
    if len(ip.cx_gate_map) == 0:
        return {"label": label, "cx_gates": 0, "shuttles": 0, "fidelity": 1.0, "events": [],
                "physical_validation": {"valid": True, "empty_cx_batch": True}, "log": "No CX operations."}
    # InputParse fails to add a CX with no predecessor as a graph vertex.
    # Add such isolated root gates in this adapter so every source CX is compiled.
    ip.gate_graph.add_nodes_from(ip.cx_gate_map)
    node_layer: dict[int, int] = {}
    for gate in nx.topological_sort(ip.gate_graph):
        node_layer[gate] = max((node_layer[pred] + 1 for pred in ip.gate_graph.predecessors(gate)), default=0)
    layers = [[] for _ in range(max(node_layer.values(), default=-1) + 1)]
    for gate, depth in node_layer.items(): layers[depth].append(gate)
    if sum(map(len, layers)) != len(ip.cx_gate_map):
        raise RuntimeError("MTS dependency layers do not contain every CX gate")
    machine = _make_machine(MachineParams, make_linear_machine)
    init_map = {0: list(range(10)), 1: list(range(10, 20))}
    import numpy as np
    np.random.seed(12345); random.seed(12345)
    with contextlib.redirect_stdout(open(output_dir / f"{label}.log", "w", encoding="utf-8")):
        ejfs = EJFSchedule(ip.gate_graph, ip.cx_gate_map, machine, init_map,
                           1, 0, 0, gate_order=[], lookahead=1, comm_cap=2, layers=layers)
        # Upstream hardcodes the six-trap L6 neighbors. Supply the actual
        # two-trap adjacency through its instance configuration.
        ejfs.neighbors = {0: [1], 1: [0]}
        ejfs.run()
        analyzer = Analyzer(ejfs.schedule, machine, copy.deepcopy(init_map))
        analyzer.move_check()
    events = _physical_events(ejfs.schedule, machine, Schedule)
    spec = importlib.util.spec_from_file_location("original_qccdsim_analyzer", "/root/projects/external/QCCDSim/analyzer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original_scores = {}
    for mode in (True, False):
        original = module.Analyzer(ejfs.schedule, machine, copy.deepcopy(init_map))
        original.honeywell_mode = mode
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer): original.move_check()
        (output_dir / f"{label}_qccdsim_honeywell_{mode}.log").write_text(buffer.getvalue())
        original_scores[str(mode)] = float(re.search(r"Fidelity:\s*([0-9.eE+-]+)", buffer.getvalue()).group(1))
    validation = _validate_physical_trace(events, capacity=12, segment_capacity=16)
    log = (output_dir / f"{label}.log").read_text(encoding="utf-8", errors="replace")
    match = re.search(r"Fidelity:\s*([0-9.eE+-]+)", log)
    if not match:
        raise RuntimeError(f"QCCDSim Analyzer did not report fidelity for {label}")
    counts = ejfs.schedule.print_stats()
    return {"label": label, "cx_gates": len(ip.cx_gate_map), "shuttles": counts[2],
            "split_events": counts[0], "merge_events": counts[1], "gate_events": counts[3],
            "fidelity": float(match.group(1)), "fidelity_model": "QCCDSim Analyzer default (CX+transport only; fresh cold Analyzer per batch)",
            "original_QCCDSim_fidelity_by_honeywell_mode": original_scores,
            "compiler_config": {"traps": [10, 10], "MTS_comm_cap_extra_per_trap": 2,
                                "initial_map": {str(k): v for k, v in init_map.items()}, "lookahead": 1,
                                "serial_trap_ops": 1, "serial_comm": 0, "global_lock": 0,
                                "gate_type": "FM", "swap_type": "GateSwap"},
            "physical_validation": validation, "events": events}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--schedule", type=Path, required=True)
    parser.add_argument("--compiled-cx", type=Path, default=ROOT / "results/native_compilation/compiled_cx.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mts-path", type=Path, default=DEFAULT_MTS)
    args = parser.parse_args()
    if not args.mts_path.is_dir(): raise SystemExit(f"MTS source not found: {args.mts_path}")
    args.out.mkdir(parents=True, exist_ok=True)
    schedule_doc = json.loads(args.schedule.read_text(encoding="utf-8"))
    compiler_doc = json.loads(args.compiled_cx.read_text(encoding="utf-8"))
    compiled = {r["benchmark"]: r for r in compiler_doc["circuits"]}
    result = {"schema_version": 1, "schedule_source": str(args.schedule), "compiled_source": str(args.compiled_cx),
              "MTS_source": str(args.mts_path), "runs": []}
    rows = []
    schedule_cutoffs: dict[tuple[int, str, int], int] = {}
    for run in schedule_doc["runs"]:
        size = run["size"]
        for method, method_doc in run["methods"].items():
            for worker in method_doc["workers"]:
                schedule_cutoffs[(size, method, worker["worker_id"])] = worker["cutoffs"]
                by_batch: dict[int, list] = defaultdict(list)
                for p in worker["placements"]: by_batch[p["batch"]].append(p)
                for batch, placements in sorted(by_batch.items()):
                    label = f"n{size}_{method}_w{worker['worker_id']}_b{batch}"
                    qasm = args.out / "cx_shadow_qasm" / f"{label}.qasm"
                    _build_batch_qasm(placements, compiled, qasm)
                    batch_result = compile_one_batch(qasm, args.out / "logs", args.mts_path, label)
                    batch_result.update({"size": size, "method": method, "worker_id": worker["worker_id"], "batch": batch})
                    result["runs"].append(batch_result)
                    rows.append({"size": size, "method": method, "worker_id": worker["worker_id"], "batch": batch,
                                 "cx_gates": batch_result["cx_gates"], "shuttles": batch_result["shuttles"],
                                 "fidelity_qccdsim_default": batch_result["fidelity"],
                                 "physical_trace_valid": batch_result["physical_validation"]["valid"]})
    # Avoid assigning one aggregate fidelity meaning to a multi-batch queue.
    groups: dict[tuple[int, str, int], list] = defaultdict(list)
    for item in result["runs"]: groups[(item["size"], item["method"], item["worker_id"])].append(item)
    aggregate = []
    refs = _paper_reference()
    for (size, method, worker), batches in sorted(groups.items()):
        fs = [b["fidelity"] for b in batches]
        cuts = schedule_cutoffs[(size, method, worker)]
        aggregate.append({"size": size, "method": method, "worker_id": worker,
                          "batch_count": len(batches), "cutoffs": cuts,
                          "total_shuttles": sum(b["shuttles"] for b in batches),
                          "batch_fidelity_mean": mean(fs),
                          "batch_fidelity_product_assuming_independent_cold_batches": __import__("math").prod(fs),
                          "paper_fidelity_percent_reference_only": refs.get(size, {}).get(method, {}).get("fidelity_percent"),
                          "fidelity_comparable_to_paper": False,
                          "fidelity_note": "QCCDSim default error score over CX and MTS transport events only; excludes 1Q/measurement/reset/cooling noise; paper Table 4 score's batch aggregation is undocumented."})
    result["aggregate"] = aggregate
    result["limitations"] = [
        "MTS InputParse only models CX gates; measurement, reset, one-qubit operations and cooling are excluded from this physical shadow circuit.",
        "Each cutoff batch gets a fresh QCCDSim Analyzer state, representing a cold reset boundary; no thermal/cooling duration is modeled.",
        "MTS adds comm_cap=2 to each configured 10-ion trap, matching its own run.py default; this is compiler buffer capacity, not part of CircPack's 20 logical data ions.",
        "Shuttle event traces are real MTS/QCCDSim output for the CX interaction shadow and fixed physical qubit map; logical layer coordinates remain unit layers and are not fed as physical release times.",
    ]
    (args.out / "physical_schedule.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    for filename, data in (("physical_batches.csv", rows), ("physical_aggregate.csv", aggregate)):
        with (args.out / filename).open("w", newline="", encoding="utf-8") as f:
            if data:
                writer = csv.DictWriter(f, fieldnames=list(data[0]))
                writer.writeheader(); writer.writerows(data)
    print(f"Wrote MTS physical CX-shadow traces to {args.out.resolve()}")
    for row in aggregate: print(row)


if __name__ == "__main__":
    main()
