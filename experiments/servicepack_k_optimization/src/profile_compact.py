#!/usr/bin/env python3
"""cProfile the optimized, but policy-identical, K-aware construction."""
from __future__ import annotations
import argparse,cProfile,json,pstats,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
KDIR=ROOT/"experiments/servicepack_k_parallel";sys.path.insert(0,str(KDIR/"src"))
from common import load_cases  # noqa
import k_schedulers  # noqa
from fast_oracle import CompactKCostOracle  # noqa

CASES={20:"holdout_s70008_n20_uniform",50:"holdout_s70008_n50_heterogeneous",
       100:"holdout_s70008_n100_heterogeneous",200:"holdout_s70008_n200_heterogeneous"}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--n",type=int,default=200);ap.add_argument("--k",type=int,default=2);a=ap.parse_args()
    load0=time.process_time();cases=load_cases();load_cpu=time.process_time()-load0
    case=next(c for c in cases if c["case"]==CASES[a.n]);old=k_schedulers.KCostOracle;k_schedulers.KCostOracle=CompactKCostOracle
    p=cProfile.Profile();wall0=time.perf_counter();cpu0=time.process_time();p.enable()
    try:schedules=k_schedulers.build_k_methods(case,a.k)
    finally:p.disable();k_schedulers.KCostOracle=old
    wall=time.perf_counter()-wall0;cpu=time.process_time()-cpu0
    out=HERE/"results";stem=f"compact_n{a.n}_k{a.k}"
    p.dump_stats(out/f"{stem}.prof")
    with (out/f"{stem}_cprofile.txt").open("w",encoding="utf-8") as f:
        f.write(f"case={case['case']} input_load_cpu_s={load_cpu:.6f} profile_cpu_s={cpu:.6f} profile_wall_s={wall:.6f}\n")
        pstats.Stats(p,stream=f).strip_dirs().sort_stats("cumulative").print_stats(100)
        f.write("\n--- SELF TIME ---\n")
        pstats.Stats(p,stream=f).strip_dirs().sort_stats("tottime").print_stats(100)
    print(json.dumps({"case":case["case"],"n":a.n,"k":a.k,"input_load_cpu_s":load_cpu,
        "profile_cpu_s":cpu,"profile_wall_s":wall,"a2_cpu_s":schedules["A2-K"]["algorithm_cpu_s"],
        "diagnostics":schedules["_diagnostics"]},indent=2))
if __name__=="__main__":main()
