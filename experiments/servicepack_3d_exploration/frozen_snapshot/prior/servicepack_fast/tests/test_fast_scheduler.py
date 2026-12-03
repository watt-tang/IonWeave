from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "servicepack_v2"))
sys.path.insert(0, str(HERE))
import run_experiment as runner
import scheduler as sp
import fast_scheduler as fast


def norm(s):
    return ([([j.circuit_id for j in b["jobs"]], b["gate_total"],
              tuple(b["trap_service_us"]), b["logical_makespan_layers"])
             for b in s["batches"]],
            sorted((p["circuit_id"], p["trap"], tuple(p["mapping"]),
                    p["local_start_layer"], p["local_end_layer"])
                   for p in s["placements"]))


class FastSchedulerTests(unittest.TestCase):
    def compare(self, names, case):
        q = runner.circuit_queue(case, names)
        old_seed = sp.batch_cost_p2(q, 170, 0, 10, adaptive_window=True, exact_tail=True)
        old = sp.batch_local_search(old_seed, 170, 0, 10, max_moves=1)
        fast._exact_bound_sorted.cache_clear()
        new = fast.fast_f(q, 170, 0, 10)
        self.assertEqual(norm(old), norm(new))
        replay = sp.validate_schedule(new, 170, 10)
        self.assertTrue(replay["valid"])
        self.assertEqual(replay["gate_events"], sum(x.two_qubit_gates for x in q))
        return old, new

    def test_exact_tail_schedule_equivalence(self):
        names = ["grover_n2", "fredkin_n3", "toffoli_n3", "3_17_13",
                 "adder_n4", "4mod5-v1_22", "4gt13_92", "mod5mils_65"]
        self.compare(names, "unit_exact_tail")

    def test_window_and_local_search_equivalence(self):
        names = ["4gt13_92", "grover_n2", "adder_n4", "fredkin_n3",
                 "mod5mils_65", "toffoli_n3", "4mod5-v1_22", "3_17_13"] * 3
        self.compare(names, "unit_window")

    def test_empty_terminal_batch_regression(self):
        q = runner.circuit_queue("holdout_s70015_n100_heterogeneous",
                                 runner.make_holdout(70015, 100, "heterogeneous"))
        old = sp.batch_local_search(sp.batch_cost_p2(q, 170, 0, 10,
            adaptive_window=True, exact_tail=True), 170, 0, 10, max_moves=1)
        new = fast.fast_f(q, 170, 0, 10)
        self.assertEqual(norm(old), norm(new))
        self.assertTrue(all(batch["jobs"] for batch in new["batches"]))

    def test_cached_exact_bound_is_multiset_keyed(self):
        fast._exact_bound_sorted.cache_clear()
        def exhaustive(values):
            total = sum(values)
            return min(max(sum(values[i] for i in range(len(values)) if mask >> i & 1),
                           total - sum(values[i] for i in range(len(values)) if mask >> i & 1))
                       for mask in range(1 << len(values))) * sp.GATE_US
        x = fast._exact_bound_sorted((2, 3, 8, 11))
        y = fast._exact_bound_sorted((2, 3, 8, 20))
        self.assertEqual(x, exhaustive([2, 3, 8, 11]))
        self.assertEqual(y, exhaustive([2, 3, 8, 20]))
        self.assertNotEqual(x, y)

    def test_original_cutoff_crossing_stays_legal(self):
        names = ["4gt13_92"] * 12
        _, schedule = self.compare(names, "unit_cutoff")
        self.assertTrue(all(b["gate_total"] >= 170
                            for b in schedule["batches"][:-1]))


if __name__ == "__main__":
    unittest.main()
