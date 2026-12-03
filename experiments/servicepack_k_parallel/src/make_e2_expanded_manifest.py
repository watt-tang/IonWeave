#!/usr/bin/env python3
"""Select evenly spaced frozen seeds in each E2 workload stratum."""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from common import load_cases

HERE = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-stratum", type=int, default=5)
    ap.add_argument("--output", default="results/e2_expanded_manifest.json")
    args = ap.parse_args()
    if args.per_stratum < 2:
        ap.error("--per-stratum must be >= 2")

    groups = defaultdict(list)
    for case in load_cases():
        groups[(case["family"], case["n"], case["profile"])].append(case)

    selected, strata = [], []
    for key, candidates in sorted(groups.items(), key=lambda item: str(item[0])):
        ordered = sorted(candidates, key=lambda c: (int(c["seed"]), c["case"]))
        count = min(args.per_stratum, len(ordered))
        indices = sorted({round(i * (len(ordered) - 1) / (count - 1)) for i in range(count)})
        chosen = [ordered[i] for i in indices]
        assert len(chosen) == count
        selected.extend(chosen)
        strata.append({
            "family": key[0], "n": key[1], "profile": key[2],
            "available_seeds": len(ordered),
            "selected_case_ids": [c["case"] for c in chosen],
            "selected_seeds": [c["seed"] for c in chosen],
        })

    manifest = {
        "selection_rule": f"{args.per_stratum} evenly spaced frozen seeds per (family,n,profile) stratum",
        "source_queue_count": 480,
        "strata": strata,
        "case_ids": [c["case"] for c in selected],
        "selected_queue_count": len(selected),
        "purpose": "expanded deterministic E2 holdout from frozen queues; not a resample",
    }
    output = (HERE / args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"selected {len(selected)} queues in {len(strata)} strata -> {output}")


if __name__ == "__main__":
    main()
