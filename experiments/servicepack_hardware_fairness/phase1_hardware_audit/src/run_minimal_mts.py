#!/usr/bin/env python3
"""Run three QASM probes against the unmodified MTS event scheduler."""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
MTS = Path('/root/projects/external/MTS-QCCD-Compiler/mts')
QASM_DIR = ROOT / 'experiments/servicepack_hardware_fairness/phase1_hardware_audit/qasm'
OUT = ROOT / 'experiments/servicepack_hardware_fairness/phase1_hardware_audit/results'
sys.dont_write_bytecode = True
sys.path.insert(0, str(MTS))

import networkx as nx
from ejf_schedule import EJFSchedule
from machine import MachineParams
from parse import InputParse
from schedule import Schedule
from test_machines import make_linear_machine


CASES = {
    'A_same_trap_independent': {
        'qasm': 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[20];\ncx q[0],q[1];\ncx q[2],q[3];\n',
        'initial': {0: [0, 1, 2, 3], 1: []},
        'expected_parallel': True,
    },
    'B_two_traps_independent': {
        'qasm': 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[20];\ncx q[0],q[1];\ncx q[10],q[11];\n',
        'initial': {0: [0, 1], 1: [10, 11]},
        'expected_parallel': True,
    },
    'C_same_trap_dependent': {
        'qasm': 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[20];\ncx q[0],q[1];\ncx q[1],q[2];\n',
        'initial': {0: [0, 1, 2], 1: []},
        'expected_parallel': False,
    },
}


def run_case(name: str, serial_trap_ops: int) -> dict:
    spec = CASES[name]
    source = QASM_DIR / f'{name}.qasm'
    source.write_text(spec['qasm'], encoding='utf-8')
    params = MachineParams()
    params.alpha = 0.003680029
    params.beta = 39.996319971
    params.split_merge_time = 80
    params.shuttle_time = 5
    params.junction2_cross_time = 5
    params.junction3_cross_time = 100
    params.junction4_cross_time = 120
    params.gate_type = 'FM'
    params.swap_type = 'GateSwap'
    params.ion_swap_time = 42
    machine = make_linear_machine(2, 10, params)
    parser = InputParse()
    parser.parse_ir(str(source))
    parser.gate_graph.add_nodes_from(parser.cx_gate_map)
    depth = {}
    for gate in nx.topological_sort(parser.gate_graph):
        depth[gate] = max((depth[p] + 1 for p in parser.gate_graph.predecessors(gate)), default=0)
    layers = [[] for _ in range(max(depth.values(), default=-1) + 1)]
    for gate, layer in depth.items():
        layers[layer].append(gate)

    class Capturing(EJFSchedule):
        def add_gate_op(self, clk, trap_id, gate, ion1, ion2):
            result = super().add_gate_op(clk, trap_id, gate, ion1, ion2)
            self.gate_ids[self.schedule.event_id - 1] = gate
            return result

    with (OUT / f'{name}_serialtrap{serial_trap_ops}.compiler.log').open('w') as log:
        import contextlib
        with contextlib.redirect_stdout(log):
            scheduler = Capturing(
                parser.gate_graph, parser.cx_gate_map, machine, spec['initial'].copy(),
                serial_trap_ops, 0, 0, gate_order=[], lookahead=0, comm_cap=0,
                layers=[list(x) for x in layers],
            )
            scheduler.neighbors = {0: [1], 1: [0]}
            scheduler.gate_ids = {}
            scheduler.run()

    events = []
    for event_id, kind, start, end, info in sorted(scheduler.schedule.events, key=lambda x: (x[2], x[0])):
        events.append({
            'event_id': event_id, 'gate_id': scheduler.gate_ids[event_id],
            'operation': 'Gate' if kind == Schedule.Gate else str(kind),
            'start_us': start, 'end_us': end, 'duration_us': end-start,
            'ions': list(info['ions']), 'trap': info['trap'],
            'resources': [f'trap:{info["trap"]}', f'gate_zone:{info["trap"]}'],
        })

    # Independent event replay: qubit exclusivity and S-mode Trap exclusion.
    by_ion = defaultdict(list)
    by_trap = defaultdict(list)
    for e in events:
        for q in e['ions']:
            by_ion[q].append(e)
        by_trap[e['trap']].append(e)
    for q, rows in by_ion.items():
        rows.sort(key=lambda e: (e['start_us'], e['end_us']))
        for a, b in zip(rows, rows[1:]):
            assert a['end_us'] <= b['start_us'], ('ion-overlap', q, a, b)
    if serial_trap_ops == 1:
        for trap, rows in by_trap.items():
            rows.sort(key=lambda e: (e['start_us'], e['end_us']))
            for a, b in zip(rows, rows[1:]):
                assert a['end_us'] <= b['start_us'], ('trap-overlap', trap, a, b)
    overlap_same_trap = any(
        a['trap'] == b['trap'] and max(a['start_us'], b['start_us']) < min(a['end_us'], b['end_us'])
        for i, a in enumerate(events) for b in events[i+1:]
    )
    overlap_cross_trap = any(
        a['trap'] != b['trap'] and max(a['start_us'], b['start_us']) < min(a['end_us'], b['end_us'])
        for i, a in enumerate(events) for b in events[i+1:]
    )
    result = {
        'case': name, 'serial_trap_ops': serial_trap_ops, 'serial_comm': 0,
        'global_serial_lock': 0, 'comm_cap': 0, 'topology': '2 linear traps x 10 ions',
        'gate_type': 'FM', 'events': events,
        'makespan_us': max((e['end_us'] for e in events), default=0),
        'same_trap_gate_overlap': overlap_same_trap,
        'cross_trap_gate_overlap': overlap_cross_trap,
        'ion_exclusivity_valid': True, 'serial_trap_exclusivity_checked': serial_trap_ops == 1,
        'event_count': len(events), 'source_qasm': source.name,
    }
    if name == 'A_same_trap_independent':
        assert overlap_same_trap == (serial_trap_ops == 0)
    if name == 'B_two_traps_independent':
        assert overlap_cross_trap
    if name == 'C_same_trap_dependent':
        assert not overlap_same_trap
    return result


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    results = [run_case(name, mode) for name in CASES for mode in (1, 0)]
    (OUT / 'minimal_mts_events.json').write_text(json.dumps(results, indent=2), encoding='utf-8')
    print(json.dumps([
        {k: r[k] for k in ('case', 'serial_trap_ops', 'makespan_us', 'same_trap_gate_overlap', 'cross_trap_gate_overlap')}
        for r in results
    ], indent=2))


if __name__ == '__main__':
    main()
