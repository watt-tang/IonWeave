#!/usr/bin/env python3
"""Independent output-shape and feasibility checks for a completed v2 run."""
import csv
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
OUT=HERE/"results"
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/"experiments"/"pccs_gonogo"))
sys.path.insert(0,str(HERE))
from circpack.model import Circuit
import scheduler as sp


def rows(name):
    with (OUT/name).open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def circuit_map(queue):
    return {j["id"]:Circuit(j["id"],j["name"],Path(""),int(j["width"]),
        int(j["depth"]),int(j["cx"])) for j in queue}


def replay_serialized(raw, jobs, alpha, capacity, strict=False):
    schedule={"method":raw["method"],"placements":raw["placements"],
        "batches":[{**b,"jobs":[jobs[jid] for jid in b["jobs"]]} for b in raw["batches"]]}
    return sp.validate_schedule(schedule,alpha,capacity,strict)


def check_sweep_traces(name, predicate):
    count=0
    for path in sorted((OUT/"sweeps").glob(name)):
        with gzip.open(path,"rt",encoding="utf-8") as f:doc=json.load(f)
        for case in doc.get("cases",[]):
            jobs=circuit_map(case["queue"])
            count+=predicate(doc,case,jobs)
    return count


def validate_mts_traces(row, gate_key, makespan_key, default_capacity=10):
    paths=[x for x in row.get("trace_paths","").split(";") if x]
    assert paths, (row.get("case"),row.get("method"),"missing MTS traces")
    root=OUT.resolve();gate_count=0;time_sum=0
    for rel in paths:
        path=(OUT/rel).resolve()
        assert path.is_relative_to(root) and path.exists(),path
        doc=json.loads(path.read_text(encoding="utf-8"))
        verdict=doc["validation"];result=doc["result"]
        assert verdict["valid"] and verdict["physical_capacity_checked"]
        capacity=int(row.get("capacity_per_trap",default_capacity))
        assert max(map(int,verdict["peak_trap_occupancy"].values()),default=0)<=capacity
        events=result["events"];byid={int(e["id"]):e for e in events}
        assert len(byid)==len(events)
        gate_count+=sum(e["operation"]=="Gate" for e in events)
        time_sum+=int(result["physical_makespan_us"])
        uses=defaultdict(list)
        for event in events:
            start=int(event["start_us"]);end=int(event["end_us"])
            assert end>start and end-start==int(event["duration_us"])
            for dep in event.get("depends",[]):
                assert int(dep) in byid and int(byid[int(dep)]["end_us"])<=start
            for resource in event.get("model_resources",event.get("resources",[])):
                uses[resource].append((start,end))
        # These trap-local traces use exclusive Trap/Gate-Zone resources.
        for resource,intervals in uses.items():
            if resource.startswith(("trap:","gate_zone:")):
                intervals.sort()
                assert all(a[1]<=b[0] for a,b in zip(intervals,intervals[1:])),(path,resource)
    assert gate_count==int(row[gate_key]),(row.get("case"),row.get("method"),gate_count,row[gate_key])
    assert time_sum==int(row[makespan_key]),(row.get("case"),row.get("method"),time_sum,row[makespan_key])
    return len(paths)


def main():
    primary=rows("primary_results.csv")
    held={r["case"] for r in primary if r["case"].startswith("holdout_")}
    assert len(held)==360, f"expected 360 held-out queues, found {len(held)}"
    expected={f"holdout_s{s}_n{n}_{p}" for s in range(70001,70031)
              for n in (20,50,100,200)
              for p in ("uniform","homogeneous","heterogeneous")}
    assert held==expected
    assert all(r["event_replay_valid"]=="True" for r in primary)
    assert all(r["total_cx"] and int(r["total_cx"])>0 for r in primary)
    methods_by_case={}
    for r in primary:methods_by_case.setdefault(r["case"],{})[r["method"]]=r
    assert all("J_guarded_adaptive_p2" in methods_by_case[c] for c in held)
    assert all(float(m["J_guarded_adaptive_p2"]["total_cost_us"])<=
               float(m["B_gate_lpt"]["total_cost_us"]) for c,m in methods_by_case.items()
               if "J_guarded_adaptive_p2" in m and "B_gate_lpt" in m)
    with gzip.open(OUT/"workloads_and_schedules.json.gz","rt",encoding="utf-8") as f:
        manifests=json.load(f)
    assert len(manifests["cases"])>=len(held)
    schedule_cases={x["case"] for x in manifests["cases"]}
    assert held<=schedule_cases
    checked_schedules=0
    for case in manifests["cases"]:
        queue={j["id"]:Circuit(j["id"],j["name"],Path(""),int(j["width"]),
            int(j["depth"]),int(j["cx"])) for j in case["queue"]}
        for raw in case["schedules"].values():
            schedule={"method":raw["method"],"placements":raw["placements"],
                "batches":[{**b,"jobs":[queue[jid] for jid in b["jobs"]]} for b in raw["batches"]]}
            verdict=sp.validate_schedule(schedule,170,10)
            assert verdict["valid"],(case["case"],raw["method"])
            checked_schedules+=1
    for file in ("overhead_sweep.csv","alpha_overshoot_sweep.csv",
                 "alpha_strict_cap_sweep.csv","joint_exact_oracle.csv",
                 "joint_exact_comparison.csv","capacity8_sweep.csv",
                 "mts_capacity8_validation.csv"):
        assert (OUT/file).exists(), f"missing {file}; run complete reproduction"
        assert rows(file), f"empty {file}"
    # Alpha scans keep original crossing semantics and strict-cap policy in
    # different files.  Infeasible strict rows are explicit, never scored.
    for filename,strict in (("alpha_overshoot_sweep.csv",False),
                            ("alpha_strict_cap_sweep.csv",True)):
        table=rows(filename)
        assert len({r["case"] for r in table})==360
        assert {int(r["alpha"]) for r in table}=={80,170,250}
        for r in table:
            if strict and r.get("status")=="infeasible_tenant_exceeds_alpha":
                assert not r.get("total_cost_us")
                assert int(r["max_tenant_cx"])>int(r["alpha"])
            else:
                assert r.get("event_replay_valid")=="True"
        if strict:
            assert all(r["alpha_mode"]=="strict_cap" for r in table)
        else:
            assert all(r["alpha_mode"]=="overshoot_crossing" for r in table)

    def alpha_pred(doc,case,jobs):
        checked=0
        for item in case["schedules"]:
            alpha=int(item["alpha"]);strict=item["mode"]=="strict_cap"
            for raw in item["schedules"]:
                verdict=replay_serialized(raw,jobs,alpha,10,strict)
                assert verdict["valid"]
                checked+=1
        return checked
    alpha_trace_count=check_sweep_traces("alpha_seed_*.json.gz",alpha_pred)
    assert alpha_trace_count>0

    exact_rows=rows("joint_exact_comparison.csv")
    feasible_exact=[r for r in exact_rows if r.get("valid")=="True"]
    assert feasible_exact
    exact_costs={(r["case"],r["alpha"],r["overhead_us"],r["alpha_mode"]):float(r["cost_us"])
                 for r in feasible_exact if r["method"].startswith("G_joint_exact")}
    for r in feasible_exact:
        key=(r["case"],r["alpha"],r["overhead_us"],r["alpha_mode"])
        assert float(r["gap_to_joint_exact_percent"])>=-1e-9
        if r["method"].startswith("G_joint_exact"):
            assert abs(float(r["gap_to_joint_exact_percent"]))<1e-9
            assert key in exact_costs
    for r in exact_rows:
        if r.get("status")=="infeasible_tenant_exceeds_alpha":
            assert int(r["max_tenant_cx"])>int(r["alpha"])

    def exact_pred(doc,case,jobs):
        alpha=int(case["alpha"]);strict=case["alpha_mode"]=="strict_cap"
        raw_oracle=next(s for s in case["schedules"] if s["method"].startswith("G_joint_exact"))
        v=replay_serialized(raw_oracle,jobs,alpha,10,strict)
        assert v["valid"]
        return 1
    exact_trace_count=check_sweep_traces("oracle_seed_*.json.gz",exact_pred)
    assert exact_trace_count>0
    independent=rows("joint_exact_independent_audit.csv")
    assert len(independent)==180
    assert all(r["oracle_match"]=="True" and r["f_matches_optimum"]=="True" for r in independent)

    cap_rows=rows("capacity8_sweep.csv")
    assert len({r["case"] for r in cap_rows})==360
    assert all(int(r["capacity_per_trap"])==8 and r["event_replay_valid"]=="True" for r in cap_rows)
    def cap_pred(doc,case,jobs):
        return sum(1 for raw in case["schedules"]
                   if replay_serialized(raw,jobs,170,8,False)["valid"])
    cap_trace_count=check_sweep_traces("capacity8_seed_*.json.gz",cap_pred)
    assert cap_trace_count>0

    paper=rows("paper_table_comparison.csv")
    assert len({r["case"] for r in paper})==120
    assert len(paper)>=480 and all(r["event_replay_valid"]=="True" for r in paper)
    paper_over=rows("paper_table_overhead.csv")
    assert len({r["case"] for r in paper_over})==120
    assert {int(r["overhead_us"]) for r in paper_over}=={0,100,500,1000,5000,10000}
    assert all(r["event_replay_valid"]=="True" for r in paper_over)
    for path in sorted((OUT/"paper_queue_schedules").glob("seed_*.json.gz")):
        with gzip.open(path,"rt",encoding="utf-8") as f:doc=json.load(f)
        assert len(doc["cases"])==4
        for case in doc["cases"]:
            jobs=circuit_map(case["queue"])
            assert len(case["schedules"])==4
            for raw in case["schedules"]:
                assert replay_serialized(raw,jobs,170,10,False)["valid"]
    mt=rows("mts_representative_validation.csv")
    assert len(mt)>=18
    assert all(r["event_replay_valid"]=="True" for r in mt)
    assert all(r["all_transport_zero"]=="True" for r in mt)
    assert all(r["physical_capacity_checked"]=="True" and r["cx_event_complete"]=="True" for r in mt)
    mt_trace_count=sum(validate_mts_traces(r,"source_cx_events","mts_makespan_us",10) for r in mt)
    mt8=rows("mts_capacity8_validation.csv")
    assert len(mt8)>=6 and all(r["all_transport_zero"]=="True" for r in mt8)
    assert all(r["physical_capacity_checked"]=="True" and r["cx_event_complete"]=="True" for r in mt8)
    assert all(r["physical_makespan_us"] and int(r["gate_events"])>0 for r in mt8)
    mt8_trace_count=sum(validate_mts_traces(r,"gate_events","physical_makespan_us",8) for r in mt8)
    paper_mt=rows("paper_table_mts_validation.csv")
    assert len(paper_mt)>=8 and all(r["event_replay_valid"]=="True" for r in paper_mt)
    assert all(r["physical_capacity_checked"]=="True" and r["cx_event_complete"]=="True" for r in paper_mt)
    paper_mt_trace_count=sum(validate_mts_traces(r,"gate_events","physical_makespan_us",10) for r in paper_mt)
    metadata=json.loads((OUT/"metadata.json").read_text())
    assert metadata["device"]=="2 traps x 10 ions, comm_cap=0"
    print(json.dumps({"heldout_queues":len(held),"primary_rows":len(primary),
        "manifest_cases":len(manifests["cases"]),
        "independently_revalidated_schedules":checked_schedules,"mts_replays":len(mt),
        "alpha_trace_replays":alpha_trace_count,"joint_oracle_trace_replays":exact_trace_count,
        "independent_joint_optimum_checks":len(independent),
        "capacity8_trace_replays":cap_trace_count,"paper_queue_cases":len({r["case"] for r in paper}),
        "paper_mts_replays":len(paper_mt),
        "independently_checked_mts_event_traces":mt_trace_count+mt8_trace_count+paper_mt_trace_count,
        "all_event_replays_valid":True,"result_directory":str(OUT)},indent=2))


if __name__=="__main__":
    main()
