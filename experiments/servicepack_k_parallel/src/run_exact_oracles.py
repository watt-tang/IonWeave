#!/usr/bin/env python3
"""Small real-workload exact oracles and heuristic optimality-gap checks."""
from __future__ import annotations
import csv,copy,json,sys,time
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE/"src"))
from common import CAPACITY,ALPHA,load_cases,cx_count
from exact_oracle import exact_joint_oracle,exact_trap_schedule
from k_schedulers import (KCostOracle,alpha_groups_in_queue_order,assign_groups,
    crossing_order,fast_f_k,greedy_split,improve_assignment,make_k_lpt_groups,
    make_schedule,refine_adjacent,validate_schedule)

OUT=HERE/"results"

def choose_subcase(case,n):
    ordered=sorted(case["queue"],key=lambda j:(int(j["cx"]),j["name"],j["id"]))
    selected=[];seen=set()
    for j in ordered:
        if j["name"] not in seen:
            selected.append(j);seen.add(j["name"])
            if len(selected)==n:break
    if len(selected)<n:
        selected_ids={j["id"] for j in selected}
        for j in ordered:
            if j["id"] not in selected_ids:
                selected.append(j);selected_ids.add(j["id"])
                if len(selected)==n:break
    selected_ids={j["id"] for j in selected}
    # Preserve the source queue's original circuit order in the subproblem.
    queue=[j for j in case["queue"] if j["id"] in selected_ids]
    sub=copy.copy(case);sub["queue"]=queue
    sub["job_by_id"]={j["id"]:j for j in queue}
    sub["catalog_by_id"]={j["id"]:case["catalog_by_id"][j["id"]] for j in queue}
    return sub


def choose_queue_prefix(case,n):
    """Use an arrival-order prefix so the exact case crosses alpha naturally."""
    queue=list(case["queue"][:n])
    assert len(queue)==n
    sub=copy.copy(case);sub["queue"]=queue
    sub["job_by_id"]={j["id"]:j for j in queue}
    sub["catalog_by_id"]={j["id"]:case["catalog_by_id"][j["id"]] for j in queue}
    return sub


def choose_alpha_crossing_mix(case, names):
    """Choose named real tenants from a frozen queue, preserving their IDs."""
    remaining = list(case["queue"])
    selected = []
    for name in names:
        idx = next((i for i, job in enumerate(remaining) if job["name"] == name), None)
        if idx is None:
            raise ValueError(f"frozen source queue lacks required benchmark {name}")
        selected.append(remaining.pop(idx))
    sub = copy.copy(case)
    sub["queue"] = selected
    sub["job_by_id"] = {j["id"]: j for j in selected}
    sub["catalog_by_id"] = {j["id"]: case["catalog_by_id"][j["id"]] for j in selected}
    return sub


def original_circpack_groups(case):
    order=list(case["queue"])
    order=sorted(order,key=lambda j:-int(j["width"]))
    groups=[];assns=[];current=[];assignment={};gates=0
    skyline=[[0]*CAPACITY for _ in range(2)]
    for pos,job in enumerate(order):
        width=int(job["width"]);depth=int(job["depth"]);jid=job["id"]
        choices=[(max(skyline[t][q:q+width]),t,q)
                 for t in (0,1) for q in range(CAPACITY-width+1)]
        layer,trap,qstart=min(choices)
        for q in range(qstart,qstart+width):skyline[trap][q]=layer+depth
        current.append(jid);assignment[jid]=trap;gates+=int(job["cx"])
        if gates>=ALPHA and pos<len(order)-1:
            groups.append(current);assns.append(assignment)
            current=[];assignment={};gates=0;skyline=[[0]*CAPACITY for _ in range(2)]
    if current:groups.append(current);assns.append(assignment)
    return groups,assns


def eval_schedule_exact(schedule,case,k,time_limit_s):
    total=0;records=[];statuses=[]
    for bi,b in enumerate(schedule["batches"]):
        ids=b["jobs"];assignment={p["circuit_id"]:int(p["trap"]) for p in b["placements"]}
        trap_values=[];gate_events=[]
        for trap in (0,1):
            subset=[jid for jid in ids if assignment[jid]==trap]
            exact=exact_trap_schedule(subset,case,k,time_limit_s,trap=trap)
            statuses.append(exact["status"])
            trap_values.append(exact["makespan_us"])
            gate_events.extend(exact.get("gate_schedule",[]))
        if any(x is None for x in trap_values):
            records.append({"batch":bi,"jobs":ids,"trap0_exact_us":trap_values[0],
                            "trap1_exact_us":trap_values[1],"batch_exact_us":None,
                            "gate_schedule":gate_events})
            return None,records,statuses
        batch_ms=max(trap_values);total+=batch_ms
        records.append({"batch":bi,"jobs":ids,"trap0_exact_us":trap_values[0],
                        "trap1_exact_us":trap_values[1],"batch_exact_us":batch_ms,
                        "gate_schedule":gate_events})
    return total,records,statuses


def make_heuristic_schedules(case,k):
    oracle=KCostOracle(case)
    started=time.process_time()
    b0g,b0a=original_circpack_groups(case)
    b0=make_schedule("B0-K",b0g,b0a,case,time.process_time()-started,
                     {"source":"local CircPack width-first Skyline on subqueue"})
    started=time.process_time()
    b1a=[]
    for ids in b0g:
        initial=greedy_split(ids,case,k,oracle)
        assn,_=improve_assignment(ids,case,k,oracle,initial,exact_limit=8,rounds=3)
        b1a.append(assn)
    b1=make_schedule("B1-K",b0g,b1a,case,time.process_time()-started,
                     {"fixed_batch_membership":True})
    started=time.process_time()
    b2g=make_k_lpt_groups(case,k,oracle);b2a,_=assign_groups(b2g,case,k,oracle,local=False)
    b2=make_schedule("B2-K",b2g,b2a,case,time.process_time()-started,{"K-aware LPT":True})
    started=time.process_time()
    b3g,_=refine_adjacent(b2g,case,k,oracle,move_budget=2);b3a,_=assign_groups(b3g,case,k,oracle,local=True)
    b3=make_schedule("B3-K",b3g,b3a,case,time.process_time()-started,
                     {"K-aware LPT+boundary local search":True})
    a1=fast_f_k(case,k,candidate_budget=8)
    started=time.process_time()
    a2g,_=refine_adjacent([b["jobs"] for b in a1["batches"]],case,k,oracle,move_budget=2)
    a2a,_=assign_groups(a2g,case,k,oracle,local=True)
    a2=make_schedule("A2-K",a2g,a2a,case,
        float(a1.get("algorithm_cpu_s",0))+time.process_time()-started,
        {"A1-K+boundary relocation/swap":True})
    for s in (b0,b1,b2,b3,a1,a2):validate_schedule(case,s)
    return {"B0-K":b0,"B1-K":b1,"B2-K":b2,"B3-K":b3,"A1-K":a1,"A2-K":a2}


def main():
    cases=load_cases();by={c["case"]:c for c in cases}
    config=[("holdout_s70001_n20_uniform",4,[1,2,3,4],"distinct_small_circuits"),
            ("holdout_s70001_n50_heterogeneous",6,[2,4],"distinct_small_circuits"),
            ("paper_small_s90001_n20",8,[2,4],"distinct_small_circuits"),
            ("holdout_s70001_n20_uniform",8,[2,4],"named_mix_forced_multibatch")]
    results=[];batch_results=[];subcase_rows=[];event_rows=[]
    time_limit=5.0
    for caseid,n,ks,selection_rule in config:
        if selection_rule=="named_mix_forced_multibatch":
            names=["adder_n10","adder_n10","adder_n10","4gt13_92",
                   "3_17_13","mod5mils_65","adder_n4","fredkin_n3"]
            sub=choose_alpha_crossing_mix(by[caseid],names)
            if sum(int(j["cx"]) for j in sub["queue"]) < ALPHA:
                raise AssertionError("alpha-crossing mix does not reach cutoff")
            if sum(int(j["cx"]) for j in sub["queue"]) - max(int(j["cx"]) for j in sub["queue"]) < ALPHA:
                raise AssertionError("mix can fit in a single terminal batch; expected forced multi-batch")
        else:
            sub=choose_subcase(by[caseid],n)
        subcase_rows.append({"source_case":caseid,"subproblem_tenants":n,
            "selection_rule":selection_rule,"total_cx":sum(int(j["cx"]) for j in sub["queue"]),
            "jobs_json":json.dumps([{"id":j["id"],"name":j["name"],"cx":j["cx"],"width":j["width"]} for j in sub["queue"]])})
        for k in ks:
            started=time.process_time()
            oracle=exact_joint_oracle(sub,[j["id"] for j in sub["queue"]],k,time_limit)
            if oracle["status"]!="OPTIMAL":
                results.append({"source_case":caseid,"n":n,"k":k,"status":oracle["status"],
                    "failed_subset":json.dumps(oracle.get("failed_subset",[])),
                    "oracle_ms":"","milp_cpu_s":oracle.get("solver_cpu_s",""),
                    "oracle_cpu_s":oracle.get("oracle_cpu_s","")})
                continue
            oracle_ms=oracle["makespan_us"]
            schedules=make_heuristic_schedules(sub,k)
            exact_sched={}
            for method,schedule in schedules.items():
                ms,records,statuses=eval_schedule_exact(schedule,sub,k,time_limit)
                exact_sched[method]=(ms,all(s=="OPTIMAL" for s in statuses))
                for rec in records:
                    for event in rec["gate_schedule"]:
                        event_rows.append({"source_case":caseid,"n":n,"k":k,"method":method,
                                           "batch":rec["batch"],**event})
                list_ms=0
                for b in schedule["batches"]:
                    ids=b["jobs"];assn={p["circuit_id"]:int(p["trap"]) for p in b["placements"]}
                    from common import build_batch_graph,list_schedule
                    nodes,_=build_batch_graph(ids,assn,sub)
                    list_ms+=list_schedule(nodes,k,keep_events=False)["makespan_us"]
                results.append({"source_case":caseid,"n":n,"k":k,"method":method,
                    "status":"OPTIMAL" if ms is not None and exact_sched[method][1] else "NOT_PROVEN",
                    "list_scheduler_ms":list_ms,
                    "exact_gate_schedule_ms":ms,"oracle_ms":oracle_ms,
                    "gap_vs_joint_oracle_percent":100*(ms-oracle_ms)/oracle_ms if ms is not None and oracle_ms else "",
                    "exact_replay_proven":exact_sched[method][1],
                    "batch_count":len(schedule["batches"]),
                    "scheduling_cpu_ms":1000*float(schedule.get("algorithm_cpu_s",0))})
                for row in records:
                    batch_results.append({"source_case":caseid,"n":n,"k":k,"method":method,
                        **{key:value for key,value in row.items() if key!="gate_schedule"},
                        "gate_schedule_json":json.dumps(row.get("gate_schedule",[]),separators=(",",":"))})
            for b in oracle["batches"]:
                batch_results.append({"source_case":caseid,"n":n,"k":k,"method":"JOINT-OPT",
                    "batch":len([r for r in batch_results if r["source_case"]==caseid and r["k"]==k and r["method"]=="JOINT-OPT"]),
                    "jobs":b["jobs"],"trap0_exact_us":b["trap0_exact_us"],"trap1_exact_us":b["trap1_exact_us"],
                    "batch_exact_us":b["makespan_us"],"trap_assignment_json":json.dumps(b["assignment"],sort_keys=True),
                    "gate_schedule_json":json.dumps(b["gate_schedule"],separators=(",",":"))})
                oracle_batch=len([r for r in batch_results if r["source_case"]==caseid and r["k"]==k and r["method"]=="JOINT-OPT"])-1
                for event in b["gate_schedule"]:
                    event_rows.append({"source_case":caseid,"n":n,"k":k,"method":"JOINT-OPT",
                                       "batch":oracle_batch,**event})
            results.append({"source_case":caseid,"n":n,"k":k,"method":"JOINT-OPT",
                "status":"OPTIMAL","list_scheduler_ms":"","exact_gate_schedule_ms":oracle_ms,
                "oracle_ms":oracle_ms,"gap_vs_joint_oracle_percent":0.0,
                "exact_replay_proven":True,"batch_count":len(oracle["batches"]),
                "scheduling_cpu_ms":1000*oracle["oracle_cpu_s"],
                "oracle_cpu_s":oracle["oracle_cpu_s"],
                "milp_cpu_s":oracle["milp_cpu_s"],
                "trap_subset_solve_count":oracle["trap_subset_solve_count"],
                "mip_run_count":oracle["mip_run_count"]})
            print(f"oracle {caseid} n={n} K={k}: {oracle_ms} us; {oracle['trap_subset_solve_count']} subset costs, {oracle['mip_run_count']} MILP runs",flush=True)
    with (OUT/"oracle_results.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in results for k in r)))
        w.writeheader();w.writerows(results)
    with (OUT/"oracle_batch_records.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in batch_results for k in r)))
        w.writeheader();w.writerows(batch_results)
    with (OUT/"oracle_subproblems.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in subcase_rows for k in r)))
        w.writeheader();w.writerows(subcase_rows)
    with (OUT/"oracle_gate_events.jsonl").open("w",encoding="utf-8") as f:
        for row in event_rows:f.write(json.dumps(row,separators=(",",":"))+"\n")
    print(json.dumps({"records":len(results),"all_status_optimal":all(r["status"]=="OPTIMAL" for r in results)},indent=2))

if __name__=="__main__":main()
