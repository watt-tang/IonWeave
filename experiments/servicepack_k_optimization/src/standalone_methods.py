#!/usr/bin/env python3
"""Standalone A2/B3 construction with per-method, per-queue cost caches."""
from __future__ import annotations
import sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/"experiments/servicepack_k_parallel"/"src"))
import k_schedulers as ks  # noqa

def build_a2(case,k,oracle_cls,candidate_budget=8):
    old=ks.KCostOracle;ks.KCostOracle=oracle_cls
    try:
        a1=ks.fast_f_k(case,k,candidate_budget=candidate_budget)
        oracle=oracle_cls(case)
        start=time.process_time()
        groups,moves=ks.refine_adjacent([b["jobs"] for b in a1["batches"]],case,k,oracle,move_budget=2)
        assignments,costs=ks.assign_groups(groups,case,k,oracle,local=True)
        refine_cpu=time.process_time()-start
        out=ks.make_schedule("A2-K",groups,assignments,case,
            float(a1.get("algorithm_cpu_s",0))+refine_cpu,
            {"base":"A1-K","candidate_budget":candidate_budget,
             "adjacent_relocation_swap":moves,"batch_costs_us":costs,
             "base_a1_cpu_s":float(a1.get("algorithm_cpu_s",0)),
             "refinement_cpu_s":refine_cpu,
             "independent_cache":True})
        ks.validate_schedule(case,out)
        return out,{"a1":a1,"oracle_calls":oracle.calls,"oracle_hits":oracle.hits}
    finally:ks.KCostOracle=old

def build_b3(case,k,oracle_cls):
    old=ks.KCostOracle;ks.KCostOracle=oracle_cls
    try:
        oracle=oracle_cls(case);start=time.process_time()
        groups=ks.make_k_lpt_groups(case,k,oracle)
        groups,moves=ks.refine_adjacent(groups,case,k,oracle,move_budget=2)
        assignments,costs=ks.assign_groups(groups,case,k,oracle,local=True)
        cpu=time.process_time()-start
        out=ks.make_schedule("B3-K",groups,assignments,case,cpu,
            {"base":"K-aware LPT","adjacent_batch_moves":moves,
             "batch_costs_us":costs,"independent_cache":True})
        ks.validate_schedule(case,out)
        return out,{"oracle_calls":oracle.calls,"oracle_hits":oracle.hits}
    finally:ks.KCostOracle=old

def schedule_signature(schedule):
    return [(tuple(b["jobs"]),tuple((p["circuit_id"],p["trap"],tuple(p["mapping"]),
             p["local_start_layer"],p["local_end_layer"]) for p in b["placements"]))
            for b in schedule["batches"]]
