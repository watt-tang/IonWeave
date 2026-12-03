#!/usr/bin/env python3
"""Independent acceptance checks for logical schedules and MTS event traces."""
from __future__ import annotations
import collections,csv,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
OUT=HERE/"results"
sys.path.insert(0,str(ROOT/"experiments"/"pccs_gonogo"))
sys.path.insert(0,str(HERE))
from compiler import CATALOG
from engine import validate

CAP=10

def expected_pairs(job):
    mapping=job["mapping"]
    return collections.Counter(tuple(sorted((mapping[a],mapping[b])))
        for g in CATALOG[job["name"]]["cx_events"] for a,b in [g["qubits"]])

def check_trace(path):
    saved=json.loads(path.read_text());doc=saved["doc"];result=saved["result"]
    assert doc["traps"]==2 and doc["capacity"]==10 and doc["comm_cap"]==0
    checked=validate(doc,result,config={},physical=True)
    assert checked["valid"] and checked["physical_capacity_checked"]
    expected={j["id"]:expected_pairs(j) for j in doc["jobs"]}
    actual=collections.defaultdict(collections.Counter)
    for e in doc["events"]:
        assert e["operation"]=="Gate",(path,e["operation"])
        assert e["duration_us"]==100,(path,e["duration_us"])
        assert len(e["ions"])==2
        actual[e["tenant"]][tuple(sorted(e["ions"]))]+=1
    assert actual==expected,(path,"CX multiset mismatch")
    byjob=collections.defaultdict(list)
    for e in result["events"]:byjob[e["tenant"]].append(e)
    end={j["id"]:max(e["end_us"] for e in byjob[j["id"]]) for j in doc["jobs"]}
    start={j["id"]:min(e["start_us"] for e in byjob[j["id"]]) for j in doc["jobs"]}
    for job in doc["jobs"]:
        for pred in job.get("depends_jobs",[]):
            assert start[job["id"]]>=end[pred],(path,pred,job["id"],start[job["id"]],end[pred])
    return {"trace":str(path.relative_to(OUT)),"events":len(doc["events"]),
        "cx_gates":sum(sum(v.values()) for v in expected.values()),
        "makespan_us":result["physical_makespan_us"],"peak_trap_occupancy":checked["peak_trap_occupancy"],
        "reused_physical_ids":sum(1 for q in {q for j in doc["jobs"] for q in j["mapping"]}
            if sum(q in j["mapping"] for j in doc["jobs"])>1)}

def check_logical_schedules():
    data=json.loads((OUT/"schedules.json").read_text());checked=0
    for case,methods in data.items():
        for method,schedule in methods.items():
            ids=[];batch_count=len(schedule["batches"])
            for bi,b in enumerate(schedule["batches"]):
                jobs={j["circuit_id"]:j for j in b["jobs"]}
                placements={p["circuit_id"]:p for p in b["placements"]}
                assert set(jobs)==set(placements),(case,method,bi)
                assert b["gate_total"]==sum(j["two_qubit_gates"] for j in b["jobs"])
                if b.get("cutoff_after"):
                    assert b["gate_total"]>=170 and bi<batch_count-1,(case,method,bi,b["gate_total"])
                used=collections.defaultdict(list)
                for p in b["placements"]:
                    assert p["width"]<=CAP and p["trap"] in (0,1)
                    assert len(p["mapping"])==p["width"]
                    assert all(q//CAP==p["trap"] for q in p["mapping"])
                    assert p["mapping"]==list(range(p["mapping"][0],p["mapping"][0]+p["width"]))
                    for q in p["mapping"]:used[q].append((p["local_start_layer"],p["local_end_layer"],p["circuit_id"]))
                for q,intervals in used.items():
                    intervals.sort()
                    assert all(a[1]<=b[0] for a,b in zip(intervals,intervals[1:])),(case,method,bi,q,intervals)
                ids.extend(jobs)
            assert len(ids)==len(set(ids)),(case,method,"duplicate/missing tenant id")
            checked+=1
    return checked

def check_service_bounds():
    rows=list(csv.DictReader((OUT/"batch_metrics.csv").open(newline="",encoding="utf-8")))
    for row in rows:
        trap0=int(row["trap0_service_us"]);trap1=int(row["trap1_service_us"])
        gates=int(row["cx_gates"])
        assert trap0+trap1==100*gates,(row["case"],row["method"],row["batch"],"service units")
        assert max(trap0,trap1)==int(row["service_bound_us"])
        assert int(row["physical_makespan_us"])==int(row["service_bound_us"]),(
            row["case"],row["method"],row["batch"],"MTS makespan differs from trap service bound")
    return len(rows)

def main():
    paths=sorted((OUT/"traces"/"execution").glob("*.json"))
    traces=[check_trace(p) for p in paths]
    logical_count=check_logical_schedules()
    checked_batches=check_service_bounds()
    events=list(csv.DictReader((OUT/"event_schedule.csv").open(newline="",encoding="utf-8")))
    groups=collections.defaultdict(list)
    for r in events:groups[(r["case"],r["method"],int(r["batch"]))].append(r)
    interval_groups=collections.defaultdict(list)
    for (case,method,batch),rows in groups.items():
        interval_groups[(case,method)].append((batch,min(int(r["start_us"]) for r in rows),max(int(r["end_us"]) for r in rows)))
    for key,intervals in interval_groups.items():
        intervals.sort()
        for a,b in zip(intervals,intervals[1:]):assert a[2]<=b[1],(key,a,b,"batch overlap")
    result={"valid":True,"logical_schedule_count":logical_count,"physical_trace_count":len(traces),
        "checked_batch_service_bounds":checked_batches,
        "event_count":sum(r["events"] for r in traces),"cx_count":sum(r["cx_gates"] for r in traces),
        "max_peak_trap_occupancy":max((max(r["peak_trap_occupancy"].values()) for r in traces),default=0),
        "checked":"trap-local injective per circuit; Skyline physical-qubit interval no-overlap; alpha after crossing circuit; per-tenant source CX pairs; 100us Gate service; exact per-Trap service lower bound vs MTS makespan; resource and ion-state replay; physical lifetime dependencies; serialized batches"}
    (OUT/"independent_acceptance.json").write_text(json.dumps(result,indent=2))
    (OUT/"independent_acceptance_traces.json").write_text(json.dumps(traces,indent=2))
    print(json.dumps(result,indent=2))

if __name__=="__main__":main()
