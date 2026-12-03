#!/usr/bin/env python3
"""Repeated, isolated CPU comparison of reference, compact and Numba cost oracles."""
from __future__ import annotations
import argparse, json, random, resource, sys, time
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]; ROOT=HERE.parents[1]
KDIR=ROOT/"experiments/servicepack_k_parallel"
sys.path.insert(0,str(KDIR/"src")); sys.path.insert(0,str(HERE/"src"))
from common import build_batch_graph, list_schedule, load_cases
from k_schedulers import KCostOracle
from fast_oracle import CompactKCostOracle, NumbaKCostOracle
from standalone_methods import build_a2,build_b3,schedule_signature

CASES={20:"holdout_s70008_n20_uniform",50:"holdout_s70008_n50_heterogeneous",
       100:"holdout_s70008_n100_heterogeneous",200:"holdout_s70008_n200_heterogeneous"}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument("--repeats",type=int,default=3)
    ap.add_argument("--sizes",default="20,50,100,200"); ap.add_argument("--k",type=int,default=2)
    ap.add_argument("--methods",default="A2-K,B3-K"); args=ap.parse_args()
    load0=time.process_time(); cases=load_cases(); load_cpu=time.process_time()-load0
    cases={c["case"]:c for c in cases}
    methods={"A2-K":build_a2,"B3-K":build_b3}
    kernels={"reference":KCostOracle,"compact":CompactKCostOracle,"numba":NumbaKCostOracle}
    rows=[]; warmup_cpu=0.0
    # Compile the optional CPU JIT on a tiny real graph before warm measurements.
    if "numba" in kernels:
        case=cases[CASES[20]]; oracle=NumbaKCostOracle(case)
        jid=case["queue"][0]["id"]
        t=time.process_time(); oracle.trap_cost([jid],args.k); warmup_cpu=time.process_time()-t
    for n in map(int,args.sizes.split(",")):
        case=cases[CASES[n]]
        tasks=[(method,kernel) for method in args.methods.split(",") for kernel in kernels]
        random.Random(20261124+n+args.k).shuffle(tasks)
        refs={}
        for rep in range(args.repeats):
            if rep:
                random.Random(91000+n*100+rep+args.k).shuffle(tasks)
            for method,kernel_name in tasks:
                fn=methods[method]; oracle_cls=kernels[kernel_name]
                t0=time.process_time(); schedule,diag=fn(case,args.k,oracle_cls)
                cpu=time.process_time()-t0
                sig=schedule_signature(schedule)
                if method not in refs: refs[method]=sig
                if sig!=refs[method]: raise AssertionError((n,args.k,method,kernel_name,"signature mismatch"))
                details={k:v for k,v in diag.items() if k!="a1"}
                if "a1" in diag:
                    a1=diag["a1"]; details.update(a1_cpu_s=a1.get("algorithm_cpu_s",0),
                        a1_cost_calls=a1.get("detail",{}).get("cost_cache_calls",0),
                        a1_cost_hits=a1.get("detail",{}).get("cost_cache_hits",0))
                score_oracle=CompactKCostOracle(case)
                makespan=sum(max(score_oracle.trap_cost([p["circuit_id"] for p in b["placements"] if int(p["trap"])==t],args.k)
                                 for t in (0,1)) for b in schedule["batches"])
                rows.append({"n":n,"k":args.k,"method":method,"kernel":kernel_name,
                    "repeat":rep,"cpu_process_s":cpu,"makespan_model_us":makespan,
                    "batch_count":len(schedule["batches"]),"signature_equal":True,
                    "max_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    "diag":details})
        # CPU timer excludes post-run schedule-cost audit, matching algorithm-only timing.
    payload={"input_load_cpu_s":load_cpu,"numba_first_singleton_call_cpu_s":warmup_cpu,
             "note":"First Numba call includes JIT compilation; benchmark rows include warm compiled calls.","rows":rows}
    out=HERE/"results";out.mkdir(exist_ok=True)
    p=out/f"kernel_benchmark_k{args.k}.json";p.write_text(json.dumps(payload,indent=2),encoding="utf-8")
    import csv
    flat=[]
    for r in rows:
        flat.append({k:r[k] for k in ("n","k","method","kernel","repeat","cpu_process_s","makespan_model_us","batch_count","max_rss_kib","signature_equal")})
    with (out/f"kernel_benchmark_k{args.k}.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(flat[0]));w.writeheader();w.writerows(flat)
    print(json.dumps({"input_load_cpu_s":load_cpu,"numba_first_singleton_call_cpu_s":warmup_cpu,
      "csv":str(out/f"kernel_benchmark_k{args.k}.csv"),"json":str(p),"samples":len(rows)},indent=2))

if __name__=="__main__":main()
