#!/usr/bin/env python3
"""Compare first-pass and placement-export rerun for deterministic outputs."""
import csv,json
from collections import defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];RES=HERE/"results"
def read(name):
    with (RES/name).open(encoding="utf-8",newline="") as f:return list(csv.DictReader(f))
def main():
    required=["e2_first_pass_queue.csv","e2_first_pass_batches.csv"]
    if not all((RES/x).exists() for x in required):
        summary={"status":"SKIPPED","reason":"no preserved first-pass E2 data in a clean reproduction"}
        (RES/"e2_pass_determinism.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
        print(json.dumps(summary,indent=2));return
    semantic_q=("makespan_us","batch_count","cutoff_count","cx_count","logical_makespan_layers",
        "slot_utilization_percent","avg_parallelism_trap0","avg_parallelism_trap1","peak_trap0","peak_trap1")
    semantic_b=("members_json","gate_total","trap0_cx","trap1_cx","makespan_us","work_lb_us",
        "critical_path_lb_us","lower_bound_us","cutoff_after","same_placement_no_tenant_interleave_makespan_us")
    comparison=[]
    qfirst=read("e2_first_pass_queue.csv");qfinal=read("e2_queue_metrics.csv")
    bfirst=read("e2_first_pass_batches.csv");bfinal=read("e2_batch_records.csv")
    qidx={tuple(r[k] for k in ("case","method","k")):r for r in qfirst}
    bidx={tuple(r[k] for k in ("case","method","k","batch")):r for r in bfirst}
    grouped=defaultdict(lambda:{"queue_rows":0,"queue_changes":0,"batch_rows":0,"batch_changes":0})
    for r in qfinal:
        key=tuple(r[k] for k in ("case","method","k"));old=qidx.get(key)
        out=grouped[(r["method"],r["k"])]
        out["queue_rows"]+=1
        changed=old is None or any(r[f]!=old[f] for f in semantic_q)
        out["queue_changes"]+=int(changed)
    for r in bfinal:
        key=tuple(r[k] for k in ("case","method","k","batch"));old=bidx.get(key)
        out=grouped[(r["method"],r["k"])]
        out["batch_rows"]+=1
        changed=old is None or any(r[f]!=old[f] for f in semantic_b)
        out["batch_changes"]+=int(changed)
    for (method,k),values in sorted(grouped.items()):comparison.append({"method":method,"k":k,**values})
    with (RES/"e2_pass_determinism.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(comparison[0]));w.writeheader();w.writerows(comparison)
    summary={"first_pass_queue_rows":len(qfirst),"final_queue_rows":len(qfinal),
        "first_pass_batch_rows":len(bfirst),"final_batch_rows":len(bfinal),
        "semantic_changes":{f"{x['method']}/K{x['k']}":x["queue_changes"]+x["batch_changes"] for x in comparison},
        "note":"CPU timings are excluded; B1 fixed-batch exact cutoff was raised from six to eight tenants before final replay."}
    (RES/"e2_pass_determinism.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))
if __name__=="__main__":main()
