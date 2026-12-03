#!/usr/bin/env python3
"""Resumable completion of ServicePack v2 sensitivity and oracle experiments.

The old all-method alpha loop was unnecessarily expensive. This runner keeps
the paper comparison (CircPack vs F) and the requested auxiliary references,
commits one seed at a time, and stores schedule manifests for audit/replay.
"""
from __future__ import annotations

import csv
import gzip
import json
import statistics
import sys
import time
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OUT=HERE/"results"
TRACE=OUT/"sweeps"
sys.path.insert(0,str(HERE))
import run_experiment as runner
import scheduler as sp

SEEDS=runner.HOLDOUT_SEEDS
NS=(20,50,100,200)
PROFILES=("uniform","homogeneous","heterogeneous")
ALPHAS=runner.ALPHA_GRID
OVERHEADS=runner.OVERHEAD_GRID


def read_csv(path: Path) -> list[dict]:
    if not path.exists() or path.stat().st_size==0:return []
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:return
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with tmp.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore")
        w.writeheader();w.writerows(rows)
    tmp.replace(path)


def save_seed_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+".tmp")
    with gzip.open(tmp,"wt",encoding="utf-8",compresslevel=6) as f:
        json.dump(doc,f,separators=(",",":"))
    tmp.replace(path)


def serializable_schedule(schedule: dict) -> dict:
    return {"method":schedule["method"],"placements":schedule["placements"],
            "batches":[{k:v for k,v in b.items() if k!="jobs"}|
                       {"jobs":[j.circuit_id for j in b["jobs"]]} for b in schedule["batches"]],
            "detail":schedule.get("detail",{})}


def records_for(queue, schedules, alpha, capacity, overhead, strict, case, seed, profile):
    rows=[]
    for schedule in schedules:
        replay=sp.validate_schedule(schedule,alpha,capacity,strict)
        assert replay["valid"]
        row={"case":case,"seed":seed,"n":len(queue),"profile":profile,
             "alpha":alpha,"alpha_mode":"strict_cap" if strict else "overshoot_crossing",
             "capacity_per_trap":capacity,"batch_overhead_us":overhead,
             **sp.summarize(schedule,replay,overhead)}
        rows.append(row)
    return rows


def original_f_candidates(queue,alpha,overhead,capacity,strict=False,include_p2=True):
    a=(sp.original_circpack_strict(queue,alpha,capacity) if strict else
       sp.original_circpack(queue,alpha,capacity))
    b=sp.lpt_schedule(queue,alpha,capacity,strict)
    adaptive=sp.batch_cost_p2(queue,alpha,overhead,capacity,strict,
                              adaptive_window=True,exact_tail=True)
    f=sp.batch_local_search(adaptive,alpha,overhead,capacity,max_moves=1,strict=strict)
    out=[a,b,f]
    if include_p2:
        out.insert(2,sp.legacy_p2(queue,alpha,capacity,strict))
    return out


def appendable_alpha_sweep():
    files={False:OUT/"alpha_overshoot_sweep.csv",True:OUT/"alpha_strict_cap_sweep.csv"}
    tables={strict:read_csv(path) for strict,path in files.items()}
    done={strict:{(r["case"],int(r["alpha"]),r["method"]) for r in rows}
          for strict,rows in tables.items()}
    for seed in SEEDS:
        trace_path=TRACE/f"alpha_seed_{seed}.json.gz"
        trace={"seed":seed,"config":{"N":NS,"profiles":PROFILES,"alpha":ALPHAS,
            "capacity_per_trap":10,"trap_count":2,"comm_cap":0,"CX_us":100},"cases":[]}
        changed={False:[],True:[]}
        for n in NS:
            for profile in PROFILES:
                case=f"alpha_s{seed}_n{n}_{profile}"
                queue=runner.circuit_queue(case,runner.make_holdout(seed,n,profile))
                qrecord={"case":case,"queue":[{"id":j.circuit_id,"name":j.name,"width":j.width,
                    "depth":j.depth,"cx":j.two_qubit_gates} for j in queue],"schedules":[]}
                for alpha in ALPHAS:
                    for strict in (False,True):
                        names=("A_circpack_strict_cap","B_gate_lpt_strict","P2_original_strict",
                               "F_batch_local_search_strict") if strict else (
                               "A_original_circpack","B_gate_lpt","P2_original_v1","F_batch_local_search")
                        if all((case,alpha,m) in done[strict] for m in names):continue
                        if strict and any(j.two_qubit_gates>alpha for j in queue):
                            missing=[m for m in names if (case,alpha,m) not in done[strict]]
                            for m in missing:
                                changed[True].append({"case":case,"seed":seed,"n":n,"profile":profile,
                                    "alpha":alpha,"alpha_mode":"strict_cap","method":m,
                                    "status":"infeasible_tenant_exceeds_alpha",
                                    "max_tenant_cx":max(j.two_qubit_gates for j in queue),
                                    "event_replay_valid":False})
                                done[True].add((case,alpha,m))
                            continue
                        schedules=original_f_candidates(queue,alpha,0,10,strict,True)
                        schedule_names=names
                        records=records_for(queue,schedules,alpha,10,0,strict,case,seed,profile)
                        for row in records:
                            if (case,alpha,row["method"]) not in done[strict]:
                                changed[strict].append(row);done[strict].add((case,alpha,row["method"]))
                        qrecord["schedules"].append({"alpha":alpha,"mode":"strict_cap" if strict else "overshoot_crossing",
                            "schedules":[serializable_schedule(s) for s in schedules]})
                if qrecord["schedules"]:trace["cases"].append(qrecord)
        for strict,path in files.items():
            if changed[strict]:tables[strict].extend(changed[strict]);write_csv(path,tables[strict])
        # Save every seed record; keeps the decisions used by the CSV auditable.
        if trace["cases"] or not trace_path.exists():save_seed_json(trace_path,trace)
        print(f"alpha checkpoint seed={seed} rows={sum(map(len,changed.values()))}",flush=True)
    return {strict:tables[strict] for strict in files}


def resumable_overhead_sweep():
    path=OUT/"overhead_sweep.csv"
    existing=read_csv(path)
    expected=30*3*2*len(OVERHEADS)*4
    # Existing all-candidate sweep (10 methods) is retained unchanged.
    if len(existing)>=expected:
        print(f"overhead scan preserved: {len(existing)} rows",flush=True);return existing
    # If a fresh checkout has no prior sweep, write a compact A/B/P2/F comparison.
    done={(r["case"],int(r["overhead_us"]),r["method"]) for r in existing}
    methods=("A_original_circpack","B_gate_lpt","P2_original_v1","F_batch_local_search")
    for seed in SEEDS:
        add=[]
        for n in (20,100,200):
            for profile in ("uniform","heterogeneous"):
                case=f"overhead_s{seed}_n{n}_{profile}"
                q=runner.circuit_queue(case,runner.make_holdout(seed,n,profile))
                for overhead in OVERHEADS:
                    schedules=original_f_candidates(q,170,overhead,10,False,True)
                    for s in schedules:
                        if (case,overhead,s["method"]) in done:continue
                        v=sp.validate_schedule(s,170,10)
                        add.append({"case":case,"seed":seed,"n":n,"profile":profile,
                            "overhead_us":overhead,**sp.summarize(s,v,overhead)})
                        done.add((case,overhead,s["method"]))
        if add:existing.extend(add);write_csv(path,existing)
        print(f"overhead checkpoint seed={seed} rows={len(add)}",flush=True)
    return existing


def resumable_exact_sweep():
    cmp_path=OUT/"joint_exact_comparison.csv"
    oracle_path=OUT/"joint_exact_oracle.csv"
    cmp_rows=read_csv(cmp_path);oracle_rows=read_csv(oracle_path)
    done={(r["case"],int(r["alpha"]),int(r["overhead_us"]),r["alpha_mode"],r["method"])
          for r in cmp_rows}
    oracle_done={(r["case"],int(r["alpha"]),int(r["overhead_us"]),r["alpha_mode"])
                 for r in oracle_rows}
    for seed in SEEDS:
        add_cmp=[];add_oracle=[];trace={"seed":seed,"cases":[]}
        for profile in PROFILES:
            case=f"exact_s{seed}_n8_{profile}"
            queue=runner.circuit_queue(case,runner.make_holdout(seed,8,profile))
            for alpha in ALPHAS:
                for overhead in (0,1000,10000):
                    for strict in (False,True):
                        mode="strict_cap" if strict else "overshoot_crossing"
                        key=(case,alpha,overhead,mode)
                        if key in oracle_done and all((case,alpha,overhead,mode,m) in done for m in (
                            "A_original_circpack" if not strict else "A_circpack_strict_cap",
                            "B_gate_lpt" if not strict else "B_gate_lpt_strict",
                            "F_batch_local_search" if not strict else "F_batch_local_search_strict",
                            "G_joint_exact" if not strict else "G_joint_exact_strict")):
                            continue
                        names=("A_circpack_strict_cap","B_gate_lpt_strict","P2_original_strict",
                               "F_batch_local_search_strict","G_joint_exact_strict") if strict else (
                               "A_original_circpack","B_gate_lpt","P2_original_v1",
                               "F_batch_local_search","G_joint_exact")
                        if strict and any(j.two_qubit_gates>alpha for j in queue):
                            maxcx=max(j.two_qubit_gates for j in queue)
                            for m in names:
                                if (case,alpha,overhead,mode,m) not in done:
                                    add_cmp.append({"case":case,"seed":seed,"profile":profile,"n":8,
                                        "alpha":alpha,"overhead_us":overhead,"alpha_mode":mode,
                                        "method":m,"status":"infeasible_tenant_exceeds_alpha",
                                        "max_tenant_cx":maxcx,"valid":False})
                                    done.add((case,alpha,overhead,mode,m))
                            if key not in oracle_done:
                                add_oracle.append({"case":case,"seed":seed,"profile":profile,"n":8,
                                    "alpha":alpha,"overhead_us":overhead,"alpha_mode":mode,
                                    "valid":False,"status":"infeasible_tenant_exceeds_alpha",
                                    "max_tenant_cx":maxcx})
                                oracle_done.add(key)
                            continue
                        a=sp.original_circpack_strict(queue,alpha,10) if strict else sp.original_circpack(queue,alpha,10)
                        b=sp.lpt_schedule(queue,alpha,10,strict)
                        p=sp.legacy_p2(queue,alpha,10,strict)
                        adaptive=sp.batch_cost_p2(queue,alpha,overhead,10,strict,
                                                  adaptive_window=True,exact_tail=True)
                        f=sp.batch_local_search(adaptive,alpha,overhead,10,1,strict)
                        oracle=sp.exact_joint(queue,alpha,overhead,10,strict,8)
                        schedules=[a,b,p,f,oracle]
                        exact_cost=sp.schedule_cost(oracle,overhead)
                        verdict=sp.validate_schedule(oracle,alpha,10,strict)
                        if key not in oracle_done:
                            add_oracle.append({"case":case,"seed":seed,"profile":profile,"n":8,
                                "alpha":alpha,"overhead_us":overhead,"alpha_mode":mode,
                                "exact_cost_us":exact_cost,
                                "gate_makespan_us":sum(x["service_bound_us"] for x in oracle["batches"]),
                                "batch_count":len(oracle["batches"]),"oracle_states":oracle["detail"]["states"],
                                "algorithm_cpu_s":oracle["algorithm_cpu_s"],"valid":verdict["valid"]})
                            oracle_done.add(key)
                        for s in schedules:
                            if (case,alpha,overhead,mode,s["method"]) in done:continue
                            v=sp.validate_schedule(s,alpha,10,strict)
                            cost=sp.schedule_cost(s,overhead)
                            add_cmp.append({"case":case,"seed":seed,"profile":profile,"n":8,
                                "alpha":alpha,"overhead_us":overhead,"alpha_mode":mode,
                                "method":s["method"],"cost_us":cost,"batch_count":len(s["batches"]),
                                "gap_to_joint_exact_percent":100*(cost-exact_cost)/max(1,exact_cost),
                                "algorithm_cpu_s":s["algorithm_cpu_s"],"valid":v["valid"]})
                            done.add((case,alpha,overhead,mode,s["method"]))
                        trace["cases"].append({"case":case,"alpha":alpha,"overhead_us":overhead,
                            "alpha_mode":mode,"queue":[{"id":j.circuit_id,"name":j.name,
                                "width":j.width,"depth":j.depth,"cx":j.two_qubit_gates} for j in queue],
                            "schedules":[serializable_schedule(s) for s in schedules]})
        if add_cmp:cmp_rows.extend(add_cmp);write_csv(cmp_path,cmp_rows)
        if add_oracle:oracle_rows.extend(add_oracle);write_csv(oracle_path,oracle_rows)
        if trace["cases"]:save_seed_json(TRACE/f"oracle_seed_{seed}.json.gz",trace)
        print(f"oracle checkpoint seed={seed} rows={len(add_cmp)}",flush=True)
    return cmp_rows,oracle_rows


def resumable_capacity8_sweep():
    path=OUT/"capacity8_sweep.csv";rows=read_csv(path)
    done={(r["case"],r["method"]) for r in rows}
    for seed in SEEDS:
        add=[];trace={"seed":seed,"cases":[]}
        for n in NS:
            for profile in PROFILES:
                case=f"capacity8_s{seed}_n{n}_{profile}"
                queue=runner.circuit_queue(case,runner.make_holdout(seed,n,profile,capacity=8))
                schedules=[sp.original_circpack(queue,170,8),sp.lpt_schedule(queue,170,8),
                    sp.legacy_p2(queue,170,8),
                    sp.batch_local_search(sp.batch_cost_p2(queue,170,0,8,adaptive_window=True,
                        exact_tail=True),170,0,8,max_moves=1)]
                for s in schedules:
                    key=(case,s["method"])
                    if key in done:continue
                    v=sp.validate_schedule(s,170,8)
                    add.append({"case":case,"seed":seed,"n":n,"profile":profile,
                        "capacity_per_trap":8,"trap_count":2,**sp.summarize(s,v,0)})
                    done.add(key)
                trace["cases"].append({"case":case,"queue":[{"id":j.circuit_id,"name":j.name,
                    "width":j.width,"depth":j.depth,"cx":j.two_qubit_gates} for j in queue],
                    "schedules":[serializable_schedule(s) for s in schedules]})
        if add:rows.extend(add);write_csv(path,rows)
        if trace["cases"]:save_seed_json(TRACE/f"capacity8_seed_{seed}.json.gz",trace)
        print(f"capacity8 checkpoint seed={seed} rows={len(add)}",flush=True)
    return rows


def main():
    OUT.mkdir(parents=True,exist_ok=True);TRACE.mkdir(parents=True,exist_ok=True)
    started=time.time()
    resumable_overhead_sweep()
    alpha=appendable_alpha_sweep()
    exact,oracle=resumable_exact_sweep()
    capacity=resumable_capacity8_sweep()
    # The 2x8 workload has width<=8; execute the existing MTS adapter on a
    # stratified N=20 sample with the same comm_cap=0 and the compiler's FM model.
    # Redirect the imported pilot adapter before it writes traces/relative paths;
    # this keeps every artifact inside the v2 experiment directory.
    runner.old_runner.OUT=OUT
    mts8=runner.run_mts_capacity8()
    runner.write_csv(OUT/"mts_capacity8_validation.csv",mts8)
    meta={"run_mode":"resumable_remaining","seeds":list(SEEDS),"N":list(NS),
        "profiles":list(PROFILES),"alpha":list(ALPHAS),"overhead_us":list(OVERHEADS),
        "hardware":{"traps":2,"capacity_per_trap":10,"comm_cap":0,"local_CX_us":100},
        "strict_infeasible_rows_are_marked":True,
        "method_scope":"paper baseline A, F proposal, with LPT/P2 auxiliary and exact oracle where N=8",
        "capacity_topologies":"2x8 and the primary 2x10; code/resource model fixes two traps",
        "elapsed_wall_s":time.time()-started}
    (OUT/"remaining_metadata.json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    print(json.dumps({"alpha_rows":{str(k):len(v) for k,v in alpha.items()},
        "oracle_comparison_rows":len(exact),"oracle_rows":len(oracle),
        "capacity_rows":len(capacity),"mts_capacity8_rows":len(mts8),
        "elapsed_wall_s":meta["elapsed_wall_s"]},indent=2),flush=True)


if __name__=="__main__":main()
