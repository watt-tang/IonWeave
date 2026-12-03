#!/usr/bin/env python3
"""Independent replay of every exported gate event in the frozen comparison."""
from __future__ import annotations
import csv, gzip, json
from collections import defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[4]
OUT=ROOT/'experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results'

def main():
    placements={}
    with (OUT/'placement_records.csv').open(encoding='utf-8') as f:
        for p in csv.DictReader(f):
            placements[(p['case'],p['method'],p['circuit_id'])]=(int(p['trap']),json.loads(p['mapping_json']),int(p['cx_gates']))
    expected={}
    with (OUT/'batch_metrics.csv').open(encoding='utf-8') as f:
        for b in csv.DictReader(f):
            key=(b['case'],b['method'],b['model'],int(b['batch']))
            expected[key]=(int(b['event_count']),int(b['trap0_cx'])+int(b['trap1_cx']),int(b['gate_zone_peak_0']),int(b['gate_zone_peak_1']))
    model_caps={'S_serialtrap1':1,'P_gatecap2_sensitivity':2,'P_gatecap4_sensitivity':4,'MTS_serialtrap0_unbounded':None}
    seen=set();group=None;events=[];groups=0;event_count=0;tenant_gate_counts={};max_parallel={}
    def finish(key,rows):
        if key is None:return
        assert key in expected,('unexpected-batch',key)
        exp_n,exp_cx,peak0,peak1=expected[key]
        assert len(rows)==exp_n and len(rows)==exp_cx,(key,len(rows),expected[key])
        cap=model_caps[key[2]]
        end_by_id={};last_ion_end={};active_by_trap={0:[],1:[]};computed_peak={0:0,1:0}
        tenant_counts=defaultdict(int)
        for e in rows:
            eid=e['event_id'];assert eid not in end_by_id,(key,eid)
            start=int(e['start_us']);end=int(e['end_us']);duration=int(e['duration_us'])
            assert end-start==duration==100,(key,eid,duration)
            trap=int(e['trap']);ions=(int(e['ion0']),int(e['ion1']))
            assert ions[0]!=ions[1] and all(q//10==trap for q in ions),(key,eid,ions,trap)
            for dep in json.loads(e['depends_json']):
                assert dep in end_by_id and end_by_id[dep]<=start,(key,eid,dep,start,end_by_id.get(dep))
            for q in ions:
                assert last_ion_end.get(q,0)<=start,('ion-conflict',key,eid,q,last_ion_end.get(q),start)
                last_ion_end[q]=end
            active_by_trap[trap]=[t for t in active_by_trap[trap] if t>start]
            active_by_trap[trap].append(end)
            computed_peak[trap]=max(computed_peak[trap],len(active_by_trap[trap]))
            if cap is not None:assert len(active_by_trap[trap])<=cap,('gate-zone-capacity',key,trap,len(active_by_trap[trap]),cap)
            end_by_id[eid]=end;tenant_counts[e['tenant']]+=1
        assert computed_peak[0]==peak0 and computed_peak[1]==peak1,(key,computed_peak,peak0,peak1)
        for tenant,n in tenant_counts.items():
            assert (key[0],key[1],tenant) in placements
            trap,mapping,cx=placements[(key[0],key[1],tenant)]
            assert n==cx,(key,tenant,n,cx)
        finish.tenant_gate_counts=tenant_counts

    trace=OUT/'physical_event_traces.csv.gz'
    with gzip.open(trace,'rt',encoding='utf-8',newline='') as f:
        for e in csv.DictReader(f):
            key=(e['case'],e['method'],e['model'],int(e['batch']))
            if group is not None and key!=group:
                finish(group,events);groups+=1;event_count+=len(events);events=[]
            group=key;events.append(e)
    finish(group,events);groups+=1;event_count+=len(events)
    assert groups==len(expected),(groups,len(expected))
    # The full event stream contains one copy of the exact gate count for each method/model/case.
    summary={'valid':True,'batch_groups_replayed':groups,'gate_events_replayed':event_count,
             'resource_models':model_caps,'checks':['gate count per batch','100us durations','dependency end <= start',
              'physical trap id from ion mapping','ion non-overlap','per-trap Gate Zone capacity','observed peak concurrency agrees with batch record']}
    (OUT/'independent_event_replay.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
