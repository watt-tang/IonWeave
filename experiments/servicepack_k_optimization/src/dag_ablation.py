#!/usr/bin/env python3
"""Controlled finalist-score ablation: CX workload, CP lower bound, actual DAG cost."""
from __future__ import annotations
import argparse,csv,json,sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
KDIR=ROOT/"experiments/servicepack_k_parallel";sys.path.insert(0,str(KDIR/"src"));sys.path.insert(0,str(HERE/"src"))
import k_schedulers as ks
from common import CAPACITY,TAU_US,_pack_ids,build_batch_graph,list_schedule,load_cases
from fast_oracle import CompactKCostOracle,NumbaKCostOracle

def feasible(ids,trap,case):
    try:_pack_ids(ids,{j:0 for j in ids},case,CAPACITY,0);return True
    except (AssertionError,ValueError,TypeError):return False

def metric_split(ids,case,k,oracle,mode):
    ids=tuple(sorted(ids))
    if mode=="dag":
        seed=ks.greedy_split(ids,case,k,oracle)
        return ks.improve_assignment(ids,case,k,oracle,seed,exact_limit=6,rounds=2)
    # Same deterministic two-bin placement policy for the cheap ablations;
    # only the demand estimate changes, not the feasible-placement check.
    def demand(jid):
        cx=int(case["job_by_id"][jid]["cx"])
        return cx if mode=="workload" else max((cx+k-1)//k,oracle.cp[jid])
    ordered=sorted(ids,key=lambda j:(-demand(j),-int(case["job_by_id"][j]["cx"]),j))
    bins=[[],[]];loads=[0,0];cps=[0,0];assignment={}
    for jid in ordered:
        options=[]
        for trap in (0,1):
            trial=bins[trap]+[jid]
            if not feasible(trial,trap,case):continue
            tl=loads[trap]+int(case["job_by_id"][jid]["cx"]);tc=max(cps[trap],oracle.cp[jid])
            if mode=="workload":score=(max(tl,loads[1-trap]),abs(tl-loads[1-trap]),trap)
            else:
                own=max((tl+k-1)//k*TAU_US,tc);other=max((loads[1-trap]+k-1)//k*TAU_US,cps[1-trap])
                score=(max(own,other),abs(tl-loads[1-trap]),trap)
            options.append((score,trap,tl,tc))
        if not options:raise RuntimeError(("no legal LPT placement",ids,jid,mode))
        _,trap,loads[trap],cps[trap]=min(options)
        bins[trap].append(jid);assignment[jid]=trap
    estimate=(max(loads)*TAU_US if mode=="workload" else max(
        (loads[0]+k-1)//k*TAU_US,cps[0],(loads[1]+k-1)//k*TAU_US,cps[1]))
    return assignment,int(estimate)

def variant(case,k,mode,oracle_cls=CompactKCostOracle,candidate_budget=8):
    started=time.process_time();oracle=oracle_cls(case);remaining=[j["id"] for j in case["queue"]];groups=[];assignments=[];decisions=[]
    while remaining:
        total=ks.cx_count(case,remaining)
        if total<ks.ALPHA:
            ids=ks.crossing_order(remaining,case);assn,cost=metric_split(ids,case,k,oracle,mode)
            groups.append(ids);assignments.append(assn);decisions.append({"terminal":True,"selected_estimate_us":cost});break
        w=ks.adaptive_window(remaining,case);pool=remaining[:w]
        if ks.cx_count(case,pool)<ks.ALPHA:
            prefix=[];g=0
            for jid in remaining:
                prefix.append(jid);g+=int(case["job_by_id"][jid]["cx"])
                if g>=ks.ALPHA:break
            ids=ks.crossing_order(prefix,case);assn,cost=metric_split(ids,case,k,oracle,mode)
            decisions.append({"fallback":True,"selected_estimate_us":cost})
        else:
            cand=[]
            for mask in range(1,1<<w):
                ids=[pool[i] for i in range(w) if (mask>>i)&1]
                gates=ks.cx_count(case,ids)
                if not ks.crossing_valid(ids,case):continue
                chosen=set(ids);rest=[j for j in remaining if j not in chosen]
                future=oracle.lower_bound_all_traps(rest,k);proxy=ks.batch_proxy(ids,case,k,oracle)
                rank=(proxy+future,abs(gates-ks.ALPHA),len(ids),tuple(sorted(ids)))
                cand.append((rank,ids,rest,gates,future))
            cand.sort(key=lambda x:x[0]);finalists=cand[:candidate_budget];best=None
            for _,ids,rest,gates,future in finalists:
                assn,estimate=metric_split(ids,case,k,oracle,mode)
                score=(estimate+future,estimate,abs(gates-ks.ALPHA),len(ids),tuple(sorted(ids)))
                if best is None or score<best[0]:best=(score,ids,assn,rest)
            _,ids,assn,rest=best;ids=ks.crossing_order(ids,case)
            decisions.append({"candidate_count":len(cand),"evaluated_count":len(finalists),"selected_estimate_us":best[0][1],"selected_cx":ks.cx_count(case,ids)})
        if len(ids)==len(remaining):assert ks.terminal_valid(ids,case)
        else:assert ks.crossing_valid(ids,case)
        groups.append(ids);assignments.append(assn)
        chosen=set(ids);remaining=[j for j in remaining if j not in chosen]
    schedule=ks.make_schedule(f"A1-{mode}",groups,assignments,case,time.process_time()-started,
        {"mode":mode,"candidate_budget":candidate_budget,"decisions":decisions,"oracle_calls":oracle.calls,"oracle_hits":oracle.hits})
    ks.validate_schedule(case,schedule);return schedule

def evaluate(case,schedule,k):
    total=0;events=0
    for bi,b in enumerate(schedule["batches"]):
        nodes,ps=build_batch_graph(b["jobs"],None,case,batch_id=bi,placements_override=b["placements"])
        r=list_schedule(nodes,k,keep_events=False);total+=r["makespan_us"];events+=len(nodes)
    return total,events

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--k",type=int,default=2);ap.add_argument("--case",action="append",default=[]);ap.add_argument("--all-e2",action="store_true");ap.add_argument("--candidate-budget",type=int,default=8);ap.add_argument("--workload-budget",type=int,default=None);ap.add_argument("--cpbound-budget",type=int,default=None);ap.add_argument("--dag-budget",type=int,default=None);ap.add_argument("--kernel",choices=("compact","numba"),default="compact");a=ap.parse_args()
    from standalone_methods import schedule_signature
    cases=load_cases();wanted=set(a.case)
    if a.all_e2:
        with (KDIR/"results/e2_queue_metrics.csv").open(newline="",encoding="utf-8") as f:wanted={r["case"] for r in csv.DictReader(f) if int(r["k"])==a.k and r["method"]=="A2-K"}
    if wanted:cases=[c for c in cases if c["case"] in wanted]
    oc=CompactKCostOracle if a.kernel=="compact" else NumbaKCostOracle
    rows=[];comparisons=[];out=HERE/"results";out.mkdir(exist_ok=True)
    budgets={"workload":a.workload_budget or a.candidate_budget,"cpbound":a.cpbound_budget or a.candidate_budget,"dag":a.dag_budget or a.candidate_budget}
    suffix=f"w{budgets['workload']}_c{budgets['cpbound']}_d{budgets['dag']}"
    final=out/f"dag_ablation_k{a.k}_{'all80' if a.all_e2 else 'sample'}_{suffix}.csv"
    partial=final.with_name(final.stem+"_partial.csv")
    if a.all_e2 and partial.exists():
        rows=read_partial(partial)
    finished={r["case"] for r in rows if sum(1 for x in rows if x["case"]==r["case"])==3}
    for case in cases:
        if case["case"] in finished:continue
        outputs={}
        for mode in ("workload","cpbound","dag"):
            sch=variant(case,a.k,mode,oc,budgets[mode]);score,events=evaluate(case,sch,a.k)
            outputs[mode]=sch
            rows.append({"case":case["case"],"n":case["n"],"profile":case["profile"],"seed":case["seed"],"k":a.k,
                "mode":mode,"makespan_us":score,"batch_count":len(sch["batches"]),"cpu_s":sch["algorithm_cpu_s"],"event_count":events,
                "candidate_budget":budgets[mode],"candidate_evaluations":sum(d.get("evaluated_count",0) for d in sch["detail"]["decisions"]),
                "oracle_calls":sch["detail"]["oracle_calls"],"oracle_hits":sch["detail"]["oracle_hits"]})
        # Reproduce the production A1 schedule for a strong exact regression.
        import k_schedulers as ks
        old=ks.KCostOracle;ks.KCostOracle=oc
        try:prod=ks.fast_f_k(case,a.k,candidate_budget=budgets["dag"])
        finally:ks.KCostOracle=old
        if schedule_signature(outputs["dag"])!=schedule_signature(prod):
            raise AssertionError((case["case"],"A1-DAGAware did not reproduce production A1",schedule_signature(outputs["dag"]),schedule_signature(prod)))
        write_rows(partial,rows)
        print(f"completed {len(finished)+1}/{len(cases)}: {case['case']}",flush=True)
        finished.add(case["case"])
    write_rows(final,rows)
    print(json.dumps({"cases":len({r['case'] for r in rows}),"rows":len(rows),"path":str(final),"dagaware_signature_matches_production":True},indent=2))

def write_rows(path,rows):
    with path.open("w",newline="",encoding="utf-8") as f:
        if rows:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def read_partial(path):
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))
if __name__=="__main__":main()
