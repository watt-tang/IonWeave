#!/usr/bin/env python3
"""Idempotently materialize the two-candidate LPT-guarded policy from raw runs.

Normal runs produce J directly. This post-processor also supports staged runs
where the primary/sensitivity sweeps were started before J was added: J is the
minimum-cost existing F (adaptive P2 plus one local move) or LPT schedule.
"""
import csv
import gzip
import json
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OUT=HERE/"results"
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/"experiments"/"pccs_gonogo"));sys.path.insert(0,str(HERE))
import run_experiment as runner


def read_csv(name):
    with (OUT/name).open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))


def write_csv(name,rows):
    if not rows:return
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with (OUT/name).open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=keys,extrasaction="ignore");w.writeheader();w.writerows(rows)


def source_winner(rows, cost_key, lpt_name="B_gate_lpt", f_name="F_batch_local_search"):
    pair={r["method"]:r for r in rows if cost_key in r and r.get(cost_key) not in (None,"")}
    if lpt_name not in pair or f_name not in pair:return None
    # Stable tie handling selects the cheaper-to-compute LPT plan.
    return min((pair[lpt_name],pair[f_name]),key=lambda r:(float(r[cost_key]),
        int(r.get("batch_count",r.get("batch_count",1))),r["method"]))


def augment_primary():
    rows=read_csv("primary_results.csv")
    if any(r["method"]=="J_guarded_adaptive_p2" for r in rows):return
    with gzip.open(OUT/"workloads_and_schedules.json.gz","rt",encoding="utf-8") as f:doc=json.load(f)
    table={}
    for r in rows:table.setdefault(r["case"],{})[r["method"]]=r
    add=[]
    for case in doc["cases"]:
        schedules=case["schedules"]
        chosen=source_winner([table[case["case"]][m] for m in ("B_gate_lpt","F_batch_local_search")],"total_cost_us")
        if chosen is None:continue
        key=chosen["method"]
        raw=dict(schedules[key]);raw["method"]="J_guarded_adaptive_p2"
        lpt_cost=float(table[case["case"]]["B_gate_lpt"]["total_cost_us"])
        f_cost=float(table[case["case"]]["F_batch_local_search"]["total_cost_us"])
        raw["detail"]={"selected_candidate":key,"lpt_cost_us":lpt_cost,"adaptive_cost_us":f_cost,
                       "policy":"min cost of LPT and adaptive-window residual exact plus one adjacent-batch local move"}
        schedules["J_guarded_adaptive_p2"]=raw
        queue={j["id"]:runner.Circuit(j["id"],j["name"],Path(""),int(j["width"]),int(j["depth"]),int(j["cx"]))
               for j in case["queue"]}
        logical_layers=sum(int(b.get("logical_makespan_layers",0)) for b in raw["batches"])
        logical_area=sum(int(p["width"])*int(p["depth"]) for p in raw["placements"])
        schedule={"method":raw["method"],"placements":raw["placements"],
                  "batches":[{**b,"jobs":[queue[jid] for jid in b["jobs"]]} for b in raw["batches"]],
                  "cutoff_count":max(0,len(raw["batches"])-1),"algorithm_cpu_s":0.0,
                  "logical_makespan_layers":logical_layers,
                  "logical_utilization_percent":100*logical_area/max(1,2*10*logical_layers)}
        validation=runner.sp.validate_schedule(schedule,170,10)
        summary=runner.sp.summarize(schedule,validation,0)
        row={**summary,"case":case["case"],"seed":table[case["case"]][key].get("seed",""),
            "n":len(queue),"profile":case["meta"].get("profile",case["meta"].get("kind","")),
            "alpha":170,"alpha_mode":"overshoot_crossing","batch_overhead_us":0,
            "capacity_per_trap":10,"exact_joint_gap_percent":table[case["case"]][key].get("exact_joint_gap_percent","")}
        row["algorithm_cpu_s"]=float(table[case["case"]]["B_gate_lpt"]["algorithm_cpu_s"])+float(table[case["case"]]["F_batch_local_search"]["algorithm_cpu_s"])
        row["detail"]=json.dumps(raw["detail"],sort_keys=True)
        add.append(row)
    rows.extend(add);write_csv("primary_results.csv",rows)
    with gzip.open(OUT/"workloads_and_schedules.json.gz","wt",encoding="utf-8") as f:
        json.dump(doc,f,separators=(",",":"))
    write_csv("primary_aggregate.csv",runner.aggregate([{**r,"n":int(r["n"])} for r in rows]))


def augment_pair_file(filename, grouping, lpt_name="B_gate_lpt", f_name="F_batch_local_search", cost_key="total_cost_us"):
    rows=read_csv(filename)
    if not rows:return
    groups={}
    for r in rows:groups.setdefault(tuple(r[k] for k in grouping),[]).append(r)
    add=[]
    existing={(tuple(r[k] for k in grouping),r["method"]) for r in rows}
    for group_key,items in groups.items():
        strict_mode=any(r.get("alpha_mode")=="strict_cap" for r in items)
        src_lpt="B_gate_lpt_strict" if strict_mode else lpt_name
        src_f="F_batch_local_search_strict" if strict_mode else f_name
        method="J_guarded_adaptive_p2_strict" if strict_mode else "J_guarded_adaptive_p2"
        if (group_key,method) in existing:continue
        winner=source_winner(items,cost_key,src_lpt,src_f)
        if winner is None:continue
        row=dict(winner)
        row["method"]=method
        row["algorithm_cpu_s"]=float(next(x for x in items if x["method"]==src_lpt)["algorithm_cpu_s"])+float(next(x for x in items if x["method"]==src_f)["algorithm_cpu_s"])
        add.append(row)
        existing.add((group_key,method))
    write_csv(filename,rows+add)


def add_gate_zone_utilization(filename):
    if not (OUT/filename).exists():return
    rows=read_csv(filename)
    if not rows or "total_cx" not in rows[0]:return
    for r in rows:
        cost=float(r.get("total_cost_us",0) or 0)
        gates=float(r.get("total_cx",0) or 0)
        r["gate_zone_utilization_percent"]=100*gates*100/max(1,2*cost)
    write_csv(filename,rows)


def main():
    augment_primary()
    if (OUT/"overhead_sweep.csv").exists():
        augment_pair_file("overhead_sweep.csv",("case","overhead_us"))
    if (OUT/"alpha_overshoot_sweep.csv").exists():
        augment_pair_file("alpha_overshoot_sweep.csv",("case","alpha","alpha_mode"))
    if (OUT/"alpha_strict_cap_sweep.csv").exists():
        augment_pair_file("alpha_strict_cap_sweep.csv",("case","alpha","alpha_mode"))
    if (OUT/"capacity8_sweep.csv").exists():
        augment_pair_file("capacity8_sweep.csv",("case",))
    if (OUT/"joint_exact_comparison.csv").exists():
        augment_pair_file("joint_exact_comparison.csv",("case","alpha","overhead_us","alpha_mode"),cost_key="cost_us")
    if (OUT/"mts_capacity8_validation.csv").exists():
        rows=read_csv("mts_capacity8_validation.csv")
        if not any(r["method"]=="J_guarded_adaptive_p2" for r in rows):
            pairs={r["method"]:r for r in rows}
            selected=min((pairs["B_gate_lpt"],pairs["F_batch_local_search"]),
                         key=lambda r:(int(r["physical_makespan_us"]),r["method"]))
            rows.append({**selected,"method":"J_guarded_adaptive_p2",
                         "selection":"minimum MTS makespan of existing LPT/F traces"})
            write_csv("mts_capacity8_validation.csv",rows)
    for filename in ("primary_results.csv","overhead_sweep.csv","alpha_overshoot_sweep.csv",
                     "alpha_strict_cap_sweep.csv","capacity8_sweep.csv"):
        add_gate_zone_utilization(filename)
    if (OUT/"primary_results.csv").exists():
        write_csv("primary_aggregate.csv",runner.aggregate(read_csv("primary_results.csv")))


if __name__=="__main__":main()
