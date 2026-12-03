from __future__ import annotations
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "experiments/servicepack_k_parallel/src"))
from common import (build_batch_graph, impose_tenant_barriers, list_schedule,
                    validate_batch_events)  # noqa: E402


def node(eid, trap, ions, deps=(), tenant="t"):
    return {"id": eid, "tenant": tenant, "benchmark": "unit",
            "sequence_index": int(eid[1:]), "trap": trap, "ions": tuple(ions),
            "duration_us": 100, "depends": set(deps)}


class ListSchedulerTests(unittest.TestCase):
    def test_serial_chain_is_bound_by_dependencies(self):
        nodes = [node("g0", 0, (0, 1)), node("g1", 0, (1, 2), ("g0",))]
        one = list_schedule(nodes, 1)
        four = list_schedule(nodes, 4)
        self.assertEqual(one["makespan_us"], 200)
        self.assertEqual(four["makespan_us"], 200)

    def test_disjoint_gates_use_slots(self):
        nodes = [node("g0", 0, (0, 1)), node("g1", 0, (2, 3))]
        self.assertEqual(list_schedule(nodes, 1)["makespan_us"], 200)
        two = list_schedule(nodes, 2)
        self.assertEqual(two["makespan_us"], 100)
        self.assertEqual(two["peak_by_trap"]["0"], 2)

    def test_same_ion_is_mutually_exclusive(self):
        nodes = [node("g0", 0, (0, 1)), node("g1", 0, (1, 2))]
        result = list_schedule(nodes, 4)
        self.assertEqual(result["makespan_us"], 200)
        self.assertEqual(result["lower_bound_us"], 100)  # valid but loose without an explicit DAG edge
        self.assertGreater(result["idle_reason_slots_us"]["0"].get("ion_conflict", 0), 0)

    def test_cross_trap_parallelism(self):
        nodes = [node("g0", 0, (0, 1)), node("g1", 1, (10, 11))]
        result = list_schedule(nodes, 1)
        self.assertEqual(result["makespan_us"], 100)
        self.assertEqual(result["peak_by_trap"], {"0": 1, "1": 1})

    def test_higher_k_does_not_increase_list_schedule_makespan(self):
        nodes = [node("g0", 0, (0, 1)), node("g1", 0, (2, 3)),
                 node("g2", 0, (4, 5)), node("g3", 0, (5, 6), ("g2",))]
        values = [list_schedule(nodes, k)["makespan_us"] for k in (1, 2, 3, 4)]
        self.assertEqual(values, sorted(values, reverse=True))

    def test_skyline_physical_ion_reuse_adds_tenant_barrier(self):
        jobs = {
            "a": {"id":"a","name":"tiny","width":10,"depth":1,"cx":1},
            "b": {"id":"b","name":"tiny","width":10,"depth":1,"cx":1},
        }
        catalog = {jid:{"benchmark":"tiny","width":10,"cx_events":[
            {"sequence_index":0,"qubits":[0,1]}]} for jid in jobs}
        case={"job_by_id":jobs,"catalog_by_id":catalog}
        nodes,placements=build_batch_graph(["a","b"],{"a":0,"b":0},case)
        result=list_schedule(nodes,4,keep_events=True)
        self.assertEqual(result["makespan_us"],200)
        self.assertEqual(placements[0]["mapping"],placements[1]["mapping"])
        self.assertLessEqual(placements[0]["local_end_layer"],placements[1]["local_start_layer"])
        self.assertEqual(len(nodes[1]["depends"]),1)
        self.assertEqual(validate_batch_events(nodes,placements,result["events"],4)["cx_events"],2)

    def test_interleaving_control_preserves_mapping_but_adds_tenant_order(self):
        jobs={
            "a":{"id":"a","name":"tiny","width":5,"depth":1,"cx":1},
            "b":{"id":"b","name":"tiny","width":5,"depth":1,"cx":1},
        }
        catalog={jid:{"benchmark":"tiny","width":5,"cx_events":[
            {"sequence_index":0,"qubits":[0,1]}]} for jid in jobs}
        case={"job_by_id":jobs,"catalog_by_id":catalog}
        nodes,placements=build_batch_graph(["a","b"],{"a":0,"b":0},case)
        joint=list_schedule(nodes,2,keep_events=False)["makespan_us"]
        serial_nodes=impose_tenant_barriers(nodes,placements)
        serial=list_schedule(serial_nodes,2,keep_events=True)
        self.assertEqual(joint,100)
        self.assertEqual(serial["makespan_us"],200)
        self.assertEqual(validate_batch_events(serial_nodes,placements,serial["events"],2)["cx_events"],2)


if __name__ == "__main__":
    unittest.main()
