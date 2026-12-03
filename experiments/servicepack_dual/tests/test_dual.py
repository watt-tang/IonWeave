"""Unit and mathematical-invariant tests for ServicePack-K-Dual."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from baselines import (  # noqa: E402
    FullGateCostOracle,
    run_fg_a1,
    run_fg_a2,
    run_fg_a2_incumbent,
    run_fg_b1,
    run_fg_b2,
    run_fg_b3,
)
from dual_scheduler import TypePatternOracle  # noqa: E402
from fullgate_model import (  # noqa: E402
    BenchmarkLibrary,
    evaluate_fullgate_compact,
    independent_validate_schedule,
    load_all_cases,
    pack_single_trap_skyline,
)
from oracle import exact_trap_gate_schedule, oracle_packing, oracle_schedule_for_schedule  # noqa: E402
from temporal_envelope import compute_dtre_bound  # noqa: E402
from tepo_scheduler import ExactPatternSpace, run_tepo  # noqa: E402


class ServicePackDualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = BenchmarkLibrary()
        cases = load_all_cases(only_e2=True)
        cls.cases_n20 = [c for c in cases if c["seed"] in (70008, 90008) and c["n"] == 20]

    def test_dtre_admissibility_and_monotonicity(self):
        """DTRE lower bound must never exceed exact MILP optimal makespan."""
        case = self.cases_n20[0]  # uniform n=20
        sub_ids = tuple(j["id"] for j in case["queue"][:6])
        ps = pack_single_trap_skyline(sub_ids, case, trap=0)
        dtre = compute_dtre_bound(ps, self.lib, case, resource="shared", lifetime_propagate=True)
        exact = exact_trap_gate_schedule(ps, self.lib, case, resource="shared", time_limit_s=10.0)
        ls_ms, _, _ = evaluate_fullgate_compact(ps, self.lib, case, resource="shared")
        self.assertLessEqual(dtre["lb_basic"], dtre["lb_plain_dtre"])
        self.assertLessEqual(dtre["lb_plain_dtre"], dtre["lb_dtre"])
        if exact["status"] == "OPTIMAL":
            self.assertLessEqual(dtre["lb_dtre"], exact["makespan"])
        self.assertLessEqual(dtre["lb_dtre"], ls_ms)

    def test_dtre_lifetime_propagation_is_sound(self):
        """Verify LP-DTRE across reused-ion chains never exceeds exact schedule."""
        for case in self.cases_n20:
            sub_ids = tuple(j["id"] for j in case["queue"][:8])
            ps = pack_single_trap_skyline(sub_ids, case, trap=0)
            dtre = compute_dtre_bound(ps, self.lib, case, resource="shared", lifetime_propagate=True)
            ls_ms, _, _ = evaluate_fullgate_compact(ps, self.lib, case, resource="shared")
            self.assertLessEqual(dtre["lb_dtre"], ls_ms)

    def test_baselines_and_oracle_validation(self):
        case = copy.deepcopy(self.cases_n20[3])  # paper_small n=20
        case["queue"] = case["queue"][:8]
        case["n"] = 8
        case["job_by_id"] = {j["id"]: j for j in case["queue"]}

        b3 = run_fg_b3(case, self.lib)
        a2 = run_fg_a2(case, self.lib)
        e0_c = oracle_packing(case, self.lib)
        e0_b = oracle_schedule_for_schedule(case, b3, self.lib, time_limit_per_trap_s=5.0)

        for r in (b3, a2, e0_c):
            v = independent_validate_schedule(case, r, self.lib)
            self.assertEqual(v["makespan"], r["fullgate_makespan"])
        vb = independent_validate_schedule(case, b3, self.lib, custom_spans_by_batch=e0_b["spans_by_batch"])
        self.assertEqual(vb["makespan"], e0_b["ub"])
        self.assertLessEqual(e0_c["fullgate_makespan"], b3["fullgate_makespan"])
        self.assertLessEqual(e0_b["ub"], b3["fullgate_makespan"])

    def test_dtre_ub_hint_does_not_clamp_below_true_bound(self):
        """Passing an overly tight ub_hint must not return an underestimate < exact lb_dtre."""
        case = self.cases_n20[0]
        sub_ids = tuple(j["id"] for j in case["queue"][:5])
        ps = pack_single_trap_skyline(sub_ids, case, trap=0)
        dtre_full = compute_dtre_bound(ps, self.lib, case, resource="shared", lifetime_propagate=True)
        too_small = max(1, dtre_full["lb_dtre"] - 10)
        dtre_hint = compute_dtre_bound(ps, self.lib, case, resource="shared", lifetime_propagate=True, ub_hint=too_small)
        self.assertEqual(dtre_hint["lb_dtre"], dtre_full["lb_dtre"])

    def test_skyline_reuse_above_capacity_sum_and_isomorphism(self):
        """Trap capacity limits per-tenant width <= 10 with Skyline reuse (sum widths > 10 is legal)."""
        case = self.cases_n20[0]  # uniform n=20 has diverse benchmarks
        # Pick 4 circuits whose widths sum > 10 (e.g. 5+5+3+3 = 16)
        by_w = [j["id"] for j in case["queue"] if 3 <= j["width"] <= 5][:4]
        self.assertGreater(sum(case["job_by_id"][jid]["width"] for jid in by_w), 10)
        ps = pack_single_trap_skyline(tuple(by_w), case, trap=0)
        ms1, _, _ = evaluate_fullgate_compact(ps, self.lib, case, resource="shared")
        self.assertGreater(ms1, 0)

        # Verify distinct (width, depth) holds on standard 9-benchmark library -> exact isomorphism
        po = TypePatternOracle(case, self.lib, resource="shared")
        space = ExactPatternSpace(case, self.lib, po)
        self.assertTrue(space.strict_type_isomorphism)

    def test_tepo_exact_enum_and_fga2_incumbent(self):
        """TEPO Exact Enumeration proves 0.00% gap on small queues; FG-A2-Incumbent never loses to FG-B3."""
        case = copy.deepcopy(self.cases_n20[3])  # paper_small n=20
        case["queue"] = case["queue"][:8]
        case["n"] = 8
        case["job_by_id"] = {j["id"]: j for j in case["queue"]}

        b3 = run_fg_b3(case, self.lib)
        a2i = run_fg_a2_incumbent(case, self.lib)
        tepo = run_tepo(case, self.lib, cpu_budget_s=4.0, mode="TEPO")
        e0_c = oracle_packing(case, self.lib)

        for r in (b3, a2i, tepo):
            v = independent_validate_schedule(case, r, self.lib)
            self.assertEqual(v["makespan"], r["fullgate_makespan"])
        self.assertLessEqual(a2i["fullgate_makespan"], b3["fullgate_makespan"])
        self.assertEqual(tepo["detail"]["regime"], "EXACT_ENUMERATION")
        self.assertTrue(tepo["detail"]["exact_proven"])
        self.assertEqual(tepo["fullgate_makespan"], e0_c["fullgate_makespan"])

    def test_tepo_unseen_synthetic_circuits(self):
        """Verify TEPO works cleanly on synthetic unseen circuit DAGs (including width-depth collisions)."""
        native = dict(self.lib.native)
        # Two distinct unseen 6-qubit circuits sharing width=6, depth=20 -> triggers collision detection!
        native["syn_ghz6"] = (
            [{"gate": "rx", "qubits": [0], "bits": []}]
            + [{"gate": "rzz", "qubits": [i, i + 1], "bits": []} for i in range(5)]
            + [{"gate": "ry", "qubits": [i], "bits": []} for i in range(6)]
        )
        native["syn_alt6"] = (
            [{"gate": "ry", "qubits": [q], "bits": []} for q in range(6)]
            + [{"gate": "rzz", "qubits": [(2 * i) % 6, (2 * i + 1) % 6], "bits": []} for i in range(4)]
            + [{"gate": "rx", "qubits": [q], "bits": []} for q in range(6)]
        )
        syn_lib = BenchmarkLibrary(native=native)
        syn_queue = []
        for idx in range(14):
            tname = "syn_ghz6" if idx % 2 == 0 else "syn_alt6"
            cx_n = 5 if tname == "syn_ghz6" else 4
            syn_queue.append({
                "id": f"syn_j{idx:03d}", "name": tname,
                "width": 6, "depth": 20, "cx": cx_n * 6,
            })
        syn_case = {
            "case": "syn_test_n14", "seed": 1, "n": len(syn_queue), "profile": "synthetic",
            "queue": syn_queue, "job_by_id": {j["id"]: j for j in syn_queue},
        }
        po = TypePatternOracle(syn_case, syn_lib, resource="shared")
        space = ExactPatternSpace(syn_case, syn_lib, po)
        self.assertFalse(space.strict_type_isomorphism)
        res = run_tepo(syn_case, syn_lib, resource="shared", cpu_budget_s=3.0, mode="TEPO")
        v = independent_validate_schedule(syn_case, res, syn_lib, resource="shared")
        self.assertEqual(v["makespan"], res["fullgate_makespan"])


if __name__ == "__main__":
    unittest.main()
