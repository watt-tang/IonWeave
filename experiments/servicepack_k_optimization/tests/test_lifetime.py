import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "src"))
from standalone_methods import ks
from fast_oracle import CompactKCostOracle
from common import build_batch_graph, list_schedule


class LifetimeTests(unittest.TestCase):
    def test_two_preceding_tenants_share_different_ions_with_successor(self):
        specs = {"a": (4, 30), "b": (4, 20), "c": (10, 10)}
        jobs = {name: dict(width=width, depth=depth, name=name, cx=1)
                for name, (width, depth) in specs.items()}
        catalog = {name: dict(width=width, benchmark=name,
                              cx_events=[dict(sequence_index=0, qubits=[0, 1])])
                   for name, (width, _) in specs.items()}
        # Fixed placements isolate the legacy root mutation independently of Skyline.
        case = dict(job_by_id=jobs, catalog_by_id=catalog)
        placements = [dict(circuit_id=name, mapping=mapping, trap=0,
                           local_start_layer=start, local_end_layer=end)
                      for name, mapping, start, end in
                      (("a", [0,1,2,3], 0,30), ("b", [4,5,6,7], 0,20),
                       ("c", list(range(10)), 30,40))]
        nodes, _ = build_batch_graph(["a","b","c"], None, case,
                                     placements_override=placements)
        successor = next(node for node in nodes if node["tenant"]=="c")
        self.assertEqual(successor["depends"], {"a:g0"})
        successor["depends"].add("b:g0")
        result = list_schedule(nodes, 2)
        by_id = {event["id"]:event for event in result["events"]}
        self.assertLessEqual(by_id["b:g0"]["end_us"], by_id["c:g0"]["start_us"])


if __name__ == "__main__":
    unittest.main()
