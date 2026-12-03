#!/usr/bin/env python3
"""Summarize per-tenant completion and slowdown records."""
from __future__ import annotations

import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path

from common import RESULTS


def main():
    groups = defaultdict(list)
    with (RESULTS / "e2_tenant_metrics.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            for key in ((row["k"], row["method"], "", ""),
                        (row["k"], row["method"], row["n"], row["profile"])):
                groups[key].append(row)
    output = []
    for (k, method, n, profile), rows in sorted(groups.items()):
        slowdown = sorted(float(r["slowdown"]) for r in rows)
        completion = [float(r["completion_fraction_of_queue"]) for r in rows]
        p95 = slowdown[max(0, math.ceil(.95 * len(slowdown)) - 1)]
        output.append({"k": k, "method": method, "n": n, "profile": profile,
            "tenants": len(rows), "mean_slowdown": statistics.mean(slowdown),
            "median_slowdown": statistics.median(slowdown), "p95_slowdown": p95,
            "mean_queue_completion_fraction": statistics.mean(completion),
            "physical_ion_reuse_tenant_percent": 100 * sum(r["shares_reused_ion"] == "True" for r in rows) / len(rows)})
    with (RESULTS / "e2_tenant_summary.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(output[0]))
        writer.writeheader()
        writer.writerows(output)

    batch_groups = defaultdict(list)
    with (RESULTS / "e2_batch_trap_metrics.csv").open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            batch_groups[(row["k"], row["method"], "", "")].append(row)
            batch_groups[(row["k"], row["method"], row["n"], row["profile"])].append(row)
    batch_output = []
    for (k, method, n, profile), rows in sorted(batch_groups.items()):
        gaps = [int(r["trap_service_imbalance_us"]) for r in rows]
        normalized = [100 * g / int(r["batch_makespan_us"]) if int(r["batch_makespan_us"]) else 0
                      for g, r in zip(gaps, rows)]
        cx_gaps = [int(r["trap_cx_imbalance"]) for r in rows]
        batch_output.append({"k": k, "method": method, "n": n, "profile": profile,
            "batches": len(rows), "mean_trap_service_imbalance_us": statistics.mean(gaps),
            "median_trap_service_imbalance_us": statistics.median(gaps),
            "mean_trap_service_imbalance_percent_of_batch": statistics.mean(normalized),
            "mean_trap_cx_imbalance": statistics.mean(cx_gaps),
            "mean_trap0_peak_parallelism": statistics.mean(int(r["trap0_peak_parallelism"]) for r in rows),
            "mean_trap1_peak_parallelism": statistics.mean(int(r["trap1_peak_parallelism"]) for r in rows)})
    with (RESULTS / "e2_batch_trap_summary.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(batch_output[0]))
        writer.writeheader()
        writer.writerows(batch_output)
    print(f"wrote {len(output)} tenant and {len(batch_output)} batch/Trap summary groups")


if __name__ == "__main__":
    main()
