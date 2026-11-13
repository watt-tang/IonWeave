#!/usr/bin/env python3
"""Compile the 14 Table 3 benchmarks with a pinned, explicit pytket pipeline.

The paper specifies pytket 1.33.1 but not the target gate set or pass sequence.
This runner makes an auditable approximation for the QCCDSim/MTS path:
expand custom/controlled boxes, decompose multi-qubit gates to CX, and rebase
single-qubit gates to TK1. The resulting metrics are never labeled as an exact
reproduction of the paper's undisclosed native-gate pass.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from circpack.benchmarks import DATA_DIR  # noqa: E402

NAMES = (
    "grover_n2", "fredkin_n3", "toffoli_n3", "3_17_13", "adder_n4",
    "4mod5-v1_22", "4gt13_92", "mod5mils_65", "adder_n10",
    "multiply_n13", "bv_n14", "multiplier_n15", "qec9xz_n17", "bigadder_n18",
)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compile_one(name: str) -> dict:
    from pytket import OpType
    from pytket.passes import AutoRebase, DecomposeBoxes, DecomposeMultiQubitsCX
    from pytket.qasm import circuit_from_qasm

    path = DATA_DIR / f"{name}.qasm"
    if path.read_text(encoding="utf-8", errors="replace").startswith("404:"):
        raise ValueError(f"Invalid benchmark download (HTTP 404 body): {path}")
    circ = circuit_from_qasm(str(path))
    declared_width = circ.n_qubits
    circ.remove_blank_wires()
    # The selected RevLib circuits are unitary QASM without readout; the
    # paper's Table 3 depths match adding one terminal measurement layer.
    if not any(cmd.op.type == OpType.Measure for cmd in circ.get_commands()):
        out_bits = circ.add_c_register("circpack_out", circ.n_qubits)
        for q, b in zip(circ.qubits, out_bits):
            circ.Measure(q, b)
    DecomposeBoxes().apply(circ)
    DecomposeMultiQubitsCX().apply(circ)
    target = {OpType.TK1, OpType.CX, OpType.Measure, OpType.Reset, OpType.Barrier}
    AutoRebase(target).apply(circ)
    commands = circ.get_commands()
    unsupported = sorted({cmd.op.type.name for cmd in commands if cmd.op.type not in target})
    if unsupported:
        raise RuntimeError(f"Unrebased operation types in {name}: {unsupported}")
    qubit_order = list(circ.qubits)
    qindex = {q: i for i, q in enumerate(qubit_order)}
    cx_events = []
    for cmd in commands:
        qargs = [qindex[q] for q in cmd.qubits]
        if cmd.op.type == OpType.CX:
            cx_events.append({"sequence_index": len(cx_events), "qubits": qargs})
        elif len(cmd.qubits) == 2:
            raise RuntimeError(f"Non-CX two-qubit operation remains in {name}: {cmd}")
    return {
        "benchmark": name,
        "source_qasm": str(path.relative_to(ROOT)),
        "source_sha256": digest(path),
        "declared_width": declared_width,
        "width": circ.n_qubits,
        "depth": circ.depth(),
        "two_qubit_gates": len(cx_events),
        "gate_basis": "TK1,CX,Measure,Reset,Barrier",
        "pytket_version": __import__("pytket").__version__,
        "cx_events": cx_events,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "native_compilation")
    args = parser.parse_args()
    from pytket import __version__ as pytket_version

    if pytket_version != "1.33.1":
        raise SystemExit(f"Expected pytket==1.33.1, found {pytket_version}")
    args.out.mkdir(parents=True, exist_ok=True)
    records = [compile_one(name) for name in NAMES]
    with (ROOT / "results" / "reference_table3.csv").open(newline="", encoding="utf-8") as f:
        references = {row["benchmark"]: row for row in csv.DictReader(f)}
    rows = []
    for record in records:
        ref = references[record["benchmark"]]
        for metric in ("width", "depth", "two_qubit_gates"):
            record[f"paper_{metric}"] = int(ref[metric])
            record[f"{metric}_delta"] = record[metric] - int(ref[metric])
        rows.append({key: record[key] for key in (
            "benchmark", "paper_width", "width", "width_delta", "paper_depth", "depth",
            "depth_delta", "paper_two_qubit_gates", "two_qubit_gates", "two_qubit_gates_delta",
            "declared_width", "gate_basis", "source_sha256")
        })
    metadata = {
        "python": platform.python_version(),
        "pytket": pytket_version,
        "pipeline": ["circuit_from_qasm", "remove_blank_wires", "DecomposeBoxes",
                     "DecomposeMultiQubitsCX", "AutoRebase(TK1,CX,Measure,Reset,Barrier)"],
        "target_gate_set": "TK1,CX plus measurement/reset/barrier",
        "caveat": "The paper does not publish its native gate set or pytket pass sequence; this reproducible target is a QCCDSim/MTS-compatible proxy, not an exact native-pass match.",
    }
    with (args.out / "compiled_metrics.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "compiled_cx.json").write_text(json.dumps({"metadata": metadata, "circuits": records}, indent=2), encoding="utf-8")
    (args.out / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(f"Wrote {len(records)} Table 3 compiler records to {args.out}")
    print("benchmark,paper_width,width,paper_depth,depth,paper_2q,2q")
    for row in rows:
        print(f"{row['benchmark']},{row['paper_width']},{row['width']},{row['paper_depth']},{row['depth']},{row['paper_two_qubit_gates']},{row['two_qubit_gates']}")


if __name__ == "__main__":
    main()
