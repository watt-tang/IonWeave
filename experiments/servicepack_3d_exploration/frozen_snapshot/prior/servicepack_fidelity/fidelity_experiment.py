#!/usr/bin/env python3
"""Paired MTS/QCCDSim fidelity pilot for CircPack and ServicePack F.

MTS accepts a CX interaction shadow, not full OpenQASM semantics. The script
therefore preserves a full mapped batch QASM as an auditable artifact and
separately emits the exact compiled-CX shadow passed to MTS. QCCDSim's legacy
Analyzer scores Gate/Split/Move/Merge events only.
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import gzip
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
import random
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
MTS_DIR = Path("/root/projects/external/MTS-QCCD-Compiler/mts")
QCCDSIM_DIR = Path("/root/projects/external/QCCDSim")
SP_DIR = ROOT / "experiments" / "servicepack_v2"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SP_DIR))
sys.path.insert(0, str(ROOT / "scripts"))

from circpack.qasm import load_qasm
import scheduler as sp
import run_experiment as sp_runner
import run_mts_physical as physical_adapter

PAPER_SMALL = (
    "grover_n2", "fredkin_n3", "toffoli_n3", "3_17_13", "adder_n4",
    "4mod5-v1_22", "4gt13_92", "mod5mils_65",
)
PAPER_SIZES = (20, 100, 150, 200)
PAPER_SEEDS = (90001, 90002, 90003)
ALPHA = 170
BASE_CAPACITY = 10
QUBIT_MAP = {0: list(range(10)), 1: list(range(10, 20))}


def csv_read(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def csv_write(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def import_mts_modules():
    sys.path.insert(0, str(MTS_DIR.resolve()))
    import networkx as nx
    from analyzer import Analyzer as MTSAnalyzer
    from ejf_schedule import EJFSchedule
    from machine import MachineParams
    from parse import InputParse
    from schedule import Schedule
    from test_machines import make_linear_machine
    return nx, MTSAnalyzer, EJFSchedule, MachineParams, InputParse, Schedule, make_linear_machine


def import_upstream_qccdsim_analyzer():
    """Load upstream QCCDSim Analyzer against its own helper modules.

    MTS and QCCDSim use top-level module names (schedule, machine_state,
    utils). Temporarily evict MTS copies so the upstream Analyzer binds to the
    upstream QCCDSim implementations, then restore the MTS import state.
    """
    names = ("utils", "machine_state", "schedule")
    saved = {name: sys.modules.pop(name, None) for name in names}
    old_path = list(sys.path)
    try:
        sys.path.insert(0, str(QCCDSIM_DIR.resolve()))
        path = QCCDSIM_DIR / "analyzer.py"
        spec = importlib.util.spec_from_file_location("servicepack_upstream_qccdsim_analyzer", path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Could not load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.Analyzer
    finally:
        sys.path[:] = old_path
        for name in names:
            sys.modules.pop(name, None)
            if saved[name] is not None:
                sys.modules[name] = saved[name]


NX, MTSAnalyzer, EJFSchedule, MachineParams, InputParse, Schedule, make_linear_machine = import_mts_modules()
UpstreamAnalyzer = import_upstream_qccdsim_analyzer()


def new_machine(comm_cap: int):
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
    machine = make_linear_machine(2, BASE_CAPACITY, params)
    return machine


def build_cx_shadow(placements: list[dict], compiled: dict[str, dict], path: Path) -> tuple[int, dict[str, int]]:
    """Map compiled CX events into the scheduled physical qubits."""
    rows: list[tuple[int, str, int, int, int]] = []
    per_tenant: dict[str, int] = {}
    for p in placements:
        name = p["name"]
        rec = compiled[name]
        mapping = p["mapping"]
        if len(mapping) != int(p["width"]):
            raise AssertionError(f"{name}: mapping length {len(mapping)} != width {p['width']}")
        if len(set(mapping)) != len(mapping):
            raise AssertionError(f"{name}: physical mapping repeats a qubit")
        if any(q // BASE_CAPACITY != int(p["trap"]) for q in mapping):
            raise AssertionError(f"{name}: circuit placement crosses Trap boundary")
        events = rec["cx_events"]
        if len(events) != int(p["two_qubit_gates"]):
            raise AssertionError(f"{name}: native CX count disagrees with placement metadata")
        per_tenant[p["circuit_id"]] = len(events)
        for seq, event in enumerate(events):
            q0, q1 = map(int, event["qubits"])
            if min(q0, q1) < 0 or max(q0, q1) >= len(mapping):
                raise AssertionError(f"{name}: CX qubit outside the circuit mapping")
            x, y = int(mapping[q0]), int(mapping[q1])
            if x // BASE_CAPACITY != y // BASE_CAPACITY:
                raise AssertionError(f"{name}: compiled CX crosses a Trap")
            rows.append((int(p["local_start_layer"]), p["circuit_id"], seq, x, y))
    rows.sort()
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[20];"]
    lines.extend(f"cx q[{x}],q[{y}];" for _, _, _, x, y in rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(rows), per_tenant


def build_full_source_qasm(placements: list[dict], path: Path) -> dict[str, Any]:
    """Emit a complete, mapped source-QASM batch with isolated classical regs."""
    circuits = {}
    ordered = []
    creg_sizes = {}
    source_ops: Counter[str] = Counter()
    for ci, p in enumerate(placements):
        source = ROOT / "data" / "benchmarks" / f"{p['name']}.qasm"
        circuit = load_qasm(source, circuit_id=p["circuit_id"])
        if circuit.width != int(p["width"]):
            raise AssertionError(f"{p['name']}: source QASM width changed")
        if len(p["mapping"]) != circuit.width:
            raise AssertionError(f"{p['name']}: source QASM width/mapping mismatch")
        circuits[p["circuit_id"]] = (ci, circuit)
        creg_sizes[p["circuit_id"]] = circuit.classical_width
        for gi, gate in enumerate(circuit.gates):
            source_ops[gate.name] += 1
            ordered.append((int(p["local_start_layer"]) + gate.layer,
                            p["circuit_id"], gi, gate, p))
    ordered.sort(key=lambda x: (x[0], x[1], x[2]))
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[20];"]
    for p in placements:
        if creg_sizes[p["circuit_id"]]:
            ci, _ = circuits[p["circuit_id"]]
            lines.append(f"creg c{ci}[{creg_sizes[p['circuit_id']]}];")
    output_ops: Counter[str] = Counter()
    for _layer, cid, _gi, gate, p in ordered:
        qargs = [int(p["mapping"][q]) for q in gate.qubits]
        if gate.name == "measure":
            ci, _ = circuits[cid]
            lines.append(f"measure q[{qargs[0]}] -> c{ci}[{gate.classical[0]}];")
            lines.append(f"reset q[{qargs[0]}];")
            output_ops["measure"] += 1
            output_ops["reset"] += 1
        elif gate.name == "reset":
            lines.append(f"reset q[{qargs[0]}];")
            output_ops["reset"] += 1
        else:
            params = f"({gate.params})" if gate.params else ""
            args = ",".join(f"q[{q}]" for q in qargs)
            lines.append(f"{gate.name}{params} {args};")
            output_ops[gate.name] += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if any(output_ops[name] != count for name, count in source_ops.items()):
        raise AssertionError(f"Full batch QASM lost source operations: {source_ops} -> {output_ops}")
    # Independent OpenQASM parse verifies syntax, qubit/classical register counts,
    # and that inserted resets remain explicit in the emitted program.
    try:
        from qiskit import QuantumCircuit
        parsed = QuantumCircuit.from_qasm_file(str(path))
        qasm_parse = {"valid": True, "num_qubits": parsed.num_qubits,
                      "num_clbits": parsed.num_clbits, "instruction_count": len(parsed.data),
                      "measurements": sum(item.operation.name == "measure" for item in parsed.data),
                      "resets": sum(item.operation.name == "reset" for item in parsed.data)}
    except Exception as exc:
        qasm_parse = {"valid": False, "error": repr(exc)}
        raise
    return {"source_operation_counts": dict(source_ops), "merged_operation_counts": dict(output_ops),
            "qasm_parse": qasm_parse, "full_qasm_not_used_by_MTS": True}


def analyzer_score(analyzer_type, schedule, machine, init_map, workdir: Path,
                   honeywell_mode: bool | None = None, label: str = "analyzer") -> dict[str, Any]:
    workdir.mkdir(parents=True, exist_ok=True)
    analyzer = analyzer_type(schedule, machine, {k: list(v) for k, v in init_map.items()})
    if honeywell_mode is not None:
        analyzer.honeywell_mode = honeywell_mode
    stream = __import__("io").StringIO()
    cwd = Path.cwd()
    try:
        os.chdir(workdir)
        with contextlib.redirect_stdout(stream):
            analyzer.move_check()
    finally:
        os.chdir(cwd)
    text = stream.getvalue()
    (workdir / f"{label}.log").write_text(text, encoding="utf-8")
    match = re.search(r"Fidelity:\s*([0-9.eE+-]+)", text)
    if not match:
        raise RuntimeError(f"{label}: Analyzer emitted no Fidelity value")
    counts = re.search(r"OPCOUNTS Gate:\s*(\d+) Split:\s*(\d+) Merge:\s*(\d+)", text)
    op_times = re.search(r"Gate:\s*(\d+) Split:\s*(\d+) Move:\s*(\d+) Merge:\s*(\d+)", text)
    heating = re.search(r"Heating:\s*(-?\d+)", text)
    return {
        "fidelity": float(match.group(1)),
        "honeywell_mode": getattr(analyzer, "honeywell_mode", None),
        "fidelity_gate_terms": len(analyzer.gate_fidelities),
        "background_term_sum": float(sum(analyzer.f_background_term)),
        "mode_term_sum": float(sum(analyzer.f_mode_term)),
        "chain_heating_final": [float(x) for x in analyzer.chain_heating],
        "heating_reported_int": int(heating.group(1)) if heating else None,
        "op_counts_printed": list(map(int, counts.groups())) if counts else None,
        "op_time_printed": list(map(int, op_times.groups())) if op_times else None,
        "raw_log": text,
    }


def compile_cx_batch(qasm_path: Path, outdir: Path, label: str, comm_cap: int,
                     expected_cx: int) -> dict[str, Any]:
    ip = InputParse()
    ip.parse_ir(str(qasm_path))
    ip.gate_graph.add_nodes_from(ip.cx_gate_map)
    if len(ip.cx_gate_map) != expected_cx:
        raise AssertionError(f"{label}: input CX={expected_cx}, MTS parsed={len(ip.cx_gate_map)}")
    if not ip.cx_gate_map:
        return {"label": label, "cx_gates": 0, "events": [], "raw_events": [],
                "physical_validation": {"valid": True, "empty_cx_batch": True},
                "scores": {}, "mts_program_finish_us": 0}
    node_layer: dict[int, int] = {}
    for gate in NX.topological_sort(ip.gate_graph):
        node_layer[gate] = max((node_layer[pred] + 1 for pred in ip.gate_graph.predecessors(gate)), default=0)
    layers = [[] for _ in range(max(node_layer.values(), default=-1) + 1)]
    for gate, depth in node_layer.items():
        layers[depth].append(gate)
    if sum(map(len, layers)) != len(ip.cx_gate_map):
        raise AssertionError(f"{label}: MTS dependency layering omitted CX operations")
    machine = new_machine(comm_cap)
    init_map = {k: list(v) for k, v in QUBIT_MAP.items()}
    np = __import__("numpy")
    np.random.seed(12345)
    random.seed(12345)
    outdir.mkdir(parents=True, exist_ok=True)
    stream = __import__("io").StringIO()
    with contextlib.redirect_stdout(stream):
        ejfs = EJFSchedule(ip.gate_graph, ip.cx_gate_map, machine, init_map,
                           1, 0, 0, gate_order=[], lookahead=1,
                           comm_cap=comm_cap, layers=layers)
        ejfs.neighbors = {0: [1], 1: [0]}
        ejfs.run()
        event_rows = physical_adapter._physical_events(ejfs.schedule, machine, Schedule)
        capacity = BASE_CAPACITY + comm_cap
        verdict = physical_adapter._validate_physical_trace(event_rows, capacity=capacity,
                                                            segment_capacity=16)
        stats = ejfs.schedule.print_stats()
    raw_events = list(ejfs.schedule.events)
    gate_count = stats[3]
    if gate_count != expected_cx:
        raise AssertionError(f"{label}: MTS Gate events={gate_count}, input CX={expected_cx}")
    score_specs = [
        ("mts_bundled_default", MTSAnalyzer, None),
        ("upstream_qccdsim_default_honeywell_true", UpstreamAnalyzer, True),
        ("upstream_qccdsim_honeywell_false", UpstreamAnalyzer, False),
    ]
    scores = {}
    for score_name, analyzer_type, mode in score_specs:
        scores[score_name] = analyzer_score(analyzer_type, ejfs.schedule, machine, init_map,
            outdir / "analyzer_runs" / label, honeywell_mode=mode, label=score_name)
    finish = max((int(e[3]) for e in raw_events), default=0)
    (outdir / f"{label}_events.json").write_text(json.dumps({
        "label": label, "comm_cap": comm_cap,
        "effective_trap_capacity": BASE_CAPACITY + comm_cap,
        "initial_mapping": init_map, "cx_gates_expected": expected_cx,
        "cx_gates_compiled": gate_count, "operation_counts_split_move_merge_gate": stats,
        "mts_program_finish_us": finish, "physical_validation": verdict,
        "events": event_rows,
    }, indent=2), encoding="utf-8")
    return {"label": label, "cx_gates": gate_count, "shuttles": stats[2],
            "split_events": stats[0], "merge_events": stats[1], "gate_events": stats[3],
            "mts_program_finish_us": finish, "physical_validation": verdict,
            "events": event_rows, "raw_events": raw_events, "scores": scores,
            "machine": machine, "init_map": init_map, "comm_cap": comm_cap}


def combine_raw_events(batch_results: list[dict]) -> tuple[SimpleNamespace, list[dict], int]:
    """Concatenate batches physically with no cooling/reset event between them."""
    merged = []
    external_rows = []
    offset = 0
    next_id = 0
    for result in batch_results:
        local_finish = int(result["mts_program_finish_us"])
        for event in result["raw_events"]:
            event_id, typ, start, end, info = event
            copied = dict(info)
            shifted = (next_id, typ, int(start) + offset, int(end) + offset, copied)
            merged.append(shifted)
            next_id += 1
        for row in result["events"]:
            external_rows.append({**row, "event_id": next_id + int(row["event_id"]),
                                  "start": int(row["start"]) + offset,
                                  "end": int(row["end"]) + offset})
        offset += local_finish
    return SimpleNamespace(events=merged), external_rows, offset


def score_continuous_no_cooling(batch_results: list[dict], label: str, outdir: Path) -> dict[str, Any]:
    if not batch_results:
        return {}
    combined, events, elapsed = combine_raw_events(batch_results)
    if len(events):
        verdict = physical_adapter._validate_physical_trace(events,
            capacity=batch_results[0]["comm_cap"] + BASE_CAPACITY, segment_capacity=16)
        if not verdict["valid"]:
            raise AssertionError(f"{label}: continuous physical replay failed")
    first = batch_results[0]
    results = {}
    for score_name, analyzer_type, mode in (
        ("mts_bundled_default", MTSAnalyzer, None),
        ("upstream_qccdsim_default_honeywell_true", UpstreamAnalyzer, True),
        ("upstream_qccdsim_honeywell_false", UpstreamAnalyzer, False),
    ):
        results[score_name] = analyzer_score(analyzer_type, combined, first["machine"],
            first["init_map"], outdir / "continuous_no_cooling" / label,
            honeywell_mode=mode, label=score_name)
    return {"scores": results, "physical_duration_us": elapsed,
            "physical_validation": verdict if events else {"valid": True, "empty": True}}


def validate_serialized_schedule(case_doc: dict, schedule_doc: dict, alpha: int) -> dict[str, Any]:
    """Independent checks of 2x10 placement, qubit-time conflicts and cutoff."""
    queue = {c["id"]: c for c in case_doc["queue"]}
    placements = schedule_doc["placements"]
    if {p["circuit_id"] for p in placements} != set(queue):
        raise AssertionError(f"{case_doc['case']}/{schedule_doc['method']}: tenant set mismatch")
    by_physical = defaultdict(list)
    for p in placements:
        q = queue[p["circuit_id"]]
        mapping = list(map(int, p["mapping"]))
        if len(mapping) != int(q["width"]) or len(set(mapping)) != len(mapping):
            raise AssertionError(f"{p['circuit_id']}: invalid mapping size")
        if any(x < 0 or x >= 20 or x // 10 != int(p["trap"]) for x in mapping):
            raise AssertionError(f"{p['circuit_id']}: placement violates 2x10 Trap map")
        if int(p["two_qubit_gates"]) != int(q["cx"]):
            raise AssertionError(f"{p['circuit_id']}: placement CX count mismatch")
        lo, hi = int(p["local_start_layer"]), int(p["local_end_layer"])
        if hi - lo != int(p["depth"]):
            raise AssertionError(f"{p['circuit_id']}: invalid placement interval")
        for qubit in mapping:
            by_physical[(int(p["batch"]), qubit)].append((lo, hi, p["circuit_id"]))
    for resource, intervals in by_physical.items():
        intervals.sort()
        for prev, nxt in zip(intervals, intervals[1:]):
            if prev[1] > nxt[0]:
                raise AssertionError(f"{case_doc['case']}: qubit resource overlap {resource}: {prev} {nxt}")
    batch_rows = schedule_doc["batches"]
    if len(batch_rows) != len({int(p["batch"]) for p in placements}):
        raise AssertionError(f"{case_doc['case']}: batch set mismatch")
    cx_by_batch = Counter()
    for p in placements:
        cx_by_batch[int(p["batch"])] += int(p["two_qubit_gates"])
    for idx, b in enumerate(batch_rows):
        observed = cx_by_batch[int(b["batch"])]
        if observed != int(b["gate_total"]):
            raise AssertionError(f"{case_doc['case']}: batch CX total mismatch")
        if bool(b.get("cutoff_after")) and observed < alpha:
            raise AssertionError(f"{case_doc['case']}: cutoff before alpha threshold")
        if idx < len(batch_rows) - 1 and not bool(b.get("cutoff_after")):
            raise AssertionError(f"{case_doc['case']}: missing nonterminal cutoff")
    return {"valid": True, "tenant_count": len(placements), "batch_count": len(batch_rows),
            "cx_total": sum(cx_by_batch.values()), "batch_cx": dict(cx_by_batch),
            "trap_capacity_per_batch": [10, 10], "trap_local": True}


def _qasm_counts_for(name: str) -> Counter[str]:
    c = load_qasm(ROOT / "data" / "benchmarks" / f"{name}.qasm")
    return Counter(g.name for g in c.gates)


def figure4_circuit(depth: int, rng: random.Random) -> tuple[list[list[tuple[int, int]]], int]:
    """Build a reproducible random 20-ion circuit with exact 2Q DAG depth.

    The paper says the depth-60 workload averages 170 CNOTs but does not
    publish generator details. We use one random backbone CX in every layer
    and a Poisson number of extra disjoint pairs with mean 11/6 per layer, so
    E[CNOTs | D=60] = 170. This is a documented reconstruction assumption.
    """
    extra = sum(rng.random() < (11.0 / 6.0) / 8.0 for _ in range(depth * 8))
    # Binomial(8D, 11/48) has expected 11D/6. Total expected gates at D=60 is 170.
    total = depth + extra
    layers: list[list[tuple[int, int]]] = []
    carry = rng.randrange(20)
    for li in range(depth):
        remaining = max(1, min(10, total - sum(len(layer) for layer in layers) - (depth - li - 1)))
        partner = rng.choice([q for q in range(20) if q != carry])
        pairs = [(carry, partner)]
        used = {carry, partner}
        while len(pairs) < remaining:
            free = [q for q in range(20) if q not in used]
            if len(free) < 2:
                break
            a, b = rng.sample(free, 2)
            pairs.append((a, b)); used.update((a, b))
        layers.append(pairs)
        carry = partner
    return layers, sum(len(x) for x in layers)


def emit_random_cx_qasm(layers: list[list[tuple[int, int]]], path: Path) -> None:
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[20];"]
    for layer in layers:
        lines.extend(f"cx q[{a}],q[{b}];" for a, b in layer)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_figure4(replicates: int, depths: list[int], seed: int) -> list[dict[str, Any]]:
    OUT.mkdir(parents=True, exist_ok=True)
    raw_rows = []
    trace_dir = OUT / "events" / "figure4"
    for depth in depths:
        for rep in range(replicates):
            sub_seed = seed + depth * 10007 + rep * 97
            rng = random.Random(sub_seed)
            layers, expected = figure4_circuit(depth, rng)
            label = f"fig4_d{depth:03d}_r{rep:02d}_s{sub_seed}"
            qasm = OUT / "figure4_qasm" / f"{label}.qasm"
            emit_random_cx_qasm(layers, qasm)
            result = compile_cx_batch(qasm, trace_dir, label, comm_cap=2, expected_cx=expected)
            # Verify graph-derived depth exactly matches requested 2Q depth.
            ip = InputParse(); ip.parse_ir(str(qasm)); ip.gate_graph.add_nodes_from(ip.cx_gate_map)
            # Exact longest-path check rather than simply counting layers by hand.
            graph_layers = {}
            for gate in NX.topological_sort(ip.gate_graph):
                graph_layers[gate] = max((graph_layers[x] + 1 for x in ip.gate_graph.predecessors(gate)), default=0)
            dag_depth = max(graph_layers.values(), default=-1) + 1
            if dag_depth != depth:
                raise AssertionError(f"{label}: actual CX DAG depth {dag_depth}, target {depth}")
            score = result["scores"]
            raw_rows.append({
                "label": label, "seed": sub_seed, "depth_requested": depth,
                "depth_verified": dag_depth, "cx_gates": result["cx_gates"],
                "comm_cap": 2, "effective_trap_capacity": 12,
                "splits": result["split_events"], "moves": result["shuttles"],
                "merges": result["merge_events"],
                "mts_finish_us": result["mts_program_finish_us"],
                "physical_valid": result["physical_validation"]["valid"],
                "mts_analyzer_fidelity": score["mts_bundled_default"]["fidelity"],
                "upstream_qccdsim_honeywell_true": score["upstream_qccdsim_default_honeywell_true"]["fidelity"],
                "upstream_qccdsim_honeywell_false": score["upstream_qccdsim_honeywell_false"]["fidelity"],
                "analyzer_mode_terms": {k: {"background": v["background_term_sum"], "heating": v["mode_term_sum"]}
                                        for k, v in score.items()},
                "qasm_sha256": sha256(qasm), "trace": str(trace_dir / f"{label}_events.json"),
            })
        print(f"Figure 4 depth={depth} complete ({replicates} circuits)", flush=True)
    csv_write(OUT / "figure4_raw.csv", raw_rows)
    summary = []
    for depth in depths:
        subset = [r for r in raw_rows if r["depth_requested"] == depth]
        for key in ("mts_analyzer_fidelity", "upstream_qccdsim_honeywell_true", "upstream_qccdsim_honeywell_false"):
            vals = [float(r[key]) for r in subset]
            summary.append({"depth": depth, "analyzer": key, "n": len(vals),
                            "cx_mean": statistics.mean(float(r["cx_gates"]) for r in subset),
                            "cx_sd": statistics.stdev(float(r["cx_gates"]) for r in subset) if len(vals) > 1 else 0,
                            "fidelity_mean": statistics.mean(vals),
                            "fidelity_sd": statistics.stdev(vals) if len(vals) > 1 else 0,
                            "fidelity_min": min(vals), "fidelity_max": max(vals),
                            "shuttles_mean": statistics.mean(float(r["moves"]) for r in subset),
                            "splits_mean": statistics.mean(float(r["splits"]) for r in subset),
                            "merges_mean": statistics.mean(float(r["merges"]) for r in subset),
                            "all_physical_traces_valid": all(r["physical_valid"] for r in subset)})
    csv_write(OUT / "figure4_summary.csv", summary)
    plot_figure4(summary)
    return raw_rows


def plot_figure4(summary: list[dict[str, Any]]) -> None:
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.2, 4.5))
    styles = {
        "mts_analyzer_fidelity": ("MTS bundled Analyzer", "o"),
        "upstream_qccdsim_honeywell_true": ("Upstream QCCDSim, Honeywell mode", "s"),
        "upstream_qccdsim_honeywell_false": ("Upstream QCCDSim, non-Honeywell mode", "^")
    }
    for analyzer, (label, marker) in styles.items():
        rows = sorted((r for r in summary if r["analyzer"] == analyzer), key=lambda r: r["depth"])
        ax.errorbar([r["depth"] for r in rows], [100 * r["fidelity_mean"] for r in rows],
                    yerr=[100 * r["fidelity_sd"] for r in rows], marker=marker, capsize=3, label=label)
    ax.axhline(90, color="gray", linestyle="--", linewidth=1, label="90% reference")
    ax.axvline(60, color="gray", linestyle=":", linewidth=1, label="D=60 (paper α anchor)")
    ax.set(xlabel="2Q DAG depth", ylabel="QCCDSim Analyzer fidelity score (%)",
           title="Figure 4 reconstruction: random 20-qubit CX circuits")
    ax.set_ylim(0, 102); ax.grid(alpha=.25); ax.legend(fontsize=8)
    fig.tight_layout()
    path = OUT / "figures" / "figure4_fidelity.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=180); plt.close(fig)


def serialized_case(seed: int, size: int) -> dict:
    path = OUT.parent.parent / "servicepack_v2" / "results" / "paper_queue_schedules" / f"seed_{seed}.json.gz"
    with gzip.open(path, "rt", encoding="utf-8") as f:
        doc = json.load(f)
    case_id = f"paper_small_s{seed}_n{size}"
    case = next(c for c in doc["cases"] if c["case"] == case_id)
    return case


def queue_compile_records() -> dict[str, dict]:
    path = ROOT / "results" / "native_compilation" / "compiled_cx.json"
    return {row["benchmark"]: row for row in json.loads(path.read_text(encoding="utf-8"))["circuits"]}


def source_queue_metadata(case_doc: dict) -> dict[str, Any]:
    return {r["id"]: r for r in case_doc["queue"]}


def get_schedule_cpu(case_id: str, method: str) -> float | None:
    path = SP_DIR / "results" / "paper_table_comparison.csv"
    for row in csv_read(path):
        if row["case"] == case_id and row["method"] == method:
            return float(row["algorithm_cpu_s"])
    return None


def schedule_summary(method: str, batches: list[dict], batch_results: list[dict],
                     case_doc: dict, alpha: int, cpu: float | None,
                     continuous_score: dict[str, Any]) -> dict[str, Any]:
    batch_scores = [r["scores"] for r in batch_results]
    seed_match = re.search(r"_s(\d+)_", case_doc["case"])
    if not seed_match:
        raise ValueError(f"Cannot parse seed from case id {case_doc['case']}")
    output = {"case": case_doc["case"], "seed": int(seed_match.group(1)),
              "n": len(case_doc["queue"]), "method": method, "alpha": alpha,
              "batch_count": len(batches), "cutoffs": len(batches) - 1,
              "total_cx": sum(r["cx_gates"] for r in batch_results),
              "shuttles": sum(r["shuttles"] for r in batch_results),
              "splits": sum(r["split_events"] for r in batch_results),
              "merges": sum(r["merge_events"] for r in batch_results),
              "cx_service_makespan_us": sum(int(b["service_bound_us"]) for b in batches),
              "mts_batch_physical_makespan_us": sum(int(r["mts_program_finish_us"]) for r in batch_results),
              "scheduling_cpu_s": cpu,
              "event_replay_valid": all(r["physical_validation"]["valid"] for r in batch_results),
              "cx_event_complete": sum(r["gate_events"] for r in batch_results) == sum(int(q["cx"]) for q in case_doc["queue"]),
              "batch_fidelity": {}}
    for key in ("mts_bundled_default", "upstream_qccdsim_default_honeywell_true", "upstream_qccdsim_honeywell_false"):
        vals = [float(x[key]["fidelity"]) for x in batch_scores]
        output["batch_fidelity"][key] = {
            "mean_descriptive_only": statistics.mean(vals), "minimum": min(vals),
            "maximum": max(vals), "independent_cold_batch_product": math.prod(vals),
        }
    output["continuous_no_cooling"] = {
        "physical_duration_us": continuous_score["physical_duration_us"],
        "scores": {key: val["fidelity"] for key, val in continuous_score["scores"].items()},
        "physical_validation": continuous_score["physical_validation"],
    }
    return output


def run_paired_case(case_doc: dict, schedule_doc: dict, compiled: dict[str, dict],
                    alpha: int, run_label: str, cpu: float | None = None,
                    comm_cap: int = 0) -> dict[str, Any]:
    validation = validate_serialized_schedule(case_doc, schedule_doc, alpha)
    case = case_doc["case"]
    method = schedule_doc["method"]
    base = OUT / "events" / "paired" / run_label / method
    batch_results = []
    batch_rows = []
    full_docs = []
    cx_total = 0
    for batch in sorted(schedule_doc["batches"], key=lambda b: int(b["batch"])):
        bi = int(batch["batch"])
        placements = batch["placements"]
        label = f"{run_label}_{method}_b{bi:03d}"
        full_path = OUT / "paired_full_qasm" / run_label / f"{method}_b{bi:03d}.qasm"
        full_doc = build_full_source_qasm(placements, full_path)
        full_docs.append(full_doc)
        shadow_path = OUT / "paired_cx_shadow" / run_label / f"{method}_b{bi:03d}.qasm"
        expected, _ = build_cx_shadow(placements, compiled, shadow_path)
        if expected != int(batch["gate_total"]):
            raise AssertionError(f"{case}/{method}/batch{bi}: compiled CX={expected} != batch total")
        result = compile_cx_batch(shadow_path, base, label, comm_cap=comm_cap, expected_cx=expected)
        batch_results.append(result); cx_total += expected
        seed_match = re.search(r"_s(\d+)_", case)
        if not seed_match:
            raise ValueError(f"Cannot parse seed from case id {case}")
        batch_rows.append({
            "case": case, "run_label": run_label, "seed": int(seed_match.group(1)),
            "n": len(case_doc["queue"]), "method": method, "alpha": alpha,
            "comm_cap": comm_cap, "effective_trap_capacity": BASE_CAPACITY + comm_cap,
            "batch": bi, "batch_gate_total": int(batch["gate_total"]),
            "cx_input": expected, "cx_gate_events": result["gate_events"],
            "split": result["split_events"], "move": result["shuttles"],
            "merge": result["merge_events"], "mts_finish_us": result["mts_program_finish_us"],
            "trap_service_bound_us": int(batch["service_bound_us"]),
            "mts_trace_valid": result["physical_validation"]["valid"],
            "full_qasm_operation_counts": full_doc["merged_operation_counts"],
            "full_qasm_parse": full_doc["qasm_parse"],
            "mts_uses_full_qasm": False,
            **{key: val["fidelity"] for key, val in result["scores"].items()},
            "qccdsim_gate_fidelity_terms": {key: val["fidelity_gate_terms"] for key, val in result["scores"].items()},
            "qccdsim_background_error_terms": {key: val["background_term_sum"] for key, val in result["scores"].items()},
            "qccdsim_heating_error_terms": {key: val["mode_term_sum"] for key, val in result["scores"].items()},
            "trace_file": str(base / f"{label}_events.json"),
            "full_qasm": str(full_path), "cx_shadow_qasm": str(shadow_path),
        })
    if cx_total != sum(int(q["cx"]) for q in case_doc["queue"]):
        raise AssertionError(f"{case}/{method}: batch CX total does not equal queue input")
    continuous = score_continuous_no_cooling(batch_results, f"{run_label}_{method}", base)
    summary = schedule_summary(method, schedule_doc["batches"], batch_results, case_doc,
                               alpha, cpu, continuous)
    summary["independent_schedule_validation"] = validation
    return {"summary": summary, "batch_rows": batch_rows, "batch_results": batch_results,
            "full_qasm_docs": full_docs}


def run_paired(seeds: list[int], sizes: list[int], run_label: str = "alpha170") -> tuple[list[dict], list[dict]]:
    compiled = queue_compile_records()
    summaries = []
    batch_rows = []
    for seed in seeds:
        for size in sizes:
            case = serialized_case(seed, size)
            methods = {s["method"]: s for s in case["schedules"]}
            for method in ("A_original_circpack", "F_batch_local_search"):
                result = run_paired_case(case, methods[method], compiled, ALPHA,
                                         f"{run_label}_s{seed}_n{size}",
                                         get_schedule_cpu(case["case"], method), comm_cap=0)
                summaries.append(result["summary"]); batch_rows.extend(result["batch_rows"])
                print(f"paired {case['case']} {method}: batches={result['summary']['batch_count']} "
                      f"CX={result['summary']['total_cx']} valid={result['summary']['event_replay_valid']}", flush=True)
    return summaries, batch_rows


def make_sp_schedule(method: str, queue: list, alpha: int) -> tuple[dict, float]:
    start = time.process_time()
    if method == "A_original_circpack":
        sched = sp.original_circpack(queue, alpha, BASE_CAPACITY)
    elif method == "F_batch_local_search":
        seed = sp.batch_cost_p2(queue, alpha, 0, BASE_CAPACITY,
                                adaptive_window=True, exact_tail=True)
        sched = sp.batch_local_search(seed, alpha, 0, BASE_CAPACITY, max_moves=1)
    else:
        raise ValueError(method)
    return sched, time.process_time() - start


def serialize_new_schedule(schedule: dict) -> dict:
    batches = []
    placements = []
    for bi, batch in enumerate(schedule["batches"]):
        row = {k: v for k, v in batch.items() if k != "jobs"}
        row["batch"] = int(row.get("batch", bi))
        jobs = batch.get("jobs", [])
        row["jobs"] = [getattr(j, "circuit_id", str(j)) for j in jobs]
        batches.append(row)
        placements.extend(batch["placements"])
    return {"method": schedule["method"], "placements": placements,
            "batches": batches, "detail": schedule.get("detail", {})}


def run_alpha_sensitivity(seed: int, sizes: list[int]) -> tuple[list[dict], list[dict]]:
    compiled = queue_compile_records()
    summaries = []
    batches_out = []
    source_case = {n: serialized_case(seed, n) for n in sizes}
    for size, case in source_case.items():
        names = [r["name"] for r in case["queue"]]
        queue = sp_runner.circuit_queue(case["case"], names)
        for alpha in (80, 170, 250):
            for method in ("A_original_circpack", "F_batch_local_search"):
                schedule, cpu = make_sp_schedule(method, queue, alpha)
                serial = serialize_new_schedule(schedule)
                run_label = f"alpha_sensitivity_s{seed}_n{size}_a{alpha}"
                result = run_paired_case(case, serial, compiled, alpha, run_label, cpu, comm_cap=0)
                result["summary"]["seed"] = seed
                # Keep the alpha-sensitivity replicate distinct from the main
                # alpha=170 queue that has the same source case identifier.
                result["summary"]["run_label"] = run_label
                summaries.append(result["summary"]); batches_out.extend(result["batch_rows"])
                print(f"alpha={alpha} {case['case']} {method}: batches={len(serial['batches'])}", flush=True)
    return summaries, batches_out


def write_pairwise_deltas(summaries: list[dict]) -> list[dict]:
    keys = ("mts_bundled_default", "upstream_qccdsim_default_honeywell_true", "upstream_qccdsim_honeywell_false")
    by_group = defaultdict(dict)
    for row in summaries:
        by_group[(row["run_label"] if "run_label" in row else row["case"], row["alpha"])][row["method"]] = row
    output = []
    for (case, alpha), methods in by_group.items():
        if "A_original_circpack" not in methods or "F_batch_local_search" not in methods:
            continue
        a, f = methods["A_original_circpack"], methods["F_batch_local_search"]
        row = {"case_or_run": case, "alpha": alpha,
               "circpack_cx_service_makespan_us": a["cx_service_makespan_us"],
               "servicepack_cx_service_makespan_us": f["cx_service_makespan_us"],
               "cx_service_improvement_percent": 100 * (a["cx_service_makespan_us"] - f["cx_service_makespan_us"]) / max(1, a["cx_service_makespan_us"]),
               "circpack_batches": a["batch_count"], "servicepack_batches": f["batch_count"],
               "circpack_shuttles": a["shuttles"], "servicepack_shuttles": f["shuttles"]}
        for key in keys:
            qa = a["batch_fidelity"][key]
            qf = f["batch_fidelity"][key]
            row[f"{key}_circpack_cold_product"] = qa["independent_cold_batch_product"]
            row[f"{key}_servicepack_cold_product"] = qf["independent_cold_batch_product"]
            row[f"{key}_fidelity_delta_pp"] = 100 * (qf["independent_cold_batch_product"] - qa["independent_cold_batch_product"])
            row[f"{key}_circpack_min_batch"] = qa["minimum"]
            row[f"{key}_servicepack_min_batch"] = qf["minimum"]
        output.append(row)
    return output


def write_metadata(figure_reps: int, figure_depths: list[int], figure_seed: int,
                   pair_seeds: list[int], pair_sizes: list[int], alpha_seed: int | None) -> None:
    qsim_git = __import__("subprocess").run(["git", "-C", str(QCCDSIM_DIR), "rev-parse", "HEAD"],
                                              capture_output=True, text=True)
    compiled = ROOT / "results" / "native_compilation" / "compiled_cx.json"
    metadata = {
        "paper": "CircPack arXiv:2512.20554v2, §III-B2 / Figure 4 / §V-A / Table IV",
        "python": sys.version,
        "qiskit": importlib.metadata.version("qiskit"),
        "networkx": importlib.metadata.version("networkx"),
        "numpy": importlib.metadata.version("numpy"),
        "matplotlib": importlib.metadata.version("matplotlib"),
        "pytket_compilation_artifact_version": json.loads(compiled.read_text(encoding="utf-8"))["metadata"]["pytket"],
        "qccdsim_git": qsim_git.stdout.strip() if qsim_git.returncode == 0 else "not_git_checkout",
        "qccdsim_analyzer_sha256": sha256(QCCDSIM_DIR / "analyzer.py"),
        "mts_analyzer_sha256": sha256(MTS_DIR / "analyzer.py"),
        "mts_ejf_schedule_sha256": sha256(MTS_DIR / "ejf_schedule.py"),
        "compiled_cx_manifest_sha256": sha256(compiled),
        "hardware_pair": {"traps": 2, "data_ions_per_trap": 10, "comm_cap": 0,
                          "effective_capacity_per_trap": 10, "alpha": 170,
                          "initial_map": QUBIT_MAP, "gate_type": "FM", "swap_type": "GateSwap"},
        "hardware_figure4": {"traps": 2, "data_ions_per_trap": 10, "comm_cap": 2,
                             "effective_capacity_per_trap": 12, "reason": "MTS run.py default comm_cap=2; cross-Trap route requires buffer capacity"},
        "mts_parameters": {"split_merge_time": 80, "shuttle_time": 5, "junction2": 5,
                           "junction3": 100, "junction4": 120, "FM": True,
                           "serial_trap_ops": 1, "serial_comm": 0, "global_lock": 0,
                           "lookahead": 1, "random_seed": 12345},
        "analyzer_definitions": {
            "MTS bundled": "Analyzer default honeywell_mode=False; k1=1e-2, k2=1e-3; MTS run.py calls this Analyzer",
            "upstream QCCDSim default": "Analyzer default honeywell_mode=True; base gate fidelity 0.992",
            "upstream QCCDSim false": "same upstream Analyzer with honeywell_mode=False; transport increments differ from MTS fork",
            "all": "QCCDSim legacy multiplicative Gate/Split/Move/Merge score; no 1Q, measurement, reset, cooling or idle-time errors",
        },
        "figure4": {"depths": figure_depths, "replicates_per_depth": figure_reps,
                    "base_seed": figure_seed,
                    "generator": "20 qubits; one random backbone CX/layer enforces exact DAG depth; additional disjoint random pairs; total gates D+Binomial(8D,11/48), so E[count|D=60]=170; generator detail in paper unspecified"},
        "reproduction_command": "python experiments/servicepack_fidelity/fidelity_experiment.py --figure4-replicates 30 --figure4-depths 10,20,30,40,50,60,70,80,90,100 --figure4-seed 20261118 --paired-seeds 90001,90002,90003 --paired-sizes 20,100,150,200 --alpha-sensitivity --alpha-seed 90001 --alpha-sizes 100,200",
        "paired_queue": {"seeds": pair_seeds, "sizes": pair_sizes,
                         "source": "saved paired ServicePack v2 paper small queue schedules; same original QASM ids and compiled_cx manifest",
                         "methods": ["A_original_circpack", "F_batch_local_search"]},
        "alpha_sensitivity_seed": alpha_seed,
        "reset_semantics": "MTS/QCCDSim events have no cooling/reset event. Report per-batch cold-start scores (conditional on complete reinitialization), product assuming independent cold batches, and continuous no-cooling concatenation separately.",
    }
    (OUT / "config.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--figure4-replicates", type=int, default=30)
    ap.add_argument("--figure4-depths", default="10,20,30,40,50,60,70,80,90,100")
    ap.add_argument("--figure4-seed", type=int, default=20261118)
    ap.add_argument("--paired-seeds", default="90001,90002,90003")
    ap.add_argument("--paired-sizes", default="20,100,150,200")
    ap.add_argument("--skip-figure4", action="store_true")
    ap.add_argument("--skip-paired", action="store_true")
    ap.add_argument("--alpha-sensitivity", action="store_true")
    ap.add_argument("--alpha-seed", type=int, default=90001)
    ap.add_argument("--alpha-sizes", default="100,200")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    depths = [int(x) for x in args.figure4_depths.split(",") if x]
    seeds = [int(x) for x in args.paired_seeds.split(",") if x]
    sizes = [int(x) for x in args.paired_sizes.split(",") if x]
    alpha_sizes = [int(x) for x in args.alpha_sizes.split(",") if x]
    alpha_seed = args.alpha_seed if args.alpha_sensitivity else None
    write_metadata(args.figure4_replicates, depths, args.figure4_seed, seeds, sizes, alpha_seed)
    figure_rows = []
    if not args.skip_figure4:
        figure_rows = run_figure4(args.figure4_replicates, depths, args.figure4_seed)
    summaries = []
    batch_rows = []
    if not args.skip_paired:
        summaries, batch_rows = run_paired(seeds, sizes)
    if args.alpha_sensitivity:
        alpha_summaries, alpha_batches = run_alpha_sensitivity(args.alpha_seed, alpha_sizes)
        summaries.extend(alpha_summaries); batch_rows.extend(alpha_batches)
    if summaries:
        # Include run labels to avoid blending alpha170 and sensitivity cases.
        for row in summaries:
            row.setdefault("run_label", row["case"])
        csv_write(OUT / "paired_queues.csv", summaries)
        csv_write(OUT / "paired_batches.csv", batch_rows)
        csv_write(OUT / "paired_deltas.csv", write_pairwise_deltas(summaries))
        plot_paired(summaries)
    print(json.dumps({"figure4_circuits": len(figure_rows), "paired_queue_methods": len(summaries),
                      "paired_batch_rows": len(batch_rows), "results": str(OUT)}, indent=2))


def plot_paired(summaries: list[dict]) -> None:
    import matplotlib.pyplot as plt
    main = [r for r in summaries if r["alpha"] == 170 and
            "alpha_sensitivity" not in str(r.get("run_label", r.get("case", "")))]
    if main:
        cases = sorted(set((int(r["n"]), int(r["seed"])) for r in main))
        fig, ax = plt.subplots(figsize=(7.2, 4.5))
        methods = ("A_original_circpack", "F_batch_local_search")
        for method, marker in zip(methods, ("o", "s")):
            vals = defaultdict(list)
            for r in main:
                if r["method"] == method:
                    vals[int(r["n"])].append(float(r["cx_service_makespan_us"]))
            xs = sorted(vals)
            ax.plot(xs, [statistics.mean(vals[x]) / 1000 for x in xs], marker=marker, label=method)
        ax.set(xlabel="Queue size N", ylabel="CX service makespan (ms)", title="Paired physical-event-model efficiency")
        ax.grid(alpha=.25); ax.legend(); fig.tight_layout()
        fig.savefig(OUT / "figures" / "paired_makespan.png", dpi=180); plt.close(fig)
        fig, ax = plt.subplots(figsize=(7.2, 4.5))
        for analyzer, marker in (("mts_bundled_default", "o"),
                                 ("upstream_qccdsim_default_honeywell_true", "s"),
                                 ("upstream_qccdsim_honeywell_false", "^")):
            for method, linestyle in (("A_original_circpack", "-"), ("F_batch_local_search", "--")):
                vals = defaultdict(list)
                for r in main:
                    if r["method"] == method:
                        # The Analyzer's score is defined per schedule. A
                        # product over separate batches is not a queue-level
                        # PST, so this curve compares descriptive mean
                        # per-batch scores; the product remains in raw JSON
                        # only as an explicitly conditional derived quantity.
                        vals[int(r["n"])].append(float(r["batch_fidelity"][analyzer]["mean_descriptive_only"]))
                xs = sorted(vals)
                ax.plot(xs, [100*statistics.mean(vals[x]) for x in xs], marker=marker,
                        linestyle=linestyle, label=f"{method} / {analyzer}")
        ax.set(xlabel="Queue size N", ylabel="Mean per-batch QCCDSim score (%)",
               title="Per-batch QCCDSim score vs. CX service workload")
        ax.grid(alpha=.25); ax.legend(fontsize=7); fig.tight_layout()
        fig.savefig(OUT / "figures" / "fidelity_makespan.png", dpi=180); plt.close(fig)


if __name__ == "__main__":
    main()
