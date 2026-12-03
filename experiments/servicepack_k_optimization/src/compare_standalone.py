#!/usr/bin/env python3
"""Compare independently cached original and compact A2/B3 implementations."""
from __future__ import annotations
import argparse,json,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
KDIR=ROOT/"experiments/servicepack_k_parallel";sys.path.insert(0,str(KDIR/"src"));sys.path.insert(0,str(HERE/"src"))
from common import build_batch_graph, list_schedule, load_cases
from k_schedulers import KCostOracle
from fast_oracle import CompactKCostOracle, NumbaKCostOracle
from standalone_methods import build_a2,build_b3,schedule_signature

CASES={20:"holdout_s70008_n20_uniform",50:"holdout_s70008_n50_heterogeneous",
       100:"holdout_s70008_n100_heterogeneous",200:"holdout_s70008_n200_heterogeneous"}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--n",type=int,default=200);ap.add_argument("--k",type=int,default=2)
    ap.add_argument("--budget",type=int,default=8);a=ap.parse_args()
    case=next(c for c in load_cases() if c["case"]==CASES[a.n])
    out={"case":case["case"],"n":a.n,"k":a.k,"budget":a.budget,"methods":{}}
    for name,fn in (("A2-K",build_a2),("B3-K",build_b3)):
        rows=[];reference=None
        kernels=[("reference",KCostOracle),("compact",CompactKCostOracle),("numba",NumbaKCostOracle)]
        for label,oracle in kernels:
            start=time.process_time()
            if name=="A2-K":schedule,diag=fn(case,a.k,oracle,a.budget)
            else:schedule,diag=fn(case,a.k,oracle)
            cpu=time.process_time()-start
            sig=schedule_signature(schedule)
            makespan=0
            for bi,batch in enumerate(schedule["batches"]):
                assignment={p["circuit_id"]:int(p["trap"]) for p in batch["placements"]}
                nodes,_=build_batch_graph(batch["jobs"],assignment,case,batch_id=bi,
                                           placements_override=batch["placements"])
                makespan+=list_schedule(nodes,a.k,keep_events=False)["makespan_us"]
            if reference is None:reference=sig;identical=True
            else:identical=(sig==reference)
            cache_diag={k:v for k,v in diag.items() if k!="a1"}
            if "a1" in diag:
                cache_diag["a1_cpu_s"]=diag["a1"].get("algorithm_cpu_s",0)
                cache_diag["a1_cache_calls"]=diag["a1"].get("detail",{}).get("cost_cache_calls",0)
                cache_diag["a1_cache_hits"]=diag["a1"].get("detail",{}).get("cost_cache_hits",0)
            rows.append({"kernel":label,"cpu_s":cpu,"makespan_us":makespan,
                         "batch_count":len(schedule["batches"]),"schedule_equal_to_reference":identical,
                         "cache_diag":cache_diag})
        if not all(r["schedule_equal_to_reference"] for r in rows):
            raise AssertionError({name:rows})
        out["methods"][name]=rows
    p=HERE/"results"/f"standalone_n{a.n}_k{a.k}_budget{a.budget}.json";p.write_text(json.dumps(out,indent=2),encoding="utf-8")
    print(json.dumps(out,indent=2))
if __name__=="__main__":main()
