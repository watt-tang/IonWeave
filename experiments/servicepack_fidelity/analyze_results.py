#!/usr/bin/env python3
"""Summarize and independently validate ServicePack Fidelity experiment outputs."""
from __future__ import annotations

import ast
import csv
import json
import re
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"


def read_csv(name: str) -> list[dict[str, str]]:
    with (OUT / name).open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def parse_obj(text: str):
    return ast.literal_eval(text)


def write_csv(name: str, rows: list[dict]) -> None:
    if not rows:
        (OUT / name).write_text("", encoding="utf-8")
        return
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with (OUT / name).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def fmean(values):
    return statistics.mean(values) if values else float("nan")


def fsd(values):
    return statistics.stdev(values) if len(values) > 1 else 0.0


def key_run_n(label: str) -> int | None:
    m = re.search(r"_n(20|50|100|150|200)(?:_|$)", label)
    return int(m.group(1)) if m else None


def make_summaries() -> tuple[list[dict], list[dict]]:
    qs = read_csv("paired_queues.csv")
    batch_rows = read_csv("paired_batches.csv")
    deltas = read_csv("paired_deltas.csv")
    main = [r for r in qs if r["alpha"] == "170" and "alpha_sensitivity" not in r["run_label"]]
    main_deltas = [r for r in deltas if r["alpha"] == "170" and "alpha_sensitivity" not in r["case_or_run"]]
    size_rows = []
    for n in (20, 100, 150, 200):
        by_method = {m: [r for r in main if int(r["n"]) == n and r["method"] == m]
                     for m in ("A_original_circpack", "F_batch_local_search")}
        delta_rows = [r for r in main_deltas if key_run_n(r["case_or_run"]) == n]
        imps = [float(r["cx_service_improvement_percent"]) for r in delta_rows]
        row = {"n": n, "paired_queues": len(delta_rows), "seeds": ";".join(sorted({r["seed"] for r in by_method["A_original_circpack"]})),
               "improvement_mean_percent": fmean(imps), "improvement_sd_percent": fsd(imps),
               "improvement_min_percent": min(imps), "improvement_max_percent": max(imps),
               "improved_pairs": sum(x > 1e-9 for x in imps),
               "circpack_makespan_mean_us": fmean([int(r["cx_service_makespan_us"]) for r in by_method["A_original_circpack"]]),
               "servicepack_makespan_mean_us": fmean([int(r["cx_service_makespan_us"]) for r in by_method["F_batch_local_search"]]),
               "circpack_batches_mean": fmean([int(r["batch_count"]) for r in by_method["A_original_circpack"]]),
               "servicepack_batches_mean": fmean([int(r["batch_count"]) for r in by_method["F_batch_local_search"]]),
               "circpack_shuttles_mean": fmean([int(r["shuttles"]) for r in by_method["A_original_circpack"]]),
               "servicepack_shuttles_mean": fmean([int(r["shuttles"]) for r in by_method["F_batch_local_search"]]),
               "circpack_scheduling_cpu_mean_s": fmean([float(r["scheduling_cpu_s"]) for r in by_method["A_original_circpack"]]),
               "servicepack_scheduling_cpu_mean_s": fmean([float(r["scheduling_cpu_s"]) for r in by_method["F_batch_local_search"]])}
        for analyzer in ("mts_bundled_default", "upstream_qccdsim_default_honeywell_true", "upstream_qccdsim_honeywell_false"):
            by = {m: [parse_obj(r["batch_fidelity"])[analyzer] for r in by_method[m]]
                  for m in by_method}
            means = {m: [float(x["mean_descriptive_only"]) for x in by[m]] for m in by}
            mins = {m: [float(x["minimum"]) for x in by[m]] for m in by}
            row[f"{analyzer}_circpack_mean_batch_score"] = fmean(means["A_original_circpack"])
            row[f"{analyzer}_servicepack_mean_batch_score"] = fmean(means["F_batch_local_search"])
            row[f"{analyzer}_mean_batch_delta_pp"] = 100 * fmean([f - a for a, f in zip(means["A_original_circpack"], means["F_batch_local_search"])])
            row[f"{analyzer}_circpack_mean_min_batch_score"] = fmean(mins["A_original_circpack"])
            row[f"{analyzer}_servicepack_mean_min_batch_score"] = fmean(mins["F_batch_local_search"])
        size_rows.append(row)

    alpha_rows = []
    for n in (100, 200):
        for alpha in (80, 170, 250):
            label = f"alpha_sensitivity_s90001_n{n}_a{alpha}"
            rr = [r for r in qs if r["run_label"] == label]
            dd = [r for r in deltas if r["case_or_run"] == label]
            if len(rr) != 2 or len(dd) != 1:
                raise AssertionError(f"Missing or duplicated alpha pair: {label} summaries={len(rr)} deltas={len(dd)}")
            a, f = next(r for r in rr if r["method"] == "A_original_circpack"), next(r for r in rr if r["method"] == "F_batch_local_search")
            ascore = parse_obj(a["batch_fidelity"])["mts_bundled_default"]
            fscore = parse_obj(f["batch_fidelity"])["mts_bundled_default"]
            alpha_rows.append({"n": n, "alpha": alpha, "seed": 90001,
                               "circpack_batches": a["batch_count"], "servicepack_batches": f["batch_count"],
                               "circpack_makespan_us": a["cx_service_makespan_us"],
                               "servicepack_makespan_us": f["cx_service_makespan_us"],
                               "improvement_percent": dd[0]["cx_service_improvement_percent"],
                               "circpack_mean_batch_mts_score": ascore["mean_descriptive_only"],
                               "servicepack_mean_batch_mts_score": fscore["mean_descriptive_only"],
                               "circpack_min_batch_mts_score": ascore["minimum"],
                               "servicepack_min_batch_mts_score": fscore["minimum"]})

    write_csv("paired_summary_by_size.csv", size_rows)
    write_csv("alpha_sensitivity_summary.csv", alpha_rows)
    return size_rows, alpha_rows


def validate() -> dict:
    fig = read_csv("figure4_raw.csv")
    queue = read_csv("paired_queues.csv")
    batch = read_csv("paired_batches.csv")
    if len(fig) != 300:
        raise AssertionError(f"Expected 300 Figure 4 traces, found {len(fig)}")
    if len(queue) != 36:
        raise AssertionError(f"Expected 36 queue-method records, found {len(queue)}")
    if len(batch) != 362:
        raise AssertionError(f"Expected 362 paired batch records, found {len(batch)}")
    for r in fig:
        if r["physical_valid"] != "True" or r["depth_verified"] != r["depth_requested"]:
            raise AssertionError(f"Invalid Figure 4 row {r['label']}")
        trace = json.loads((OUT / "events" / "figure4" / f"{r['label']}_events.json").read_text())
        if trace["cx_gates_compiled"] != int(r["cx_gates"]) or not trace["physical_validation"]["valid"]:
            raise AssertionError(f"Figure 4 event trace mismatch: {r['label']}")
    for r in batch:
        if r["mts_trace_valid"] != "True" or r["cx_input"] != r["cx_gate_events"]:
            raise AssertionError(f"Invalid paired physical batch: {r['run_label']} / {r['method']} / {r['batch']}")
        if not Path(r["full_qasm"]).is_file() or not Path(r["cx_shadow_qasm"]).is_file() or not Path(r["trace_file"]).is_file():
            raise AssertionError(f"Missing QASM/trace artifact: {r['run_label']} / {r['batch']}")
        qasm = parse_obj(r["full_qasm_operation_counts"])
        parsed = parse_obj(r["full_qasm_parse"])
        if not parsed["valid"] or sum(qasm.values()) != parsed["instruction_count"]:
            raise AssertionError(f"Full QASM parser/count mismatch: {r['full_qasm']}")
        trace = json.loads(Path(r["trace_file"]).read_text())
        if trace["cx_gates_compiled"] != int(r["cx_input"]):
            raise AssertionError(f"MTS trace CX count mismatch: {r['trace_file']}")
    for r in queue:
        if r["event_replay_valid"] != "True" or r["cx_event_complete"] != "True":
            raise AssertionError(f"Queue validation failed {r['run_label']} {r['method']}")
        if int(r["shuttles"]) != 0:
            raise AssertionError("Trap-local paired queue unexpectedly incurred shuttle operations")
    return {"valid": True, "figure4_traces": len(fig), "paired_queue_method_records": len(queue),
            "paired_batch_traces": len(batch), "all_figure4_depths_verified": True,
            "all_mts_cx_gate_counts_match_input": True, "all_paired_physical_traces_replayed": True,
            "all_full_qasm_parse_counts_match": True,
            "trap_local_paired_shuttles": 0,
            "physical_model_scope": "MTS CX plus transport event subset; not full QASM execution"}


def main():
    size_rows, alpha_rows = make_summaries()
    verdict = validate()
    (OUT / "validation_summary.json").write_text(json.dumps(verdict, indent=2), encoding="utf-8")
    print(json.dumps({"validation": verdict, "size_summary_rows": len(size_rows),
                      "alpha_summary_rows": len(alpha_rows)}, indent=2))


if __name__ == "__main__":
    main()
