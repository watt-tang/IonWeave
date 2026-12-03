import unittest
from pathlib import Path

from circpack.model import Circuit
from servicepack import (ALPHA, exact_service_assignment, lpt_schedule,
                         _choose_batch, pack_fixed_assignment,
                         schedule_invariants)


def c(name, width, depth, gates):
    return Circuit(name, name, Path(""), width, depth, gates)


class ServicePackTests(unittest.TestCase):
    def test_gate_and_uniform_service_lpt_are_identical(self):
        queue = [c("a", 4, 7, 13), c("b", 3, 9, 21), c("c", 5, 5, 8), c("d", 2, 6, 17)]
        gate = lpt_schedule(queue, use_service=False)
        service = lpt_schedule(queue, use_service=True)
        self.assertEqual(gate["cutoff_count"], service["cutoff_count"])
        self.assertEqual(gate["placements"], service["placements"])

    def test_exact_subset_sum_balances_gate_service(self):
        queue = [c("a", 4, 7, 70), c("b", 3, 9, 60), c("c", 5, 5, 50)]
        assignment = exact_service_assignment(queue)
        loads = [sum(j.two_qubit_gates for j in queue if assignment[j.circuit_id] == t) for t in (0, 1)]
        self.assertEqual(max(loads), 110)

    def test_lpt_cutoff_occurs_after_crossing_circuit(self):
        queue = [c("a", 4, 7, 90), c("b", 3, 9, 80), c("c", 5, 5, 50), c("d", 2, 6, 40)]
        result = lpt_schedule(queue)
        self.assertEqual(result["cutoff_count"], 1)
        self.assertEqual(result["batches"][0]["gate_total"], 170)
        self.assertTrue(result["batches"][0]["cutoff_after"])
        self.assertTrue(schedule_invariants(result)["valid"])

    def test_cotenant_selection_obeys_alpha_overshoot_semantics(self):
        queue = [c("a", 4, 7, 60), c("b", 3, 9, 60), c("c", 5, 5, 40),
                 c("d", 2, 6, 30), c("e", 3, 4, 20)]
        batch, detail = _choose_batch(queue)
        gates = sum(j.two_qubit_gates for j in batch)
        largest = max(j.two_qubit_gates for j in batch)
        self.assertGreaterEqual(gates, ALPHA)
        self.assertLess(gates - largest, ALPHA)
        self.assertEqual(detail["reason"], "windowed co-tenant selection")

    def test_trap_local_geometry_rejects_overlapping_reuse(self):
        queue = [c("a", 5, 4, 2), c("b", 5, 3, 2)]
        batch = pack_fixed_assignment(queue, {"a": 0, "b": 0}, 0, 0)
        self.assertTrue(schedule_invariants({"batches": [batch], "placements": batch["placements"]})["valid"])

    def test_reported_trap_service_is_mts_microseconds(self):
        queue = [c("a", 5, 4, 2), c("b", 5, 3, 3)]
        batch = pack_fixed_assignment(queue, {"a": 0, "b": 1}, 0, 0)
        self.assertEqual(batch["trap_service_us"], [200, 300])
        self.assertEqual(batch["service_bound_us"], 300)


if __name__ == "__main__":
    unittest.main()
