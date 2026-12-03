#!/usr/bin/env python3
"""Independent small-instance oracle check for the memoized joint solver.

This reference uses explicit two-bin assignment enumeration per batch subset,
then a separate subset-partition DP.  It deliberately does not call
``scheduler.exact_joint`` or its assignment helper.
"""
from __future__ import annotations

import csv
import gzip
import json
from functools import lru_cache
from pathlib import Path

HERE=Path(__file__).resolve().parent
OUT=HERE/"results"
TRACE=OUT/"sweeps"


def brute_joint_cost(cx: list[int], alpha: int, overhead_us: int,
                     strict: bool, gate_us: int = 100) -> int:
    """Return exact two-Trap service + batch overhead for at most 8 tenants."""
    n=len(cx)
    if n>8:raise ValueError("independent audit is limited to N<=8")
    if not cx:return 0
    size=1<<n;gate_sum=[0]*size;largest=[0]*size
    for mask in range(1,size):
        bit=mask&-mask;i=bit.bit_length()-1;rest=mask^bit
        gate_sum[mask]=gate_sum[rest]+int(cx[i])
        largest[mask]=max(largest[rest],int(cx[i]))
    # Independently enumerate every binary Trap assignment for each subset.
    service=[0]*size
    for mask in range(1,size):
        best=None;sub=mask
        while True:
            left=0;bits=sub
            while bits:
                bit=bits&-bits;i=bit.bit_length()-1
                if mask>>i&1:left+=int(cx[i])
                bits^=bit
            candidate=max(left,gate_sum[mask]-left)*gate_us
            best=candidate if best is None else min(best,candidate)
            if sub==0:break
            sub=(sub-1)&mask
        service[mask]=int(best or 0)

    def legal_nonterminal(mask: int) -> bool:
        if strict:return gate_sum[mask]<=alpha
        return gate_sum[mask]>=alpha and gate_sum[mask]-largest[mask]<alpha

    def legal_terminal(mask: int) -> bool:
        if strict:return gate_sum[mask]<=alpha
        return gate_sum[mask]<alpha or legal_nonterminal(mask)

    @lru_cache(None)
    def solve(mask: int) -> int:
        if mask==0:return 0
        best=(service[mask]+overhead_us) if legal_terminal(mask) else 10**30
        # Anchor each partition on the lowest-index tenant to avoid duplicate
        # partition orders. Any legal nonterminal subset can be selected next.
        anchor=mask&-mask;sub=mask
        while sub:
            if sub&anchor and sub!=mask and legal_nonterminal(sub):
                best=min(best,service[sub]+overhead_us+solve(mask^sub))
            sub=(sub-1)&mask
        return best

    answer=solve(size-1)
    if answer>=10**30:raise ValueError("no feasible alpha partition")
    return answer


def run_audit() -> list[dict]:
    recorded={}
    with (OUT/"joint_exact_oracle.csv").open(newline="",encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("valid")=="True" and int(r["alpha"])==170 and int(r["overhead_us"])==0:
                recorded[(r["case"],r["alpha_mode"])]=int(float(r["exact_cost_us"]))
    rows=[]
    for path in sorted(TRACE.glob("oracle_seed_*.json.gz")):
        with gzip.open(path,"rt",encoding="utf-8") as f:doc=json.load(f)
        for item in doc["cases"]:
            if int(item["alpha"])!=170 or int(item["overhead_us"])!=0:continue
            mode=item["alpha_mode"];strict=mode=="strict_cap"
            jobs=item["queue"];key=(item["case"],mode)
            oracle=brute_joint_cost([int(j["cx"]) for j in jobs],170,0,strict)
            assert oracle==recorded[key],(key,oracle,recorded.get(key))
            f_sched=next(s for s in item["schedules"] if s["method"].startswith("F_batch_local_search"))
            job_map={j["id"]:int(j["cx"]) for j in jobs}
            f_cost=0
            for b in f_sched["batches"]:
                trap_map={p["circuit_id"]:int(p["trap"]) for p in b["placements"]}
                f_cost+=max(sum(job_map[jid] for jid in b["jobs"] if trap_map[jid]==t)
                            for t in (0,1))*100
            assert f_cost==oracle,(key,f_cost,oracle)
            rows.append({"case":item["case"],"alpha":170,"alpha_mode":mode,"n":len(jobs),
                "independent_joint_optimum_us":oracle,"scheduler_oracle_us":recorded[key],
                "servicepack_f_us":f_cost,"oracle_match":True,"f_matches_optimum":True})
    target=180
    assert len(rows)==target,f"expected {target} independent checks, found {len(rows)}"
    out=OUT/"joint_exact_independent_audit.csv"
    with out.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    print(json.dumps({"independent_checks":len(rows),"all_oracle_costs_match":True,
        "all_servicepack_f_costs_match_optimum":True,"output":str(out)},indent=2))
    return rows


if __name__=="__main__":
    import json
    run_audit()
