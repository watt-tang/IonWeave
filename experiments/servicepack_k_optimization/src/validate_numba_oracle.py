#!/usr/bin/env python3
"""Differential test of optional Numba cost backend and admissible global LB."""
from __future__ import annotations
import json,random,sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/"experiments/servicepack_k_parallel"/"src"));sys.path.insert(0,str(HERE/"src"))
from common import load_cases
from k_schedulers import KCostOracle
from fast_oracle import NumbaKCostOracle

def main():
    rng=random.Random(440127);wanted={"holdout_s70008_n20_uniform","holdout_s70008_n50_heterogeneous","holdout_s70008_n100_heterogeneous","holdout_s70008_n200_heterogeneous","paper_small_s90001_n20"}
    cases=[c for c in load_cases() if c["case"] in wanted];checks=0;lb_checks=0
    for case in cases:
        eligible=[j["id"] for j in case["queue"] if int(j["width"])<=10 and int(j["cx"])>0]
        ref=KCostOracle(case);jit=NumbaKCostOracle(case)
        subsets=[list(b["jobs"]) for b in case["schedules"]["B0_CircPack"]["batches"][:4]]
        subsets += [rng.sample(eligible,rng.randint(1,min(20,len(eligible)))) for _ in range(36)]
        for ids in subsets:
            for k in (1,2,3,4):
                old=ref.trap_cost(ids,k);new=jit.trap_cost(ids,k)
                if old!=new:raise AssertionError((case["case"],ids,k,old,new))
                checks+=1
            # Both lower bounds are optimistic for any two-trap assignment.
            for k in (1,2,3,4):
                lb=jit.lower_bound_all_traps(ids,k)
                one_trap=jit.trap_cost(ids,k)
                if lb>one_trap:raise AssertionError(("invalid LB",case["case"],k,lb,one_trap))
                lb_checks+=1
    result={"status":"PASS","rng_seed":440127,"numba_cost_checks":checks,"lower_bound_checks":lb_checks,
            "cases":[c["case"] for c in cases],"proof_basis":"ceil(total CX/(2K)) and max per-circuit CX critical path are lower bounds on a two-trap schedule"}
    p=HERE/"results/numba_oracle_validation.json";p.write_text(json.dumps(result,indent=2),encoding="utf-8");print(json.dumps(result,indent=2))
if __name__=="__main__":main()
