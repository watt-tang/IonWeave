#!/usr/bin/env python3
"""Run paired ServicePack placement, batching and compiler-feedback experiments."""
from __future__ import annotations

import collections
import csv
import hashlib
import itertools
import json
import platform
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
TRACES = OUT / "traces"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "pccs_gonogo"))
sys.path.insert(0, str(HERE))

from circpack.model import Circuit
from compiler import CATALOG, compile_jobs
from engine import execute, validate
from servicepack import (ALPHA, DEVICE_QUBITS, FM_GATE_US, TRAP_CAPACITY,
    candidate_assignments, compiler_guided_schedule, cotenant_schedule,
    exact_batch_schedule, exact_service_assignment, finish_schedule, lpt_schedule,
    original_schedule, pack_fixed_assignment, placement_order, schedule_invariants,
    service_bound_assignment, service_bound_schedule)

TABLE3 = {r["benchmark"]: r for r in csv.DictReader(open(ROOT / "results" / "reference_table3.csv", newline="", encoding="utf-8"))}
PHYSICAL_CACHE: dict[tuple, dict] = {}
COMPILER_CALLS = 0
COMPILER_CPU_S = 0.0
ORACLE_ROWS = []
RUN_SEEDS = (31001, 31002, 31003)


def revision(path: Path | str) -> str | None:
    p = subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else None


def make_queue(case: str, names: list[str]) -> list[Circuit]:
    result=[]
    for i,name in enumerate(names):
        row=TABLE3[name]
        gates=len(CATALOG[name]["cx_events"])
        if gates!=int(row["two_qubit_gates"]):
            raise AssertionError(f"CX count mismatch for {name}: catalog={gates}, Table3={row['two_qubit_gates']}")
        result.append(Circuit(f"{case}_c{i:04d}",name,Path(""),int(row["width"]),int(row["depth"]),gates))
    return result


def load_exploration_workloads() -> dict[str,list[str]]:
    p=ROOT/"experiments"/"shuttle_aware_packing_pilot"/"results"/"workloads.json"
    doc=json.loads(p.read_text())
    return {**doc["fixed"],**doc["random"]}


def generate_validation_workloads() -> dict[str,list[str]]:
    pool=[n for n,r in CATALOG.items() if int(r["width"])<=TRAP_CAPACITY and len(r["cx_events"])>0]
    out={}
    for seed in RUN_SEEDS:
        rng=random.Random(seed)
        stream=[rng.choice(pool) for _ in range(200)]
        for n in (20,100,200):
            out[f"independent_s{seed}_n{n}"]=stream[:n]
    return out


def lifetime_dependencies(jobs: list[Circuit], placements: list[dict]) -> list[dict]:
    """Pass time-multiplexed physical-ion lifetimes to the unchanged MTS bridge."""
    byid={p["circuit_id"]:p for p in placements}
    ordered=sorted(jobs,key=lambda j:(byid[j.circuit_id]["local_start_layer"],
                                      byid[j.circuit_id]["local_end_layer"],j.circuit_id))
    last_on_ion={};result=[]
    for job in ordered:
        p=byid[job.circuit_id]
        deps=set()
        for q in p["mapping"]:
            if q in last_on_ion:
                prev_id,prev_end=last_on_ion[q]
                if prev_end>p["local_start_layer"]:
                    raise AssertionError(f"overlapping physical-ion lifetime q{q}: {prev_id}/{job.circuit_id}")
                deps.add(prev_id)
        result.append({"id":job.circuit_id,"name":job.name,"mapping":list(p["mapping"]),
                       "depends_jobs":sorted(deps),"placement":p})
        for q in p["mapping"]:last_on_ion[q]=(job.circuit_id,p["local_end_layer"])
    return result


def _source_gate_pairs(job: dict) -> collections.Counter:
    m=job["mapping"]
    return collections.Counter(tuple(sorted((m[a],m[b]))) for g in CATALOG[job["name"]]["cx_events"]
                                for a,b in [g["qubits"]])


def physical_eval(jobs: list[Circuit], placements: list[dict], tag: str) -> dict:
    """Compile one trap-local batch with MTS, resource-schedule it, replay-check it."""
    global COMPILER_CALLS, COMPILER_CPU_S
    job_docs=lifetime_dependencies(jobs,placements)
    key=tuple((j["id"],j["name"],tuple(j["mapping"]),tuple(j["depends_jobs"])) for j in job_docs)
    if key in PHYSICAL_CACHE:
        return {**PHYSICAL_CACHE[key],"cache_hit":True,"compile_cpu_s":PHYSICAL_CACHE[key]["compile_cpu_s"]}
    safe="".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in tag)
    safe=f"{safe}_{hashlib.sha256(repr(key).encode()).hexdigest()[:12]}"
    out=TRACES/"compiled"
    start=time.process_time()
    doc=compile_jobs([{k:j[k] for k in ("id","name","mapping","depends_jobs")} for j in job_docs],
                     traps=2,capacity=TRAP_CAPACITY,tag=safe,out=out)
    result=execute(doc,mode="constrained",policy="greedy")
    checked=validate(doc,result,config={},physical=True)
    if not checked.get("valid") or not checked.get("physical_capacity_checked"):
        raise AssertionError(f"event replay invalid: {safe}: {checked}")
    expected={j["id"]:_source_gate_pairs(j) for j in job_docs}
    actual=collections.defaultdict(collections.Counter)
    opcounts=collections.Counter()
    for e in doc["events"]:
        opcounts[e["operation"]]+=1
        if e["operation"]=="Gate":
            if len(e["ions"])!=2:raise AssertionError("malformed 2Q event")
            actual[e["tenant"]][tuple(sorted(e["ions"]))]+=1
            if int(e["duration_us"])!=FM_GATE_US:
                raise AssertionError(f"unexpected FM local gate service: {e['duration_us']} us")
    if actual!=expected:raise AssertionError(f"CX multiset changed in {safe}")
    if opcounts["Split"] or opcounts["Move"] or opcounts["Merge"]:
        raise AssertionError(f"trap-local ServicePack candidate unexpectedly shuttled: {safe}: {opcounts}")
    elapsed=time.process_time()-start
    COMPILER_CALLS+=1;COMPILER_CPU_S+=elapsed
    trace=TRACES/"execution"/f"{safe}.json";trace.parent.mkdir(parents=True,exist_ok=True)
    trace.write_text(json.dumps({"doc":doc,"result":result,"validation":checked},indent=2))
    metric={"physical_makespan_us":int(result["physical_makespan_us"]),
        "gate_events":opcounts["Gate"],"split_events":opcounts["Split"],
        "move_events":opcounts["Move"],"merge_events":opcounts["Merge"],
        "transport_routine_us":sum(e["duration_us"] for e in doc["events"] if e["operation"]!="Gate"),
        "resource_utilization":result["resource_utilization"],
        "tenant_completion_us":result["tenant_completion_us"],
        "events":result["events"],"trace_tag":safe,"trace_path":str(trace.relative_to(OUT)),
        "compile_cpu_s":elapsed,"cache_hit":False,"validation":checked}
    PHYSICAL_CACHE[key]=metric
    return metric


def _json_schedule(schedule: dict) -> dict:
    batches=[]
    for b in schedule["batches"]:
        batches.append({k:v for k,v in b.items() if k!="jobs"})
        batches[-1]["jobs"]=[{"circuit_id":j.circuit_id,"name":j.name,"width":j.width,
                               "depth":j.depth,"two_qubit_gates":j.two_qubit_gates} for j in b["jobs"]]
    return {k:v for k,v in schedule.items() if k not in ("batches","placements")} | {
        "batches":batches,"placements":schedule["placements"]}


def evaluate_schedule(case: str, schedule: dict, *, write_events: bool = True) -> tuple[dict,list[dict],list[dict]]:
    physical_total=0;batch_rows=[];tenant_rows=[];event_rows=[];resource_busy=collections.Counter()
    compiler_calls=0;compiler_cpu=0.0;offset=0
    for i,b in enumerate(schedule["batches"]):
        tag=f"{case}_{schedule['method']}_b{i:03d}"
        metric=physical_eval(b["jobs"],b["placements"],tag)
        physical_total+=metric["physical_makespan_us"]
        if not metric["cache_hit"]:compiler_calls+=1
        compiler_cpu+=metric["compile_cpu_s"]
        for resource,ratio in metric["resource_utilization"].items():
            resource_busy[resource]+=float(ratio)*metric["physical_makespan_us"]
        batch_rows.append({"case":case,"method":schedule["method"],"batch":i,
            "tenant_count":len(b["jobs"]),"cx_gates":b["gate_total"],
            "trap0_service_us":b["trap_service_us"][0],"trap1_service_us":b["trap_service_us"][1],
            "service_bound_us":b["service_bound_us"],"logical_makespan_layers":b["logical_makespan_layers"],
            "physical_makespan_us":metric["physical_makespan_us"],"moves":metric["move_events"],
            "splits":metric["split_events"],"merges":metric["merge_events"],
            "cutoff_after":b.get("cutoff_after",False),"trace_tag":metric["trace_tag"],
            "compile_cache_hit":metric["cache_hit"],"compiler_cpu_s":metric["compile_cpu_s"]})
        event_by_tenant=collections.defaultdict(list)
        for e in metric["events"]:event_by_tenant[e["tenant"]].append(e)
        for job in b["jobs"]:
            events=event_by_tenant[job.circuit_id]
            if not events:continue
            start=min(e["start_us"] for e in events);end=max(e["end_us"] for e in events)
            service=max(1,job.two_qubit_gates*FM_GATE_US)
            tenant_rows.append({"case":case,"method":schedule["method"],"circuit_id":job.circuit_id,
                "benchmark":job.name,"batch":i,"gate_count":job.two_qubit_gates,
                "logical_start_layer":next(p["global_start_layer"] for p in b["placements"] if p["circuit_id"]==job.circuit_id),
                "logical_end_layer":next(p["global_end_layer"] for p in b["placements"] if p["circuit_id"]==job.circuit_id),
                "physical_start_us":offset+start,"physical_end_us":offset+end,
                "physical_response_us":end-start,"isolated_fm_service_us":service,
                "slowdown":(end-start)/service})
        if write_events:
            for e in metric["events"]:
                event_rows.append({"case":case,"method":schedule["method"],"batch":i,
                    "event_id":e["id"],"tenant":e["tenant"],"operation":e["operation"],
                    "start_us":offset+e["start_us"],"end_us":offset+e["end_us"],
                    "duration_us":e["duration_us"],"ions":json.dumps(e["ions"]),
                    "resources":json.dumps(e["resources"]),"depends":json.dumps(e["depends"]),
                    "trace_tag":metric["trace_tag"]})
        offset+=metric["physical_makespan_us"]
    total_jobs=sum(len(b["jobs"]) for b in schedule["batches"])
    gate_total=sum(b["gate_total"] for b in schedule["batches"])
    gatezone_busy=sum(v for k,v in resource_busy.items() if k.startswith("gate_zone:"))
    makespan=max(1,physical_total)
    guided=[b.get("compiler_feedback",{}) for b in schedule["batches"]]
    guided_candidates=[c for b in guided for c in b.get("measured_candidates",[])]
    if schedule["method"].startswith("P3_compiler_"):
        compiler_calls_required=sum(len(b.get("measured_candidates",[])) for b in guided)
        compiler_cpu=sum(float(c.get("compile_cpu_s",0.0)) for c in guided_candidates)
        unique_calls=len({c.get("trace_tag") for c in guided_candidates})
    else:
        compiler_calls_required=len(batch_rows)
        unique_calls=len({r["trace_tag"] for r in batch_rows})
    summary={"case":case,"method":schedule["method"],"tenant_count":total_jobs,
        "total_2q_gates":gate_total,"batch_count":len(schedule["batches"]),
        "cutoff_count":schedule["cutoff_count"],
        "logical_makespan_layers":schedule["logical_makespan_layers"],
        "logical_utilization_percent":schedule["logical_utilization_percent"],
        "physical_makespan_model_us":physical_total,
        "throughput_jobs_per_second":total_jobs*1_000_000/makespan,
        "mean_tenant_slowdown":statistics.mean(r["slowdown"] for r in tenant_rows) if tenant_rows else 0.0,
        "max_tenant_slowdown":max((r["slowdown"] for r in tenant_rows),default=0.0),
        "mean_service_imbalance_percent":statistics.mean(
            100*abs(b["trap_service_us"][0]-b["trap_service_us"][1])/max(1,sum(b["trap_service_us"]))
            for b in schedule["batches"]),
        "mean_gate_zone_utilization_percent":100*gatezone_busy/(2*makespan),
        "moves":sum(int(r["moves"]) for r in batch_rows),
        "splits":sum(int(r["splits"]) for r in batch_rows),
        "merges":sum(int(r["merges"]) for r in batch_rows),
        "compiler_calls_required":compiler_calls_required,"unique_compiler_traces_used":unique_calls,
        "actual_new_compiler_invocations":compiler_calls,"compiler_cpu_s_estimated_cold":compiler_cpu,
        "algorithm_cpu_s":schedule["algorithm_cpu_s"],"detail":json.dumps(schedule.get("detail",{}),sort_keys=True)}
    return summary,batch_rows,tenant_rows,event_rows


def build_small_schedules(case: str, queue: list[Circuit]) -> dict[str,dict]:
    a=original_schedule(queue)
    result={a["method"]:a}
    result["B_gate_lpt"]=lpt_schedule(queue,False)
    result["B_service_lpt"]=lpt_schedule(queue,True)
    result["C_exact_batch_balance"]=exact_batch_schedule(queue,a)
    result["P1_service_bound"]=service_bound_schedule(queue,a)
    result["P2_cotenant_service_aware"]=cotenant_schedule(queue)
    return result


def exact_physical_oracle(case: str, anchor: dict) -> tuple[dict,list[dict]]:
    """Enumerate every binary Trap assignment for small fixed-alpha batches."""
    batches=[];offset=0;candidate_rows=[]
    for bi,b in enumerate(anchor["batches"]):
        jobs=b["jobs"]
        if len(jobs)>12:raise ValueError("small physical oracle cap exceeded")
        assignments=[]
        if len(jobs)==1:
            masks=[(0,)]
        else:
            masks=[(0,)+tail for tail in itertools.product((0,1),repeat=len(jobs)-1)]
        best=None
        for index,bits in enumerate(masks):
            assignment={j.circuit_id:bits[k] for k,j in enumerate(jobs)}
            packed=pack_fixed_assignment(jobs,assignment,bi,offset)
            metric=physical_eval(jobs,packed["placements"],f"{case}_exact_oracle_b{bi}_m{index}")
            row={"case":case,"batch":bi,"candidate":index,"assignment":json.dumps(assignment,sort_keys=True),
                 "trap_service_us":json.dumps(packed["trap_service_us"]),
                 "physical_makespan_us":metric["physical_makespan_us"],
                 "trace_tag":metric["trace_tag"],"valid":True}
            candidate_rows.append(row)
            choice=(metric["physical_makespan_us"],max(packed["trap_service_us"]),bits)
            if best is None or choice<best[0]:best=(choice,packed)
        selected=best[1]
        selected["cutoff_after"]=b.get("cutoff_after",False)
        batches.append(selected);offset+=selected["logical_makespan_layers"]
    schedule=finish_schedule("C_exact_physical_oracle",batches,
        detail={"domain":"all whole-circuit Trap assignments for each Original batch; exact MTS event objective",
                "candidate_assignments":len(candidate_rows)})
    return schedule,candidate_rows


def csv_write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    if not rows:return
    fields=list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)


def main():
    OUT.mkdir(parents=True,exist_ok=True);TRACES.mkdir(parents=True,exist_ok=True)
    exploration=load_exploration_workloads()
    validation=generate_validation_workloads()
    workloads={**exploration,**validation}
    (OUT/"workloads.json").write_text(json.dumps({"exploration_reused":exploration,
        "validation_seed_policy":{"seeds":RUN_SEEDS,"sizes":[20,100,200],"pool":"Table 3 circuits width<=10; each size is a prefix of a 200-job stream per seed"},
        "hardware":{"traps":2,"capacity_per_trap":10,"comm_cap":0,"alpha":ALPHA,
                     "MTS_gate_type":"FM","GateSwap":"enabled","serial_trap_ops":1,
                     "serial_comm":0,"global_lock":0},
        "note":"All candidates keep each circuit in one trap; batches are executed sequentially with a fresh cold ion map. No reset/cooling time is added."},indent=2))
    meta={"python":sys.version,"platform":platform.platform(),"cpu":platform.processor(),
        "circpack_commit":revision(ROOT),"qccdsim_commit":revision("/root/projects/external/QCCDSim"),
        "mts_commit":revision("/root/projects/external/MTS-QCCD-Compiler"),
        "mts_source_sha256":{},"trap_capacity":[10,10],"comm_cap":0,"alpha":ALPHA,
        "gate_service_estimator":"source MTS FM equation at trap capacity 10; verified every compiled Gate=100us",
        "physical_scope":"MTS CX + event replay; local candidates must have zero Split/Move/Merge",
        "exploration_cases":len(exploration),"validation_cases":len(validation),"seeds":list(RUN_SEEDS)}
    import hashlib as _hashlib
    for rel in ("mts/machine.py","mts/schedule.py","mts/ejf_schedule.py"):
        path=Path("/root/projects/external/MTS-QCCD-Compiler")/rel
        if path.exists():meta["mts_source_sha256"][rel]=_hashlib.sha256(path.read_bytes()).hexdigest()
    (OUT/"metadata.json").write_text(json.dumps(meta,indent=2))
    result_rows=[];batch_rows=[];tenant_rows=[];event_rows=[];schedules_doc={}
    search_rows=[];oracle_rows=[];acceptance=[]
    for case,names in workloads.items():
        queue=make_queue(case,names)
        schedules=build_small_schedules(case,queue)
        if case in exploration:
            oracle,orows=exact_physical_oracle(case,schedules["A_original_circpack"])
            schedules[oracle["method"]]=oracle;oracle_rows.extend(orows)
            budgets=(2,4,8,999)
        else:
            budgets=(2,)
        for budget in budgets:
            method=f"P3_compiler_k{budget}" if budget!=999 else "P3_compiler_all"
            cgs=compiler_guided_schedule(queue,schedules["P2_cotenant_service_aware"],budget,
                lambda jobs,placements,label: physical_eval(jobs,placements,f"{case}_{label}"),method)
            schedules[method]=cgs
            detail=cgs["detail"].get("batch_feedback",[])
            for batch_index,item in enumerate(detail):
                search_rows.append({"case":case,"method":method,"batch":batch_index,
                    "budget":budget,"candidate_count":item["candidate_count"],
                    "compiled_candidates":item["compiled_candidates"],"selected":item["selected"],
                    "physical_makespan_us":item["physical_makespan_us"]})
        case_doc={}
        for method,schedule in schedules.items():
            inv=schedule_invariants(schedule)
            if inv["tenant_count"]!=len(queue):raise AssertionError("schedule dropped a tenant")
            summary,brows,trows,erows=evaluate_schedule(case,schedule)
            result_rows.append(summary);batch_rows.extend(brows);tenant_rows.extend(trows);event_rows.extend(erows)
            serial=_json_schedule(schedule);serial["logical_validation"]=inv
            serial["physical_summary"]={k:summary[k] for k in ("physical_makespan_model_us","moves","splits","merges",
                "compiler_calls_required","compiler_cpu_s_estimated_cold")}
            case_doc[method]=serial
            acceptance.append({"case":case,"method":method,"valid":True,"tenant_count":inv["tenant_count"],
                "batch_count":inv["batch_count"],"physical_makespan_model_us":summary["physical_makespan_model_us"],
                "moves":summary["moves"],"splits":summary["splits"],"merges":summary["merges"]})
            print(f"{case} {method}: logical={summary['logical_makespan_layers']} physical={summary['physical_makespan_model_us']}us batches={summary['batch_count']}",flush=True)
        schedules_doc[case]=case_doc
    csv_write(OUT/"summary.csv",result_rows)
    csv_write(OUT/"batch_metrics.csv",batch_rows)
    csv_write(OUT/"tenant_metrics.csv",tenant_rows)
    csv_write(OUT/"event_schedule.csv",event_rows)
    csv_write(OUT/"compiler_candidate_search.csv",search_rows)
    csv_write(OUT/"exact_physical_oracle_candidates.csv",oracle_rows)
    (OUT/"schedules.json").write_text(json.dumps(schedules_doc,indent=2))
    acceptance_doc={"valid":True,"run_count":len(acceptance),"unique_physical_traces":len(PHYSICAL_CACHE),
        "compiler_calls":COMPILER_CALLS,"compiler_cpu_s":COMPILER_CPU_S,
        "checks":"per-circuit CX multiset; MTS event replay dependency/resource/location/capacity/ion conservation; trap-local no-transport invariant; Skyline non-overlap; alpha cutoff"}
    (OUT/"acceptance.json").write_text(json.dumps(acceptance_doc,indent=2))
    (OUT/"acceptance_runs.json").write_text(json.dumps(acceptance,indent=2))
    print(json.dumps(acceptance_doc,indent=2))


if __name__=="__main__":main()
