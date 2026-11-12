import tempfile
import unittest
from pathlib import Path

from circpack.benchmarks import load_small_benchmarks
from circpack.export import _write_merged_qasm
from circpack.model import Circuit
from circpack.qasm import load_qasm
from circpack.schedulers import schedule


class QasmTests(unittest.TestCase):
    def test_paper_circuit_dimensions_after_compacting_unused_source_wires(self):
        circuits = {c.name: c for c in load_small_benchmarks()}
        expected = {
            "grover_n2": (2, 2), "fredkin_n3": (3, 8), "toffoli_n3": (3, 6),
            "3_17_13": (3, 17), "adder_n4": (4, 10), "4mod5-v1_22": (5, 11),
            "4gt13_92": (5, 30), "mod5mils_65": (5, 16),
        }
        for name, (width, twoq) in expected.items():
            with self.subTest(name=name):
                self.assertEqual(circuits[name].width, width)
                self.assertEqual(circuits[name].two_qubit_gates, twoq)
                self.assertGreater(circuits[name].depth, 0)

    def test_layering_and_reindexed_qasm(self):
        c = load_qasm(Path(__file__).parent / "fixtures" / "tiny.qasm")
        self.assertEqual(c.width, 2)
        self.assertEqual(c.depth, 3)
        self.assertEqual(c.two_qubit_gates, 1)
        self.assertEqual(c.gates[0].qubits, (0,))
        self.assertEqual(c.source_qubit_ids, (1, 3))


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.circuits = load_small_benchmarks()[:4]

    def test_all_methods_produce_in_bounds_nonoverlapping_rectangles(self):
        for method in ("serial", "fifo", "rectpack", "circpack"):
            with self.subTest(method=method):
                result = schedule(self.circuits, method)
                placements = result.workers[0].placements
                self.assertEqual(len(placements), len(self.circuits))
                for p in placements:
                    self.assertEqual(p.width, len(p.qubit_mapping))
                    self.assertTrue(all(0 <= q < 20 for q in p.qubit_mapping))
                for i, a in enumerate(placements):
                    for b in placements[i + 1:]:
                        time_overlap = a.global_start_layer < b.global_end_layer and b.global_start_layer < a.global_end_layer
                        qubit_overlap = bool(set(a.qubit_mapping) & set(b.qubit_mapping))
                        self.assertFalse(time_overlap and qubit_overlap)

    def test_circpack_keeps_each_circuit_inside_one_trap(self):
        result = schedule(self.circuits, "circpack")
        for p in result.workers[0].placements:
            self.assertEqual(len(set(p.trap_ids)), 1)

    def test_cutoff_resets_skyline_and_preserves_global_layer_offset(self):
        base = self.circuits[0]
        testset = [Circuit(f"c{i}", base.name, base.qasm_path, 2, 20, 90, base.gates) for i in range(3)]
        result = schedule(testset, "circpack")
        worker = result.workers[0]
        self.assertEqual(worker.cutoffs, 1)
        self.assertEqual(worker.placements[0].batch, 0)
        self.assertEqual(worker.placements[1].batch, 0)
        self.assertEqual(worker.placements[2].batch, 1)
        self.assertEqual(worker.placements[2].global_start_layer, worker.batch_makespans[0])

    def test_greedy_multi_worker_assignment(self):
        result = schedule(self.circuits * 2, "circpack", workers=2)
        self.assertEqual(len(result.workers), 2)
        self.assertEqual(sum(len(w.placements) for w in result.workers), 8)

    def test_algorithm1_assigns_equal_loads_round_robin_on_ties(self):
        base = self.circuits[0]
        jobs = [Circuit(f"job{i}", base.name, base.qasm_path, 1, 1, 0, ()) for i in range(6)]
        result = schedule(jobs, "circpack", workers=2)
        self.assertEqual([p.circuit_id for p in result.workers[0].placements], ["job0", "job2", "job4"])
        self.assertEqual([p.circuit_id for p in result.workers[1].placements], ["job1", "job3", "job5"])

    def test_merged_qasm_contains_reindexed_gates_and_measure_resets(self):
        c = load_qasm(Path(__file__).parent / "fixtures" / "tiny.qasm", circuit_id="tiny")
        result = schedule([c], "fifo")
        with tempfile.TemporaryDirectory() as td:
            paths = _write_merged_qasm(result, [c], Path(td), "test")
            data = Path(paths[0]).read_text()
        self.assertIn("qreg q[20];", data)
        self.assertIn("cx q[0],q[1];", data)
        self.assertIn("measure q[1] -> c0[0];", data)
        self.assertIn("reset q[1];", data)


if __name__ == "__main__":
    unittest.main()
