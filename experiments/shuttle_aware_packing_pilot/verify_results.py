#!/usr/bin/env python3
"""Independent source-gate, dependency, resource and ion-state replay checks."""
from __future__ import annotations
import collections,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent/'results'
sys.path.insert(0,str(ROOT/'experiments/pccs_gonogo'))
from compiler import CATALOG
from engine import validate

def expected_pairs(job):
    mapping=job['mapping'];pairs=[]
    for cx in CATALOG[job['name']]['cx_events']:
        a,b=cx['qubits'];pairs.append(tuple(sorted((mapping[a],mapping[b]))))
    return collections.Counter(pairs)

def check(path):
    saved=json.loads(path.read_text())
    doc=saved['doc'];result=saved['result']
    assert doc['traps']==2 and doc['capacity']==10 and doc['comm_cap']==0
    physical=[q for job in doc['jobs'] for q in job['mapping']]
    assert len(physical)==len(set(physical)),(path,'aliased tenant mapping')
    assert all(0<=q<20 for q in physical),(path,'physical address out of range')
    state=validate(doc,result,config={},physical=True)
    assert state['valid'] and state['physical_capacity_checked'],(path,state)
    expected={j['id']:expected_pairs(j) for j in doc['jobs']}
    actual=collections.defaultdict(collections.Counter)
    for event in doc['events']:
        if event['operation']=='Gate':
            assert len(event['ions'])==2
            actual[event['tenant']][tuple(sorted(event['ions']))]+=1
    assert actual==expected,(path,'CX multiset differs from input',actual,expected)
    assert len(doc['events'])==len(result['events'])
    assert all(e['duration_us']>0 for e in doc['events'])
    return {'trace':str(path.relative_to(OUT)),'events':len(doc['events']),'cx_gates':sum(sum(c.values()) for c in expected.values()),
            'moves':sum(e['operation']=='Move' for e in doc['events']),
            'splits':sum(e['operation']=='Split' for e in doc['events']),
            'merges':sum(e['operation']=='Merge' for e in doc['events']),
            'makespan_model_us':result['physical_makespan_us'],'peak_trap_occupancy':state['peak_trap_occupancy']}

def main():
    paths=sorted((OUT/'traces'/'execution').glob('*.json'))+sorted((OUT/'single_circuit_traces_v2'/'execution').glob('*.json'))
    rows=[check(p) for p in paths]
    result={'valid':True,'trace_count':len(rows),'total_event_instances':sum(r['events'] for r in rows),
            'total_CX_instances':sum(r['cx_gates'] for r in rows),'total_moves':sum(r['moves'] for r in rows),
            'checked':'source-CX multiset per tenant; dependency times; exclusive resources; Gate co-location; Split/Merge/Move positions; one-ion-per-segment; trap capacity; ion conservation'}
    (OUT/'independent_acceptance.json').write_text(json.dumps(result,indent=2))
    (OUT/'independent_acceptance_traces.json').write_text(json.dumps(rows,indent=2))
    print(json.dumps(result,indent=2))
if __name__=='__main__':main()
