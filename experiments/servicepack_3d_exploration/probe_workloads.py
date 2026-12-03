#!/usr/bin/env python3
"""Rebuild the fixed probe suite from local circuits and the unmodified MTS bridge.

Outputs are isolated under results/reproduction.  The only hand-authored circuits
are two tiny CNOT DAGs used to isolate dependency-pattern effects; their QASM is
written beside the compiled MTS traces and is explicitly marked synthetic.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import platform
import sys
import time
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results" / "reproduction"
MTS_OUT = OUT / "mts"
EXEC_OUT = OUT / "execution"
for p in (ROOT, ROOT / "scripts", ROOT / "experiments" / "pccs_gonogo", HERE,
          ROOT / "experiments" / "servicepack_v2", ROOT / "experiments" / "servicepack_fast"):
    sys.path.insert(0, str(p))

import compiler as mts_bridge
from engine import execute, validate
from event_scheduler import exact_event_schedule
from circpack.model import Circuit
from circpack.schedulers import _circpack_worker
import fast_scheduler
import scheduler as service_scheduler


def _circuit(name: str, cid: str | None = None) -> Circuit:
    row = mts_bridge.CATALOG[name]
    return Circuit(cid or name, name, ROOT / row["source_qasm"], int(row["width"]),
                   int(row["depth"]), len(row["cx_events"]))


def _queue_doc(tag: str, method: str, queue: list[Circuit]) -> dict:
    if method == "circpack":
        result = _circpack_worker(queue, worker=0, alpha=170)
        placements = result.placements
        provenance = "circpack.schedulers._circpack_worker, local repository source"
        placement_cpu_s = result.scheduling_seconds
    elif method == "fastf":
        result = fast_scheduler.fast_f(queue, alpha=170, overhead_us=0)
        placements = result["placements"]
        provenance = "experiments/servicepack_fast.fast_scheduler.fast_f"
        placement_cpu_s = result["algorithm_cpu_s"]
    elif method == "lpt":
        result = service_scheduler.lpt_schedule(queue, alpha=170, capacity=10)
        placements = result["placements"]
        provenance = "experiments/servicepack_v2.scheduler.lpt_schedule"
        placement_cpu_s = result["algorithm_cpu_s"]
    else:
        raise ValueError(method)
    jobs = []
    for p in placements:
        if isinstance(p, dict):
            jobs.append({"id": p["circuit_id"], "name": p["name"], "mapping": p["mapping"]})
        else:
            jobs.append({"id": p.circuit_id, "name": p.circuit_name, "mapping": p.qubit_mapping})
    doc = _compile_timed(jobs, tag)
    doc["placement_provenance"] = provenance
    doc["placement_cpu_s"] = placement_cpu_s
    (MTS_OUT / tag / f"{tag}.json").write_text(json.dumps(doc, indent=2))
    return doc


def _compile_timed(jobs, tag: str) -> dict:
    wall0=time.perf_counter();cpu0=time.process_time()
    doc=mts_bridge.compile_jobs(jobs,traps=2,capacity=10,tag=tag,out=MTS_OUT/tag)
    doc["mts_compile_cpu_s"]=time.process_time()-cpu0
    doc["mts_compile_wall_s"]=time.perf_counter()-wall0
    return doc


def _map_for_partition(side0: set[int], width: int) -> list[int]:
    side1 = set(range(width)) - side0
    assert len(side0) == 9 and len(side1) == 8
    mapping = [-1] * width
    for physical, logical in enumerate(sorted(side0)):
        mapping[logical] = physical
    for physical, logical in enumerate(sorted(side1), start=10):
        mapping[logical] = physical
    return mapping


def _balanced_partitions(name: str, side0_size: int = 9):
    row = mts_bridge.CATALOG[name]
    width = int(row["width"])
    edges = [tuple(g["qubits"]) for g in row["cx_events"]]
    scored = []
    for comb in itertools.combinations(range(width), side0_size):
        s0 = set(comb)
        cut = sum((u in s0) != (v in s0) for u, v in edges)
        scored.append((cut, comb))
    lo = min(scored)
    hi = max(scored, key=lambda x: (x[0], tuple(-q for q in x[1])))
    return edges, lo, hi


def _emit_qec_cases() -> list[tuple[str, dict]]:
    qname = "qec9xz_n17"
    partition_cpu0=time.process_time()
    edges, min_result, max_result = _balanced_partitions(qname)
    partition_search_cpu_s=time.process_time()-partition_cpu0
    qrow = mts_bridge.CATALOG[qname]
    grover = "grover_n2"
    qmap_local = list(range(9)) + list(range(10, 18))
    candidates = [
        ("qec_grover_default", qmap_local, [9, 18], ["qec", "grover"]),
        ("mincut_qec_first", _map_for_partition(set(min_result[1]), 17), [9, 18], ["qec", "grover"]),
        ("mincut_grover_first", _map_for_partition(set(min_result[1]), 17), [9, 18], ["grover", "qec"]),
        ("maxcut_qec_first", _map_for_partition(set(max_result[1]), 17), [9, 18], ["qec", "grover"]),
        ("maxcut_grover_first", _map_for_partition(set(max_result[1]), 17), [9, 18], ["grover", "qec"]),
    ]
    records=[]
    for tag,qmap,gmap,order in candidates:
        jobs_by_id={"qec":{"id":"qec","name":qname,"mapping":qmap},
                    "grover":{"id":"grover","name":grover,"mapping":gmap}}
        doc=_compile_timed([jobs_by_id[k] for k in order],tag)
        doc["candidate_metadata"]={"qec_partition_side0":sorted(set(i for i,x in enumerate(qmap) if x<10)),
            "cut_edges":sum((u in set(i for i,x in enumerate(qmap) if x<10)) !=
                            (v in set(i for i,x in enumerate(qmap) if x<10)) for u,v in edges),
            "partition_min_cut":min_result[0],"partition_max_cut":max_result[0],"tenant_serialization":order,
            "partition_search_cpu_s":partition_search_cpu_s,
            "scope_note":"qec9xz_n17 width 17 exceeds one 10-ion trap; outside original CircPack/F input domain"}
        (MTS_OUT/tag/f"{tag}.json").write_text(json.dumps(doc,indent=2))
        records.append((tag,doc))
    return records


def _custom_cx(name: str, gates: list[tuple[int,int]]) -> dict:
    return {"benchmark":name,"width":4,
            "cx_events":[{"sequence_index":i,"qubits":[a,b]} for i,(a,b) in enumerate(gates)]}


def _dependency_depth(gates: list[tuple[int,int]]) -> int:
    last={};depth=0
    for a,b in gates:
        d=max(last.get(a,0),last.get(b,0))+1
        last[a]=last[b]=d
        depth=max(depth,d)
    return depth


def _emit_pattern_cases() -> list[tuple[str,dict]]:
    # Same W=4, CX-depth=2 and 3 CXs.  A executes two local gates before one
    # inter-trap gate. B executes the inter-trap gate first, then two local gates.
    fanin=[(0,2),(1,3),(0,1)]
    fanout=[(0,1),(0,2),(1,3)]
    for name,gates in (("pattern_fanin",fanin),("pattern_fanout",fanout)):
        qasm=("OPENQASM 2.0;\ninclude \"qelib1.inc\";\nqreg q[4];\n"+
              "".join(f"cx q[{a}],q[{b}];\n" for a,b in gates))
        path=OUT/"inputs"/f"{name}.qasm";path.parent.mkdir(parents=True,exist_ok=True);path.write_text(qasm)
    mts_bridge.CATALOG["pattern_fanin"]=_custom_cx("pattern_fanin",fanin)
    mts_bridge.CATALOG["pattern_fanout"]=_custom_cx("pattern_fanout",fanout)
    assignments={
      "pattern_AA_cross":[("a0","pattern_fanin",[0,10,1,11]),("a1","pattern_fanin",[2,12,3,13])],
      "pattern_AB_cross":[("a0","pattern_fanin",[0,10,1,11]),("b1","pattern_fanout",[2,12,3,13])],
      "pattern_BB_cross":[("b0","pattern_fanout",[0,10,1,11]),("b1","pattern_fanout",[2,12,3,13])],
    }
    out=[]
    for tag,items in assignments.items():
        jobs=[{"id":jid,"name":nm,"mapping":mp} for jid,nm,mp in items]
        doc=_compile_timed(jobs,tag)
        doc["candidate_metadata"]={"synthetic_isolation_case":True,"width_per_tenant":4,
            "depth_per_tenant":2,"cx_per_tenant":3,"computed_dependency_depths":{"pattern_fanin":_dependency_depth(fanin),"pattern_fanout":_dependency_depth(fanout)},
            "patterns":{"pattern_fanin":fanin,"pattern_fanout":fanout},
            "scope_note":"valid hand-authored QASM used only to isolate dependency-order effects; MTS emits all durations and transports"}
        (MTS_OUT/tag/f"{tag}.json").write_text(json.dumps(doc,indent=2))
        out.append((tag,doc))
    local_queue=[Circuit("a0","pattern_fanin",OUT/"inputs"/"pattern_fanin.qasm",4,2,3),
                 Circuit("b1","pattern_fanout",OUT/"inputs"/"pattern_fanout.qasm",4,2,3)]
    for name,method in (("pattern_AB_trap_local","circpack"),("pattern_AB_fastf_local","fastf")):
        doc=_queue_doc(name,method,local_queue)
        out.append((name,doc))
    return out


def _resource_profile(doc: dict, result: dict) -> tuple[dict,dict]:
    by_id={e["id"]:e for e in result["events"]}
    busy=Counter();overlap={}
    for raw in doc["events"]:
        e=by_id[raw["id"]]
        phase_start=e["start_us"]
        for ph in raw.get("resource_phases",[]):
            dur=int(ph["duration_us"])
            for resource in ph["resources"]:
                busy[resource]+=dur
            phase_start+=dur
    gates=Counter();ops=Counter()
    for e in doc["events"]:
        ops[e["operation"]]+=1
        if e["operation"]=="Gate":gates[str(e["info"]["trap"])]+=e["duration_us"]
        if e["info"].get("embedded_gate_swap_us",0):
            gates[str(e["info"]["trap"])]+=e["info"]["embedded_gate_swap_us"]
    return ({"operation_counts":dict(ops),"gate_us_by_trap":dict(gates),"resource_busy_us":dict(busy)},
            {"cross_tenant_ready_stall_exposure_us":result["cross_tenant_ready_stall_us"],
             "resource_wait_exposure_us":result["resource_wait_us"],
             "tenant_completion_us":result["tenant_completion_us"],
             "resource_utilization":result["resource_utilization"]})


def _sha256(path: Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1<<20),b""):h.update(b)
    return h.hexdigest()


def main() -> None:
    for p in (OUT,MTS_OUT,EXEC_OUT):p.mkdir(parents=True,exist_ok=True)
    q=[_circuit("4gt13_92","pair_c0000"),_circuit("mod5mils_65","pair_c0001")]
    docs=[]
    for policy in ("circpack","fastf","lpt"):
        doc=_queue_doc(f"control_{policy}",policy,q)
        docs.append((doc["tag"],doc))
    # Explicit cross-trap route candidate for the same pair; this is a stress case,
    # not a baseline placement for width<=10 CircPack workloads.
    doc=_compile_timed([
      {"id":"j0","name":"4gt13_92","mapping":[0,1,2,10,11]},
      {"id":"j1","name":"mod5mils_65","mapping":[3,4,5,12,13]}],tag="cross_small_pair")
    docs.append((doc["tag"],doc))
    docs.extend(_emit_qec_cases())
    docs.extend(_emit_pattern_cases())

    rows=[];exact_rows=[]
    for tag,doc in docs:
        expected_cx=sum(len(mts_bridge.CATALOG[j["name"]]["cx_events"]) for j in doc["jobs"])
        actual_gates=[e for e in doc["events"] if e["operation"]=="Gate"]
        if len(actual_gates)!=expected_cx or len({e.get("source_cx_id") for e in actual_gates})!=expected_cx:
            raise AssertionError(f"CX conservation failed for {tag}: expected={expected_cx} actual={len(actual_gates)}")
        (MTS_OUT/tag/f"{tag}.json").write_text(json.dumps(doc,indent=2))
        for policy in ("circpack","greedy","phase"):
            res=execute(doc,mode="constrained",policy=policy)
            verdict=validate(doc,res,config={},physical=True)
            assert verdict["valid"] and verdict["physical_capacity_checked"]
            profile,diag=_resource_profile(doc,res)
            display={"circpack":"mts_input_priority","greedy":"resource_ready_greedy","phase":"phase_aware"}[policy]
            schedpath=EXEC_OUT/f"{tag}_{display}.json"
            schedpath.write_text(json.dumps(res,indent=2))
            rows.append({"case":tag,"scheduler":display,"event_count":len(doc["events"]),
                "physical_makespan_us":res["physical_makespan_us"],"cross_tenant_ready_stall_exposure_us":res["cross_tenant_ready_stall_us"],
                "scheduler_cpu_s":res["scheduler_cpu_s"],"placement_cpu_s":doc.get("placement_cpu_s"),
                "mts_compile_cpu_s":doc.get("mts_compile_cpu_s"),"mts_compile_wall_s":doc.get("mts_compile_wall_s"),"valid":verdict["valid"],
                "peak_trap_occupancy":json.dumps(verdict["peak_trap_occupancy"],sort_keys=True),
                "operation_counts":json.dumps(profile["operation_counts"],sort_keys=True),
                "gate_us_by_trap":json.dumps(profile["gate_us_by_trap"],sort_keys=True),
                "resource_busy_us":json.dumps(profile["resource_busy_us"],sort_keys=True),
                "tenant_completion_us":json.dumps(diag["tenant_completion_us"],sort_keys=True),
                "trace":str(schedpath.relative_to(HERE))})
        exact=exact_event_schedule(doc,time_limit_s=30)
        (EXEC_OUT/f"{tag}_exact.json").write_text(json.dumps(exact,indent=2))
        exact_rows.append({"case":tag,"events":len(doc["events"]),"exact_makespan_us":exact["physical_makespan_us"],
            "optimal":exact["solver_optimal"],"gap":exact.get("solver_gap"),"binary_order_variables":exact["binary_order_variables"],
            "solver_cpu_s":exact["solver_cpu_s"],"validation":exact["validation"]["valid"]})
    for path,records in ((OUT/"policy_metrics.csv",rows),(OUT/"fixed_route_oracle.csv",exact_rows)):
        with path.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
    route_cases={"qec_grover_default","mincut_qec_first","mincut_grover_first",
                 "maxcut_qec_first","maxcut_grover_first"}
    exact_by_case={r["case"]:r for r in exact_rows}
    doc_by_case={tag:doc for tag,doc in docs}
    greedy_by_case={r["case"]:r for r in rows if r["scheduler"]=="resource_ready_greedy"}
    route_rows=[]
    for case in sorted(route_cases):
        d=doc_by_case[case];x=exact_by_case[case];p=greedy_by_case[case]
        op=Counter(e["operation"] for e in d["events"])
        meta=d.get("candidate_metadata",{})
        route_rows.append({"candidate":case,"cut_edges":meta.get("cut_edges","default"),
            "tenant_serialization":"-".join(meta.get("tenant_serialization",[j["id"] for j in d["jobs"]])),
            "makespan_exact_us":x["exact_makespan_us"],"greedy_us":p["physical_makespan_us"],
            "cx_events":op["Gate"],"split_events":op["Split"],"move_events":op["Move"],"merge_events":op["Merge"],
            "placement_cpu_s":d.get("placement_cpu_s"),"mts_compile_cpu_s":d.get("mts_compile_cpu_s"),
            "exact_solver_cpu_s":x["solver_cpu_s"],"exact_optimal":x["optimal"]})
    with (OUT/"route_candidate_search.csv").open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(route_rows[0]));w.writeheader();w.writerows(route_rows)
    chosen=min(route_rows,key=lambda r:(r["makespan_exact_us"],r["candidate"]))
    default=next(r for r in route_rows if r["candidate"]=="qec_grover_default")
    route_total_cpu=sum((doc_by_case[r["candidate"]].get("placement_cpu_s") or 0)+
                        (doc_by_case[r["candidate"]].get("mts_compile_cpu_s") or 0)+
                        (exact_by_case[r["candidate"]].get("solver_cpu_s") or 0) for r in route_rows)
    route_total_cpu += float(doc_by_case["mincut_qec_first"].get("candidate_metadata",{}).get("partition_search_cpu_s",0.0))
    (OUT/"route_candidate_search.json").write_text(json.dumps({
        "selection_metric":"minimum fixed-route MTS event makespan",
        "candidate_count":len(route_rows),"best_candidate":chosen["candidate"],
        "best_makespan_us":chosen["makespan_exact_us"],"default_makespan_us":default["makespan_exact_us"],
        "improvement_vs_default_percent":100*(default["makespan_exact_us"]-chosen["makespan_exact_us"])/default["makespan_exact_us"],
        "sum_candidate_cpu_s_including_partition_enumeration_compile_and_exact_evaluation":route_total_cpu,
        "scope":"small fixed candidate set for one width-17 QEC circuit plus one 2-qubit Grover circuit; candidate maps and serialization order only; MTS route is recompiled; no claim of global optimum"},indent=2))
    try:
        qccdsim_commit=subprocess.check_output(["git","-C",str(ROOT/".."/"external"/"QCCDSim"),"rev-parse","HEAD"],text=True).strip()
    except Exception:qccdsim_commit="unavailable"
    manifest={"python":platform.python_version(),"repository_commit":subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD"],text=True).strip(),
        "qccdsim_commit":qccdsim_commit,"mts_compiler_git_metadata":"not present in local directory",
        "scipy":__import__("scipy").__version__,
        "numpy":__import__("numpy").__version__,"workload_count":len(docs),"compile_model":"MTS FM legacy CX+transport; 2 traps x 10; comm_cap=0",
        "hardware_config":{"topology":"linear two-Trap QCCD","traps":2,"capacity_per_trap":10,"comm_cap":0,"gate_model":"FM",
            "gate_time_us_at_capacity_10":100,"split_merge_us":80,"shuttle_us":5,
            "degree_2_junction_cross_us":5,"swap_type":"GateSwap","serial_trap_ops":1,
            "serial_communication":0,"global_serial_lock":0},
        "event_model":"MTS emitted durations and dependencies; fixed route; event starts optimized by greedy/phase/MILP",
        "exact_scope":"minimum makespan for each fixed MTS route event DAG; not joint global route optimum",
        "source_sha256":{str(p.relative_to(ROOT)): _sha256(p) for p in [HERE/"probe_workloads.py",HERE/"event_scheduler.py",ROOT/"experiments"/"pccs_gonogo"/"compiler.py",ROOT/"experiments"/"pccs_gonogo"/"engine.py",ROOT/"results"/"native_compilation"/"compiled_cx.json"]}}
    external_root=ROOT.parent/"external"
    manifest["external_source_sha256"]={str(p):_sha256(p) for p in [external_root/"QCCDSim"/"machine.py",
        external_root/"MTS-QCCD-Compiler"/"mts"/"ejf_schedule.py",external_root/"MTS-QCCD-Compiler"/"mts"/"run.py"] if p.is_file()}
    (OUT/"manifest.json").write_text(json.dumps(manifest,indent=2))
    print(json.dumps({"cases":len(docs),"policy_rows":len(rows),"exact_rows":len(exact_rows),"out":str(OUT)},indent=2))


if __name__=="__main__":main()
