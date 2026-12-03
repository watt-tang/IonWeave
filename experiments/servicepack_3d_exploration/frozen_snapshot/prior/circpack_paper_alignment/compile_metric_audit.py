#!/usr/bin/env python3
"""Audit what published Table-III 'Depth' numerically matches in the inputs."""
from __future__ import annotations

import csv
import hashlib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "results"


def main() -> None:
    from pytket import OpType, __version__
    from pytket.passes import AutoRebase, DecomposeBoxes, DecomposeMultiQubitsCX
    from pytket.qasm import circuit_from_qasm
    if __version__ != "1.33.1":
        raise SystemExit(f"need pytket 1.33.1; found {__version__}")
    refs = {r["benchmark"]: r for r in csv.DictReader(
        (ROOT / "results/reference_table3.csv").open(newline="", encoding="utf-8"))}
    rows = []
    for name, ref in refs.items():
        path = ROOT / "data/benchmarks" / f"{name}.qasm"
        raw = circuit_from_qasm(str(path))
        raw.remove_blank_wires()
        raw_depth = raw.depth()
        raw_count = Counter(c.op.type.name for c in raw.get_commands())
        had_measure = any(c.op.type == OpType.Measure for c in raw.get_commands())
        if not had_measure:
            bits = raw.add_c_register("circpack_out", raw.n_qubits)
            for q, b in zip(raw.qubits, bits):
                raw.Measure(q, b)
        DecomposeBoxes().apply(raw)
        DecomposeMultiQubitsCX().apply(raw)
        AutoRebase({OpType.TK1, OpType.CX, OpType.Measure, OpType.Reset, OpType.Barrier}).apply(raw)
        counts = Counter(c.op.type.name for c in raw.get_commands())
        nonmeasure_ops = sum(v for k, v in counts.items() if k not in {"Measure", "Reset", "Barrier"})
        paper_depth = int(ref["depth"])
        rows.append({
            "benchmark": name, "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "paper_width": int(ref["width"]), "compiled_width": raw.n_qubits,
            "paper_depth": paper_depth, "raw_qasm_dag_depth_before_terminal_readout": raw_depth,
            "raw_nonmeasure_command_count": sum(v for k, v in raw_count.items() if k != "Measure"),
            "added_terminal_measurements": int(not had_measure),
            "paper_depth_equals_raw_depth_plus_added_readout_layer":
                paper_depth == raw_depth + int(not had_measure),
            "compiled_pytket_dag_depth": raw.depth(),
            "compiled_cx_count": counts["CX"], "compiled_tk1_count": counts["TK1"],
            "compiled_nonmeasurement_instruction_count": nonmeasure_ops,
            "paper_depth_equals_compiled_instruction_count": paper_depth == nonmeasure_ops,
            "paper_depth_minus_compiled_dag_depth": paper_depth - raw.depth(),
            "paper_cx_count": int(ref["two_qubit_gates"]),
            "compiled_cx_matches_table": counts["CX"] == int(ref["two_qubit_gates"]),
            "pytket_version": __version__,
        })
    out = OUT / "compiled_depth_metric_fingerprint.csv"
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    print(f"pytket={__version__}; benchmarks={len(rows)}; ")
    print("paper-depth matches compiled non-measurement instruction count:",
          sum(r["paper_depth_equals_compiled_instruction_count"] for r in rows))
    print("paper-depth matches raw DAG depth plus terminal readout layer:",
          sum(r["paper_depth_equals_raw_depth_plus_added_readout_layer"] for r in rows))
    print("all widths/CX agree:", all(r["compiled_width"] == r["paper_width"] and
                                       r["compiled_cx_matches_table"] for r in rows))


if __name__ == "__main__":
    main()
