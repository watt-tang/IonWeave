"""Budgeted restarts with a shared feasible incumbent and isolated cost caches."""
import argparse
import csv
import json
import random
import time
from pathlib import Path

from standalone_methods import ks
from common import build_batch_graph, list_schedule, load_cases, validate_batch_events
from fast_oracle import NumbaKCostOracle

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT.parent / "servicepack_k_parallel" / "results"


class BudgetExhausted(Exception):
    pass


def replay(case, schedule, k):
    ks.validate_schedule(case, schedule)
    total = 0
    for batch in schedule["batches"]:
        nodes, placements = build_batch_graph(batch["jobs"], None, case,
                                              placements_override=batch["placements"])
        result = list_schedule(nodes, k)
        validate_batch_events(nodes, placements, result["events"], k)
        total += result["makespan_us"]
    return total


def run(case, k, method, limit, unit, initial, initial_cost, setup_cpu):
    start = time.process_time()
    calls = queries = 0
    best, cost = initial, initial_cost
    completed = 0
    improvements = []

    def check():
        used = {"cpu": time.process_time() - start + setup_cpu,
                "queries": queries, "calls": calls}[unit]
        if used >= limit:
            raise BudgetExhausted

    class Oracle(NumbaKCostOracle):
        def trap_cost(self, ids, capacity):
            nonlocal calls, queries
            check()
            queries += 1
            before = self.calls
            value = super().trap_cost(ids, capacity)
            calls += self.calls - before
            return value

    previous = ks.KCostOracle
    ks.KCostOracle = Oracle
    try:
        oracle = Oracle(case)
        queue = [job["id"] for job in case["queue"]]
        rng = random.Random(3819)
        for attempt, width in enumerate((2, 4, 8, 12, 16, 24, 32)):
            check()
            if method.startswith("B3"):
                if attempt and method == "B3":
                    break
                if attempt:
                    ties = {j: rng.random() for j in queue}
                    order = sorted(queue, key=lambda j: (
                        -(oracle.singleton_cost(j, k) // (100 * (attempt + 1))), ties[j]))
                    groups = ks.alpha_groups_in_queue_order(order, case)
                else:
                    groups = ks.make_k_lpt_groups(case, k, oracle)
            else:
                proposal = ks.fast_f_k(case, k, candidate_budget=width)
                groups = [b["jobs"] for b in proposal["batches"]]
            for refine in ((False,) if method == "A1" else (False, True)):
                check()
                if refine:
                    groups, _ = ks.refine_adjacent(groups, case, k, oracle, move_budget=2)
                assignments, costs = ks.assign_groups(groups, case, k, oracle, local=True)
                score = sum(costs)
                proposal = ks.make_schedule(method, groups, assignments, case, 0)
                ks.validate_schedule(case, proposal)
                elapsed = time.process_time() - start + setup_cpu
                if unit == "cpu" and elapsed > limit:
                    raise BudgetExhausted
                completed += 1
                if score < cost:
                    best, cost = proposal, score
                    improvements.append([elapsed, queries, calls, cost])
    except BudgetExhausted:
        pass
    finally:
        ks.KCostOracle = previous
    elapsed = time.process_time() - start + setup_cpu
    assert replay(case, best, k) == cost
    return dict(method=method, unit=unit, limit=limit, cpu_s=elapsed, setup_cpu_s=setup_cpu,
                queries=queries, calls=calls, completed=completed, makespan_us=cost,
                initial_us=initial_cost, improvements=json.dumps(improvements))


def main():
    global NumbaKCostOracle, replay
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--all80", action="store_true")
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if args.strict:
        from strict_comparison import StrictOracle, replay
        NumbaKCostOracle = StrictOracle
    with (HISTORY / "e2_queue_metrics.csv").open() as file:
        ids = {r["case"] for r in csv.DictReader(file)}
    cases = [c for c in load_cases() if c["case"] in ids]
    if not args.all80:
        cases = [c for c in cases if c["seed"] in (70008, 90008)]
    output = ROOT / "results" / ("anytime_all80.csv" if args.all80 else "anytime_stratified.csv")
    if args.strict:
        output = output.with_name("strict_" + output.name)
    warm = NumbaKCostOracle(cases[0])
    warm.trap_cost([cases[0]["queue"][0]["id"]], 2)
    existing = []
    if output.exists():
        with output.open() as file:
            existing = list(csv.DictReader(file))
    done = {(r["case"], int(r["repeat"]), r["method"], r["unit"], float(r["limit"]))
            for r in existing}
    with output.open("a", newline="") as file:
        writer = None
        for case in cases:
            initial = case["schedules"]["B0_CircPack"]
            start = time.process_time()
            cost = replay(case, initial, 2)
            setup_cpu = time.process_time() - start
            tasks = [(rep, method, unit, limit)
                     for rep in range(args.repeats)
                     for method in ("B3", "B3-Multistart", "A1", "A2")
                     for unit, limits in (("cpu", (.1,.25,.5,1,2,5)),
                                          ("queries",(1000,4000)), ("calls",(300,1200)))
                     for limit in limits]
            random.Random(5102).shuffle(tasks)
            for rep, method, unit, limit in tasks:
                if (case["case"], rep, method, unit, limit) in done:
                    continue
                row = dict(case=case["case"], seed=case["seed"], n=case["n"],
                           profile=case["profile"], k=2, repeat=rep,
                           **run(case, 2, method, limit, unit, initial, cost, setup_cpu))
                if writer is None:
                    writer = csv.DictWriter(file, fieldnames=list(row))
                    if file.tell() == 0:
                        writer.writeheader()
                writer.writerow(row)
                file.flush()
            print(case["case"], flush=True)


if __name__ == "__main__":
    main()
