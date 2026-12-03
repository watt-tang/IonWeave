#!/usr/bin/env python3
"""Run E2 in durable chunks and merge only fully completed segments.

If the archived edge-seed pilot exists and --reuse-edge32 is set, those 32
queues are reused and only the remaining queues from the frozen expanded
manifest are run. A clean run without the archive simply executes the full
manifest in chunks.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
RES = HERE / "results"
CHUNKS = RES / "e2_chunks"

CSV_FILES = ("e2_queue_metrics.csv", "e2_batch_records.csv", "e2_placements.csv",
             "e2_validation.csv")
ARTIFACTS = (*CSV_FILES, "e2_search_diagnostics.json", "e2_summary.json",
             "e2_event_traces_sample.csv.gz")
EDGE_PREFIX = {
    "e2_queue_metrics.csv": "e2_edge32_queue_metrics.csv",
    "e2_batch_records.csv": "e2_edge32_batch_records.csv",
    "e2_placements.csv": "e2_edge32_placements.csv",
    "e2_validation.csv": "e2_edge32_validation.csv",
    "e2_search_diagnostics.json": "e2_edge32_search_diagnostics.json",
    "e2_summary.json": "e2_edge32_summary.json",
    "e2_event_traces_sample.csv.gz": "e2_edge32_event_traces_sample.csv.gz",
}


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def atomic_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_segment(segment_dir, name):
    path = segment_dir / name
    summary = json.loads((segment_dir / "e2_summary.json").read_text(encoding="utf-8"))
    if not summary.get("all_valid") or not path.is_file():
        raise RuntimeError(f"incomplete segment artifact: {path}")
    return path


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default="results/e2_expanded_manifest.json")
    ap.add_argument("--chunk-size", type=int, default=16)
    ap.add_argument("--reuse-edge32", action="store_true")
    ap.add_argument("--k", type=int, action="append", default=None)
    ap.add_argument("--trace-sample-cases", type=int, default=8)
    args = ap.parse_args()
    if args.chunk_size < 1:
        ap.error("--chunk-size must be positive")
    kvals = args.k or [2, 3, 4]

    raw_manifest_path = Path(args.manifest)
    if raw_manifest_path.is_absolute():
        manifest_path = raw_manifest_path
    elif raw_manifest_path.is_file():
        # Accept paths relative to the repository root (as used by run_all.sh).
        manifest_path = raw_manifest_path.resolve()
    else:
        manifest_path = (HERE / raw_manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    all_ids = list(manifest["case_ids"])
    if len(all_ids) != len(set(all_ids)):
        raise ValueError("manifest contains duplicate case IDs")

    edge_files = {name: RES / archived for name, archived in EDGE_PREFIX.items()}
    use_edge = args.reuse_edge32 and all(p.is_file() for p in edge_files.values())
    if use_edge:
        edge_ids = {r["case"] for r in read_rows(edge_files["e2_queue_metrics.csv"])}
        if not edge_ids.issubset(set(all_ids)):
            raise ValueError("archived edge32 cases are not a subset of the requested manifest")
    else:
        edge_ids = set()
    remaining = [case_id for case_id in all_ids if case_id not in edge_ids]
    chunks = [remaining[i:i + args.chunk_size] for i in range(0, len(remaining), args.chunk_size)]

    CHUNKS.mkdir(parents=True, exist_ok=True)
    (CHUNKS / "manifests").mkdir(exist_ok=True)
    atomic_json(CHUNKS / "run_plan.json", {
        "status": "RUNNING", "requested_cases": len(all_ids),
        "reused_edge32_cases": len(edge_ids), "remaining_cases": len(remaining),
        "chunk_size": args.chunk_size, "chunk_count": len(chunks),
        "k_values": kvals, "manifest": str(manifest_path),
    })

    segment_paths = []
    py = sys.executable
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for ci, ids in enumerate(chunks):
        tag = f"chunk_{ci:03d}"
        seg = CHUNKS / tag
        seg.mkdir(exist_ok=True)
        chunk_manifest = {"selection_rule": "contiguous slice of frozen expanded manifest",
                          "source_manifest": str(manifest_path), "case_ids": ids,
                          "selected_queue_count": len(ids)}
        chunk_manifest_path = CHUNKS / "manifests" / f"{tag}.json"
        atomic_json(chunk_manifest_path, chunk_manifest)
        complete = False
        if (seg / "e2_summary.json").is_file():
            try:
                s = json.loads((seg / "e2_summary.json").read_text(encoding="utf-8"))
                saved_ids = {r["case"] for r in read_rows(seg / "e2_queue_metrics.csv")}
                complete = (s.get("queues") == len(ids) and s.get("all_valid")
                            and saved_ids == set(ids)
                            and s.get("k_values") == kvals
                            and all((seg / n).is_file() for n in ARTIFACTS))
            except (ValueError, OSError):
                complete = False
        if not complete:
            cmd = [py, str(HERE / "src" / "run_e2.py"), "--manifest", str(chunk_manifest_path),
                   "--trace-sample-cases", str(args.trace_sample_cases)]
            for k in kvals:
                cmd.extend(["--k", str(k)])
            log_path = seg / "run.log"
            with log_path.open("w", encoding="utf-8") as log:
                proc = subprocess.run(cmd, cwd=ROOT, env=env, stdout=log,
                                      stderr=subprocess.STDOUT, check=False)
            if proc.returncode != 0:
                atomic_json(CHUNKS / "run_plan.json", {
                    "status": "INTERRUPTED_OR_FAILED", "requested_cases": len(all_ids),
                    "reused_edge32_cases": len(edge_ids), "remaining_cases": len(remaining),
                    "completed_chunks": [p.name for p in segment_paths],
                    "failed_chunk": tag, "returncode": proc.returncode,
                    "resume_command": "rerun this script; complete chunk directories are skipped",
                })
                raise subprocess.CalledProcessError(proc.returncode, cmd)
            for name in ARTIFACTS:
                src = RES / name
                if not src.is_file():
                    raise FileNotFoundError(src)
                shutil.copy2(src, seg / name)
        segment_paths.append(seg)
        atomic_json(CHUNKS / "run_plan.json", {
            "status": "RUNNING", "requested_cases": len(all_ids),
            "reused_edge32_cases": len(edge_ids), "remaining_cases": len(remaining),
            "completed_chunks": [p.name for p in segment_paths],
            "chunk_count": len(chunks), "k_values": kvals,
            "resume_command": "rerun this script; complete chunk directories are skipped",
        })
        print(f"durably completed {tag} ({ci + 1}/{len(chunks)})", flush=True)

    sources = []
    if use_edge:
        sources.append({name: edge_files[name] for name in ARTIFACTS})
    sources.extend([{name: seg / name for name in ARTIFACTS} for seg in segment_paths])

    merged_csv = {}
    for name in CSV_FILES:
        rows = []
        fieldnames = None
        for source in sources:
            with source[name].open(encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                fieldnames = fieldnames or reader.fieldnames
                if reader.fieldnames != fieldnames:
                    raise ValueError(f"CSV header mismatch in {source[name]}")
                rows.extend(reader)
        if fieldnames is None:
            raise ValueError(f"no rows or header for {name}")
        tmp = RES / (name + ".tmp")
        with tmp.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader(); writer.writerows(rows)
        tmp.replace(RES / name)
        merged_csv[name] = rows

    diagnostics = []
    for source in sources:
        diagnostics.extend(json.loads(source["e2_search_diagnostics.json"].read_text(encoding="utf-8")))
    atomic_json(RES / "e2_search_diagnostics.json", diagnostics)

    event_rows = []
    for source in sources:
        with gzip.open(source["e2_event_traces_sample.csv.gz"], "rt", encoding="utf-8", newline="") as f:
            event_rows.extend(csv.DictReader(f))
    event_header = ["case", "method", "k", "batch", "event_id", "tenant", "trap",
        "ions_json", "start_us", "end_us", "duration_us", "depends_json", "remaining_cp_us"]
    tmp = RES / "e2_event_traces_sample.csv.gz.tmp"
    with gzip.open(tmp, "wt", encoding="utf-8", newline="", compresslevel=5) as f:
        writer = csv.DictWriter(f, fieldnames=event_header); writer.writeheader(); writer.writerows(event_rows)
    tmp.replace(RES / "e2_event_traces_sample.csv.gz")

    actual_cases = {r["case"] for r in merged_csv["e2_queue_metrics.csv"]}
    if actual_cases != set(all_ids):
        raise AssertionError(f"merged case set mismatch: expected {len(all_ids)}, got {len(actual_cases)}")
    summary = {
        "queues": len(all_ids), "k_values": kvals,
        "methods": ["B0-K", "B1-K", "B2-K", "B3-K", "Legacy-Gate-LPT", "Legacy-Fast-F", "A1-K", "A2-K"],
        "queue_rows": len(merged_csv["e2_queue_metrics.csv"]),
        "batch_rows": len(merged_csv["e2_batch_records.csv"]),
        "placement_rows": len(merged_csv["e2_placements.csv"]),
        "validation_rows": len(merged_csv["e2_validation.csv"]),
        "all_valid": all(r["valid"] == "True" for r in merged_csv["e2_validation.csv"]),
        "event_trace_cases": len({r["case"] for r in event_rows}),
        "event_trace_rows": len(event_rows),
        "event_trace_path": "results/e2_event_traces_sample.csv.gz",
        "edge32_reused": use_edge,
    }
    atomic_json(RES / "e2_summary.json", summary)
    atomic_json(CHUNKS / "run_plan.json", {
        "status": "COMPLETE", "requested_cases": len(all_ids),
        "reused_edge32_cases": len(edge_ids), "completed_chunks": [p.name for p in segment_paths],
        "summary": summary,
    })
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    run()
