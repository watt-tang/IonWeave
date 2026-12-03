#!/usr/bin/env python3
"""Re-evaluate the frozen 480 CircPack/ServicePack plans under shared models.

The event model uses only the saved, compiled CX DAG catalog. It is not a full
program execution model: 1Q gates, measurements, reset, cooling, and crosstalk
are outside the authoritative input snapshot.
"""
from __future__ import annotations

import csv
import argparse
import gzip
import heapq
import json
import math
import random
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[4]
HERE = ROOT / 'experiments/servicepack_hardware_fairness/phase2_fair_evaluation'
IN = HERE / 'results/all_schedules_frozen.json.gz'
OUT = HERE / 'results'
sys.path.insert(0, str(ROOT / 'experiments/pccs_gonogo'))
sys.path.insert(0, str(ROOT / 'experiments/servicepack_ablation'))
from compiler import CATALOG

METHODS = (
    'B0_CircPack', 'B1_CircPack_OptTrap', 'B2b_GateLPT_Cutoff',
    'A1_FastF_NoRefine', 'A2_FastF_Full',
)
# K=1 matches MTS SerialTrapOps=1. K=None matches MTS SerialTrapOps=0's
# unconstrained same-trap overlap semantics. K=2/4 are separately labeled
# finite-zone sensitivity cases; MTS has no native gate-zone-count control.
MODELS = {'S_serialtrap1': 1, 'P_gatecap2_sensitivity': 2,
          'P_gatecap4_sensitivity': 4, 'MTS_serialtrap0_unbounded': None}
GATE_US = 100
ALPHA = 170
REPS = 4000
PACKING_CPU_MS: dict[tuple[str, str], float] = {}


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def build_batch_graph(batch: dict, case_queue: list[dict]) -> tuple[list[dict], int]:
    placements = {p['circuit_id']: p for p in batch['placements']}
    batch_jobs = list(batch['jobs'])
    assert set(placements) == set(batch_jobs)
    nodes: list[dict] = []
    by_job: dict[str, list[dict]] = {}
    prev: dict[tuple[str, int], str] = {}
    job_meta = {j['id']: j for j in case_queue}
    for cid in batch_jobs:
        p = placements[cid]
        job = job_meta[cid]
        rec = CATALOG[job['name']]
        assert len(p['mapping']) == int(rec['width']) == int(job['width'])
        assert p['trap'] in (0, 1)
        assert all(q // 10 == p['trap'] for q in p['mapping'])
        assert len(set(p['mapping'])) == len(p['mapping'])
        gate_nodes = []
        cx_events = sorted(rec['cx_events'], key=lambda g: int(g['sequence_index']))
        assert len(cx_events) == int(job['cx'])
        for g in cx_events:
            seq = int(g['sequence_index'])
            logical = tuple(map(int, g['qubits']))
            assert len(logical) == 2 and logical[0] != logical[1]
            ions = [int(p['mapping'][q]) for q in logical]
            assert ions[0] != ions[1] and all(q // 10 == p['trap'] for q in ions)
            eid = f'{cid}:g{seq}'
            deps = {prev[(cid, q)] for q in logical if (cid, q) in prev}
            node = {'id': eid, 'tenant': cid, 'benchmark': job['name'],
                    'trap': int(p['trap']), 'ions': ions, 'duration_us': GATE_US,
                    'depends': deps, 'sequence_index': seq}
            gate_nodes.append(node)
            for q in logical:
                prev[(cid, q)] = eid
        by_job[cid] = gate_nodes
        nodes.extend(gate_nodes)

    # Skyline time-multiplexed physical-ion reuse barriers, identical in
    # definition to servicepack_v2.scheduler.validate_schedule.
    owners_by_physical = defaultdict(list)
    for cid, p in placements.items():
        for q in p['mapping']:
            owners_by_physical[int(q)].append(cid)
    for q, owners in owners_by_physical.items():
        owners.sort(key=lambda cid: (placements[cid]['local_start_layer'],
                                     placements[cid]['local_end_layer'], cid))
        for before, after in zip(owners, owners[1:]):
            before_nodes = by_job[before]
            after_nodes = by_job[after]
            if not before_nodes or not after_nodes:
                continue
            before_ids = {n['id'] for n in before_nodes}
            predecessor_ids = {d for n in before_nodes for d in n['depends'] if d in before_ids}
            sinks = [n['id'] for n in before_nodes if n['id'] not in predecessor_ids]
            roots = [n for n in after_nodes if not n['depends']]
            for root in roots:
                root['depends'].update(sinks)

    byid = {n['id']: n for n in nodes}
    assert len(byid) == len(nodes)
    for n in nodes:
        assert all(d in byid and d != n['id'] for d in n['depends'])
    # Independent acyclicity check.
    indeg = {n['id']: len(n['depends']) for n in nodes}
    succ = defaultdict(list)
    for n in nodes:
        for d in n['depends']:
            succ[d].append(n['id'])
    ready = [eid for eid, d in indeg.items() if d == 0]
    seen = 0
    while ready:
        eid = ready.pop()
        seen += 1
        for nxt in succ[eid]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                ready.append(nxt)
    assert seen == len(nodes), 'gate/lifetime dependency cycle'
    expected = sum(int(job_meta[cid]['cx']) for cid in batch_jobs)
    assert len(nodes) == expected == int(batch['gate_total'])
    return nodes, expected


def schedule_graph(nodes: list[dict], gate_cap: int | None) -> dict:
    """Deterministic nonpreemptive MTS-style EJF scheduling for CX events."""
    t0 = time.process_time()
    byid = {n['id']: n for n in nodes}
    rank = {n['id']: i for i, n in enumerate(nodes)}
    indeg = {n['id']: len(n['depends']) for n in nodes}
    succ = defaultdict(list)
    for n in nodes:
        for dep in n['depends']:
            succ[dep].append(n['id'])
    ready = sorted((eid for eid, d in indeg.items() if d == 0), key=rank.__getitem__)
    pending = set(byid)
    running: list[tuple[int, int, str]] = []
    active_by_trap = defaultdict(set)
    active_ions = set()
    scheduled: list[dict] = []
    done = set()
    now = 0
    while pending or running:
        while running and running[0][0] <= now:
            end, _, eid = heapq.heappop(running)
            event = byid[eid]
            done.add(eid)
            active_by_trap[event['trap']].remove(eid)
            for ion in event['ions']:
                active_ions.remove(ion)
            for child in succ[eid]:
                indeg[child] -= 1
                if indeg[child] == 0:
                    ready.append(child)
            ready.sort(key=rank.__getitem__)

        started = False
        for eid in list(ready):
            node = byid[eid]
            if gate_cap is not None and len(active_by_trap[node['trap']]) >= gate_cap:
                continue
            if any(q in active_ions for q in node['ions']):
                continue
            ready.remove(eid)
            pending.remove(eid)
            event = {
                'id': eid, 'tenant': node['tenant'], 'benchmark': node['benchmark'],
                'sequence_index': node['sequence_index'], 'trap': node['trap'],
                'ions': list(node['ions']), 'start_us': now,
                'end_us': now + node['duration_us'], 'duration_us': node['duration_us'],
                'depends': sorted(node['depends']),
                'resources': [f'trap:{node["trap"]}', f'gate_zone:{node["trap"]}'],
            }
            scheduled.append(event)
            active_by_trap[node['trap']].add(eid)
            active_ions.update(node['ions'])
            heapq.heappush(running, (event['end_us'], rank[eid], eid))
            started = True

        if running:
            # At this point all fitting ready gates have been launched. Moving
            # directly to the next finish preserves event-time semantics.
            now = running[0][0]
        elif pending:
            raise RuntimeError('DAG deadlock or invalid physical-ion lifetime order')

    makespan = max((e['end_us'] for e in scheduled), default=0)
    return {'makespan_us': makespan, 'events': scheduled,
            'scheduler_cpu_s': time.process_time() - t0,
            'max_concurrent_gates_per_trap': {
                str(trap): peak_concurrency([e for e in scheduled if e['trap'] == trap])
                for trap in (0, 1)}}


def peak_concurrency(events: list[dict]) -> int:
    bounds = []
    for e in events:
        bounds.extend([(e['start_us'], 1), (e['end_us'], -1)])
    active = peak = 0
    for _, delta in sorted(bounds, key=lambda x: (x[0], x[1])):
        active += delta
        peak = max(peak, active)
    return peak


def validate_geometry_and_cutoff(case: dict, sched: dict) -> dict:
    queue = {j['id']: j for j in case['queue']}
    placements_all = sched['placements']
    assert len(placements_all) == len(queue)
    assert {p['circuit_id'] for p in placements_all} == set(queue)
    assert len({p['circuit_id'] for p in placements_all}) == len(queue)
    placement_by_id = {p['circuit_id']: p for p in placements_all}
    for p in placements_all:
        assert p['width'] == len(p['mapping']) <= 10
        assert p['trap'] in (0, 1)
        assert all(q // 10 == p['trap'] for q in p['mapping'])
        assert len(set(p['mapping'])) == p['width']
    cutoff_count = 0
    total_gates = 0
    for bi, b in enumerate(sched['batches']):
        members = [p['circuit_id'] for p in b['placements']]
        assert set(members) == set(b['jobs'])
        gates = sum(int(queue[cid]['cx']) for cid in members)
        assert gates == int(b['gate_total'])
        loads = [sum(int(queue[cid]['cx']) for cid in members
                     if placement_by_id[cid]['trap'] == trap) for trap in (0, 1)]
        assert [x * GATE_US for x in loads] == b['trap_service_us']
        expected_cutoff = bool(b['cutoff_after'])
        assert expected_cutoff == (gates >= ALPHA and bi < len(sched['batches']) - 1), (case['case'], sched['method'], bi, gates, expected_cutoff)
        cutoff_count += int(expected_cutoff)
        total_gates += gates
        # Trap-local qubit-time nonoverlap / capacity.
        used = defaultdict(list)
        for p in b['placements']:
            for q in p['mapping']:
                used[q].append((p['local_start_layer'], p['local_end_layer']))
        for q, intervals in used.items():
            intervals.sort()
            assert all(a[1] <= z[0] for a, z in zip(intervals, intervals[1:])), (case['case'], sched['method'], bi, q)
        assert len(b['placements']) == len(set(members))
    assert cutoff_count == int(sched['cutoff_count'])
    assert total_gates == int(sched['total_2q_gates'])
    assert sum(int(j['cx']) for j in case['queue']) == total_gates
    return {'valid': True, 'tenants_once': len(queue), 'cx_count': total_gates,
            'cutoff_count': cutoff_count, 'batch_count': len(sched['batches']),
            'geometry_checked': True}


def evaluate_case(case: dict, metrics: list[dict], batches_out: list[dict], placements_out: list[dict], event_writer, validation_out: list[dict]) -> None:
    for method in METHODS:
        sched = case['schedules'][method]
        validation = validate_geometry_and_cutoff(case, sched)
        validation_out.append({'case': case['case'], 'method': method, **validation})
        batch_makespans = []
        all_events_by_model = {}
        for model, gate_cap in MODELS.items():
            model_batches = []
            for b in sched['batches']:
                nodes, gate_count = build_batch_graph(b, case['queue'])
                result = schedule_graph(nodes, gate_cap)
                assert len(result['events']) == gate_count
                model_batches.append((b, result))
            case_ms = sum(result['makespan_us'] for _, result in model_batches)
            total_gates = sum(int(j['cx']) for j in case['queue'])
            if model == 'S_serialtrap1':
                legacy = sum(int(b['service_bound_us']) for b in sched['batches'])
                assert case_ms == legacy, (case['case'], method, case_ms, legacy)
            expected = int(sched['total_2q_gates'])
            assert total_gates == expected
            util = (100 * total_gates * GATE_US / (2 * int(gate_cap) * case_ms)
                    if gate_cap is not None and case_ms else '')
            peak0 = max((r['max_concurrent_gates_per_trap']['0'] for _, r in model_batches), default=0)
            peak1 = max((r['max_concurrent_gates_per_trap']['1'] for _, r in model_batches), default=0)
            metrics.append({
                'case': case['case'], 'family': case['family'], 'seed': case['seed'],
                'n': case['n'], 'profile': case['profile'], 'method': method,
                'model': model, 'gate_cap_per_trap': 'unbounded' if gate_cap is None else gate_cap,
                'physical_makespan_us': case_ms, 'logical_makespan_layers': sched['logical_makespan_layers'],
                'logical_utilization_percent': sched['logical_utilization_percent'],
                'gate_zone_utilization_percent': util, 'batch_count': len(sched['batches']),
                'cutoff_count': sched['cutoff_count'], 'cx_count': total_gates,
                'trap_peak_concurrency_0': peak0, 'trap_peak_concurrency_1': peak1,
                'trap_loads_per_batch_json': json.dumps([b['trap_service_us'] for b in sched['batches']]),
                'packing_cpu_ms_snapshot': PACKING_CPU_MS.get((case['case'], method), ''),
            })
            if model == 'S_serialtrap1':
                case_ms_s = case_ms
            for bi, (b, result) in enumerate(model_batches):
                total_batch_cx = int(b['gate_total'])
                trap_counts = [int(x // GATE_US) for x in b['trap_service_us']]
                p0 = result['max_concurrent_gates_per_trap']['0']
                p1 = result['max_concurrent_gates_per_trap']['1']
                batches_out.append({
                    'case': case['case'], 'family': case['family'], 'seed': case['seed'],
                    'n': case['n'], 'profile': case['profile'], 'method': method,
                    'model': model, 'batch': bi, 'members_json': json.dumps(b['jobs']),
                    'cx_count': total_batch_cx, 'trap0_cx': trap_counts[0], 'trap1_cx': trap_counts[1],
                    'logical_depth_layers': b['logical_makespan_layers'],
                    'logical_cutoff_after': b['cutoff_after'], 'makespan_us': result['makespan_us'],
                    'gate_zone_peak_0': p0, 'gate_zone_peak_1': p1,
                    'trap_load_imbalance_cx': abs(trap_counts[0] - trap_counts[1]),
                    'event_count': len(result['events']),
                })
                for e in result['events']:
                    event_writer.writerow({
                        'case': case['case'], 'method': method, 'model': model, 'batch': bi,
                        'event_id': e['id'], 'tenant': e['tenant'], 'benchmark': e['benchmark'],
                        'sequence_index': e['sequence_index'], 'trap': e['trap'],
                        'ion0': e['ions'][0], 'ion1': e['ions'][1],
                        'start_us': e['start_us'], 'end_us': e['end_us'], 'duration_us': e['duration_us'],
                        'depends_json': json.dumps(e['depends'], separators=(',', ':')),
                        'resources_json': json.dumps(e['resources'], separators=(',', ':')),
                    })
        for p in sched['placements']:
            placements_out.append({
                'case': case['case'], 'family': case['family'], 'seed': case['seed'],
                'n': case['n'], 'profile': case['profile'], 'method': method,
                'circuit_id': p['circuit_id'], 'benchmark': p['name'], 'batch': p['batch'],
                'trap': p['trap'], 'mapping_json': json.dumps(p['mapping']),
                'qubit_start': p['qubit_start'], 'width': p['width'],
                'local_start_layer': p['local_start_layer'], 'local_end_layer': p['local_end_layer'],
                'cx_gates': p['two_qubit_gates'],
            })


def bootstrap_ci_seed_cluster(rows: list[dict], reps: int = REPS, seed: int = 5142026) -> tuple[float, float]:
    clusters = defaultdict(list)
    for row in rows:
        clusters[(row['family'], row['seed'])].append(float(row['relative_improvement_percent']))
    by_family = defaultdict(list)
    for (family, cluster), vals in clusters.items():
        by_family[family].append(vals)
    rng = np.random.default_rng(seed)
    weighted_family_means = []
    family_weights = []
    for family, groups in sorted(by_family.items()):
        widths = np.asarray([len(group) for group in groups], dtype=np.int64)
        matrix = np.zeros((len(groups), int(widths.max())), dtype=np.float64)
        for i, group in enumerate(groups):
            matrix[i, :len(group)] = group
        picks = rng.integers(0, len(groups), size=(reps, len(groups)))
        sums = matrix[picks].sum(axis=(1, 2))
        counts = widths[picks].sum(axis=1)
        weighted_family_means.append(sums / counts)
        family_weights.append(int(widths.sum()))
    boot = np.average(np.stack(weighted_family_means, axis=1), axis=1, weights=family_weights)
    lo, hi = np.quantile(boot, [.025, .975])
    return float(lo), float(hi)


def summarize(metrics: list[dict]) -> tuple[list[dict], list[dict]]:
    by_case_model = defaultdict(dict)
    meta = {}
    for r in metrics:
        by_case_model[(r['case'], r['model'])][r['method']] = r
        meta[(r['case'], r['model'])] = {k: r[k] for k in ('family', 'seed', 'n', 'profile', 'model')}
    comparisons = [
        ('B0_to_A2_total', 'B0_CircPack', 'A2_FastF_Full'),
        ('B1_to_A1_joint', 'B1_CircPack_OptTrap', 'A1_FastF_NoRefine'),
        ('A1_to_A2_refine', 'A1_FastF_NoRefine', 'A2_FastF_Full'),
        ('B2b_to_A2', 'B2b_GateLPT_Cutoff', 'A2_FastF_Full'),
        ('B0_to_B1_trap_balance', 'B0_CircPack', 'B1_CircPack_OptTrap'),
    ]
    per_case, summary_rows = [], []
    for comp, base, proposed in comparisons:
      for model in MODELS:
        entries = []
        for key, methods in by_case_model.items():
            if key[1] != model or base not in methods or proposed not in methods:
                continue
            x = float(methods[base]['physical_makespan_us']); y = float(methods[proposed]['physical_makespan_us'])
            abs_save = x-y
            rel = 100 * abs_save / max(1, x)
            entry = {'comparison': comp, **meta[key], 'baseline': base, 'proposed': proposed,
                     'baseline_makespan_us': x, 'proposed_makespan_us': y,
                     'absolute_saving_us': abs_save, 'relative_improvement_percent': rel,
                     'baseline_batches': int(methods[base]['batch_count']),
                     'proposed_batches': int(methods[proposed]['batch_count'])}
            entries.append(entry); per_case.append({'case': key[0], **entry})
        if not entries:
            continue
        def add_summary(label, subset, salt):
            relative = [e['relative_improvement_percent'] for e in subset]
            absolute = [e['absolute_saving_us'] for e in subset]
            ci = bootstrap_ci_seed_cluster(subset, reps=REPS, seed=salt)
            summary_rows.append({
                'comparison': comp, 'model': model, 'group': label, 'queues': len(subset),
                'mean_absolute_saving_us': statistics.mean(absolute),
                'median_absolute_saving_us': statistics.median(absolute),
                'mean_relative_improvement_percent': statistics.mean(relative),
                'median_relative_improvement_percent': statistics.median(relative),
                'seed_cluster_bootstrap_95ci_low_percent': ci[0],
                'seed_cluster_bootstrap_95ci_high_percent': ci[1],
                'wins': sum(x > 1e-9 for x in absolute), 'ties': sum(abs(x) <= 1e-9 for x in absolute),
                'losses': sum(x < -1e-9 for x in absolute),
            })
        add_summary('all', entries, 5142026 + sum(map(ord, comp+model)))
        groups = [('N=' + str(n), lambda e, n=n: int(e['n']) == n)
                  for n in sorted({int(e['n']) for e in entries})]
        groups += [('profile=' + p, lambda e, p=p: e['profile'] == p)
                   for p in sorted({e['profile'] for e in entries})]
        groups += [('family=' + f, lambda e, f=f: e['family'] == f)
                   for f in sorted({e['family'] for e in entries})]
        for label, predicate in groups:
            subset = [e for e in entries if predicate(e)]
            add_summary(label, subset, 82731 + sum(map(ord, label+comp+model)))
    return summary_rows, per_case


def main() -> None:
    ap=argparse.ArgumentParser()
    ap.add_argument('--analysis-only',action='store_true',help='recompute paired summaries from completed CSVs')
    args=ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.analysis_only:
        metrics=[]
        with (OUT/'queue_metrics.csv').open(encoding='utf-8') as f:
            for r in csv.DictReader(f):
                r['physical_makespan_us']=int(r['physical_makespan_us']);r['batch_count']=int(r['batch_count'])
                metrics.append(r)
        summary,paired=summarize(metrics)
        write_csv(OUT/'paired_comparisons.csv',paired)
        write_csv(OUT/'comparison_summary.csv',summary)
        print(json.dumps({'analysis_only':True,'paired_rows':len(paired),'summary_rows':len(summary)},indent=2))
        return
    cases = json.load(gzip.open(IN, 'rt', encoding='utf-8'))
    assert len(cases) == 480
    cpu_path = ROOT / 'experiments/servicepack_ablation/results/queue_metrics.csv'
    with cpu_path.open(encoding='utf-8') as f:
        for row in csv.DictReader(f):
            PACKING_CPU_MS[(row['case'], row['method'])] = float(row['algorithm_cpu_ms_single_run'])
    metrics: list[dict] = []; batch_rows: list[dict] = []; placement_rows: list[dict] = []; checks: list[dict] = []
    event_path = OUT / 'physical_event_traces.csv.gz'
    with gzip.open(event_path, 'wt', newline='', encoding='utf-8', compresslevel=6) as f:
        fields = ['case','method','model','batch','event_id','tenant','benchmark','sequence_index','trap',
                  'ion0','ion1','start_us','end_us','duration_us','depends_json','resources_json']
        writer = csv.DictWriter(f, fieldnames=fields); writer.writeheader()
        for ix, case in enumerate(cases, 1):
            for method in METHODS:
                assert method in case['schedules']
            evaluate_case(case, metrics, batch_rows, placement_rows, writer, checks)
            if ix % 40 == 0:
                print(f'processed {ix}/{len(cases)} frozen queues', flush=True)
    write_csv(OUT / 'queue_metrics.csv', metrics)
    write_csv(OUT / 'batch_metrics.csv', batch_rows)
    write_csv(OUT / 'placement_records.csv', placement_rows)
    write_csv(OUT / 'validation.csv', checks)
    summary, paired = summarize(metrics)
    write_csv(OUT / 'paired_comparisons.csv', paired)
    write_csv(OUT / 'comparison_summary.csv', summary)
    metadata = {
        'queue_count': len(cases), 'methods': METHODS, 'records': len(metrics),
        'schedule_snapshot': str(IN.relative_to(ROOT)), 'frozen_schedule_sha256': (OUT/'frozen_input_sha256.txt').read_text(),
        'topology': '2 linear traps x 10 ions; comm_cap=0; trap-local placement; no shuttles',
        'alpha': ALPHA, 'alpha_semantics': 'whole-circuit overshoot: close at first cumulative CX >= 170; final remainder is terminal',
        'cx_duration_us': GATE_US,
        'scope': 'native compiled CX DAG events only; same model applied to all algorithms; no 1Q, measurement, reset, cooling, crosstalk, or calibrated gate-zone multiplicity',
        'models': {
            'S_serialtrap1': 'MTS SerialTrapOps=1; one trap-wide operation at a time; matches CX-only max(G_trap)*100us model',
            'P_gatecap2_sensitivity': 'parameterized max 2 simultaneous disjoint CX events per trap; not configured in MTS and not hardware-calibrated',
            'P_gatecap4_sensitivity': 'parameterized max 4 simultaneous disjoint CX events per trap; not configured in MTS and not hardware-calibrated',
            'MTS_serialtrap0_unbounded': 'MTS SerialTrapOps=0 semantics; no explicit per-trap Gate Zone capacity; abstract upper-bound/concurrency mode, not hardware claim',
        },
        'duration_source': 'MTS Machine.gate_time FM, 10-ion trap: max(100,13.33*10-54)=100 model time units; validated on minimal QASM probe',
        'independent_checks': {'valid_rows': sum(bool(x['valid']) for x in checks), 'failed_rows': sum(not bool(x['valid']) for x in checks)},
        'bootstrap': {'method':'seed-cluster percentile bootstrap, within family, 4000 replicates', 'seed':5142026},
        'packing_cpu_source': 'servicepack_ablation/results/queue_metrics.csv; same saved algorithm schedule timing, excluded event replay and compilation',
        'event_traces': str(event_path.name),
    }
    (OUT/'metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    print(json.dumps({'queue_count':len(cases),'metric_rows':len(metrics),'batch_rows':len(batch_rows),
                      'placement_rows':len(placement_rows),'event_trace':str(event_path),
                      'summary_rows':len(summary),'checks':metadata['independent_checks']},indent=2))


if __name__ == '__main__':
    main()
