"""Read-only bridge to the existing MTS compiler. No fabricated movement events."""
from __future__ import annotations
import sys,copy,contextlib,json,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts'))
sys.dont_write_bytecode=True
from run_mts_physical import import_mts,_make_machine,DEFAULT_MTS,_junction_for_move

CATALOG={r['benchmark']:r for r in json.loads((ROOT/'results/native_compilation/compiled_cx.json').read_text())['circuits']}

def compile_jobs(jobs, traps=2, capacity=10, tag='case', out=None):
    """jobs: {id,name,mapping,depends_jobs?}; mapping is an actual ion assignment.
    comm_cap=0; capacity is the final operational capacity, never silently expanded.
    """
    saved_path=list(sys.path)
    nx,_,E,Params,Parser,S,make_linear=import_mts(DEFAULT_MTS)
    sys.path[:]=saved_path
    machine=_make_machine(Params,make_linear)
    machine=make_linear(traps,capacity,machine.mparams)
    # Full physical device includes idle spectator data ions, leaving two free
    # transport positions per trap. These are counted in the declared capacity.
    active=sorted({q for j in jobs for q in j['mapping']})
    assert all(0<=q<traps*capacity for q in active)
    init={t:sorted(q for q in active if q//capacity==t) for t in range(traps)}
    assert all(len(v)<=capacity for v in init.values())
    text=['OPENQASM 2.0;','include "qelib1.inc";',f'qreg q[{traps*capacity}];']
    owners=[]
    for job in jobs:
        rec=CATALOG[job['name']]
        assert len(job['mapping'])==rec['width']
        for gate in rec['cx_events']:
            q0,q1=[job['mapping'][q] for q in gate['qubits']]
            text.append(f'cx q[{q0}],q[{q1}];');owners.append(job['id'])
    if out is None:raise ValueError('An output directory is required for source/log provenance')
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    qasm=out/f'{tag}.qasm';qasm.write_text('\n'.join(text)+'\n')
    parser=Parser();parser.parse_ir(str(qasm));parser.gate_graph.add_nodes_from(parser.cx_gate_map)
    gateids=sorted(parser.cx_gate_map);gate_owner=dict(zip(gateids,owners))
    depth={}
    for g in nx.topological_sort(parser.gate_graph):depth[g]=max((depth[p]+1 for p in parser.gate_graph.predecessors(g)),default=0)
    layers=[[] for _ in range(max(depth.values(),default=-1)+1)]
    for g,d in depth.items():layers[d].append(g)
    class Instrumented(E):
        def add_gate_op(self,clk,trap_id,gate,ion1,ion2):
            eid=self.schedule.event_id
            result=super().add_gate_op(clk,trap_id,gate,ion1,ion2)
            self.event_gates[eid]=gate
            return result
    with (out/f'{tag}.log').open('w') as log,contextlib.redirect_stdout(log):
        scheduler=Instrumented(parser.gate_graph,parser.cx_gate_map,machine,copy.deepcopy(init),1,0,0,gate_order=[],lookahead=1,comm_cap=0,layers=layers)
        scheduler.neighbors={t:[n for n in (t-1,t+1) if 0<=n<traps] for t in range(traps)}
        scheduler.event_gates={};scheduler.run()
    raw=sorted(list(scheduler.schedule.events),key=lambda e:(e[2],e[0]))
    event_gate={g:e for e,g in scheduler.event_gates.items()}
    # Assign moving ions to tenants only for disjoint-lifetime cohort experiments.
    ionowners={}
    for j in jobs:
        for q in j['mapping']:ionowners.setdefault(q,set()).add(j['id'])
    last_ion={};last_transport={};last_layout_resource={};last_own_resource={};events=[];job_events={j['id']:[] for j in jobs}
    for eid,kind,start,end,info in raw:
        op={S.Gate:'Gate',S.Split:'Split',S.Move:'Move',S.Merge:'Merge'}[kind]
        info=dict(info)
        info['embedded_gate_swap_us']=(end-start-machine.mparams.split_merge_time) if op=='Split' and info['swap_cnt'] else 0
        ions=list(info['ions']);touch=set(ions)
        if op=='Split' and info['swap_cnt'] and info['i1']!=info['i2']:touch.update([info['i1'],info['i2']])
        if op=='Gate':owner=gate_owner[scheduler.event_gates[eid]]
        else:
            oo=ionowners[ions[0]]
            if len(oo)!=1:raise ValueError('Transport owner ambiguous across reused ion lifetimes')
            owner=next(iter(oo))
        deps={last_ion[q] for q in touch if q in last_ion}
        resources=[]
        e=dict(id=eid,tenant=owner,operation=op,duration_us=end-start,original_start_us=start,original_end_us=end,ions=ions,touched_ions=sorted(touch),info=info,resources=resources,depends=sorted(deps))
        if op=='Gate':
            resources.extend([f'trap:{info["trap"]}',f'gate_zone:{info["trap"]}'])
            g=scheduler.event_gates[eid]
            deps.update(event_gate[p] for p in parser.gate_graph.predecessors(g))
            e['source_cx_id']=g
        elif op in ('Split','Merge'):
            resources.extend([f'trap:{info["trap"]}',f'segment:{info["seg"]}'])
            # Fixed-route layout transitions cannot be arbitrarily permuted:
            # preserve compiler's structural order in each ion chain.
            if info['trap'] in last_transport:deps.add(last_transport[info['trap']])
            last_transport[info['trap']]=eid
        else:
            resources.extend([f'segment:{info["source_seg"]}',f'segment:{info["dest_seg"]}'])
            junction=_junction_for_move(machine,info['source_seg'],info['dest_seg'])
            if junction is not None:resources.append(f'junction:{junction}')
        if op!='Gate':
            for r in resources:
                if r.startswith(('trap:','segment:')):
                    if r in last_layout_resource:deps.add(last_layout_resource[r])
                    last_layout_resource[r]=eid
        # Freeze the compiler's within-tenant resource order so ideal
        # execution is a monotone lower bound for every dispatch policy.
        for r in resources:
            key=(owner,r)
            if key in last_own_resource:deps.add(last_own_resource[key])
            last_own_resource[key]=eid
        for q in touch:last_ion[q]=eid
        e['depends']=sorted(deps)
        embedded=info.get('embedded_gate_swap_us',0)
        e['resource_phases']=([dict(kind='embedded_GateSwap',duration_us=embedded,resources=[f"trap:{info['trap']}",f"gate_zone:{info['trap']}"]),dict(kind='Split',duration_us=end-start-embedded,resources=resources)] if embedded else [dict(kind=op,duration_us=end-start,resources=resources)])
        events.append(e);job_events[owner].append(eid)
    byid={e['id']:e for e in events}
    for job in jobs:
        predecessor_ends=[eid for p in job.get('depends_jobs',[]) for eid in job_events[p]]
        for eid in job_events[job['id']]:
            if not any(byid[d]['tenant']==job['id'] for d in byid[eid]['depends']):
                byid[eid]['depends']=sorted(set(byid[eid]['depends'])|set(predecessor_ends))
    for e in events:
        for d in e['depends']:
            assert d in byid and d!=e['id']
    doc=dict(tag=tag,scope='CX+transport frozen-route legacy QCCD model',traps=traps,capacity=capacity,comm_cap=0,initial_map=init,jobs=jobs,events=events,source_sha256=hashlib.sha256(qasm.read_bytes()).hexdigest())
    (out/f'{tag}.json').write_text(json.dumps(doc,indent=2))
    return doc
