#!/usr/bin/env python3
"""cProfile the K-aware schedule-construction path for one frozen queue."""
import argparse,cProfile,pstats,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"src"))
from common import load_cases
from k_schedulers import build_k_methods

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--case",default="holdout_s70001_n50_heterogeneous")
    ap.add_argument("--k",type=int,default=2)
    args=ap.parse_args()
    case=next(c for c in load_cases() if c["case"]==args.case)
    prof=cProfile.Profile();wall0=time.perf_counter();cpu0=time.process_time()
    prof.enable();schedules=build_k_methods(case,args.k);prof.disable()
    wall=time.perf_counter()-wall0;cpu=time.process_time()-cpu0
    out=HERE/"results";out.mkdir(parents=True,exist_ok=True)
    raw=out/f"profile_{args.case}_k{args.k}.prof";txt=out/f"profile_{args.case}_k{args.k}.txt"
    prof.dump_stats(raw)
    with txt.open("w",encoding="utf-8") as f:
        f.write(f"case={args.case} K={args.k} wall_s={wall:.6f} cpu_s={cpu:.6f}\n")
        pstats.Stats(prof,stream=f).strip_dirs().sort_stats("cumulative").print_stats(40)
    diag=schedules.pop("_diagnostics")
    with (out/f"profile_{args.case}_k{args.k}_diagnostics.json").open("w",encoding="utf-8") as f:
        import json
        json.dump({"case":args.case,"k":args.k,"wall_s":wall,"cpu_s":cpu,"diagnostics":diag,
                   "methods":{m:{"cpu_s":s.get("algorithm_cpu_s",0),"detail":s.get("detail",{})} for m,s in schedules.items()}},f,indent=2)
    print(f"profiled {args.case}, K={args.k}: wall={wall:.3f}s CPU={cpu:.3f}s")
if __name__=="__main__":main()
