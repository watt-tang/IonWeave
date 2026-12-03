#!/usr/bin/env python3
"""K=1 negative control: legal tenant interleaving cannot reduce serial service."""
from __future__ import annotations
import csv,json,sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1];KDIR=ROOT/"experiments/servicepack_k_parallel"
sys.path.insert(0,str(KDIR/"src"))
from common import build_batch_graph,impose_tenant_barriers,list_schedule,load_cases,validate_batch_events

def main():
    cases={c["case"]:c for c in load_cases()}
    with (KDIR/"results/e2_batch_records.csv").open(newline="",encoding="utf-8") as f:batches=list(csv.DictReader(f))
    with (KDIR/"results/e2_placements.csv").open(newline="",encoding="utf-8") as f:placements=list(csv.DictReader(f))
    methods={"A2-K","B3-K"};wanted={}
    for p in placements:
        if p["method"] in methods and int(p["k"])==2:
            wanted.setdefault((p["case"],p["method"],int(p["batch"])),[]).append(p)
    out=[];max_abs=0
    for b in batches:
        if b["method"] not in methods or int(b["k"])!=2:continue
        case=cases[b["case"]];bi=int(b["batch"]);ids=json.loads(b["members_json"]);ps=[];assn={}
        for p in wanted[(b["case"],b["method"],bi)]:
            q={"circuit_id":p["circuit_id"],"name":"","batch":bi,"trap":int(p["trap"]),"qubit_start":int(p["qubit_start"]),
               "mapping":json.loads(p["mapping_json"]),"local_start_layer":int(p["local_start_layer"]),"local_end_layer":int(p["local_end_layer"]),
               "width":int(p["width"]),"depth":int(p["depth"]),"two_qubit_gates":int(p["cx_count"])}
            ps.append(q);assn[p["circuit_id"]]=int(p["trap"])
        nodes,_=build_batch_graph(ids,assn,case,batch_id=bi,placements_override=ps)
        on=list_schedule(nodes,1,keep_events=True);check=validate_batch_events(nodes,ps,on["events"],1)
        off_nodes=impose_tenant_barriers(nodes,ps);off=list_schedule(off_nodes,1,keep_events=True)
        d=abs(on["makespan_us"]-off["makespan_us"]);max_abs=max(max_abs,d)
        if d:raise AssertionError((b["case"],b["method"],bi,on["makespan_us"],off["makespan_us"]))
        out.append({"case":b["case"],"method":b["method"],"batch":bi,"source_mapping_k":2,"evaluation_k":1,
            "on_makespan_us":on["makespan_us"],"off_makespan_us":off["makespan_us"],"difference_us":d,"events":len(nodes),"valid":True})
    result={"status":"PASS","batches":len(out),"maximum_abs_difference_us":max_abs,
        "scope":"Frozen E2 batch members and Trap placements; reevaluated at K=1, same DAG and physical-ion lifecycle graph",
        "reason":"each Trap executes a fixed CX workload serially at K=1; inter-tenant temporal overlap cannot reduce the sum of equal-duration CX service"}
    R=HERE/"results";R.mkdir(exist_ok=True);(R/"k1_interleaving_negative_control.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    with (R/"k1_interleaving_negative_control.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
