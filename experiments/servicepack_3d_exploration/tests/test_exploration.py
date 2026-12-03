from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
sys.path[:0]=[str(HERE),str(ROOT/"experiments"/"pccs_gonogo")]
from engine import execute, validate
from event_scheduler import exact_event_schedule

TRACE=HERE/"results"/"reproduction"/"mts"


def read_doc(name):
    stem=Path(name).stem
    return json.loads((TRACE/stem/f"{stem}.json").read_text())


class ExplorationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not TRACE.exists():
            raise RuntimeError("run experiments/servicepack_3d_exploration/reproduce.sh first")

    def test_gate_only_formula_is_a_certified_bound(self):
        cases={"control_circpack":4600,"control_fastf":3000,"control_lpt":3000}
        for case,expected in cases.items():
            with self.subTest(case=case):
                doc=read_doc(case)
                self.assertTrue(all(e["operation"]=="Gate" for e in doc["events"]))
                ans=exact_event_schedule(doc)
                self.assertTrue(ans["solver_optimal"])
                self.assertEqual(ans["solver_status"],"certified_by_per_zone_workload_lower_bound")
                self.assertEqual(ans["physical_makespan_us"],expected)
                self.assertTrue(ans["validation"]["valid"])

    def test_same_width_depth_cx_patterns_have_distinct_physical_routes(self):
        aa=read_doc("pattern_AA_cross")
        bb=read_doc("pattern_BB_cross")
        for doc in (aa,bb):
            self.assertEqual(len(doc["jobs"]),2)
            self.assertTrue(all(len(j["mapping"])==4 for j in doc["jobs"]))
            self.assertEqual(sum(e["operation"]=="Gate" for e in doc["events"]),6)
        exact_aa=exact_event_schedule(aa)
        exact_bb=exact_event_schedule(bb)
        self.assertEqual(exact_aa["physical_makespan_us"],1150)
        self.assertEqual(exact_bb["physical_makespan_us"],1880)
        self.assertLess(exact_aa["physical_makespan_us"],exact_bb["physical_makespan_us"])
        self.assertEqual(sum(e["operation"]=="Move" for e in aa["events"]),2)
        self.assertEqual(sum(e["operation"]=="Move" for e in bb["events"]),4)
        self.assertTrue(exact_aa["validation"]["valid"] and exact_bb["validation"]["valid"])

    def test_fixed_route_exact_is_no_worse_than_legal_list_schedules(self):
        for case in ("cross_small_pair","qec_grover_default","mincut_qec_first",
                     "mincut_grover_first","maxcut_qec_first","maxcut_grover_first",
                     "pattern_AA_cross","pattern_AB_cross","pattern_BB_cross"):
            with self.subTest(case=case):
                doc=read_doc(case)
                exact=exact_event_schedule(doc)
                self.assertTrue(exact["solver_optimal"])
                for policy in ("circpack","greedy","phase"):
                    schedule=execute(doc,mode="constrained",policy=policy)
                    self.assertTrue(validate(doc,schedule,physical=True)["valid"])
                    self.assertLessEqual(exact["physical_makespan_us"],schedule["physical_makespan_us"])

    def test_mincut_qec_candidate_is_legally_replayed(self):
        doc=read_doc("mincut_grover_first")
        exact=exact_event_schedule(doc)
        self.assertEqual(exact["physical_makespan_us"],5630)
        self.assertEqual(exact["validation"]["peak_trap_occupancy"],{0:10,1:10})
        self.assertEqual(sum(e["operation"]=="Gate" for e in doc["events"]),34)
        self.assertEqual(sum(e["operation"]=="Move" for e in doc["events"]),9)


if __name__=="__main__":unittest.main()
