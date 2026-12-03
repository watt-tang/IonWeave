"""Re-optimize the historical E2 cohort with complete reused-ion barriers."""
import csv
import time
from collections import defaultdict

from anytime import HISTORY, ROOT, ks
from common import build_batch_graph, list_schedule, load_cases, validate_batch_events
from controlled_ablation import CPOracle, WorkloadOracle
from fast_oracle import NumbaKCostOracle
from standalone_methods import build_a2, build_b3


class StrictOracle(NumbaKCostOracle):
    strict_lifetimes = True
    graph_version = "all-ion-predecessors-v1"


def replay(case, schedule, k):
    ks.validate_schedule(case, schedule)
    total = 0
    for batch in schedule["batches"]:
        nodes, placements = build_batch_graph(batch["jobs"], None, case,
                                              placements_override=batch["placements"])
        groups = defaultdict(list)
        for node in nodes:
            groups[node["tenant"]].append(node)
        for i, first in enumerate(placements):
            for second in placements[i+1:]:
                if set(first["mapping"]).isdisjoint(second["mapping"]):
                    continue
                early, late = sorted((first, second), key=lambda p:p["local_start_layer"])
                x, y = early["circuit_id"], late["circuit_id"]
                own = {n["id"] for n in groups[x]}
                sinks = own - {d for n in groups[x] for d in n["depends"]}
                later = {n["id"] for n in groups[y]}
                for n in groups[y]:
                    if later.isdisjoint(n["depends"]):
                        n["depends"].update(sinks)
        result = list_schedule(nodes, k)
        validate_batch_events(nodes, placements, result["events"], k)
        by_tenant = defaultdict(list)
        for event in result["events"]:
            by_tenant[event["tenant"]].append(event)
        for i, first in enumerate(placements):
            for second in placements[i+1:]:
                if set(first["mapping"]).isdisjoint(second["mapping"]):
                    continue
                early, late = sorted((first, second), key=lambda p:p["local_start_layer"])
                x, y = by_tenant[early["circuit_id"]], by_tenant[late["circuit_id"]]
                if x and y:
                    assert max(e["end_us"] for e in x) <= min(e["start_us"] for e in y)
        total += result["makespan_us"]
    return total


def main():
    with (HISTORY / "e2_queue_metrics.csv").open() as f:
        wanted = {r["case"] for r in csv.DictReader(f)}
    cases = [c for c in load_cases() if c["case"] in wanted]
    path = ROOT / "results/strict_k2.csv"
    done = set()
    if path.exists():
        with path.open() as file:
            done = {(r["case"],r["method"]) for r in csv.DictReader(file)}
    warm = StrictOracle(cases[0])
    warm.trap_cost([cases[0]["queue"][0]["id"]], 2)
    with path.open("a", newline="") as file:
        writer = csv.writer(file)
        if file.tell() == 0:
            writer.writerow(("case","seed","n","profile","method","makespan_us","cpu_s"))
        for case in cases:
            for method in ("B3","A2","A1","workload","cpbound"):
                if (case["case"],method) in done:
                    continue
                start = time.process_time()
                if method == "B3":
                    schedule, _ = build_b3(case, 2, StrictOracle)
                elif method == "A2":
                    schedule, _ = build_a2(case, 2, StrictOracle)
                else:
                    previous = ks.KCostOracle
                    ks.KCostOracle = {"A1":StrictOracle,"workload":WorkloadOracle,
                                      "cpbound":CPOracle}[method]
                    try:
                        schedule = ks.fast_f_k(case, 2)
                    finally:
                        ks.KCostOracle = previous
                elapsed = time.process_time()-start
                score = replay(case, schedule, 2)
                oracle = StrictOracle(case)
                predicted = sum(oracle.split_cost(b["jobs"], {p["circuit_id"]:p["trap"]
                                for p in b["placements"]},2) for b in schedule["batches"])
                assert predicted == score, (case["case"], method, predicted, score)
                writer.writerow((case["case"],case["seed"],case["n"],case["profile"],
                                 method,score,elapsed))
            file.flush()


if __name__ == "__main__":
    main()
