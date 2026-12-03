from __future__ import annotations
import sys, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"experiments/servicepack_k_parallel/src"))
from exact_oracle import exact_trap_schedule


class ExactMilpTests(unittest.TestCase):
    def setUp(self):
        self.jobs={
            "a":{"id":"a","name":"tiny","width":4,"depth":2,"cx":2},
        }
        self.catalog={"a":{"benchmark":"tiny","width":4,"cx_events":[
            {"sequence_index":0,"qubits":[0,1]},
            {"sequence_index":1,"qubits":[2,3]},
        ]}}
        self.case={"job_by_id":self.jobs,"catalog_by_id":self.catalog}

    def test_lower_bound_fast_path_proves_optimality(self):
        serial=exact_trap_schedule(["a"],self.case,1)
        parallel=exact_trap_schedule(["a"],self.case,2)
        self.assertEqual(serial["status"],"OPTIMAL")
        self.assertEqual(parallel["status"],"OPTIMAL")
        self.assertEqual(serial["makespan_us"],200)
        self.assertEqual(parallel["makespan_us"],100)
        self.assertIn("proof",parallel)

    def test_time_indexed_milp_path(self):
        # Force the solver path after constructing the same valid graph. This
        # test checks the MILP independently from the lower-bound shortcut.
        fake_events=[{"id":"a:g0","start_us":0,"end_us":100,"duration_us":100,
                       "trap":0,"ions":[0,1],"depends":[]},
                     {"id":"a:g1","start_us":0,"end_us":100,"duration_us":100,
                       "trap":0,"ions":[2,3],"depends":[]}]
        with patch("exact_oracle.list_schedule",return_value={"makespan_us":999,"lower_bound_us":0,
                                                               "events":fake_events}):
            result=exact_trap_schedule(["a"],self.case,2)
        self.assertEqual(result["status"],"OPTIMAL")
        self.assertEqual(result["makespan_us"],100)
        self.assertNotIn("proof",result)


if __name__=="__main__":unittest.main()
