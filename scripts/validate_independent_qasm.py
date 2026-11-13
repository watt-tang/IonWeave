#!/usr/bin/env python3
"""Validate merged QASM with Qiskit QASM2 parsing and noiseless Aer shots."""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from qiskit import ClassicalRegister, qasm2, transpile
from qiskit_aer import AerSimulator

from circpack.qasm import load_qasm
from circpack.benchmarks import DATA_DIR


def _flat_bit(key: str, bit_index: int, total_bits: int) -> str:
    flat = key.replace(" ", "")
    if len(flat) != total_bits:
        raise ValueError(f"Unexpected Qiskit count key {key!r}: expected {total_bits} bits")
    return flat[total_bits - 1 - bit_index]


def _prepare_source(path: Path, seed: int, shots: int, sim: AerSimulator):
    qc = qasm2.load(path)
    parsed = load_qasm(path)
    if not any(inst.operation.name == "measure" for inst in qc.data):
        output = ClassicalRegister(len(parsed.source_qubit_ids), "circpack_out")
        qc.add_register(output)
        for i, source_q in enumerate(parsed.source_qubit_ids):
            qc.measure(qc.qubits[source_q], output[i])
    tqc = transpile(qc, sim)
    counts = sim.run(tqc, shots=shots, seed_simulator=seed).result().get_counts()
    # `source_classical_ids` are the source OpenQASM flat cbit indices used by
    # measured gates; synthetic output measurements follow any declared cregs.
    if parsed.source_classical_ids:
        bit_ids = list(parsed.source_classical_ids)
    else:
        bit_ids = list(range(parsed.classical_width))
    distribution: Counter[str] = Counter()
    for key, count in counts.items():
        value = "".join(_flat_bit(key, bit, qc.num_clbits) for bit in bit_ids)
        distribution[value] += count
    return parsed, distribution


def _extract_register(counts: dict[str, int], nbits: int, register_offset: int, total_bits: int) -> Counter[str]:
    distribution: Counter[str] = Counter()
    for key, count in counts.items():
        value = "".join(_flat_bit(key, register_offset + i, total_bits) for i in range(nbits))
        distribution[value] += count
    return distribution


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--schedule", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--shots", type=int, default=1024)
    ap.add_argument("--seed", type=int, default=12345)
    ap.add_argument("--max-batches", type=int, default=0,
                    help="Limit semantic Aer runs for smoke checks; 0 checks every merged batch")
    ap.add_argument("--sizes", type=int, nargs="*", default=None)
    ap.add_argument("--parse-only", action="store_true", help="Parse all selected merged QASM files without Aer simulation")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    doc = json.loads(args.schedule.read_text(encoding="utf-8"))
    sim = AerSimulator(method="matrix_product_state", max_parallel_threads=1)
    refs: dict[str, tuple] = {}
    source_cache = {}
    source_parse_count = 0
    for source_path in sorted(DATA_DIR.glob("*.qasm")):
        qasm2.load(source_path)
        source_parse_count += 1
    for run in doc["runs"]:
        if args.sizes and run["size"] not in args.sizes:
            continue
        for item in run["queue"]:
            if item["id"] not in refs:
                source_path = Path(item["qasm"])
                if source_path not in source_cache and not args.parse_only:
                    source_cache[source_path] = _prepare_source(source_path, args.seed, args.shots, sim)
                if args.parse_only:
                    parsed = load_qasm(source_path)
                    distribution = Counter()
                else:
                    parsed, distribution = source_cache[source_path]
                refs[item["id"]] = (parsed, distribution, source_path)
    rows = []
    parsed_count = 0
    semantic_count = 0
    failures = []
    all_merged = []
    for run in doc["runs"]:
        if args.sizes and run["size"] not in args.sizes:
            continue
        for method, method_doc in run["methods"].items():
            placements_by_batch = defaultdict(list)
            for worker in method_doc["workers"]:
                for p in worker["placements"]:
                    placements_by_batch[(worker["worker_id"], p["batch"])].append(p)
            for batch_key, placements in sorted(placements_by_batch.items()):
                worker, batch = batch_key
                # Export order gives c{placement-index}; resolve the exact output file.
                target_name = f"n{run['size']}_{method}_qpu_{worker}_batch_{batch}.qasm"
                candidates = [Path(p) for p in method_doc["qasm_files"] if Path(p).name == target_name]
                if not candidates:
                    raise FileNotFoundError(f"Merged QASM file not found: {target_name}")
                merged_path = candidates[0]
                merged = qasm2.load(merged_path)
                parsed_count += 1
                if merged.num_qubits != 20:
                    failures.append(f"{merged_path}: expected qreg width 20, found {merged.num_qubits}")
                regnames = [reg.name for reg in merged.cregs]
                if len(regnames) != len(set(regnames)):
                    failures.append(f"{merged_path}: duplicate classical register names")
                for inst in merged.data:
                    for q in inst.qubits:
                        qidx = merged.find_bit(q).index
                        if not 0 <= qidx < 20: failures.append(f"{merged_path}: qubit index {qidx} out of device range")
                merged_counts = ({} if args.parse_only else sim.run(transpile(merged, sim), shots=args.shots,
                                        seed_simulator=args.seed + parsed_count).result().get_counts())
                offsets = {}
                running = 0
                for reg in merged.cregs:
                    offsets[reg.name] = running
                    running += len(reg)
                pos = {p["circuit_id"]: i for i, p in enumerate(placements)}
                if args.parse_only:
                    all_merged.append(str(merged_path))
                    if args.max_batches and parsed_count >= args.max_batches: break
                    continue
                for p in placements:
                    parsed, expected, source_path = refs[p["circuit_id"]]
                    width = parsed.classical_width
                    if not width:
                        continue
                    regname = f"c{pos[p['circuit_id']]}"
                    if regname not in offsets:
                        failures.append(f"{merged_path}: missing output register {regname}")
                        continue
                    observed = _extract_register(merged_counts, width, offsets[regname], merged.num_clbits)
                    expected_norm = {k: v / args.shots for k, v in expected.items()}
                    observed_norm = {k: v / args.shots for k, v in observed.items()}
                    keys = set(expected_norm) | set(observed_norm)
                    tv = 0.5 * sum(abs(expected_norm.get(k, 0.0) - observed_norm.get(k, 0.0)) for k in keys)
                    # Table 3 benchmark outputs are deterministic in the paper's
                    # noiseless premise. Permit sampling noise for future inputs.
                    ok = tv <= 0.08
                    semantic_count += 1
                    rows.append({"size": run["size"], "method": method, "worker_id": worker, "batch": batch,
                                 "circuit_id": p["circuit_id"], "benchmark": p["circuit_name"],
                                 "source_qasm": str(source_path), "qasm2_parse_ok": True,
                                 "standalone_distribution": json.dumps(dict(expected), sort_keys=True),
                                 "merged_register": regname,
                                 "merged_distribution": json.dumps(dict(observed), sort_keys=True),
                                 "total_variation_distance": tv, "semantic_match": ok})
                    if not ok: failures.append(f"{merged_path} {regname}: source-vs-merged TV={tv:.4f}")
                all_merged.append(str(merged_path))
                if args.max_batches and parsed_count >= args.max_batches:
                    break
            if args.max_batches and parsed_count >= args.max_batches: break
        if args.max_batches and parsed_count >= args.max_batches: break
    with (args.out / "semantic_checks.csv").open("w", newline="", encoding="utf-8") as f:
        if rows:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)
    report = {"independent_parser": "Qiskit 0.44.0 qasm2.load", "source_qasm_files_parsed": source_parse_count,
              "noiseless_simulator": "Qiskit Aer 0.12.2 matrix_product_state, CPU, threads=1",
              "shots": args.shots, "seed": args.seed, "merged_qasm_files_parsed": parsed_count,
              "circuit-output-semantics_compared": semantic_count, "semantic_matches": sum(r["semantic_match"] for r in rows),
              "failures": failures, "merged_files": all_merged}
    (args.out / "validation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    if failures: raise SystemExit(1)


if __name__ == "__main__":
    main()
