from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"experiments"/"pccs_gonogo"))
sys.path.insert(0,str(Path(__file__).resolve().parent))

import scheduler as sp
from circpack.model import Circuit
from compiler import CATALOG


def queue_from(names):
    return [Circuit(f"t{i}",name,Path(""),int(CATALOG[name]["width"]),
        int(CATALOG[name]["depth"]),len(CATALOG[name]["cx_events"]))
        for i,name in enumerate(names)]


class ServicePackV2Tests(unittest.TestCase):
    def test_alpha_crossing_semantics(self):
        def fake(i,g):return Circuit(str(i),"x",Path(""),1,1,g)
        self.assertTrue(sp.crossing_valid([fake(0,100),fake(1,70)],170))
        self.assertTrue(sp.crossing_valid([fake(0,170),fake(1,1)],170))
        self.assertFalse(sp.crossing_valid([fake(0,170),fake(1,170)],170))

    def test_original_cutoff_closes_only_after_nonterminal_crossing(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13"]*5)
        s=sp.original_circpack(q)
        v=sp.validate_schedule(s,170,10)
        self.assertTrue(v["valid"])
        self.assertEqual(len(s["batches"])-1,s["cutoff_count"])
        for b in s["batches"][:-1]:
            self.assertTrue(sp.crossing_valid(b["jobs"],170))

    def test_joint_oracle_dominates_small_candidate_set(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13",
                      "4mod5-v1_22","grover_n2"])
        methods=[sp.original_circpack(q),sp.lpt_schedule(q),sp.best_fit_decreasing(q),
                 sp.legacy_p2(q),sp.batch_cost_p2(q),sp.beam_joint(q)]
        exact=sp.exact_joint(q,max_jobs=8)
        exact_cost=sp.schedule_cost(exact)
        self.assertTrue(sp.validate_schedule(exact,170,10)["valid"])
        for m in methods:
            self.assertTrue(sp.validate_schedule(m,170,10)["valid"])
            self.assertGreaterEqual(sp.schedule_cost(m),exact_cost)

    def test_strict_and_crossing_are_separate_constraints(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13"]*4)
        crossing=sp.batch_cost_p2(q,alpha=170,overhead_us=1000)
        strict=sp.batch_cost_p2(q,alpha=170,overhead_us=1000,strict=True)
        self.assertTrue(sp.validate_schedule(crossing,170,10)["valid"])
        self.assertTrue(sp.validate_schedule(strict,170,10,strict=True)["valid"])
        self.assertTrue(all(b["gate_total"]<=170 for b in strict["batches"]))
        self.assertTrue(all(sp.crossing_valid(b["jobs"],170)
                            for b in crossing["batches"][:-1]))

    def test_circpack_strict_alpha_keeps_skyline_placement_and_enforces_cap(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13"]*4)
        schedule=sp.original_circpack_strict(q,alpha=100,capacity=10)
        verdict=sp.validate_schedule(schedule,100,10,strict=True)
        self.assertTrue(verdict["valid"])
        self.assertTrue(all(b["gate_total"]<=100 for b in schedule["batches"]))
        self.assertTrue(all(p["width"]<=10 and p["trap"] in (0,1)
                            for p in schedule["placements"]))

    def test_strict_alpha_rejects_an_indivisible_oversize_tenant(self):
        q=[Circuit("too_large","x",Path(""),2,1,81)]
        with self.assertRaises(ValueError):
            sp.original_circpack_strict(q,alpha=80)

    def test_strict_local_move_preserves_cap(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13"]*4)
        base=sp.batch_cost_p2(q,alpha=80,capacity=10,strict=True,
                              adaptive_window=True,exact_tail=True)
        moved=sp.batch_local_search(base,alpha=80,capacity=10,max_moves=1,strict=True)
        self.assertTrue(sp.validate_schedule(moved,80,10,strict=True)["valid"])

    def test_adaptive_does_not_lose_to_included_lpt_model_score(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13"]*3)
        lpt=sp.lpt_schedule(q)
        adaptive=sp.adaptive_joint(q)
        self.assertLessEqual(sp.schedule_cost(adaptive),sp.schedule_cost(lpt))
        self.assertTrue(sp.validate_schedule(adaptive,170,10)["valid"])

    def test_guarded_adaptive_cost_is_never_worse_than_lpt(self):
        q=queue_from(["toffoli_n3","fredkin_n3","adder_n4","3_17_13"]*3)
        lpt=sp.lpt_schedule(q)
        guarded=sp.guarded_adaptive_p2(q,overhead_us=1000)
        self.assertLessEqual(sp.schedule_cost(guarded,1000),sp.schedule_cost(lpt,1000))
        self.assertTrue(sp.validate_schedule(guarded,170,10)["valid"])


if __name__=="__main__":
    unittest.main()
