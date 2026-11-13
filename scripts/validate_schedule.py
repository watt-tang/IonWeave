#!/usr/bin/env python3
"""Check logical placement and MTS event-trace invariants independently."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path


def validate_schedule(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    issues = []
    circuit_ids = {run["size"]: {c["id"] for c in run["queue"]} for run in doc["runs"]}
    checked_placements = 0
    for run in doc["runs"]:
        size = run["size"]
        for method, md in run["methods"].items():
            seen = []
            for worker in md["workers"]:
                ps = worker["placements"]
                seen.extend(p["circuit_id"] for p in ps)
                checked_placements += len(ps)
                by_batch = defaultdict(list)
                for p in ps:
                    if p["width"] != len(p["qubit_mapping"]): issues.append(f"{method}/{p['circuit_id']}: mapping width mismatch")
                    if p["depth"] <= 0 or p["end_layer"] - p["start_layer"] != p["depth"]: issues.append(f"{method}/{p['circuit_id']}: invalid local duration")
                    if p["global_end_layer"] - p["global_start_layer"] != p["depth"]: issues.append(f"{method}/{p['circuit_id']}: invalid global duration")
                    if len(set(p["qubit_mapping"])) != p["width"]: issues.append(f"{method}/{p['circuit_id']}: duplicate physical qubit within circuit")
                    if any(q < 0 or q >= 20 for q in p["qubit_mapping"]): issues.append(f"{method}/{p['circuit_id']}: physical qubit out of range")
                    expected_traps = [q // 10 for q in p["qubit_mapping"]]
                    if p["trap_ids"] != expected_traps: issues.append(f"{method}/{p['circuit_id']}: trap id does not match physical map")
                    if p["qubit_start"] != min(p["qubit_mapping"]): issues.append(f"{method}/{p['circuit_id']}: qubit_start mismatch")
                    if p["global_start_layer"] < 0: issues.append(f"{method}/{p['circuit_id']}: negative schedule start")
                    if method == "circpack" and len(set(p["trap_ids"])) != 1: issues.append(f"CircPack/{p['circuit_id']}: placement crosses traps")
                    by_batch[p["batch"]].append(p)
                for batch, rects in by_batch.items():
                    for i, a in enumerate(rects):
                        for b in rects[i + 1:]:
                            time_overlap = a["start_layer"] < b["end_layer"] and b["start_layer"] < a["end_layer"]
                            qubit_overlap = bool(set(a["qubit_mapping"]) & set(b["qubit_mapping"]))
                            if time_overlap and qubit_overlap: issues.append(f"{method}/worker{worker['worker_id']}/batch{batch}: overlapping rectangles")
                # Qubits cannot be reused across logically sequential batches until the prior interval ends.
                for i, a in enumerate(ps):
                    for b in ps[i + 1:]:
                        if not (set(a["qubit_mapping"]) & set(b["qubit_mapping"])): continue
                        if a["global_start_layer"] < b["global_start_layer"]:
                            if a["global_end_layer"] > b["global_start_layer"]: issues.append(f"{method}: physical qubit reused before prior placement ended")
                        elif b["global_end_layer"] > a["global_start_layer"]:
                            issues.append(f"{method}: physical qubit reused before prior placement ended")
                batch_ms = worker["batch_makespans"]
                if len(batch_ms) != len(by_batch): issues.append(f"{method}: batch makespan count disagrees with placements")
                if method == "circpack":
                    if worker["cutoffs"] != max(0, len(batch_ms) - 1): issues.append(f"CircPack: cutoff count disagrees with batch boundaries")
                    ordered_batches = sorted(by_batch)
                    for b in ordered_batches[:-1]:
                        gate_sum = sum(p["two_qubit_gates"] for p in by_batch[b])
                        if gate_sum < doc["alpha"]: issues.append(f"CircPack batch {b} closed below alpha: {gate_sum}")
                        if gate_sum > doc["alpha"] + max(p["two_qubit_gates"] for p in by_batch[b]): issues.append(f"CircPack batch {b} overshot alpha by more than one circuit")
            if sorted(seen) != sorted(circuit_ids[size]): issues.append(f"{method}: circuits were omitted or assigned more than once")
    return {"valid": not issues, "runs": len(doc["runs"]), "placements_checked": checked_placements, "issues": issues}


def validate_physical(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    issues = []
    count = 0
    for batch in doc["runs"]:
        events = batch["events"]
        event_ids = {e["event_id"] for e in events}
        if len(event_ids) != len(events): issues.append(f"{batch['label']}: duplicate event id")
        last_by_ion = defaultdict(list)
        by_resource = defaultdict(list)
        for event in events:
            count += 1
            for dep in event["depends_on"]:
                if dep not in event_ids: issues.append(f"{batch['label']}: dangling dependency {dep}")
                else:
                    prev = next(e for e in events if e["event_id"] == dep)
                    if prev["end"] > event["start"]: issues.append(f"{batch['label']}: dependency finishes after dependent starts")
            for ion in event["ions"]: last_by_ion[ion].append(event)
            for resource in event["resources"]: by_resource[resource].append(event)
        for ion, rows in last_by_ion.items():
            rows.sort(key=lambda e: (e["start"], e["event_id"]))
            if any(a["end"] > b["start"] for a, b in zip(rows, rows[1:])): issues.append(f"{batch['label']}: ion {ion} overlap")
        for resource, rows in by_resource.items():
            rows.sort(key=lambda e: (e["start"], e["event_id"]))
            if any(a["end"] > b["start"] for a, b in zip(rows, rows[1:])): issues.append(f"{batch['label']}: {resource} conflict")
        if not batch.get("physical_validation", {}).get("valid", False): issues.append(f"{batch['label']}: adapter physical invariants did not pass")
        if batch["gate_events"] != sum(e["operation"] == "Gate" for e in events): issues.append(f"{batch['label']}: gate event count mismatch")
        if batch["shuttles"] != sum(e["operation"] == "Move" for e in events): issues.append(f"{batch['label']}: shuttle count mismatch")
    return {"valid": not issues, "batches_checked": len(doc["runs"]), "physical_events_checked": count, "issues": issues}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--schedule", type=Path, required=True)
    ap.add_argument("--physical", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    logical = validate_schedule(args.schedule)
    result = {"logical": logical}
    if args.physical: result["physical"] = validate_physical(args.physical)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not logical["valid"] or (args.physical and not result["physical"]["valid"]): raise SystemExit(1)


if __name__ == "__main__": main()
