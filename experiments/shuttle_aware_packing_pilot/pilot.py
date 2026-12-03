#!/usr/bin/env python3
"""Small paired packing pilot using CircPack placements and real MTS CX traces.

The experiment deliberately reuses the existing MTS adapter and independent
event replay checker. All physical durations come from the unchanged MTS model.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
import random
import statistics
import sys
import time
import subprocess
import platform
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "results"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments" / "pccs_gonogo"))

from circpack.model import Circuit
from circpack.schedulers import _circpack_worker
from compiler import CATALOG, compile_jobs
from engine import execute, validate

CAP = 10
ALPHA = 170
TRACES = OUT / "traces"
FIXED = {
    "cohort_a": ["toffoli_n3", "fredkin_n3", "3_17_13", "adder_n4"],
    "cohort_b": ["fredkin_n3", "3_17_13", "adder_n4", "4mod5-v1_22"],
    "cohort_c": ["4mod5-v1_22", "4gt13_92", "mod5mils_65"],
}


def load_metrics():
    with (ROOT / "results" / "reference_table3.csv").open(newline="", encoding="utf-8") as f:
        return {r["benchmark"]: r for r in csv.DictReader(f)}


METRICS = load_metrics()


def make_queue(names, tag):
    jobs = []
    for i, name in enumerate(names):
        r = METRICS[name]
        jobs.append(Circuit(f"{tag}_t{i}", name, Path(""), int(r["width"]),
                            int(r["depth"]), int(r["two_qubit_gates"])))
    return jobs


def original_pack(queue):
    worker = _circpack_worker(queue, 0, ALPHA)
    batches = defaultdict(list)
    for p in worker.placements:
        batches[p.batch].append(p)
    result = {}
    for batch, placements in batches.items():
        used = [q for p in placements for q in p.qubit_mapping]
        if len(set(used)) != len(used):
            raise ValueError("Original CircPack reused a physical ion within one batch")
        result[batch] = {
            "jobs": [dict(id=p.circuit_id, name=p.circuit_name,
                          mapping=list(p.qubit_mapping)) for p in placements],
            "logical_makespan_layers": worker.batch_makespans[batch],
            "cutoffs": worker.cutoffs,
            "placement_rows": [p.__dict__ for p in placements],
        }
    return worker, result


def graph_edges(name):
    rec = CATALOG[name]
    return [tuple(g["qubits"]) for g in rec["cx_events"]]


def cross_edges(jobs):
    n = 0
    for job in jobs:
        for a, b in graph_edges(job["name"]):
            n += job["mapping"][a] // CAP != job["mapping"][b] // CAP
    return int(n)


def local_lookahead(queue):
    """Exact two-bin assignment for small cohorts; objective is predicted trap CX load."""
    n = len(queue)
    best = None
    for bits in itertools.product((0, 1), repeat=n):
        widths = [0, 0]
        loads = [0, 0]
        for c, t in zip(queue, bits):
            widths[t] += c.width
            loads[t] += len(CATALOG[c.name]["cx_events"])
        if max(widths) > CAP:
            continue
        key = (max(loads), abs(loads[0] - loads[1]), max(widths), bits)
        if best is None or key < best[0]:
            best = (key, bits)
    if best is None:
        raise ValueError("No legal Trap-local 2-bin assignment")
    slots = [list(range(CAP)), list(range(CAP, 2 * CAP))]
    out = []
    for c, trap in zip(queue, best[1]):
        ids = [slots[trap].pop(0) for _ in range(c.width)]
        out.append(dict(id=c.circuit_id, name=c.name, mapping=ids))
    return out, {"trap_gate_loads": [sum(len(CATALOG[c.name]["cx_events"]) for c, t in zip(queue, best[1]) if t == x) for x in (0, 1)],
                 "trap_width_loads": [sum(c.width for c, t in zip(queue, best[1]) if t == x) for x in (0, 1)]}


def global_round_robin(queue):
    """A deliberately boundary-blind global qubit allocator (physical result is measured)."""
    slots = [list(range(CAP)), list(range(CAP, 2 * CAP))]
    out = []
    next_trap = 0
    for c in queue:
        mapping = []
        for _ in range(c.width):
            choices = [t for t in (next_trap, 1 - next_trap) if slots[t]]
            t = min(choices, key=lambda x: (len(slots[x]), x))
            mapping.append(slots[t].pop(0))
            next_trap = 1 - t
        out.append(dict(id=c.circuit_id, name=c.name, mapping=mapping))
    return out


def active_counts(jobs):
    counts = [0, 0]
    for j in jobs:
        for q in j["mapping"]:
            counts[q // CAP] += 1
    return counts


def cut_for_subset(name, subset):
    s = set(subset)
    return sum((a in s) != (b in s) for a, b in graph_edges(name))


def limited_cross(local_jobs, max_remote=2):
    """Move at most two ions of one tenant to its other Trap, preferring low cuts."""
    counts = active_counts(local_jobs)
    candidates = []
    for ji, job in enumerate(local_jobs):
        traps = {q // CAP for q in job["mapping"]}
        if len(traps) != 1:
            continue
        src = next(iter(traps)); dst = 1 - src
        spare = CAP - counts[dst]
        width = len(job["mapping"])
        for k in range(1, min(max_remote, spare, width - 1) + 1):
            for subset in itertools.combinations(range(width), k):
                new = json.loads(json.dumps(local_jobs))
                used = {q for j in new for q in j["mapping"]}
                free = [q for q in range(dst * CAP, (dst + 1) * CAP) if q not in used]
                free.sort(reverse=(dst == 0))  # adjacent to the linear junction first
                if len(free) < k:
                    continue
                for logical, physical in zip(subset, free):
                    new[ji]["mapping"][logical] = physical
                cut = cut_for_subset(job["name"], subset)
                new_counts = active_counts(new)
                if max(new_counts) > CAP:
                    continue
                # First minimize inter-Trap gate count; then balance covered CX work.
                loads = [0, 0]
                for j in new:
                    for a, b in graph_edges(j["name"]):
                        loads[j["mapping"][a] // CAP] += 1
                candidates.append(((cut, abs(loads[0] - loads[1]), k, ji, subset), new,
                                   {"moved_tenant": job["id"], "moved_qubits": list(subset), "cut_gates": cut,
                                    "trap_cx_loads": loads, "active_qubits_per_trap": new_counts}))
    return min(candidates, key=lambda x: x[0])[1:] if candidates else (None, None)


def interaction_aware(local_jobs):
    """Enumerate balanced interaction-graph cuts; rank by cut count, then CX balance."""
    counts = active_counts(local_jobs)
    candidates = []
    for ji, job in enumerate(local_jobs):
        srcs = {q // CAP for q in job["mapping"]}
        if len(srcs) != 1:
            continue
        src = next(iter(srcs)); dst = 1 - src
        spare = CAP - counts[dst]
        width = len(job["mapping"])
        for k in range(1, min(width - 1, spare) + 1):
            for subset in itertools.combinations(range(width), k):
                # Avoid a nominally cross-Trap split with a singleton isolated wire.
                if width >= 4 and min(k, width - k) < 2:
                    continue
                new = json.loads(json.dumps(local_jobs))
                used = {q for j in new for q in j["mapping"]}
                free = [q for q in range(dst * CAP, (dst + 1) * CAP) if q not in used]
                free.sort(reverse=(dst == 0))
                if len(free) < k:
                    continue
                for logical, physical in zip(subset, free):
                    new[ji]["mapping"][logical] = physical
                cut = cut_for_subset(job["name"], subset)
                loads = [0, 0]
                for j in new:
                    for a, b in graph_edges(j["name"]):
                        loads[j["mapping"][a] // CAP] += 1
                candidates.append(((cut, abs(loads[0] - loads[1]), abs(width - 2*k), ji, subset), new,
                                   {"partition_tenant": job["id"], "partition_qubits_trap1": list(subset),
                                    "cut_gates": cut, "trap_cx_loads": loads,
                                    "active_qubits_per_trap": active_counts(new)}))
    return min(candidates, key=lambda x: x[0])[1:] if candidates else (None, None)


def logical_stats(queue, placements):
    ms = max((int(p["global_end_layer"]) for p in placements), default=0)
    area = sum(c.width * c.depth for c in queue)
    return ms, 100.0 * area / (20 * ms) if ms else 0.0


def compile_eval(case, method, jobs, queue, logical_ms, logical_util, extra=None, cache=None):
    cache = cache if cache is not None else {}
    mapping_key = tuple((j["id"], j["name"], tuple(j["mapping"])) for j in jobs)
    if mapping_key in cache:
        prev = cache[mapping_key]
        return {**prev, "method": method, "algorithm_cpu_s": 0.0,"physical_backend_cpu_s":0.0,
                "strategy_detail":json.dumps(extra or {},sort_keys=True),
                "selection_note": "same placement already compiled"}
    tag = f"{case}_{method}".replace("/", "_")
    start = time.process_time()
    doc = compile_jobs(jobs, 2, CAP, tag, TRACES / "compiled")
    result = execute(doc, mode="constrained", policy="greedy")
    checked = validate(doc, result)
    if not checked.get("valid") or not checked.get("physical_capacity_checked"):
        raise AssertionError(f"physical replay did not validate: {tag}: {checked}")
    elapsed = time.process_time() - start
    counts = Counter(e["operation"] for e in doc["events"])
    expected_cx=sum(len(CATALOG[j["name"]]["cx_events"]) for j in jobs)
    if counts["Gate"]!=expected_cx:
        raise AssertionError(f"MTS gate/event preservation failed for {tag}: {counts['Gate']} != {expected_cx}")
    physical_ids=[q for j in jobs for q in j["mapping"]]
    if len(set(physical_ids))!=len(physical_ids):
        raise AssertionError(f"non-injective multi-tenant physical mapping in {tag}")
    gate_swaps = sum(int(e["info"].get("swap_cnt", 0)) for e in doc["events"] if e["operation"] == "Split")
    row = dict(case=case, method=method, tenant_count=len(jobs), logical_makespan_layers=logical_ms,
               logical_packing_utilization_percent=logical_util,
               physical_makespan_model_us=result["physical_makespan_us"],
               event_count=len(doc["events"]), cx_gates=expected_cx,
               cross_trap_cx_gates=cross_edges(jobs), trap0_peak_ions=checked["peak_trap_occupancy"].get(0, 0),
               trap1_peak_ions=checked["peak_trap_occupancy"].get(1, 0),
               gate_events=counts["Gate"], split_events=counts["Split"], move_events=counts["Move"],
               merge_events=counts["Merge"], embedded_gateswap_count=gate_swaps,
               transport_routine_us=sum(e["duration_us"] for e in doc["events"] if e["operation"] in ("Split", "Move", "Merge")),
               physical_resource_utilization=json.dumps(result["resource_utilization"], sort_keys=True),
               algorithm_cpu_s=elapsed, physical_backend_cpu_s=elapsed, placement_search_cpu_s=0.0,
               valid=True, validation=json.dumps(checked, sort_keys=True),
               strategy_detail=json.dumps(extra or {}, sort_keys=True), trace_tag=tag)
    trace_path = TRACES / "execution" / f"{tag}.json"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    trace_path.write_text(json.dumps({"doc": doc, "result": result, "validation": checked}, indent=2))
    cache[mapping_key] = row
    return row


def run_case(case, names, cache, records, placements_doc):
    queue = make_queue(names, case)
    worker, batches = original_pack(queue)
    a_search_cpu=worker.scheduling_seconds
    if len(batches) != 1:
        raise ValueError(f"pilot workloads must stay inside one alpha batch: {case}")
    base = batches[0]
    a_jobs = base["jobs"]
    assert sum(len(CATALOG[j["name"]]["cx_events"]) for j in a_jobs) < ALPHA
    logical_ms, logical_util = logical_stats(queue, base["placement_rows"])
    placements_doc[case] = dict(input=names, logical_makespan=worker.makespan,
                                batch_makespans=worker.batch_makespans, cutoff_count=worker.cutoffs,
                                placements=base["placement_rows"])

    tb=time.process_time();b_jobs, b_detail = local_lookahead(queue);b_search_cpu=time.process_time()-tb
    b_ms = max(c.depth for c in queue)
    area = sum(c.width * c.depth for c in queue)
    b_util = 100 * area / (20 * b_ms) if b_ms else 0
    tc=time.process_time();c_jobs = global_round_robin(queue);c_search_cpu=time.process_time()-tc
    td=time.process_time();d_jobs, d_detail = limited_cross(b_jobs);d_search_cpu=time.process_time()-td
    te=time.process_time();e_jobs, e_detail = interaction_aware(b_jobs);e_search_cpu=time.process_time()-te
    candidates = {"A_original": (a_jobs, logical_ms, logical_util, {}),
                 "B_trap_local_lookahead": (b_jobs, b_ms, b_util, b_detail),
                 "C_global_boundary_blind": (c_jobs, logical_ms, logical_util, {"placement": "global round-robin physical slots; ignores Trap interaction cut"})}
    if d_jobs:
        candidates["D_limited_cross"] = (d_jobs, logical_ms, logical_util, d_detail)
    if e_jobs:
        candidates["E_interaction_aware"] = (e_jobs, logical_ms, logical_util, e_detail)

    case_rows = {}
    search_cpu={"A_original":a_search_cpu,"B_trap_local_lookahead":b_search_cpu,
                "C_global_boundary_blind":c_search_cpu,"D_limited_cross":d_search_cpu,
                "E_interaction_aware":e_search_cpu}
    for method, (jobs, ms, util, detail) in candidates.items():
        row = compile_eval(case, method, jobs, queue, ms, util, detail, cache)
        row["placement_search_cpu_s"]=search_cpu.get(method,0.0)
        records.append(row); case_rows[method] = row

    # F evaluates the measured MTS cost of A/B and the one-step C/D/E proposals.
    f_candidates = [case_rows[m] for m in case_rows if m in {
        "A_original", "B_trap_local_lookahead", "C_global_boundary_blind",
        "D_limited_cross", "E_interaction_aware"}]
    f_pick = min(f_candidates, key=lambda r: (r["physical_makespan_model_us"], r["cross_trap_cx_gates"], r["method"]))
    f_cost = sum(float(r["physical_backend_cpu_s"]) for r in f_candidates)
    f_search = sum(search_cpu.get(r["method"],0.0) for r in f_candidates)
    f_row = {**f_pick, "method": "F_shuttle_cost_aware_greedy", "algorithm_cpu_s": f_cost,
             "physical_backend_cpu_s":f_cost,"placement_search_cpu_s":f_search,
             "strategy_detail": json.dumps({"selected_candidate": f_pick["method"],
                 "candidate_physical_makespans_us": {r["method"]: r["physical_makespan_model_us"] for r in f_candidates},
                 "objective": "minimum measured MTS event-driven legal makespan"}, sort_keys=True)}
    records.append(f_row); case_rows["F_shuttle_cost_aware_greedy"] = f_row

    # G is activated only when a physically validated cross-Trap candidate beats B.
    cross_rows = [r for r in case_rows.values() if r["method"] in {"D_limited_cross", "E_interaction_aware"}
                  and r["valid"] and r["cross_trap_cx_gates"] > 0]
    g_started = False
    if cross_rows and min(r["physical_makespan_model_us"] for r in cross_rows) < case_rows["B_trap_local_lookahead"]["physical_makespan_model_us"]:
        g_started = True
        # Bounded one-step neighborhood around the best cross candidate: swap
        # two logical ions' physical addresses within that tenant, at most 12 probes.
        best_source = min(cross_rows, key=lambda r: r["physical_makespan_model_us"])
        source_jobs = candidates[best_source["method"]][0]
        best_row, best_jobs = best_source, source_jobs
        probes = 0
        for ji, job in enumerate(source_jobs):
            pairs = list(itertools.combinations(range(len(job["mapping"])), 2))
            for a, b in pairs:
                if probes >= 12: break
                trial = json.loads(json.dumps(source_jobs))
                trial[ji]["mapping"][a], trial[ji]["mapping"][b] = trial[ji]["mapping"][b], trial[ji]["mapping"][a]
                probe_row = compile_eval(case, f"G_probe{probes:02d}", trial, queue, logical_ms, logical_util,
                                         {"neighbor_of": best_source["method"], "swapped_logical_qubits": [a, b]}, cache)
                probe_row["method"] = f"G_local_search_probe{probes:02d}"
                records.append(probe_row)
                if probe_row["physical_makespan_model_us"] < best_row["physical_makespan_model_us"]:
                    best_row, best_jobs = probe_row, trial
                probes += 1
            if probes >= 12: break
        g_row = {**best_row, "method": "G_local_search", "algorithm_cpu_s": sum(float(r["algorithm_cpu_s"]) for r in records if r["case"] == case and r["method"].startswith("G_local_search_probe")),
                 "strategy_detail": json.dumps({"initial": best_source["method"], "probes": probes,
                    "best_makespan_us": best_row["physical_makespan_model_us"]}, sort_keys=True)}
        records.append(g_row);case_rows["G_local_search"] = g_row
    if not g_started:
        records.append(dict(case=case, method="G_not_run", tenant_count=len(a_jobs), logical_makespan_layers=logical_ms,
                            logical_packing_utilization_percent=logical_util, physical_makespan_model_us="",
                            event_count="", cx_gates=sum(len(CATALOG[j["name"]]["cx_events"]) for j in a_jobs),
                            cross_trap_cx_gates="", trap0_peak_ions="", trap1_peak_ions="", gate_events="",
                            split_events="", move_events="", merge_events="", embedded_gateswap_count="",
                            transport_routine_us="", physical_resource_utilization="", algorithm_cpu_s=0,
                            physical_backend_cpu_s=0,placement_search_cpu_s=0,
                            valid="not_run_no_positive_cross_candidate", validation="", strategy_detail="",
                            trace_tag=""))
    return case_rows


def generate_random_workloads():
    pool = [n for n, r in CATALOG.items() if r["width"] <= 5]
    workloads = {}
    for seed in range(20554, 20562):
        rng = random.Random(seed)
        for tenant_count in (3, 4):
            for attempt in range(500):
                names = [rng.choice(pool) for _ in range(tenant_count)]
                if sum(CATALOG[n]["width"] for n in names) > 18:
                    continue
                if sum(len(CATALOG[n]["cx_events"]) for n in names) >= ALPHA:
                    continue
                case = f"random_s{seed}_n{tenant_count}"
                try:
                    q = make_queue(names, case)
                    worker, bs = original_pack(q)
                    if len(bs) != 1:
                        continue
                    # Only workloads with a one-to-one physical mapping are paired.
                    p = bs[0]["jobs"]
                    if len({q for j in p for q in j["mapping"]}) != sum(len(j["mapping"]) for j in p):
                        continue
                    local_lookahead(q)
                except ValueError:
                    continue
                workloads[case] = names
                break
    return workloads


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields);w.writeheader();w.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True);TRACES.mkdir(parents=True, exist_ok=True)
    workloads = dict(FIXED)
    workloads.update(generate_random_workloads())
    (OUT / "workloads.json").write_text(json.dumps({"seed_policy": "Python random.Random; fixed seeds 20554-20561; first feasible sample per (seed, tenant count)",
        "fixed": FIXED, "random": {k:v for k,v in workloads.items() if k.startswith("random_")},
        "hardware": {"traps": 2, "trap_capacity": 10, "MTS_comm_cap": 0, "alpha_2q_gate_cutoff": ALPHA}},indent=2))
    records=[];placements={};cache={}
    for case,names in workloads.items():
        try:
            run_case(case,names,cache,records,placements)
            print(f"completed {case} ({len(names)} tenants)",flush=True)
        except Exception as exc:
            (OUT / "failures.jsonl").open("a").write(json.dumps({"case":case,"names":names,"error":repr(exc)})+"\n")
            print(f"failed {case}: {exc!r}",flush=True)
    (OUT / "logical_placements.json").write_text(json.dumps(placements,indent=2))
    write_csv(OUT / "raw_results.csv",records)
    # Candidate-level physical means; G probe rows are retained separately.
    aggregate=[]
    primary=[r for r in records if r["method"] in {"A_original","B_trap_local_lookahead","C_global_boundary_blind","D_limited_cross","E_interaction_aware","F_shuttle_cost_aware_greedy","G_local_search"} and r["valid"] is True]
    for method in sorted({r["method"] for r in primary}):
        rows=[r for r in primary if r["method"]==method]
        vals=[float(r["physical_makespan_model_us"]) for r in rows]
        aggregate.append(dict(method=method,cases=len(rows),physical_makespan_mean_model_us=statistics.mean(vals),
                              physical_makespan_sd_model_us=statistics.stdev(vals) if len(vals)>1 else 0,
                              mean_shuttles=statistics.mean(float(r["move_events"]) for r in rows),
                              mean_split=statistics.mean(float(r["split_events"]) for r in rows),
                              mean_merge=statistics.mean(float(r["merge_events"]) for r in rows),
                              mean_cross_trap_cx=statistics.mean(float(r["cross_trap_cx_gates"]) for r in rows),
                              valid_fraction=1.0))
    write_csv(OUT / "method_summary.csv",aggregate)
    def revision(path):
        p=subprocess.run(["git","-C",str(path),"rev-parse","HEAD"],capture_output=True,text=True)
        return p.stdout.strip() if p.returncode==0 else None
    def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    meta={"python":sys.version,"platform":platform.platform(),"cpu":platform.processor(),"circpack_git_commit":revision(ROOT),
          "qccdsim_git_commit":revision('/root/projects/external/QCCDSim'),
          "MTS_repository_git_commit":revision('/root/projects/external/MTS-QCCD-Compiler'),
          "MTS_source_sha256":{"machine.py":sha('/root/projects/external/MTS-QCCD-Compiler/mts/machine.py'),
             "ejf_schedule.py":sha('/root/projects/external/MTS-QCCD-Compiler/mts/ejf_schedule.py'),
             "schedule.py":sha('/root/projects/external/MTS-QCCD-Compiler/mts/schedule.py')},
          "circpack_scheduler_sha256":sha(ROOT/'circpack'/'schedulers.py'),
          "mts_repository":"/root/projects/external/MTS-QCCD-Compiler",
          "mts_config":"make_linear_machine(2,10); comm_cap=0; FM; GateSwap; serial_trap_ops=1; serial_comm=0; global_lock=0",
          "duration_unit":"MTS historical timing unit interpreted as microseconds by QCCDSim literature; not calibrated to a current device",
          "scope":"CX+Split/Merge/Move legacy physical trace; one-qubit gates, measurement, reset, cooling omitted",
          "compiled_circuit_catalog_sha256":hashlib.sha256((ROOT/"results/native_compilation/compiled_cx.json").read_bytes()).hexdigest(),
          "fixed_seed_set":list(range(20554,20562)),"workload_count":len(workloads),
          "event_driven_policy":"same engine greedy resource-legalizer for every mapping; durations from MTS output",
          "cross_trap_count": "CX edges whose two logical qubits are assigned to different traps; shuttle events are separately counted"}
    (OUT / "metadata.json").write_text(json.dumps(meta,indent=2))
    print(f"wrote {len(records)} result rows for {len(workloads)} workloads")


if __name__ == "__main__":
    main()
