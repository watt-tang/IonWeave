#!/usr/bin/env python3
"""Explain frozen K=2/4 deltas against the prior FIFO-style evaluator."""
from __future__ import annotations
import csv,importlib.util,sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE/"src"))
sys.path.insert(0,str(ROOT/"experiments/pccs_gonogo"))
OLD_DIR=ROOT/"experiments/servicepack_hardware_fairness/phase2_fair_evaluation/src"
spec=importlib.util.spec_from_file_location("legacy_eval",OLD_DIR/"evaluate_frozen_schedules.py")
old=importlib.util.module_from_spec(spec);sys.modules[spec.name]=old;spec.loader.exec_module(old)
from common import build_batch_graph,load_cases,list_schedule

def norm_old(nodes):
    return [(n["id"],n["tenant"],n["trap"],tuple(n["ions"]),tuple(sorted(n["depends"]))) for n in nodes]
def norm_new(nodes):
    return [(n["id"],n["tenant"],n["trap"],tuple(n["ions"]),tuple(sorted(n["depends"]))) for n in nodes]
def main():
    all_cases=load_cases();selected={}
    for c in all_cases:selected.setdefault((c["family"],c["n"],c["profile"]),c)
    historical={}
    with (ROOT/"experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results/queue_metrics.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["model"] in ("P_gatecap2_sensitivity","P_gatecap4_sensitivity"):
                historical[(r["case"],r["method"],int(r["gate_cap_per_trap"]))]=int(r["physical_makespan_us"])
    rows=[]
    for case in selected.values():
        for method,sched in case["schedules"].items():
            if method not in old.METHODS:continue
            for k in (2,4):
                prior_total=new_total=0;graphs_match=True
                for bi,batch in enumerate(sched["batches"]):
                    no,_=old.build_batch_graph(batch,case["queue"])
                    nn,_=build_batch_graph(batch["jobs"],None,case,placements_override=batch["placements"],batch_id=bi)
                    graphs_match &= norm_old(no)==norm_new(nn)
                    prior_total+=old.schedule_graph(no,k)["makespan_us"]
                    new_total+=list_schedule(nn,k,keep_events=False)["makespan_us"]
                hist=historical[(case["case"],method,k)]
                assert prior_total==hist,(case["case"],method,k,prior_total,hist)
                rows.append({"case":case["case"],"family":case["family"],"n":case["n"],"profile":case["profile"],
                    "method":method,"k":k,"graph_node_and_dependency_order_identical":graphs_match,
                    "prior_fifo_replay_us":prior_total,"historical_saved_us":hist,
                    "critical_path_priority_us":new_total,"delta_cp_minus_fifo_us":new_total-prior_total,
                    "historical_replay_exact":prior_total==hist})
    out=HERE/"results"/"legacy_crosscheck.csv"
    with out.open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    print(f"crosschecked {len(rows)} case-method-K combinations; exact historical replay={sum(r['historical_replay_exact'] for r in rows)}/{len(rows)}; identical graphs={sum(r['graph_node_and_dependency_order_identical'] for r in rows)}/{len(rows)}")
if __name__=="__main__":main()
