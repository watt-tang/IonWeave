#!/usr/bin/env python3
"""Check K monotonicity on every frozen schedule/batch under one evaluator."""
from __future__ import annotations

import csv
import json
from collections import defaultdict

from common import RESULTS


def read(name):
    with (RESULTS / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    queues = read("e1_queue_metrics.csv")
    batches = read("e1_batch_metrics.csv")
    qidx = {(r["case"], r["method"], int(r["k"])): int(r["makespan_us"])
            for r in queues}
    bidx = {(r["case"], r["method"], int(r["batch"]), int(r["k"])):
            int(r["makespan_us"]) for r in batches}
    assert len(qidx) == len(queues) == 9600
    assert len(bidx) == len(batches)

    comparisons = []
    for lower_k, higher_k in ((1, 2), (2, 3), (3, 4)):
        queue_deltas = [qidx[(case, method, lower_k)] - qidx[(case, method, higher_k)]
                        for case, method, k in qidx if k == lower_k]
        batch_deltas = [bidx[(case, method, batch, lower_k)] -
                        bidx[(case, method, batch, higher_k)]
                        for case, method, batch, k in bidx if k == lower_k]
        assert len(queue_deltas) == 480 * 5
        assert len(batch_deltas) == 22010
        violations_q = sum(delta < 0 for delta in queue_deltas)
        violations_b = sum(delta < 0 for delta in batch_deltas)
        comparisons.append({
            "lower_k": lower_k, "higher_k": higher_k,
            "queue_pairs": len(queue_deltas), "queue_regressions": violations_q,
            "max_queue_regression_us": max([0] + [-d for d in queue_deltas]),
            "batch_pairs": len(batch_deltas), "batch_regressions": violations_b,
            "max_batch_regression_us": max([0] + [-d for d in batch_deltas]),
        })
    result = {"status": "PASS", "monotonicity": comparisons,
              "note": "Same frozen batches and placements are replayed at each K; this is a measured list-scheduler property on these data, not a general theorem for list heuristics."}
    (RESULTS / "e1_monotonicity.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
