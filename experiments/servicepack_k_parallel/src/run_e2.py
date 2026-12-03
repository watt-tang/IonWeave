#!/usr/bin/env python3
"""E2/E3 queue runner for K-aware methods on frozen workloads."""
from __future__ import annotations
import argparse, csv, gzip, json, statistics, sys, time
from collections import defaultdict
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE/"src"))
from common import (RESULTS, TAU_US, build_batch_graph, cx_count, load_cases,
                    impose_tenant_barriers, list_schedule, validate_batch_events)
from k_schedulers import build_k_methods, validate_schedule

METHODS=("B0-K","B1-K","B2-K","B3-K","Legacy-Gate-LPT","Legacy-Fast-F","A1-K","A2-K")

def write_csv(path, rows):
    rows=list(rows)
    with path.open("w",newline="",encoding="utf-8") as f:
        if rows:
            w=csv.DictWriter(f,fieldnames=list(rows[0]))
            w.writeheader();w.writerows(rows)

def frozen_one(case, method):
    return case["schedules"][method]

def evaluate_schedule(case, method, schedule, k, case_index, trace_writer, trace_limit=8):
    total_ms=0; total_gates=0; lower_sum=0; work_sum=0; cp_sum=0
    no_interleave_total=0
    idle=defaultdict(int); peak={0:0,1:0}; parallel_area={0:0,1:0}
    max_gap=0; batch_rows=[]; validation=[]
    for bi,batch in enumerate(schedule["batches"]):
        ids=list(batch["jobs"])
        nodes,placements=build_batch_graph(ids,None,case,placements_override=batch["placements"],batch_id=bi)
        result=list_schedule(nodes,k,keep_events=True)
        check=validate_batch_events(nodes,placements,result["events"],k)
        assert check["makespan_us"]==result["makespan_us"]
        expected=cx_count(case,ids)
        assert len(nodes)==expected==int(batch.get("gate_total",expected))
        total_ms+=result["makespan_us"];total_gates+=len(nodes)
        no_interleave_ms=""
        if method in ("B1-K","A1-K","A2-K"):
            serial_nodes=impose_tenant_barriers(nodes,placements)
            serial_result=list_schedule(serial_nodes,k,keep_events=True)
            validate_batch_events(serial_nodes,placements,serial_result["events"],k)
            no_interleave_ms=serial_result["makespan_us"]
            no_interleave_total+=no_interleave_ms
        lower_sum+=result["lower_bound_us"];work_sum+=result["work_lb_us"];cp_sum+=result["critical_path_lb_us"]
        max_gap=max(max_gap,result["optimality_gap_percent"])
        for trap in (0,1):
            peak[trap]=max(peak[trap],result["peak_by_trap"][str(trap)])
            parallel_area[trap]+=TAU_US*sum(n["trap"]==trap for n in nodes)
            for reason,value in result["idle_reason_slots_us"][str(trap)].items():
                idle[f"trap{trap}:{reason}"]+=int(value)
        if case_index<trace_limit:
            for e in result["events"]:
                trace_writer.writerow({"case":case["case"],"method":method,"k":k,"batch":bi,
                    "event_id":e["id"],"tenant":e["tenant"],"trap":e["trap"],
                    "ions_json":json.dumps(e["ions"],separators=(",",":")),
                    "start_us":e["start_us"],"end_us":e["end_us"],"duration_us":e["duration_us"],
                    "depends_json":json.dumps(e["depends"],separators=(",",":")),
                    "remaining_cp_us":e["remaining_cp_us"]})
        bcx=[sum(int(case["job_by_id"][jid]["cx"]) for jid in ids
                 if int(next(p["trap"] for p in batch["placements"] if p["circuit_id"]==jid))==t)
             for t in (0,1)]
        batch_rows.append({"batch":bi,"members_json":json.dumps(ids),"gate_total":expected,
            "trap0_cx":bcx[0],"trap1_cx":bcx[1],"makespan_us":result["makespan_us"],
            "work_lb_us":result["work_lb_us"],"critical_path_lb_us":result["critical_path_lb_us"],
            "lower_bound_us":result["lower_bound_us"],"gap_percent":result["optimality_gap_percent"],
            "trap0_peak":peak[0],"trap1_peak":peak[1],
            "idle_reason_slots_us_json":json.dumps(result["idle_reason_slots_us"],sort_keys=True),
            "cutoff_after":bi<len(schedule["batches"])-1,
            "same_placement_no_tenant_interleave_makespan_us":no_interleave_ms})
        validation.append({"batch":bi,"valid":True,"cx_events":expected,
                           "makespan_us":result["makespan_us"]})
    assert total_gates==sum(int(j["cx"]) for j in case["queue"])
    queue_row={"case":case["case"],"family":case["family"],"seed":case["seed"],
        "n":case["n"],"profile":case["profile"],"method":method,"k":k,
        "makespan_us":total_ms,"batch_count":len(schedule["batches"]),
        "cutoff_count":max(0,len(schedule["batches"])-1),"cx_count":total_gates,
        "logical_makespan_layers":schedule.get("logical_makespan_layers",""),
        "slot_utilization_percent":100*total_gates*TAU_US/(2*k*total_ms) if total_ms else 0,
        "avg_parallelism_trap0":parallel_area[0]/total_ms if total_ms else 0,
        "avg_parallelism_trap1":parallel_area[1]/total_ms if total_ms else 0,
        "peak_trap0":peak[0],"peak_trap1":peak[1],
        "summed_batch_lower_bound_us":lower_sum,"summed_work_lb_us":work_sum,
        "summed_critical_path_lb_us":cp_sum,"max_batch_gap_percent":max_gap,
        "same_placement_no_tenant_interleave_makespan_us":no_interleave_total if method in ("B1-K","A1-K","A2-K") else "",
        "estimated_interleave_saving_us":no_interleave_total-total_ms if method in ("B1-K","A1-K","A2-K") else "",
        "algorithm_cpu_ms":1000*float(schedule.get("algorithm_cpu_s",0)),
        "valid":True}
    return queue_row,batch_rows,validation

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--case",action="append",default=[])
    ap.add_argument("--manifest",default="",help="JSON file containing a fixed stratified list of case IDs")
    ap.add_argument("--k",type=int,action="append",default=[])
    ap.add_argument("--trace-sample-cases",type=int,default=8)
    args=ap.parse_args()
    RESULTS.mkdir(parents=True,exist_ok=True)
    cases=load_cases()
    if args.case and args.manifest:
        ap.error("use either --case or --manifest")
    wanted=set(args.case)
    if args.manifest:
        data=json.loads(Path(args.manifest).read_text(encoding="utf-8"))
        wanted=set(data["case_ids"] if isinstance(data,dict) else data)
    if wanted:
        cases=[c for c in cases if c["case"] in wanted]
        assert {c["case"] for c in cases}==wanted
    kvals=args.k or [1,2,3,4]
    queue_rows=[];batch_rows=[];placement_rows=[];validation_rows=[];diagnostics=[]
    ep=RESULTS/"e2_event_traces_sample.csv.gz"
    with gzip.open(ep,"wt",encoding="utf-8",newline="",compresslevel=5) as f:
        writer=csv.DictWriter(f,fieldnames=["case","method","k","batch","event_id","tenant","trap",
            "ions_json","start_us","end_us","duration_us","depends_json","remaining_cp_us"])
        writer.writeheader()
        for ci,case in enumerate(cases):
            for k in kvals:
                if k==1:
                    schedules={
                        "B0-K":frozen_one(case,"B0_CircPack"),
                        "B1-K":frozen_one(case,"B1_CircPack_OptTrap"),
                        "B2-K":frozen_one(case,"B2b_GateLPT_Cutoff"),
                        "B3-K":frozen_one(case,"B2b_GateLPT_Cutoff"),
                        "Legacy-Gate-LPT":frozen_one(case,"B2b_GateLPT_Cutoff"),
                        "Legacy-Fast-F":frozen_one(case,"A2_FastF_Full"),
                        "A1-K":frozen_one(case,"A1_FastF_NoRefine"),
                        "A2-K":frozen_one(case,"A2_FastF_Full"),
                    }
                    cpu={m:0.0 for m in schedules}
                    validate_schedule(case,schedules["B0-K"])
                else:
                    started=time.process_time()
                    schedules=build_k_methods(case,k)
                    diagnostics.append({"case":case["case"],"k":k,**schedules.pop("_diagnostics")})
                    for method in METHODS:
                        validate_schedule(case,schedules[method])
                    cpu={m:float(schedules[m].get("algorithm_cpu_s",0)) for m in schedules}
                    # K-aware scheduler construction is recorded both in each method and in this wall CPU field.
                    diagnostics[-1]["total_method_cpu_ms"]={m:1000*cpu[m] for m in cpu}
                    diagnostics[-1]["method_details"]={m:schedules[m].get("detail",{}) for m in schedules}
                for method in METHODS:
                    schedule=schedules[method]
                    for bi,batch in enumerate(schedule["batches"]):
                        for p in batch["placements"]:
                            placement_rows.append({"case":case["case"],"family":case["family"],
                                "seed":case["seed"],"n":case["n"],"profile":case["profile"],
                                "method":method,"k":k,"batch":bi,"circuit_id":p["circuit_id"],
                                "trap":p["trap"],"qubit_start":p["qubit_start"],
                                "mapping_json":json.dumps(p["mapping"],separators=(",",":")),
                                "local_start_layer":p["local_start_layer"],
                                "local_end_layer":p["local_end_layer"],"width":p["width"],
                                "depth":p["depth"],"cx_count":p["two_qubit_gates"]})
                    q,b,v=evaluate_schedule(case,method,schedule,k,ci,writer,args.trace_sample_cases)
                    q["algorithm_cpu_ms"]=1000*cpu.get(method,0)
                    queue_rows.append(q)
                    for row in b:batch_rows.append({"case":case["case"],"family":case["family"],
                        "seed":case["seed"],"n":case["n"],"profile":case["profile"],
                        "method":method,"k":k,**row})
                    for row in v:validation_rows.append({"case":case["case"],"method":method,"k":k,**row})
            if (ci+1)%5==0:print(f"completed {ci+1}/{len(cases)} frozen queues",flush=True)
    write_csv(RESULTS/"e2_queue_metrics.csv",queue_rows)
    write_csv(RESULTS/"e2_batch_records.csv",batch_rows)
    write_csv(RESULTS/"e2_placements.csv",placement_rows)
    write_csv(RESULTS/"e2_validation.csv",validation_rows)
    (RESULTS/"e2_search_diagnostics.json").write_text(json.dumps(diagnostics,indent=2),encoding="utf-8")
    summary={"queues":len(cases),"k_values":kvals,"methods":list(METHODS),
        "queue_rows":len(queue_rows),"batch_rows":len(batch_rows),
        "all_valid":all(x["valid"] for x in validation_rows),
        "event_trace_cases":min(args.trace_sample_cases,len(cases)),
        "event_trace_path":str(ep),"compatibility_k1":True}
    (RESULTS/"e2_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))

if __name__=="__main__":main()
