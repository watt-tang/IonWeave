#!/usr/bin/env python3
"""Run untouched K-aware policy with only the exact-output cost kernel swapped."""
from __future__ import annotations
import copy, json, sys, time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
KDIR=ROOT/"experiments/servicepack_k_parallel"
sys.path.insert(0,str(KDIR/"src"))
from fast_oracle import FastKCostOracle, CompactKCostOracle  # noqa
import k_schedulers  # noqa

def run_optimized(case,k,oracle_cls):
    old=k_schedulers.KCostOracle
    k_schedulers.KCostOracle=oracle_cls
    try:
        return k_schedulers.build_k_methods(case,k)
    finally:
        k_schedulers.KCostOracle=old

def signature(schedule):
    return [(tuple(b["jobs"]),
             tuple((p["circuit_id"],p["trap"],tuple(p["mapping"]),p["local_start_layer"],p["local_end_layer"])
                   for p in b["placements"]),
             tuple(b.get("trap_cx",[])),b.get("gate_total",0),
             b.get("logical_makespan_layers",0),b.get("cutoff_after",False))
            for b in schedule["batches"]]

def main():
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument("--case",required=True);ap.add_argument("--k",type=int,default=2)
    ap.add_argument("--kernel",choices=("heap","compact"),default="compact");a=ap.parse_args()
    from common import load_cases
    cases=load_cases();case=next(c for c in cases if c["case"]==a.case)
    started=time.process_time(); ref=k_schedulers.build_k_methods(case,a.k); ref_cpu=time.process_time()-started
    oracle_cls=FastKCostOracle if a.kernel=="heap" else CompactKCostOracle
    started=time.process_time(); fast=run_optimized(case,a.k,oracle_cls); fast_cpu=time.process_time()-started
    method_sigs={m:signature(ref[m])==signature(fast[m]) for m in ("B0-K","B1-K","B2-K","B3-K","A1-K","A2-K")}
    if not all(method_sigs.values()):raise AssertionError(method_sigs)
    output={"case":case["case"],"n":case["n"],"k":a.k,"all_schedule_signatures_equal":method_sigs,
      "reference_build_process_cpu_s":ref_cpu,"fast_build_process_cpu_s":fast_cpu,
      "reference_a2_algorithm_cpu_s":ref["A2-K"].get("algorithm_cpu_s",0),
      "fast_a2_algorithm_cpu_s":fast["A2-K"].get("algorithm_cpu_s",0),
      "speedup_a2_cpu":(ref["A2-K"].get("algorithm_cpu_s",0)/fast["A2-K"].get("algorithm_cpu_s",1e-12)),
      "reference_cost_cache":ref["_diagnostics"],"fast_cost_cache":fast["_diagnostics"]}
    p=HERE/"results"/f"{a.kernel}_kernel_{a.case}_k{a.k}.json";p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(output,indent=2),encoding="utf-8");print(json.dumps(output,indent=2))
if __name__=="__main__":main()
