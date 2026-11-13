from __future__ import annotations

import csv
import json
import platform
from dataclasses import asdict
from pathlib import Path

from .model import Circuit, MethodResult


def _write_merged_qasm(result: MethodResult, circuits: list[Circuit], output_dir: Path, label: str) -> list[str]:
    by_id = {c.circuit_id: c for c in circuits}
    paths = []
    for worker in result.workers:
        by_batch: dict[int, list] = {}
        for p in worker.placements:
            by_batch.setdefault(p.batch, []).append(p)
        for batch, placements in sorted(by_batch.items()):
            lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', "qreg q[20];"]
            for j, p in enumerate(placements):
                c = by_id[p.circuit_id]
                if c.classical_width:
                    lines.append(f"creg c{j}[{c.classical_width}];")
            events = []
            for p in placements:
                c = by_id[p.circuit_id]
                for g in c.gates:
                    events.append((p.start_layer + g.layer, p.circuit_id, g, p))
            events.sort(key=lambda e: (e[0], e[1], e[2].qubits))
            cidx = {p.circuit_id: i for i, p in enumerate(placements)}
            for _layer, _cid, g, p in events:
                qargs = [p.qubit_mapping[q] for q in g.qubits]
                if g.name == "measure":
                    lines.append(f"measure q[{qargs[0]}] -> c{cidx[p.circuit_id]}[{g.classical[0]}];")
                    lines.append(f"reset q[{qargs[0]}];")
                elif g.name == "reset":
                    lines.append(f"reset q[{qargs[0]}];")
                else:
                    params = f"({g.params})" if g.params else ""
                    args = ",".join(f"q[{q}]" for q in qargs)
                    lines.append(f"{g.name}{params} {args};")
            target = output_dir / f"{label}_qpu_{worker.worker_id}_batch_{batch}.qasm"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(lines) + "\n", encoding="utf-8")
            paths.append(str(target))
    return paths


def write_experiment(output_dir: str | Path, seed: int, sampled: dict[int, list[Circuit]], results: dict[int, dict[str, MethodResult]], reference: dict,
                     depth_model: str = "source-QASM ASAP layers"):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    merged_dir = output_dir / "merged_qasm"
    placement_rows = []
    result_rows = []
    worker_rows = []
    document = {"seed": seed, "device": {"qubits_per_worker": 20, "traps": [10, 10]},
                "alpha": 170, "depth_model": depth_model, "runs": []}
    comparison_rows = []
    for size, methods in results.items():
        circuits = sampled[size]
        source_queue = [{"id": c.circuit_id, "benchmark": c.name, "width": c.width,
                         "depth": c.depth, "two_qubit_gates": c.two_qubit_gates,
                         "source_qubit_ids": list(c.source_qubit_ids or range(c.width)),
                         "source_classical_ids": list(c.source_classical_ids),
                         "qasm": str(c.qasm_path)} for c in circuits]
        run_doc = {"size": size, "queue": source_queue, "methods": {}}
        for name, result in methods.items():
            qasm_files = _write_merged_qasm(result, circuits, merged_dir, f"n{size}_{name}")
            result_rows.append({"size": size, "method": name, "workers": len(result.workers),
                                "makespan_layers": result.makespan, "cutoffs": result.cutoffs,
                                "average_utilization": result.average_utilization,
                                "lrf_percent": result.lrf_percent,
                                "scheduling_seconds": result.scheduling_seconds,
                                "shuttles": result.shuttles, "fidelity": result.fidelity})
            method_doc = {"metrics": result_rows[-1], "qasm_files": qasm_files,
                          "workers": [asdict(w) for w in result.workers]}
            run_doc["methods"][name] = method_doc
            for worker in result.workers:
                for p in worker.placements:
                    row = asdict(p)
                    row["method"] = name
                    placement_rows.append(row)
            ref = reference.get(size, {}).get(name)
            if ref is not None:
                comparison_rows.append({"size": size, "method": name,
                                    "actual_makespan_layers": result.makespan,
                                    "paper_makespan_layers": ref["makespan"],
                                    "makespan_delta": result.makespan - ref["makespan"],
                                    "actual_cutoffs": result.cutoffs, "paper_cutoffs": ref["cutoffs"],
                                    "cutoffs_delta": result.cutoffs - ref["cutoffs"],
                                    "actual_utilization_percent": result.average_utilization * 100,
                                    "paper_utilization_percent": ref["utilization"],
                                    "utilization_delta_pp": result.average_utilization * 100 - ref["utilization"],
                                    "actual_lrf_percent": result.lrf_percent, "paper_lrf_percent": ref["lrf"],
                                    "lrf_delta_pp": result.lrf_percent - ref["lrf"] if result.lrf_percent is not None and ref["lrf"] is not None else None,
                                    "actual_scheduling_seconds": result.scheduling_seconds,
                                    "paper_scheduling_seconds": ref["seconds"],
                                    "scheduling_seconds_delta": result.scheduling_seconds - ref["seconds"] if ref["seconds"] is not None else None,
                                    "actual_shuttles": result.shuttles, "paper_shuttles": ref["shuttles"],
                                    "actual_fidelity": result.fidelity, "paper_fidelity_percent": ref["fidelity"]})
            for worker in result.workers:
                area = sum(p.width * p.depth for p in worker.placements)
                worker_rows.append({"size": size, "method": name, "worker_id": worker.worker_id,
                                    "circuit_count": len(worker.placements), "makespan_layers": worker.makespan,
                                    "average_utilization": area / (20 * worker.makespan) if worker.makespan else 0.0,
                                    "cutoffs": worker.cutoffs, "scheduling_seconds": worker.scheduling_seconds})
        document["runs"].append(run_doc)
    (output_dir / "schedule.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
    metadata = {"seed": seed, "python_version": platform.python_version(), "platform": platform.platform(),
                "device": document["device"], "alpha_2q_gates": document["alpha"],
                "sampling": "uniform with replacement from the eight Table 3 small circuits; one RNG stream across sizes",
                "sizes": list(sampled), "methods": sorted({m for methods in results.values() for m in methods}),
                "depth_model": document["depth_model"],
                "reference_source": "CircPack paper Table 4 in results/reference_table4.csv"}
    (output_dir / "run_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    _write_csv(output_dir / "placements.csv", placement_rows)
    _write_csv(output_dir / "results.csv", result_rows)
    _write_csv(output_dir / "worker_metrics.csv", worker_rows)
    _write_csv(output_dir / "comparison_table.csv", comparison_rows)
    _write_comparison_md(output_dir / "comparison_table.md", comparison_rows)


def _write_csv(path: Path, rows: list[dict]):
    if not rows:
        return
    fieldnames = list(rows[0])
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _write_comparison_md(path: Path, rows: list[dict]):
    cols = ("size", "method", "actual_makespan_layers", "paper_makespan_layers", "makespan_delta",
            "actual_cutoffs", "paper_cutoffs", "cutoffs_delta", "actual_utilization_percent",
            "paper_utilization_percent", "utilization_delta_pp", "actual_lrf_percent", "paper_lrf_percent",
            "lrf_delta_pp", "actual_scheduling_seconds", "paper_scheduling_seconds", "scheduling_seconds_delta")
    lines = ["# Observed schedule vs. paper Table 4", "",
             "Observed columns are this implementation's new logical scheduling run. Paper columns are reference values; fidelity/shuttle fields remain NA for observed runs.", "",
             "| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(f"{row[c]:.4f}" if isinstance(row[c], float) else str(row[c]) for c in cols) + " |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
