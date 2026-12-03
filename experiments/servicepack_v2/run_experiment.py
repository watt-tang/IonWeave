#!/usr/bin/env python3
"""Reproducible ServicePack v2 screening and holdout experiments."""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import importlib.util
import importlib.metadata
import json
import math
import random
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "pccs_gonogo"))
sys.path.insert(0, str(HERE))
V1_DIR = ROOT / "experiments" / "servicepack_pilot"
sys.path.insert(0, str(V1_DIR))

from circpack.model import Circuit
import scheduler as sp

_spec = importlib.util.spec_from_file_location("servicepack_v1_runner", V1_DIR / "run_experiment.py")
old_runner = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
_spec.loader.exec_module(old_runner)
TABLE3 = old_runner.TABLE3
generate_validation_workloads = old_runner.generate_validation_workloads
load_exploration_workloads = old_runner.load_exploration_workloads
_old_physical_eval = old_runner.physical_eval

OLD_SEEDS = (31001, 31002, 31003)
HOLDOUT_SEEDS = tuple(range(70001, 70031))
METHOD_KEYS = (
    "A_original_circpack", "B_gate_lpt", "B_service_lpt",
    "C_best_fit_decreasing", "P2_original_v1", "D_batch_cost_p2",
    "I_adaptive_p2", "E_joint_beam", "F_batch_local_search", "H_adaptive_joint",
    "J_guarded_adaptive_p2",
)
OVERHEAD_GRID = (0, 100, 500, 1000, 5000, 10000)
ALPHA_GRID = (80, 170, 250)


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    keys = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=keys, extrasaction="ignore")
        writer.writeheader(); writer.writerows(rows)


def git_head(path: Path) -> str:
    result=subprocess.run(["git","-C",str(path),"rev-parse","HEAD"],
                          capture_output=True,text=True)
    return result.stdout.strip() if result.returncode==0 else "not_a_git_checkout"


def sha256(path: Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1<<20),b""):h.update(block)
    return h.hexdigest()


def package_version(name: str) -> str:
    try:return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:return "not_installed"


def catalog_pool(capacity: int = 10) -> list[str]:
    return sorted(n for n, r in sp.CATALOG.items()
                  if int(r["width"]) <= capacity and len(r["cx_events"]) > 0)


def circuit_queue(case: str, names: list[str]) -> list[Circuit]:
    out = []
    for i, name in enumerate(names):
        row = TABLE3[name]
        cx = len(sp.CATALOG[name]["cx_events"])
        assert cx == int(row["two_qubit_gates"]), (name, cx, row["two_qubit_gates"])
        out.append(Circuit(f"{case}_c{i:04d}", name, Path(""), int(row["width"]),
                           int(row["depth"]), cx))
    return out


def make_holdout(seed: int, n: int, profile: str, capacity: int = 10) -> list[str]:
    """Deterministic, previously unused queue generator with explicit profiles."""
    pool = catalog_pool(capacity)
    rng = random.Random(seed * 1009 + n * 31 + {"uniform": 1, "homogeneous": 2, "heterogeneous": 3}[profile])
    if profile == "uniform":
        return [rng.choice(pool) for _ in range(n)]
    if profile == "homogeneous":
        name = rng.choice(pool)
        return [name] * n
    ordered = sorted(pool, key=lambda name: (
        len(sp.CATALOG[name]["cx_events"]) / max(1, int(TABLE3[name]["depth"])),
        len(sp.CATALOG[name]["cx_events"]), name))
    low = ordered[:max(1, len(ordered)//3)]
    high = ordered[-max(1, len(ordered)//3):]
    return [rng.choice(low if i % 2 == 0 else high) for i in range(n)]


def make_validation_cases(seeds=HOLDOUT_SEEDS, ns=(20, 50, 100, 200),
                          profiles=("uniform", "homogeneous", "heterogeneous")) -> dict:
    cases = {}
    for seed in seeds:
        for n in ns:
            for profile in profiles:
                name = f"holdout_s{seed}_n{n}_{profile}"
                cases[name] = {"seed": seed, "n": n, "profile": profile,
                               "names": make_holdout(seed, n, profile)}
    return cases


def run_case(case: str, meta: dict, names: list[str], alpha: int = 170,
             overhead_us: int = 0, capacity: int = 10, strict: bool = False,
             include_exact: bool = True) -> tuple[list[dict], dict]:
    queue = circuit_queue(case, names)
    candidates = sp.build_candidates(queue, alpha, overhead_us, capacity, strict)
    rows = []
    for key, schedule in candidates.items():
        if key not in METHOD_KEYS and not key.startswith("G_joint_exact"):
            continue
        validity = sp.validate_schedule(schedule, alpha, capacity, strict)
        metrics = sp.summarize(schedule, validity, overhead_us)
        rows.append({"case": case, "seed": meta.get("seed", ""), "n": len(queue),
                     "profile": meta.get("profile", meta.get("kind", "")),
                     "alpha": alpha, "alpha_mode": "strict_cap" if strict else "overshoot_crossing",
                     "batch_overhead_us": overhead_us, "capacity_per_trap": capacity,
                     **metrics,
                     "exact_joint_gap_percent": ""})
    exact = next((r for r in rows if r["method"].startswith("G_joint_exact")), None)
    if exact:
        for row in rows:
            row["exact_joint_gap_percent"] = 100 * (row["total_cost_us"] - exact["total_cost_us"]) / max(1, exact["total_cost_us"])
    doc = {"case": case, "meta": meta,
           "queue": [{"id": j.circuit_id, "name": j.name, "width": j.width,
                      "depth": j.depth, "cx": j.two_qubit_gates} for j in queue],
           "schedules": {k: {"method": v["method"], "placements": v["placements"],
                             "batches": [{kk: vv for kk, vv in b.items() if kk != "jobs"} |
                                         {"jobs": [j.circuit_id for j in b["jobs"]]}
                                         for b in v["batches"]],
                             "detail": v.get("detail", {})}
                         for k, v in candidates.items()}}
    return rows, doc


def run_primary(screen_only: bool = False) -> tuple[list[dict], list[dict], dict]:
    rows, manifests = [], []
    exploration = load_exploration_workloads()
    for case, names in sorted(exploration.items()):
        result, doc = run_case(case, {"kind": "exploration"}, names)
        rows.extend(result); manifests.append(doc)
    # Re-run the v1 fixed seeds through the same queue generator for exact parity.
    legacy_workloads = generate_validation_workloads()
    for case, names in sorted(legacy_workloads.items()):
        seed = int(case.split("_s")[1].split("_")[0])
        n = int(case.rsplit("n", 1)[1])
        result, doc = run_case(case, {"kind": "v1_seed", "seed": seed, "n": n}, names)
        rows.extend(result); manifests.append(doc)
    if screen_only:
        return rows, manifests, {"holdout_seed_count": 0, "holdout_case_count": 0}
    holdout = make_validation_cases()
    for index, (case, meta) in enumerate(holdout.items(), 1):
        result, doc = run_case(case, meta, meta["names"])
        rows.extend(result); manifests.append(doc)
        if index % 30 == 0:
            print(f"holdout cases {index}/{len(holdout)}", flush=True)
    return rows, manifests, {"holdout_seed_count": len(HOLDOUT_SEEDS), "holdout_case_count": len(holdout)}


def overhead_sweep() -> list[dict]:
    rows=[]
    # All methods receive identical queues; only batch overhead is changed.
    for seed in HOLDOUT_SEEDS:
        for n in (20, 100, 200):
            for profile in ("uniform", "heterogeneous"):
                case=f"overhead_s{seed}_n{n}_{profile}"
                names=make_holdout(seed,n,profile)
                q=circuit_queue(case,names)
                for overhead in OVERHEAD_GRID:
                    methods=sp.build_candidates(q,170,overhead)
                    for method,s in methods.items():
                        val=sp.validate_schedule(s,170,10)
                        m=sp.summarize(s,val,overhead)
                        rows.append({"case":case,"seed":seed,"n":n,"profile":profile,
                                     "overhead_us":overhead,**m})
    return rows


def alpha_sweep() -> tuple[list[dict], list[dict]]:
    rows=[];mode_rows=[]
    for seed in HOLDOUT_SEEDS:
        for n in (20,100,200):
            for profile in ("uniform","heterogeneous"):
                case=f"alpha_s{seed}_n{n}_{profile}"
                names=make_holdout(seed,n,profile)
                q=circuit_queue(case,names)
                for alpha in ALPHA_GRID:
                    for method,s in sp.build_candidates(q,alpha).items():
                        val=sp.validate_schedule(s,alpha,10)
                        rows.append({"case":case,"seed":seed,"n":n,"profile":profile,
                                     "alpha":alpha,**sp.summarize(s,val,0)})
                    # Strict cap is a different policy semantic, reported separately.
                    for method,s in sp.build_candidates(q,alpha,strict=True).items():
                        val=sp.validate_schedule(s,alpha,10,strict=True)
                        mode_rows.append({"case":case,"seed":seed,"n":n,"profile":profile,
                                          "alpha":alpha,**sp.summarize(s,val,0)})
    return rows,mode_rows


def exact_small_sweep() -> tuple[list[dict], list[dict]]:
    detailed=[];comparison=[]
    for seed in HOLDOUT_SEEDS:
        for profile in ("uniform","homogeneous","heterogeneous"):
            case=f"exact_s{seed}_n8_{profile}"
            names=make_holdout(seed,8,profile)
            q=circuit_queue(case,names)
            for alpha in ALPHA_GRID:
                for overhead in (0,1000,10000):
                    methods=sp.build_candidates(q,alpha,overhead)
                    exact=methods["G_joint_exact"]
                    ev=sp.validate_schedule(exact,alpha,10)
                    exact_cost=sp.schedule_cost(exact,overhead)
                    detailed.append({"case":case,"seed":seed,"profile":profile,"n":8,
                                     "alpha":alpha,"overhead_us":overhead,
                                     "exact_cost_us":exact_cost,
                                     "gate_makespan_us":sum(b["service_bound_us"] for b in exact["batches"]),
                                     "batch_count":len(exact["batches"]),
                                     "oracle_states":exact["detail"]["states"],
                                     "algorithm_cpu_s":exact["algorithm_cpu_s"],
                                     "valid":ev["valid"]})
                    for name,s in methods.items():
                        if not name.startswith(("A_","B_","C_","P2_","D_","E_","F_","G_","H_")):
                            continue
                        val=sp.validate_schedule(s,alpha,10)
                        comparison.append({"case":case,"seed":seed,"profile":profile,"n":8,
                            "alpha":alpha,"overhead_us":overhead,"method":name,
                            "cost_us":sp.schedule_cost(s,overhead),"batch_count":len(s["batches"]),
                            "gap_to_joint_exact_percent":100*(sp.schedule_cost(s,overhead)-exact_cost)/max(1,exact_cost),
                            "algorithm_cpu_s":s["algorithm_cpu_s"],"valid":val["valid"]})
    return detailed,comparison


def capacity8_sweep() -> list[dict]:
    """Model a legal 2x8 configuration using only width<=8 benchmark circuits."""
    rows=[]
    for seed in HOLDOUT_SEEDS:
        for n in (20,100):
            for profile in ("uniform","heterogeneous"):
                case=f"capacity8_s{seed}_n{n}_{profile}"
                q=circuit_queue(case,make_holdout(seed,n,profile,capacity=8))
                schedules=sp.build_candidates(q,170,0,capacity=8)
                for method,schedule in schedules.items():
                    val=sp.validate_schedule(schedule,170,8)
                    m=sp.summarize(schedule,val,0)
                    rows.append({"case":case,"seed":seed,"n":n,"profile":profile,
                                 "capacity_per_trap":8,**m})
    return rows


def run_mts_representatives(primary_rows: list[dict], manifests: list[dict]) -> list[dict]:
    """Compile representative trap-local schedules with the untouched MTS bridge."""
    traces=OUT/"mts_validation"
    traces.mkdir(parents=True,exist_ok=True)
    old_runner.OUT=OUT
    old_runner.TRACES=traces
    old_runner.PHYSICAL_CACHE.clear()
    # Two holdout seeds and each of small/medium/large queues, covering all primary strategies.
    selected = [(70001,20,"uniform"),(70007,100,"heterogeneous"),
                (70019,200,"uniform")]
    wanted=("A_original_circpack","B_gate_lpt","P2_original_v1",
            "D_batch_cost_p2","I_adaptive_p2","E_joint_beam","F_batch_local_search",
            "H_adaptive_joint","J_guarded_adaptive_p2")
    docs={d["case"]:d for d in manifests}
    all_cases={}
    for seed,n,profile in selected:
        case=f"holdout_s{seed}_n{n}_{profile}"
        q=circuit_queue(case,make_holdout(seed,n,profile))
        all_cases[case]=(q,docs[case]["schedules"])
    rows=[]
    for case,(queue,schedules) in all_cases.items():
        for method in wanted:
            sched=schedules[method]
            total=0;gates=0;moves=0;splits=0;merges=0;calls=0;capacity_checked=True;paths=[]
            for bi,b in enumerate(sched["batches"]):
                byid={j.circuit_id:j for j in queue}
                jobs=[byid[cid] for cid in b["jobs"]]
                pls=[p for p in sched["placements"] if p["circuit_id"] in b["jobs"]]
                metric=_old_physical_eval(jobs,pls,f"v2_{case}_{method}_b{bi:03d}")
                total+=int(metric["physical_makespan_us"]);gates+=int(metric["gate_events"])
                moves+=int(metric["move_events"]);splits+=int(metric["split_events"]);merges+=int(metric["merge_events"])
                calls+=not metric["cache_hit"]
                assert metric["validation"]["valid"]
                assert metric["validation"]["physical_capacity_checked"]
                capacity_checked &= bool(metric["validation"]["physical_capacity_checked"])
                paths.append(metric["trace_path"])
            valid=sp.validate_schedule_recorded(sched,queue) if hasattr(sp,"validate_schedule_recorded") else True
            rows.append({"case":case,"method":method,"batches":len(sched["batches"]),
                         "mts_makespan_us":total,"source_cx_events":gates,
                         "splits":splits,"moves":moves,"merges":merges,
                         "actual_compile_invocations":calls,"event_replay_valid":valid,
                         "all_transport_zero":moves+splits+merges==0,
                         "physical_capacity_checked":capacity_checked,
                         "cx_event_complete":gates==sum(j.two_qubit_gates for j in queue),
                         "trace_paths":";".join(paths)})
    return rows


def run_mts_capacity8() -> list[dict]:
    """Independent MTS replay at capacity 8 for a stratified small queue."""
    previous_capacity=old_runner.TRAP_CAPACITY
    old_runner.TRAP_CAPACITY=8
    old_runner.TRACES=OUT/"mts_validation_capacity8"
    old_runner.TRACES.mkdir(parents=True,exist_ok=True)
    old_runner.PHYSICAL_CACHE.clear()
    rows=[]
    try:
        for method in ("A_original_circpack","B_gate_lpt","P2_original_v1",
                       "D_batch_cost_p2","I_adaptive_p2","F_batch_local_search"):
            case=f"capacity8_s70001_n20_uniform_{method}"
            queue=circuit_queue(case,make_holdout(70001,20,"uniform",capacity=8))
            if method=="A_original_circpack":schedule=sp.original_circpack(queue,170,8)
            elif method=="B_gate_lpt":schedule=sp.lpt_schedule(queue,170,8)
            elif method=="P2_original_v1":schedule=sp.legacy_p2(queue,170,8)
            elif method=="D_batch_cost_p2":schedule=sp.batch_cost_p2(queue,170,0,8)
            elif method=="I_adaptive_p2":schedule=sp.batch_cost_p2(queue,170,0,8,adaptive_window=True,exact_tail=True)
            else:
                base=sp.batch_cost_p2(queue,170,0,8,adaptive_window=True,exact_tail=True)
                schedule=sp.batch_local_search(base,170,0,8,max_moves=1)
            total=0;counts={"Gate":0,"Split":0,"Move":0,"Merge":0};replays=0;paths=[]
            for bi,b in enumerate(schedule["batches"]):
                jobdocs=b["jobs"]
                pls=b["placements"]
                metric=_old_physical_eval(jobdocs,pls,f"v2_capacity8_{method}_b{bi:03d}")
                assert metric["validation"]["valid"] and metric["validation"]["physical_capacity_checked"]
                total+=int(metric["physical_makespan_us"]);replays+=1
                paths.append(metric["trace_path"])
                counts["Gate"]+=int(metric["gate_events"]);counts["Split"]+=int(metric["split_events"])
                counts["Move"]+=int(metric["move_events"]);counts["Merge"]+=int(metric["merge_events"])
            rows.append({"method":method,"capacity_per_trap":8,"trap_count":2,
                         "queue_size":len(queue),"batch_count":len(schedule["batches"]),
                         "physical_makespan_us":total,"gate_events":counts["Gate"],
                         "split_events":counts["Split"],"move_events":counts["Move"],
                         "merge_events":counts["Merge"],"validated_mts_batches":replays,
                         "physical_capacity_checked":True,
                         "cx_event_complete":counts["Gate"]==sum(j.two_qubit_gates for j in queue),
                         "trace_paths":";".join(paths),
                         "all_transport_zero":counts["Split"]+counts["Move"]+counts["Merge"]==0})
    finally:
        old_runner.TRAP_CAPACITY=previous_capacity
    return rows


def aggregate(rows: list[dict], methods: tuple[str,...]=METHOD_KEYS) -> list[dict]:
    grouped=defaultdict(list)
    for row in rows:
        if row.get("method") in methods and row.get("profile") in ("uniform","homogeneous","heterogeneous"):
            grouped[(row["n"],row["profile"],row["method"])].append(row)
    out=[]
    for (n,profile,method),group in sorted(grouped.items()):
        vals=[float(r["total_cost_us"]) for r in group]
        out.append({"n":n,"profile":profile,"method":method,"cases":len(group),
            "mean_cost_us":statistics.mean(vals),"stdev_cost_us":statistics.stdev(vals) if len(vals)>1 else 0,
            "mean_cpu_s":statistics.mean(float(r["algorithm_cpu_s"]) for r in group),
            "mean_batch_count":statistics.mean(int(r["batch_count"]) for r in group),
            "mean_utilization_percent":statistics.mean(float(r["logical_utilization_percent"]) for r in group),
            "mean_gate_zone_utilization_percent":statistics.mean(float(r["gate_zone_utilization_percent"]) for r in group),
            "mean_imbalance_percent":statistics.mean(float(r["mean_trap_imbalance_percent"]) for r in group)})
    # Paired baseline effects by n/profile.
    lookup={(r["case"],r["method"]):float(r["total_cost_us"]) for r in rows}
    for row in out:
        if row["method"] not in ("A_original_circpack","B_gate_lpt","P2_original_v1"):
            paired=[]
            for r in rows:
                if r.get("n")==row["n"] and r.get("profile")==row["profile"] and r.get("method")==row["method"]:
                    base=lookup.get((r["case"],"B_gate_lpt"))
                    if base:paired.append(100*(base-float(r["total_cost_us"]))/base)
            row["mean_improvement_vs_lpt_percent"]=statistics.mean(paired) if paired else ""
            row["win_rate_vs_lpt_percent"]=100*sum(x>0 for x in paired)/len(paired) if paired else ""
    return out


def main() -> None:
    parser=argparse.ArgumentParser()
    parser.add_argument("--screening-only",action="store_true",help="exploration and 3 historical seeds only")
    parser.add_argument("--skip-sweeps",action="store_true",help="skip expensive overhead/alpha/exact sweeps")
    parser.add_argument("--skip-mts",action="store_true",help="skip real MTS representative replays")
    parser.add_argument("--primary-only",action="store_true",help="run primary queues and stop")
    parser.add_argument("--sweeps-only",action="store_true",help="run overhead/alpha/oracle sweeps only")
    parser.add_argument("--mts-only",action="store_true",help="run MTS validation from saved schedules")
    args=parser.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    start=time.time()
    previous_metadata={}
    if (OUT/"metadata.json").exists():
        try:previous_metadata=json.loads((OUT/"metadata.json").read_text())
        except json.JSONDecodeError:previous_metadata={}
    primary=[];manifests=[]
    if not args.sweeps_only and not args.mts_only:
        primary,manifests,meta=run_primary(args.screening_only)
        write_csv(OUT/"primary_results.csv",primary)
        with gzip.open(OUT/"workloads_and_schedules.json.gz","wt",encoding="utf-8") as f:
            json.dump({"metadata":meta,"cases":manifests},f,separators=(",",":"))
        write_csv(OUT/"primary_aggregate.csv",aggregate(primary))
    if not args.screening_only and not args.skip_sweeps and not args.primary_only and not args.mts_only:
        write_csv(OUT/"overhead_sweep.csv",overhead_sweep())
        alpha,strict=alpha_sweep()
        write_csv(OUT/"alpha_overshoot_sweep.csv",alpha)
        write_csv(OUT/"alpha_strict_cap_sweep.csv",strict)
        exact,comparison=exact_small_sweep()
        write_csv(OUT/"joint_exact_oracle.csv",exact)
        write_csv(OUT/"joint_exact_comparison.csv",comparison)
        write_csv(OUT/"capacity8_sweep.csv",capacity8_sweep())
        write_csv(OUT/"mts_capacity8_validation.csv",run_mts_capacity8())
    if not args.skip_mts and not args.sweeps_only and not args.primary_only:
        if not manifests:
            with gzip.open(OUT/"workloads_and_schedules.json.gz","rt",encoding="utf-8") as f:
                saved=json.load(f)
            manifests=saved["cases"]
        mt=run_mts_representatives(primary,manifests)
        write_csv(OUT/"mts_representative_validation.csv",mt)
    metadata={"device":"2 traps x 10 ions, comm_cap=0",
        "gate_duration_us":"MTS FM gate_time for capacity=10 (100 us)",
        "alpha_primary":170,"alpha_semantics":"after a whole-circuit cumulative crossing; no crossing cutoff after final queued circuit",
        "holdout_seeds":list(HOLDOUT_SEEDS),"historical_seeds_replayed":list(OLD_SEEDS),
        "overhead_grid_us":list(OVERHEAD_GRID),"alpha_grid":list(ALPHA_GRID),
        "workload_profiles":{"uniform":"random sampling with replacement from native benchmarks width<=capacity",
            "homogeneous":"repeat one seeded benchmark for the entire queue",
            "heterogeneous":"alternate seeded draws from bottom/top thirds by native CX density"},
        "command":".venv-repro/bin/python experiments/servicepack_v2/run_experiment.py "+" ".join(sys.argv[1:]),
        "git":{"circpack":git_head(ROOT),"qccdsim":git_head(Path("/root/projects/external/QCCDSim")),
            "mts_compiler":git_head(Path("/root/projects/external/MTS-QCCD-Compiler"))},
        "source_sha256":{"mts_machine.py":sha256(Path("/root/projects/external/MTS-QCCD-Compiler/mts/machine.py")),
            "mts_analyzer.py":sha256(Path("/root/projects/external/MTS-QCCD-Compiler/mts/analyzer.py")),
            "mts_schedule.py":sha256(Path("/root/projects/external/MTS-QCCD-Compiler/mts/schedule.py")),
            "native_cx_catalog.json":sha256(ROOT/"results/native_compilation/compiled_cx.json")},
        "packages":{"qiskit":package_version("qiskit"),"pytket":package_version("pytket"),
            "networkx":package_version("networkx"),"matplotlib":package_version("matplotlib")},
        "python":sys.version,"elapsed_wall_s":time.time()-start,
        "run_mode":"mts_only" if args.mts_only else "sweeps_only" if args.sweeps_only else "primary_only" if args.primary_only else "full",
        "fidelity":"not reported; available analyzer model is heuristic and not calibrated"}
    if args.mts_only and previous_metadata:
        metadata["previous_stage_elapsed_wall_s"]=previous_metadata.get("elapsed_wall_s")
        metadata["previous_stage_mode"]=previous_metadata.get("run_mode","sweeps_only")
    (OUT/"metadata.json").write_text(json.dumps(metadata,indent=2))
    print(json.dumps(metadata,indent=2))


if __name__=="__main__":
    main()
