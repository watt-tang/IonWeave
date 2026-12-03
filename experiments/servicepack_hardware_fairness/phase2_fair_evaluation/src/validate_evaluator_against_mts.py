#!/usr/bin/env python3
"""Cross-check the shared event evaluator against actual MTS for saved batches."""
from __future__ import annotations
import contextlib, gzip, json, sys
import gzip as gz
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
HERE = ROOT / 'experiments/servicepack_hardware_fairness/phase2_fair_evaluation'
OUT = HERE / 'results/mts_crosscheck'
MTS = Path('/root/projects/external/MTS-QCCD-Compiler/mts')
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE / 'src'))
sys.path.insert(0, str(MTS))
import networkx as nx
from ejf_schedule import EJFSchedule
from machine import MachineParams
from parse import InputParse
from schedule import Schedule
from test_machines import make_linear_machine
import evaluate_frozen_schedules as ev


def compile_actual_mts(case, method, gate_lock):
    spec = case['schedules'][method]['batches'][0]
    nodes, _ = ev.build_batch_graph(spec, case['queue'])
    pmap = {p['circuit_id']: p for p in spec['placements']}
    jobmap = {j['id']: j for j in case['queue']}
    lines = []
    for cid in spec['jobs']:
        p = pmap[cid]
        rec = ev.CATALOG[jobmap[cid]['name']]
        for g in rec['cx_events']:
            q0, q1 = map(int, g['qubits'])
            lines.append((p['local_start_layer'], cid, int(g['sequence_index']),
                          int(p['mapping'][q0]), int(p['mapping'][q1])))
    lines.sort(key=lambda x: (x[0], x[1], x[2]))
    OUT.mkdir(parents=True, exist_ok=True)
    tag = f'{case["case"]}_{method}_serial{gate_lock}'
    qasm = OUT / f'{tag}.qasm'
    qasm.write_text('\n'.join(['OPENQASM 2.0;', 'include "qelib1.inc";', 'qreg q[20];'] +
                              [f'cx q[{a}],q[{b}];' for _, _, _, a, b in lines]) + '\n', encoding='utf-8')
    parser = InputParse(); parser.parse_ir(str(qasm)); parser.gate_graph.add_nodes_from(parser.cx_gate_map)
    gateids = sorted(parser.cx_gate_map)
    assert len(gateids) == len(lines) == len(nodes)
    node_to_gate = {f'{cid}:g{seq}': gid for gid, (_, cid, seq, _, _) in zip(gateids, lines)}
    for node in nodes:
        for dep in node['depends']:
            parser.gate_graph.add_edge(node_to_gate[dep], node_to_gate[node['id']])
    depth = {}
    for gid in nx.topological_sort(parser.gate_graph):
        depth[gid] = max((depth[d] + 1 for d in parser.gate_graph.predecessors(gid)), default=0)
    layers = [[] for _ in range(max(depth.values(), default=-1) + 1)]
    for gid, d in depth.items(): layers[d].append(gid)
    initial = {t: sorted({q for p in spec['placements'] for q in p['mapping'] if q // 10 == t}) for t in (0, 1)}
    params = MachineParams()
    params.alpha=0.003680029; params.beta=39.996319971
    params.split_merge_time=80; params.shuttle_time=5; params.junction2_cross_time=5
    params.junction3_cross_time=100; params.junction4_cross_time=120
    params.gate_type='FM'; params.swap_type='GateSwap'; params.ion_swap_time=42
    machine=make_linear_machine(2,10,params)
    class Capture(EJFSchedule):
        def add_gate_op(self,clk,trap_id,gate,ion1,ion2):
            res=super().add_gate_op(clk,trap_id,gate,ion1,ion2)
            self.gate_ids[self.schedule.event_id-1]=gate
            return res
    with (OUT/f'{tag}.log').open('w') as log, contextlib.redirect_stdout(log):
        scheduler=Capture(parser.gate_graph,parser.cx_gate_map,machine,initial,gate_lock,0,0,
                          gate_order=[],lookahead=0,comm_cap=0,layers=[list(x) for x in layers])
        scheduler.neighbors={0:[1],1:[0]}; scheduler.gate_ids={}; scheduler.run()
    actual={}
    for eid,kind,start,end,info in scheduler.schedule.events:
        assert kind==Schedule.Gate
        gate=scheduler.gate_ids[eid]
        # map back to frozen node id
        node_id=next(k for k,v in node_to_gate.items() if v==gate)
        actual[node_id]=(start,end,info['trap'],tuple(info['ions']))
    model=ev.schedule_graph(nodes,1 if gate_lock==1 else None)
    expected={e['id']:(e['start_us'],e['end_us'],e['trap'],tuple(e['ions'])) for e in model['events']}
    assert set(actual)==set(expected)
    for eid in actual:
        assert actual[eid][2:] == expected[eid][2:], (case['case'],method,gate_lock,eid,actual[eid],expected[eid])
        assert actual[eid][1]-actual[eid][0] == expected[eid][1]-expected[eid][0] == 100
    actual_by_id = {n['id']: actual[n['id']] for n in nodes}
    for node in nodes:
        start = actual_by_id[node['id']][0]
        for dep in node['depends']:
            assert actual_by_id[dep][1] <= start, ('mts-dependency-conflict', case['case'], method, gate_lock, dep, node['id'])
    by_ion = {}
    by_trap = {}
    for eid, (start, end, trap, ions) in actual.items():
        by_trap.setdefault(trap, []).append((start, end, eid))
        for ion in ions:
            by_ion.setdefault(ion, []).append((start, end, eid))
    for ion, spans in by_ion.items():
        spans.sort()
        assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:])), ('mts-ion-conflict', case['case'], method, gate_lock, ion)
    if gate_lock == 1:
        for trap, spans in by_trap.items():
            spans.sort()
            assert all(left[1] <= right[0] for left, right in zip(spans, spans[1:])), ('mts-trap-conflict', case['case'], method, gate_lock, trap)
    actual_ms=max((x[1] for x in actual.values()),default=0)
    expected_ms=max((x[1] for x in expected.values()),default=0)
    timestamp_differences=[(k,actual[k],expected[k]) for k in actual if actual[k]!=expected[k]]
    event_rows=[]
    for event_id,kind,start,end,info in sorted(scheduler.schedule.events,key=lambda x:(x[2],x[0])):
        event_rows.append({'event_id':event_id,'operation':'Gate','start_us':start,'end_us':end,
                           'duration_us':end-start,'ions':list(info['ions']),'trap':info['trap'],
                           'resources':[f'trap:{info["trap"]}',f'gate_zone:{info["trap"]}']})
    return {'case':case['case'],'method':method,'serial_trap_ops':gate_lock,
            'cx_events':len(actual),'makespan_us':actual_ms,
            'shared_evaluator_makespan_us':expected_ms,
            'makespan_matches_shared_evaluator':actual_ms==expected_ms,
            'timestamp_difference_count':len(timestamp_differences),
            'max_abs_start_time_difference_us':max((abs(actual[k][0]-expected[k][0]) for k in actual),default=0),
            'independent_legality_valid':True,
            'dependency_checked':True,'ion_exclusivity_checked':True,
            'serial_trap_exclusivity_checked':gate_lock == 1,
            'exact_gate_timestamps_match':actual==expected,'shuttles':0,
            'events':event_rows}


def main():
    cases=json.load(gzip.open(HERE/'results/all_schedules_frozen.json.gz','rt',encoding='utf-8'))
    wanted=['holdout_s70001_n20_uniform','holdout_s70001_n50_heterogeneous',
            'holdout_s70001_n100_uniform','holdout_s70001_n200_heterogeneous',
            'paper_small_s90001_n20','paper_small_s90001_n100',
            'paper_small_s90001_n150','paper_small_s90001_n200']
    bycase={c['case']:c for c in cases}
    assert set(wanted)<=set(bycase)
    rows=[];all_events=[]
    for case_id in wanted:
        case=bycase[case_id]
        for method in ev.METHODS:
            for gate_lock in (1,0):
                result=compile_actual_mts(case,method,gate_lock)
                all_events.extend({'case':case_id,'method':method,'serial_trap_ops':gate_lock,**e}
                                  for e in result.pop('events'))
                rows.append(result)
    (OUT/'summary.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    with gz.open(OUT/'actual_mts_events.jsonl.gz','wt',encoding='utf-8') as f:
        for event in all_events:f.write(json.dumps(event,separators=(',',':'))+'\n')
    print(json.dumps({'cases':wanted,'compilations':len(rows),'events':len(all_events),
                      'all_makespans_match':all(r['makespan_matches_shared_evaluator'] for r in rows),
                      'exact_timestamps_match_in_unlocked_mode':all(r['exact_gate_timestamps_match'] for r in rows if r['serial_trap_ops']==0),
                      'serial_mode_timestamp_differences':sum(not r['exact_gate_timestamps_match'] for r in rows if r['serial_trap_ops']==1),
                      'unlocked_mode_timestamp_differences':sum(not r['exact_gate_timestamps_match'] for r in rows if r['serial_trap_ops']==0),
                      'makespan_mismatches':[{'case':r['case'],'method':r['method'],'serial_trap_ops':r['serial_trap_ops'],
                                              'mts_us':r['makespan_us'],'shared_us':r['shared_evaluator_makespan_us']}
                                             for r in rows if not r['makespan_matches_shared_evaluator']]},indent=2))

if __name__=='__main__': main()
