#!/usr/bin/env python3
"""Paired ServicePack vs. local CircPack runs on the paper's eight small circuits."""
from __future__ import annotations

import csv
import gzip
import json
import random
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OUT=HERE/"results"
sys.path.insert(0,str(HERE))
import run_experiment as runner
import scheduler as sp

PAPER_SMALL=("grover_n2","fredkin_n3","toffoli_n3","3_17_13","adder_n4",
             "4mod5-v1_22","4gt13_92","mod5mils_65")
PAPER_SEEDS=tuple(range(90001,90031))
PAPER_N=(20,100,150,200)


def read_rows(path):
    if not path.exists():return []
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))


def write_rows(path,rows):
    if not rows:return
    tmp=path.with_suffix(path.suffix+".tmp")
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with tmp.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore");w.writeheader();w.writerows(rows)
    tmp.replace(path)


def save_trace(seed,trace):
    path=OUT/"paper_queue_schedules"/f"seed_{seed}.json.gz"
    path.parent.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix(".gz.tmp")
    with gzip.open(tmp,"wt",encoding="utf-8",compresslevel=6) as f:json.dump(trace,f,separators=(",",":"))
    tmp.replace(path)


def serial(s):
    return {"method":s["method"],"placements":s["placements"],
        "batches":[{k:v for k,v in b.items() if k!="jobs"}|{"jobs":[j.circuit_id for j in b["jobs"]]}
                    for b in s["batches"]],"detail":s.get("detail",{})}


def make_names(seed,n):
    rng=random.Random(seed*1009+n*31+0x51A11)
    return [rng.choice(PAPER_SMALL) for _ in range(n)]


def method_schedules(queue,overhead):
    a=sp.original_circpack(queue,170,10)
    b=sp.lpt_schedule(queue,170,10)
    p2=sp.legacy_p2(queue,170,10)
    adapt=sp.batch_cost_p2(queue,170,overhead,10,adaptive_window=True,exact_tail=True)
    f=sp.batch_local_search(adapt,170,overhead,10,max_moves=1)
    return [a,b,p2,f]


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    if any(n not in runner.TABLE3 for n in PAPER_SMALL):raise AssertionError("paper small benchmark missing")
    (OUT/"paper_queue_metadata.json").write_text(json.dumps({
        "source":"CircPack arXiv:2512.20554v2 Table III/V-C.1",
        "small_benchmark_ids":list(PAPER_SMALL),"seeds":list(PAPER_SEEDS),"queue_sizes":list(PAPER_N),
        "sampling":"uniform with replacement; deterministic seed=seed*1009+N*31+0x51A11",
        "hardware":{"trap_count":2,"capacity_per_trap":10,"comm_cap":0,"alpha":170,
                     "MTS_local_CX_duration_us":100},
        "baseline":"local reproduction of CircPack with Algorithm-2-like width-first Skyline/cutoff",
        "paper_queue_seed_list":"not published; this is a paired local reconstruction, not an exact seed-level replica",
        "parameters":"Table III native width/depth/CX; local native-gate catalog cross-checked against the published CX count",
        "fidelity":"not reported; local QCCDSim analyzer has uncalibrated heuristic defaults"
    },indent=2),encoding="utf-8")
    rows=read_rows(OUT/"paper_table_comparison.csv")
    existing={(r["case"],r["method"]) for r in rows}
    over=read_rows(OUT/"paper_table_overhead.csv")
    over_existing={(r["case"],int(r["overhead_us"]),r["method"]) for r in over}
    for seed in PAPER_SEEDS:
        trace={"seed":seed,"benchmark_pool":list(PAPER_SMALL),"N":list(PAPER_N),"cases":[]}
        add=[];add_over=[]
        for n in PAPER_N:
            case=f"paper_small_s{seed}_n{n}"
            names=make_names(seed,n)
            queue=runner.circuit_queue(case,names)
            base_schedules=method_schedules(queue,0)
            for schedule in base_schedules:
                if (case,schedule["method"]) in existing:continue
                verdict=sp.validate_schedule(schedule,170,10)
                row={"case":case,"seed":seed,"n":n,"profile":"paper_table3_small_uniform",
                    "alpha":170,"alpha_mode":"overshoot_crossing","capacity_per_trap":10,
                    **sp.summarize(schedule,verdict,0)}
                rows.append(row);add.append(row);existing.add((case,schedule["method"]))
            for h in runner.OVERHEAD_GRID:
                for schedule in method_schedules(queue,h):
                    key=(case,h,schedule["method"])
                    if key in over_existing:continue
                    verdict=sp.validate_schedule(schedule,170,10)
                    row={"case":case,"seed":seed,"n":n,"profile":"paper_table3_small_uniform",
                         "alpha":170,"alpha_mode":"overshoot_crossing","capacity_per_trap":10,
                         "overhead_us":h,**sp.summarize(schedule,verdict,h)}
                    over.append(row);add_over.append(row);over_existing.add(key)
            trace["cases"].append({"case":case,"names":names,
                "queue":[{"id":j.circuit_id,"name":j.name,"width":j.width,
                           "depth":j.depth,"cx":j.two_qubit_gates} for j in queue],
                "schedules":[serial(s) for s in base_schedules]})
        if add:write_rows(OUT/"paper_table_comparison.csv",rows)
        if add_over:write_rows(OUT/"paper_table_overhead.csv",over)
        save_trace(seed,trace)
        print(f"paper queue seed={seed} base_rows={len(add)} overhead_rows={len(add_over)}",flush=True)

    # Real MTS event compile/replay on the paper queue pool for all four sizes.
    old=runner.old_runner
    old.OUT=OUT
    old.TRACES=OUT/"mts_paper_table"
    old.TRACES.mkdir(parents=True,exist_ok=True)
    old.PHYSICAL_CACHE.clear()
    mrows=read_rows(OUT/"paper_table_mts_validation.csv")
    mdone={(r["case"],r["method"]) for r in mrows}
    for n in PAPER_N:
        seed=PAPER_SEEDS[0];case=f"paper_small_s{seed}_n{n}"
        q=runner.circuit_queue(case,make_names(seed,n))
        for method,schedule in (("A_original_circpack",sp.original_circpack(q,170,10)),
            ("F_batch_local_search",sp.batch_local_search(sp.batch_cost_p2(
                q,170,0,10,adaptive_window=True,exact_tail=True),170,0,10,max_moves=1))):
            if (case,method) in mdone:continue
            total=0;gate_events=splits=moves=merges=compiler_calls=0;capacity_checked=True;paths=[]
            for bi,batch in enumerate(schedule["batches"]):
                result=runner._old_physical_eval(batch["jobs"],batch["placements"],
                    f"paper_table_{case}_{method}_b{bi:03d}")
                v=result["validation"]
                assert v["valid"] and v["physical_capacity_checked"]
                total+=int(result["physical_makespan_us"]);gate_events+=int(result["gate_events"])
                splits+=int(result["split_events"]);moves+=int(result["move_events"]);merges+=int(result["merge_events"])
                compiler_calls+=not result["cache_hit"]
                capacity_checked &= bool(v["physical_capacity_checked"])
                paths.append(result["trace_path"])
            assert gate_events==sum(j.two_qubit_gates for j in q)
            mrows.append({"case":case,"seed":seed,"n":n,"method":method,
                "physical_makespan_us":total,"gate_events":gate_events,
                "splits":splits,"moves":moves,"merges":merges,
                "compiler_invocations":compiler_calls,"event_replay_valid":True,
                "physical_capacity_checked":capacity_checked,
                "cx_event_complete":gate_events==sum(j.two_qubit_gates for j in q),
                "trace_paths":";".join(paths),
                "all_transport_zero":splits+moves+merges==0})
            mdone.add((case,method));write_rows(OUT/"paper_table_mts_validation.csv",mrows)
    print(f"paper MTS replay rows={len(mrows)}",flush=True)


if __name__=="__main__":main()
