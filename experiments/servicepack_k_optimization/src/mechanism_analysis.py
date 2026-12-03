#!/usr/bin/env python3
"""Re-evaluate frozen E2 B3/A2 placements for interleaving and complementarity."""
from __future__ import annotations
import csv,gzip,json,math,sys
from collections import defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
KDIR=ROOT/"experiments/servicepack_k_parallel"
sys.path.insert(0,str(KDIR/"src"));sys.path.insert(0,str(HERE/"src"))
from common import build_batch_graph,impose_tenant_barriers,list_schedule,load_cases,validate_batch_events
from k_schedulers import KCostOracle

def read_csv(path):
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))

def write_csv(path,rows):
    rows=list(rows)
    with path.open("w",newline="",encoding="utf-8") as f:
        if rows:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def parallel_overlap_us(events,trap=None):
    if not events:return 0
    selected=[e for e in events if trap is None or int(e["trap"])==trap]
    if not selected:return 0
    points=sorted({int(e["start_us"]) for e in selected}|{int(e["end_us"]) for e in selected})
    total=0
    for a,b in zip(points,points[1:]):
        active={e["tenant"] for e in selected if int(e["start_us"])<b and int(e["end_us"])>a}
        if len(active)>1:total+=b-a
    return total

def main():
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument("--k",type=int,action="append",default=[1,2,3,4]);ap.add_argument("--methods",default="B3-K,A2-K");a=ap.parse_args()
    allcases={c["case"]:c for c in load_cases()}
    batch_rows=read_csv(KDIR/"results/e2_batch_records.csv")
    placement_rows=read_csv(KDIR/"results/e2_placements.csv")
    qmetrics={(r["case"],r["method"],int(r["k"])):r for r in read_csv(KDIR/"results/e2_queue_metrics.csv")}
    chosen=set(a.methods.split(","));wanted_k=set(a.k);batches=defaultdict(list);placements=defaultdict(list)
    for r in batch_rows:
        if r["method"] in chosen and int(r["k"]) in wanted_k:
            batches[(r["case"],r["method"],int(r["k"]))].append(r)
    for r in placement_rows:
        if r["method"] in chosen and int(r["k"]) in wanted_k:
            placements[(r["case"],r["method"],int(r["k"]),int(r["batch"]))].append(r)
    cache={};out_batches=[];queue_rows=[];tracepath=HERE/"results/interleaving_sample_events.csv.gz"
    tracepath.parent.mkdir(exist_ok=True)
    with gzip.open(tracepath,"wt",encoding="utf-8",newline="") as tf:
        tw=csv.DictWriter(tf,fieldnames=["case","method","k","batch","event_id","tenant","trap","ions_json","start_us","end_us","depends_json"]);tw.writeheader()
        for (caseid,method,k),brows in batches.items():
            case=allcases[caseid];oracle=cache.setdefault((caseid,k),KCostOracle(case))
            normal_total=off_total=0;queue_c=queue_iso=0;queue_events=0;gate_total=0
            for br in sorted(brows,key=lambda r:int(r["batch"])):
                bi=int(br["batch"]);ids=json.loads(br["members_json"])
                prs=placements[(caseid,method,k,bi)]
                ps=[];assignment={}
                for p in prs:
                    q={"circuit_id":p["circuit_id"],"name":"","batch":bi,"trap":int(p["trap"]),
                       "qubit_start":int(p["qubit_start"]),"mapping":json.loads(p["mapping_json"]),
                       "local_start_layer":int(p["local_start_layer"]),"local_end_layer":int(p["local_end_layer"]),
                       "width":int(p["width"]),"depth":int(p["depth"]),"two_qubit_gates":int(p["cx_count"])}
                    ps.append(q);assignment[p["circuit_id"]]=int(p["trap"])
                nodes,_=build_batch_graph(ids,assignment,case,batch_id=bi,placements_override=ps)
                result=list_schedule(nodes,k,keep_events=True);check=validate_batch_events(nodes,ps,result["events"],k)
                if int(br["makespan_us"])!=int(result["makespan_us"]):raise AssertionError((caseid,method,k,bi,br["makespan_us"],result["makespan_us"]))
                off_nodes=impose_tenant_barriers(nodes,ps);off=list_schedule(off_nodes,k,keep_events=False)
                normal_total+=int(result["makespan_us"]);off_total+=int(off["makespan_us"]);gate_total+=len(nodes);queue_events+=len(nodes)
                for t in (0,1):
                    ids_t=[jid for jid in ids if assignment[jid]==t]
                    if not ids_t:continue
                    trap_nodes=[n for n in nodes if int(n["trap"])==t]
                    shared=int(list_schedule(trap_nodes,k,keep_events=False)["makespan_us"])
                    isolated=sum(int(oracle.singleton_cost(jid,k)) for jid in ids_t)
                    comp=isolated-shared;queue_iso+=isolated;queue_c+=comp
                    reused=sum(1 for ion in {q for p in ps if int(p["trap"])==t for q in p["mapping"]}
                               if sum(ion in p["mapping"] for p in ps if int(p["trap"])==t)>1)
                    out_batches.append({"case":caseid,"method":method,"k":k,"batch":bi,"trap":t,
                        "tenant_count":len(ids_t),"cx_count":len(trap_nodes),"cx_imbalance":abs(int(br["trap0_cx"])-int(br["trap1_cx"])),
                        "shared_ms_us":shared,"isolated_sum_us":isolated,"complementarity_us":comp,
                        "normalized_complementarity":comp/isolated if isolated else 0,
                        "max_single_tenant_cx":max((int(case["job_by_id"][jid]["cx"]) for jid in ids_t),default=0),
                        "max_tenant_cx_depth":max((int(oracle.cp[jid]) for jid in ids_t),default=0),
                        "tenant_width_sum":sum(int(case["job_by_id"][jid]["width"]) for jid in ids_t),
                        "reused_ion_count":reused,"shared_interleave_active_us":parallel_overlap_us(result["events"],trap=t)})
                if len(queue_rows)<12:
                    for e in result["events"]:
                        tw.writerow({"case":caseid,"method":method,"k":k,"batch":bi,"event_id":e["id"],"tenant":e["tenant"],"trap":e["trap"],
                            "ions_json":json.dumps(e["ions"]),"start_us":e["start_us"],"end_us":e["end_us"],"depends_json":json.dumps(e["depends"])})
            existing=qmetrics[(caseid,method,k)]
            if normal_total!=int(existing["makespan_us"]):raise AssertionError((caseid,method,k,normal_total,existing["makespan_us"]))
            if method in ("B3-K","A2-K"):
                queue_rows.append({"case":caseid,"family":case["family"],"seed":case["seed"],"n":case["n"],"profile":case["profile"],"method":method,"k":k,
                    "makespan_interleaving_on_us":normal_total,"makespan_off_us":off_total,"interleave_saving_us":off_total-normal_total,
                    "parallel_active_overlap_us":sum(x["shared_interleave_active_us"] for x in out_batches if x["case"]==caseid and x["method"]==method and x["k"]==k),
                    "batch_count":len(brows),"total_cx":gate_total,"complementarity_us":queue_c,
                    "isolated_sum_us":queue_iso,"complementarity_fraction":queue_c/queue_iso if queue_iso else 0})
    # Paired M1 and queue-level controls.
    qidx={(r["case"],r["method"],int(r["k"])):r for r in queue_rows};paired=[]
    for caseid in sorted({r["case"] for r in queue_rows}):
        for k in wanted_k:
            if (caseid,"A2-K",k) in qidx and (caseid,"B3-K",k) in qidx:
                x=qidx[(caseid,"A2-K",k)];y=qidx[(caseid,"B3-K",k)]
                paired.append({"case":caseid,"k":k,"a2_interleave_saving_us":x["interleave_saving_us"],"b3_interleave_saving_us":y["interleave_saving_us"],
                    "difference_a2_minus_b3_us":x["interleave_saving_us"]-y["interleave_saving_us"],
                    "a2_complementarity_us":x["complementarity_us"],"b3_complementarity_us":y["complementarity_us"]})
    # Greedy, without-replacement batch matching within each queue on equal CX total first.
    match=[]
    bycase=defaultdict(lambda:{"A2-K":[],"B3-K":[]})
    for r in out_batches:bycase[(r["case"],r["k"],r["trap"])][r["method"]].append(r)
    for (caseid,k,trap),pool in bycase.items():
        left=sorted(pool["A2-K"],key=lambda r:(r["cx_count"],r["batch"]));right=list(pool["B3-K"]);used=set()
        for x in left:
            candidates=[]
            for idx,y in enumerate(right):
                if idx in used:continue
                # Explicit, predeclared tolerances for a close workload match.
                exact_cx=int(x["cx_count"])==int(y["cx_count"])
                imb_diff=abs(int(x["cx_imbalance"])-int(y["cx_imbalance"]))
                tcnt_diff=abs(int(x["tenant_count"])-int(y["tenant_count"]))
                dist=(abs(int(x["cx_count"])-int(y["cx_count"])) / max(1,int(x["cx_count"]))
                      +imb_diff/max(1,int(x["cx_count"]))+0.15*tcnt_diff)
                candidates.append((not exact_cx,dist,idx,y,imb_diff,tcnt_diff))
            if not candidates:continue
            _,dist,idx,y,imb_diff,tcnt_diff=min(candidates)
            if int(x["cx_count"])==int(y["cx_count"]) and imb_diff<=max(10,int(x["cx_count"])*0.05) and tcnt_diff<=1:
                used.add(idx);match.append({"case":caseid,"k":k,"trap":trap,"a2_batch":x["batch"],"b3_batch":y["batch"],
                    "cx_count":x["cx_count"],"imbalance_a2":x["cx_imbalance"],"imbalance_b3":y["cx_imbalance"],"imbalance_abs_diff":imb_diff,
                    "tenant_count_a2":x["tenant_count"],"tenant_count_b3":y["tenant_count"],"matching_distance":dist,
                    "a2_complementarity_us":x["complementarity_us"],"b3_complementarity_us":y["complementarity_us"],
                    "complementarity_diff_us":int(x["complementarity_us"])-int(y["complementarity_us"]),
                    "shared_makespan_improvement_us":int(y["shared_ms_us"])-int(x["shared_ms_us"]),
                    "max_cx_depth_diff_us":int(x["max_tenant_cx_depth"])-int(y["max_tenant_cx_depth"]),
                    "tenant_width_sum_diff":int(x["tenant_width_sum"])-int(y["tenant_width_sum"]),
                    "reused_ion_count_diff":int(x["reused_ion_count"])-int(y["reused_ion_count"]),
                    "a2_shared_ms_us":x["shared_ms_us"],"b3_shared_ms_us":y["shared_ms_us"]})
    out=HERE/"results";out.mkdir(exist_ok=True)
    write_csv(out/"interleaving_queue_metrics.csv",queue_rows);write_csv(out/"interleaving_paired.csv",paired)
    write_csv(out/"batch_complementarity.csv",out_batches);write_csv(out/"matched_batch_compositions.csv",match)
    summary={"queues":len({r["case"] for r in queue_rows}),"queue_method_k_rows":len(queue_rows),"batch_trap_rows":len(out_batches),
        "m1_paired_rows":len(paired),"m2_close_match_rows":len(match),"m2_candidate_trap_rows":len(out_batches),
        "m1_scope":"replayed frozen E2 B3-K/A2-K schedules, exact same placements; ON allows legal list interleaving, OFF adds tenant-completion barriers",
        "m2_match_rule":"same case/K/trap, exact trap CX count, imbalance difference <= max(10,5% CX), tenant count difference <=1; greedy no-replacement matching",
        "event_trace_sample":"interleaving_sample_events.csv.gz","full_event_replay_validated":True}
    (out/"mechanism_analysis_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))
if __name__=="__main__":main()
