#!/usr/bin/env python3
"""Profile the untouched ServicePack-K implementation on frozen queues."""
from __future__ import annotations
import argparse, cProfile, json, pstats, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
KDIR = ROOT / "experiments/servicepack_k_parallel"
sys.path.insert(0, str(KDIR / "src"))
from common import load_cases  # noqa: E402
from k_schedulers import build_k_methods  # noqa: E402

CASES = {
    20: "holdout_s70008_n20_uniform",
    50: "holdout_s70008_n50_heterogeneous",
    100: "holdout_s70008_n100_heterogeneous",
    200: "holdout_s70008_n200_heterogeneous",
}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--n",type=int,choices=CASES,default=200)
    ap.add_argument("--k",type=int,default=2)
    args=ap.parse_args()
    load0=time.process_time(); cases=load_cases(); load_cpu=time.process_time()-load0
    case=next(c for c in cases if c["case"]==CASES[args.n])
    p=cProfile.Profile(); wall0=time.perf_counter(); cpu0=time.process_time()
    p.enable(); schedules=build_k_methods(case,args.k); p.disable()
    wall=time.perf_counter()-wall0; cpu=time.process_time()-cpu0
    RES=HERE/"results"; RES.mkdir(parents=True,exist_ok=True)
    stem=f"original_n{args.n}_k{args.k}"
    p.dump_stats(RES/f"{stem}.prof")
    with (RES/f"{stem}_cprofile.txt").open("w",encoding="utf-8") as f:
        f.write(f"case={case['case']} n={args.n} K={args.k} input_load_cpu_s={load_cpu:.6f} profile_wall_s={wall:.6f} profile_cpu_s={cpu:.6f}\n")
        pstats.Stats(p,stream=f).strip_dirs().sort_stats("cumulative").print_stats(100)
        f.write("\n--- SELF TIME ---\n")
        pstats.Stats(p,stream=f).strip_dirs().sort_stats("tottime").print_stats(100)
    diag=schedules.pop("_diagnostics")
    row={"case":case["case"],"n":args.n,"k":args.k,"input_load_cpu_s":load_cpu,
         "profile_cpu_s":cpu,"profile_wall_s":wall,
         "reported_a2_algorithm_cpu_s":schedules["A2-K"].get("algorithm_cpu_s",0),
         "methods_cpu_s":{m:s.get("algorithm_cpu_s",0) for m,s in schedules.items()},
         "diagnostics":diag}
    (RES/f"{stem}_profile.json").write_text(json.dumps(row,indent=2),encoding="utf-8")
    print(json.dumps(row,indent=2))

if __name__=="__main__":main()
