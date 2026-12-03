import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "experiments" / "servicepack_ablation"))
import run_ablation as ab
import scheduler as sp


class AblationTests(unittest.TestCase):
    def queue(self, names, case="test"):
        return ab.runner.circuit_queue(case, names)

    def test_b1_exact_matches_exhaustive_trap_split(self):
        q = self.queue(["adder_n10", "toffoli_n3", "4mod5-v1_22", "fredkin_n3"])
        total = sum(j.two_qubit_gates for j in q)
        brute = min(max(sum(j.two_qubit_gates for i, j in enumerate(q) if mask >> i & 1),
                        total - sum(j.two_qubit_gates for i, j in enumerate(q) if mask >> i & 1))
                    for mask in range(1 << len(q)))
        assignment, _, packed = ab.exact_legal_trap_assignment(q, 0, 0)
        observed = max(packed["trap_service_us"]) // sp.GATE_US
        self.assertEqual(observed, brute)
        schedule = sp._from_groups("test", [q], ab.ALPHA, ab.CAPACITY,
                                   [assignment], 0.0)
        self.assertTrue(sp.validate_schedule(schedule, ab.ALPHA, ab.CAPACITY)["valid"])

    def test_b1_keeps_b0_batch_members_and_order(self):
        q = self.queue(["adder_n10", "adder_n10", "4mod5-v1_22", "fredkin_n3", "toffoli_n3"] * 3)
        b0 = sp.original_circpack(q, ab.ALPHA, ab.CAPACITY)
        b1 = ab.b1_schedule(b0)
        b2a = ab.b2a_schedule(q)
        self.assertEqual([[j.circuit_id for j in b["jobs"]] for b in b0["batches"]],
                         [[j.circuit_id for j in b["jobs"]] for b in b1["batches"]])
        self.assertEqual([[j.circuit_id for j in b["jobs"]] for b in b0["batches"]],
                         [[j.circuit_id for j in b["jobs"]] for b in b2a["batches"]])
        sp.validate_schedule(b1, ab.ALPHA, ab.CAPACITY)
        sp.validate_schedule(b2a, ab.ALPHA, ab.CAPACITY)

    def test_a1_a2_have_same_search_options_except_refinement(self):
        q = self.queue(["adder_n10", "4mod5-v1_22", "fredkin_n3", "toffoli_n3"] * 3)
        a1 = ab.schedule("A1_FastF_NoRefine", q)
        a2 = ab.schedule("A2_FastF_Full", q)
        ab.fast._exact_bound_sorted.cache_clear()
        base = ab.fast.fast_batch_cost_p2(q, ab.ALPHA, ab.OVERHEAD, ab.CAPACITY,
                                          adaptive_window=True, exact_tail=True)
        ab.fast._exact_bound_sorted.cache_clear()
        refined = ab.fast.fast_f(q, ab.ALPHA, ab.OVERHEAD, ab.CAPACITY)
        self.assertEqual(ab.normalized(a1), ab.normalized(base))
        self.assertEqual(ab.normalized(a2), ab.normalized(refined))
        self.assertEqual(a1["detail"].get("fast_f"), None)
        self.assertTrue(a2["detail"].get("fast_f"))
        self.assertEqual(a1["alpha"], a2["alpha"])
        self.assertEqual(a1["capacity_per_trap"], a2["capacity_per_trap"])
        sp.validate_schedule(a1, ab.ALPHA, ab.CAPACITY)
        sp.validate_schedule(a2, ab.ALPHA, ab.CAPACITY)

    def test_methods_execute_each_circuit_once_at_alpha_crossing(self):
        q = self.queue(["adder_n10", "adder_n10", "4mod5-v1_22", "fredkin_n3", "toffoli_n3"] * 3)
        expected = {j.circuit_id for j in q}
        for method in ab.METHODS:
            doc = ab.schedule(method, q)
            actual = [j.circuit_id for b in doc["batches"] for j in b["jobs"]]
            self.assertEqual(len(actual), len(set(actual)))
            self.assertEqual(set(actual), expected)
            self.assertEqual(sum(b["gate_total"] for b in doc["batches"]),
                             sum(j.two_qubit_gates for j in q))
            sp.validate_schedule(doc, ab.ALPHA, ab.CAPACITY)

    def test_crossing_cutoff_and_subalpha_tail_boundaries(self):
        crossing = self.queue(["adder_n10"] * 6, "crossing")
        for method in ab.METHODS:
            doc = ab.schedule(method, crossing)
            self.assertEqual(doc["cutoff_count"], len(doc["batches"]) - 1)
            for batch in doc["batches"][:-1]:
                gates = batch["gate_total"]
                largest = max(j.two_qubit_gates for j in batch["jobs"])
                self.assertGreaterEqual(gates, ab.ALPHA)
                self.assertLess(gates - largest, ab.ALPHA)
            sp.validate_schedule(doc, ab.ALPHA, ab.CAPACITY)
        tail = self.queue(["adder_n10"], "tail")
        for method in ab.METHODS:
            doc = ab.schedule(method, tail)
            self.assertEqual(len(doc["batches"]), 1)
            self.assertEqual(doc["cutoff_count"], 0)
            self.assertLess(doc["batches"][0]["gate_total"], ab.ALPHA)


if __name__ == "__main__":
    unittest.main()
