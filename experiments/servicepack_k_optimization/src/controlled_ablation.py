"""Change the cost function while retaining the partition search implementation."""
import csv
import time

from anytime import HISTORY, ROOT, ks, replay
from common import load_cases, TAU_US
from fast_oracle import NumbaKCostOracle
from standalone_methods import schedule_signature


class WorkloadOracle(NumbaKCostOracle):
    include_cp = False

    def trap_cost(self, ids, k):
        ids = tuple(sorted(ids))
        key = (k, ids)
        if key in self.cache:
            self.hits += 1
            return self.cache[key]
        self.calls += 1
        gates = sum(self.jobs[j]["cx"] for j in ids)
        waves = (gates + k - 1) // k
        if self.include_cp:
            waves = max(waves, max((self.cp[j] for j in ids), default=0))
        value = waves * TAU_US
        self.cache[key] = value
        return value


class CPOracle(WorkloadOracle):
    include_cp = True


def main():
    with (HISTORY / "e2_queue_metrics.csv").open() as file:
        reference = {r["case"]: int(r["makespan_us"]) for r in csv.DictReader(file)
                     if r["method"] == "A1-K" and r["k"] == "2"}
    cases = [c for c in load_cases() if c["case"] in reference]
    warm = NumbaKCostOracle(cases[0])
    warm.trap_cost([cases[0]["queue"][0]["id"]], 2)
    original = ks.KCostOracle
    output = ROOT / "results/controlled_ablation_k2.csv"
    with output.open("w", newline="") as file:
        writer = None
        for case in cases:
            rows = []
            for mode, oracle in (("workload", WorkloadOracle), ("cpbound", CPOracle),
                                 ("dag", NumbaKCostOracle)):
                ks.KCostOracle = oracle
                try:
                    start = time.process_time()
                    schedule = ks.fast_f_k(case, 2, candidate_budget=8)
                    elapsed = time.process_time() - start
                finally:
                    ks.KCostOracle = original
                score = replay(case, schedule, 2)
                if mode == "dag":
                    assert score == reference[case["case"]]
                rows.append(dict(case=case["case"], seed=case["seed"], n=case["n"],
                                 profile=case["profile"], mode=mode, makespan_us=score,
                                 cpu_s=elapsed, finalists=schedule["detail"]["candidate_evaluations_total"],
                                 cost_misses=schedule["detail"]["cost_cache_calls"]))
            if writer is None:
                writer = csv.DictWriter(file, fieldnames=list(rows[0]))
                writer.writeheader()
            writer.writerows(rows)
            file.flush()


if __name__ == "__main__":
    main()
