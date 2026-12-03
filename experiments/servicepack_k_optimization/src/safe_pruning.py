#!/usr/bin/env python3
"""Admissible finalist pruning for the unchanged Fast-F-K candidate policy."""
from __future__ import annotations
import sys,time
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]; ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/"experiments/servicepack_k_parallel"/"src"));sys.path.insert(0,str(HERE/"src"))
import k_schedulers as ks

_EXACT_SPLIT_PRUNED=0
_EXACT_SPLIT_TOTAL=0

def safe_exact_split(ids,case,k,oracle):
    """Exact Trap split search with a provably optimistic single-Trap bound."""
    global _EXACT_SPLIT_PRUNED,_EXACT_SPLIT_TOTAL
    ids=tuple(sorted(ids))
    if not ids:return {},0
    first=ids[0];best=None
    lb_cache=getattr(oracle,"_single_lb_cache",None)
    if lb_cache is None:lb_cache={};oracle._single_lb_cache=lb_cache
    def trap_lb(group):
        key=(int(k),tuple(group))
        if key not in lb_cache:
            gates=ks.cx_count(case,group)
            cp=max((oracle.cp[j] for j in group),default=0)
            lb_cache[key]=max((gates+int(k)-1)//int(k),cp)*ks.TAU_US
        return lb_cache[key]
    for mask in range(1<<(len(ids)-1)):
        left=(first,)+tuple(ids[i+1] for i in range(len(ids)-1) if (mask>>i)&1)
        leftset=set(left);right=tuple(j for j in ids if j not in leftset)
        bound=max(trap_lb(left),trap_lb(right));_EXACT_SPLIT_TOTAL+=1
        # Strict inequality preserves the original deterministic tie-break.
        if best is not None and bound>best[0][0]:_EXACT_SPLIT_PRUNED+=1;continue
        cost=max(oracle.trap_cost(left,k),oracle.trap_cost(right,k));key=(cost,left)
        if best is None or key<best[0]:best=(key,{j:0 for j in left}|{j:1 for j in right})
    return best[1],best[0][0]

def _safe_choice(remaining,case,k,oracle,candidate_budget=8):
    total=ks.cx_count(case,remaining)
    if total<ks.ALPHA:return ks.crossing_order(remaining,case),{"candidate_count":1,"evaluated_count":1,"terminal":True,"lb_pruned":0}
    w=ks.adaptive_window(remaining,case);pool=remaining[:w]
    if ks.cx_count(case,pool)<ks.ALPHA:
        prefix=[];gates=0
        for jid in remaining:
            prefix.append(jid);gates+=int(case["job_by_id"][jid]["cx"])
            if gates>=ks.ALPHA:break
        assert ks.crossing_valid(prefix,case)
        return ks.crossing_order(prefix,case),{"candidate_count":1,"evaluated_count":1,"window":len(prefix),"fallback":"adaptive prefix could not reach alpha","lb_pruned":0}
    candidates=[]
    for mask in range(1,1<<w):
        ids=[pool[i] for i in range(w) if (mask>>i)&1]
        total_gates=ks.cx_count(case,ids)
        if not ks.crossing_valid(ids,case):continue
        chosen=set(ids);rest=[jid for jid in remaining if jid not in chosen]
        rest_lb=oracle.lower_bound_all_traps(rest,k)
        proxy=ks.batch_proxy(ids,case,k,oracle)
        rank=(proxy+rest_lb,abs(total_gates-ks.ALPHA),len(ids),tuple(sorted(ids)))
        batch_lb=oracle.lower_bound_all_traps(ids,k)
        candidates.append((rank,ids,rest,total_gates,rest_lb,batch_lb))
    if not candidates:raise RuntimeError(f"no alpha-crossing candidate, remaining={len(remaining)}")
    candidates.sort(key=lambda x:x[0]);finalists=candidates[:candidate_budget]
    best=None;pruned=0;evals=0
    for _,ids,rest,total_gates,rest_lb,batch_lb in finalists:
        if best is not None and batch_lb+rest_lb>best[0][0]:
            pruned+=1;continue
        base=ks.greedy_split(ids,case,k,oracle)
        assignment,batch_ms=ks.improve_assignment(ids,case,k,oracle,base,exact_limit=6,rounds=2)
        score=(batch_ms+rest_lb,batch_ms,abs(total_gates-ks.ALPHA),len(ids),tuple(sorted(ids)))
        evals+=1
        if best is None or score<best[0]:best=(score,ids,assignment,rest)
    assert best is not None
    return ks.crossing_order(best[1],case),{"candidate_count":len(candidates),"evaluated_count":evals,
        "window":w,"selected_batch_ms":best[0][1],"selected_cx":ks.cx_count(case,best[1]),
        "future_lb_us":best[0][0]-best[0][1],"lb_pruned":pruned}

def run_pruned(case,k,candidate_budget=8):
    from fast_oracle import CompactKCostOracle
    old=ks._fast_batch_choice;old_oracle=ks.KCostOracle;old_exact=ks.exact_split
    ks._fast_batch_choice=_safe_choice;ks.KCostOracle=CompactKCostOracle;ks.exact_split=safe_exact_split
    try:
        started=time.process_time();sched=ks.fast_f_k(case,k,candidate_budget)
        # Original fast_f_k currently hardcodes this diagnostic to zero. Recompute
        # truthful work counters from decisions, not by altering the policy.
        sched["detail"]["lower_bound_prunes"]=sum(d.get("lb_pruned",0) for d in sched["detail"]["decisions"])
        sched["detail"]["safe_lower_bound_prunes"]="batch optimistic bound + rest optimistic bound > incumbent objective"
        sched["algorithm_cpu_s"]=time.process_time()-started
        ks.validate_schedule(case,sched)
        return sched
    finally:ks._fast_batch_choice=old;ks.KCostOracle=old_oracle;ks.exact_split=old_exact

def main():
    import argparse,json
    from common import load_cases
    from fast_oracle import CompactKCostOracle
    from standalone_methods import schedule_signature
    ap=argparse.ArgumentParser();ap.add_argument("--count",type=int,default=8);ap.add_argument("--k",type=int,default=2);ap.add_argument("--n",type=int,default=200);a=ap.parse_args()
    global _EXACT_SPLIT_PRUNED,_EXACT_SPLIT_TOTAL
    cases=load_cases();selected=[c for c in cases if int(c["n"])==a.n][:a.count];rows=[]
    for case in selected:
        from fast_oracle import CompactKCostOracle
        old_oracle=ks.KCostOracle;ks.KCostOracle=CompactKCostOracle
        try:base=ks.fast_f_k(case,a.k,candidate_budget=8)
        finally:ks.KCostOracle=old_oracle
        _EXACT_SPLIT_PRUNED=_EXACT_SPLIT_TOTAL=0
        new=run_pruned(case,a.k,8)
        if schedule_signature(base)!=schedule_signature(new):raise AssertionError(f"changed schedule: {case['case']}")
        rows.append({"case":case["case"],"k":a.k,"base_cpu_s":base["algorithm_cpu_s"],"pruned_cpu_s":new["algorithm_cpu_s"],
                     "base_cost_calls":base["detail"]["cost_cache_calls"],"pruned_cost_calls":new["detail"]["cost_cache_calls"],
                     "lower_bound_prunes":new["detail"]["lower_bound_prunes"],"candidate_count":new["detail"]["candidate_count_total"],
                     "exact_split_pruned":_EXACT_SPLIT_PRUNED,"exact_split_total":_EXACT_SPLIT_TOTAL,
                     "same_schedule":True,
                     "decisions":new["detail"]["decisions"]})
    out=HERE/"results";out.mkdir(exist_ok=True);p=out/f"safe_pruning_n{a.n}_k{a.k}.json"
    p.write_text(json.dumps(rows,indent=2),encoding="utf-8");print(json.dumps({"path":str(p),"cases":len(rows),"prunes":sum(x["lower_bound_prunes"] for x in rows),"saved_cost_calls":sum(x["base_cost_calls"]-x["pruned_cost_calls"] for x in rows)},indent=2))
if __name__=="__main__":main()
