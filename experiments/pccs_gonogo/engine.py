"""Deterministic nonpreemptive event-driven list scheduler and independent replay.

Durations are immutable MTS output. No layer-to-time conversion is performed.
'ideal' replicates shared operation resources by tenant but retains all DAG
edges and physical ion dependencies. It is a counterfactual, not legal hardware.
"""
from __future__ import annotations
import copy,time,collections

def keys(e,mode,config):
    resources=list(e['resources'])
    if config.get('global_gate_cap') and e['operation']=='Gate':resources.append('laser:global')
    if config.get('global_no_gate_transport_overlap'):resources.append('controller:global')
    if mode=='ideal':resources=[r+'@'+e['tenant'] for r in resources]
    return resources

def cap(resource,config):
    base=resource.split('@')[0]
    if base.startswith('gate_zone:'):return config.get('gate_cap',1)
    if base=='laser:global':return config['global_gate_cap']
    if base.startswith('junction:'):return config.get('junction_cap',1)
    return 1

def execute(doc,mode='constrained',policy='circpack',config=None,offsets=None):
    startcpu=time.process_time();config=config or {};offsets=offsets or {}
    pending={e['id']:copy.deepcopy(e) for e in doc['events']};byid=copy.deepcopy(pending)
    done={};running=[];used=collections.defaultdict(list);scheduled=[];t=0
    jobs=[j['id'] for j in doc['jobs']];rank={j:i for i,j in enumerate(jobs)}
    perjob=collections.defaultdict(list)
    for e in doc['events']:perjob[e['tenant']].append(e)
    # Resource phase order uses measured per-tenant gate/transport work. No
    # manual circuit-name labels. Same model and job-eligibility DAG for all.
    vectors={j:(sum(e['duration_us'] for e in es if e['operation']=='Gate')+sum(e['info'].get('embedded_gate_swap_us',0) for e in es),sum(e['duration_us'] for e in es if e['operation']!='Gate')-sum(e['info'].get('embedded_gate_swap_us',0) for e in es)) for j,es in perjob.items()}
    phase_rank={j:i for i,j in enumerate(sorted(jobs,key=lambda j: (vectors[j][0]/max(1,sum(vectors[j])),rank[j])))}
    waits=collections.Counter();conflicts=collections.Counter();cross_waits=collections.Counter();own_wait=0;cross_wait=0
    ready_at={};cross_seen=set();last_t=0
    while pending or running:
        finishing=sorted([e for e in running if e['end_us']<=t],key=lambda e:e['id'])
        for e in finishing:
            done[e['id']]=e['end_us'];running.remove(e)
            for resource in e['model_resources']:used[resource].remove(e)
        ready=[e for e in pending.values() if all(d in done for d in e['depends']) and offsets.get(e['tenant'],0)<=t]
        for e in ready:ready_at.setdefault(e['id'],t)
        if policy=='circpack': ready.sort(key=lambda e:(rank[e['tenant']],e['original_start_us'],e['id']))
        elif policy=='greedy':ready.sort(key=lambda e:(e['duration_us'],ready_at[e['id']],e['id']))
        elif policy=='phase':
            # Prefer an operation using resources unlike other currently running
            # tenants; durations break ties, then measured phase rank.
            footprint={r for op in running for r in op['model_resources']}
            ready.sort(key=lambda e:(len(set(keys(e,mode,config))&footprint),e['duration_us'],phase_rank[e['tenant']],e['id']))
        else:raise ValueError(policy)
        for e in ready:
            rr=keys(e,mode,config)
            if any(len(used[r])>=cap(r,config) for r in rr):continue
            item={**e,'start_us':t,'end_us':t+e['duration_us'],'model_resources':rr}
            del pending[e['id']];scheduled.append(item);running.append(item)
            for r in rr:used[r].append(item)
        future=[e['end_us'] for e in running]+[offsets[e['tenant']] for e in pending.values() if offsets.get(e['tenant'],0)>t]
        if not future:
            if pending:raise ValueError('DAG deadlock or cyclic lifetime dependencies')
            break
        nxt=min(future);dt=nxt-t
        # Only dependency-ready operations can accrue resource stall; waits due
        # to a predecessor or planned release are excluded. Attribute each
        # interval once to a blocking resource (sorted), with overlapping
        # bottlenecks recorded separately in diagnostics.
        for e in pending.values():
            if any(d not in done for d in e['depends']) or offsets.get(e['tenant'],0)>t:continue
            blocked=[r for r in keys(e,mode,config) if len(used[r])>=cap(r,config)]
            if not blocked:raise AssertionError('Non-work-conserving dispatcher')
            cross=[r for r in blocked if any(x['tenant']!=e['tenant'] for x in used[r])]
            if cross:
                resource=sorted(cross)[0].split('@')[0];cross_wait+=dt;cross_waits[resource]+=dt
                token=(e['id'],resource)
                if token not in cross_seen:conflicts[resource]+=1;cross_seen.add(token)
            else:own_wait+=dt
            for resource in blocked:waits[resource.split('@')[0]]+=dt
        t=nxt
    makespan=max(done.values(),default=0)
    completion={j:max((e['end_us'] for e in scheduled if e['tenant']==j),default=0) for j in jobs}
    util={}
    for e in scheduled:
        for r in e['resources']:util[r]=util.get(r,0)+e['duration_us']
        if e['info'].get('embedded_gate_swap_us',0):
            resource=f"gate_zone:{e['info']['trap']}"
            util[resource]=util.get(resource,0)+e['info']['embedded_gate_swap_us']
    util={r:v/max(1,makespan)/cap(r,config) for r,v in util.items()}
    demand=collections.defaultdict(list);peaks={}
    for e in scheduled:
        for resource in e['resources']:demand[resource].extend([(e['start_us'],1),(e['end_us'],-1)])
    for resource,bounds in demand.items():
        occupied=0;peak=0
        for _,delta in sorted(bounds,key=lambda x:(x[0],x[1])):occupied+=delta;peak=max(peak,occupied)
        peaks[resource]=peak
    return dict(mode=mode,policy=policy,physical_makespan_us=makespan,cross_tenant_ready_stall_us=cross_wait,
                own_resource_ready_stall_us=own_wait,resource_wait_us=dict(waits),cross_resource_wait_us=dict(cross_waits),
                conflict_counts=dict(conflicts),resource_utilization=util,peak_resource_demand=peaks,tenant_completion_us=completion,
                throughput_jobs_per_ms=len(jobs)*1000/max(1,makespan),scheduler_cpu_s=time.process_time()-startcpu,events=scheduled)

def validate(doc,result,config=None,physical=True):
    """Independent timestamp replay with begin/end transitions and real occupancy."""
    config=config or {};events=result['events'];byid={e['id']:e for e in events}
    assert len(byid)==len(doc['events']) and len(byid)==len(events)
    for e in events:
        assert e['end_us']-e['start_us']==e['duration_us'] and e['duration_us']>0
        for d in e['depends']:assert byid[d]['end_us']<=e['start_us'],('dependency',d,e['id'])
    resource_rows=collections.defaultdict(list);ion_rows=collections.defaultdict(list)
    for e in events:
        for r in e['model_resources']:resource_rows[r].extend([(e['start_us'],1),(e['end_us'],-1)])
        for q in e['touched_ions']:ion_rows[q].append(e)
    for r,bounds in resource_rows.items():
        occ=0
        for _,delta in sorted(bounds,key=lambda x:(x[0],x[1])):
            occ+=delta;assert occ<=cap(r,config),('resource',r)
    for q,rows in ion_rows.items():
        rows.sort(key=lambda x:x['start_us'])
        for a,b in zip(rows,rows[1:]):assert a['end_us']<=b['start_us'],('ion_overlap',q)
    if not physical:return dict(valid=True,physical_capacity_checked=False,counterfactual=True)
    loc={q:('trap',int(trap)) for trap,ions in doc['initial_map'].items() for q in ions}
    initial_ions=set(loc);traps={int(k):list(v) for k,v in doc['initial_map'].items()};segs=collections.defaultdict(list);transit=set();reserved=collections.Counter()
    peak={t:len(v) for t,v in traps.items()};timeline=[]
    for e in events:timeline.extend([(e['start_us'],1,e),(e['end_us'],0,e)])
    # At equal times all ends commit before any new starts.
    for ts,phase,e in sorted(timeline,key=lambda a:(a[0],a[1],a[2]['id'])):
        info=e['info'];op=e['operation'];ion=e['ions'][0]
        if phase==1:
            if op=='Gate':assert all(loc[q]==('trap',info['trap']) for q in e['ions']),('gate_location',e)
            elif op=='Split':
                trap=info['trap'];assert loc[ion]==('trap',trap)
                # MTS folds an actual three-gate SWAP into split duration.
                if info['swap_cnt'] and info['i1']!=info['i2']:
                    a,b=info['i1'],info['i2'];assert a in traps[trap] and b in traps[trap]
                    ia,ib=traps[trap].index(a),traps[trap].index(b);traps[trap][ia],traps[trap][ib]=b,a
                assert traps[trap][0 if trap>info['seg']//2 else -1]==ion,('split_end_position',e['id'],trap,traps[trap],ion)
                traps[trap].remove(ion);loc[ion]=('transit',e['id']);transit.add(ion)
            elif op=='Move':
                src=info['source_seg'];assert loc[ion]==('segment',src)
                segs[src].remove(ion);loc[ion]=('transit',e['id']);transit.add(ion)
            else:
                seg=info['seg'];trap=info['trap'];assert loc[ion]==('segment',seg)
                assert len(traps[trap])+reserved[trap]<doc['capacity'],('trap_capacity',trap)
                reserved[trap]+=1;segs[seg].remove(ion);loc[ion]=('transit',e['id']);transit.add(ion)
        elif op!='Gate':
            transit.remove(ion)
            if op=='Split':segs[info['seg']].append(ion);loc[ion]=('segment',info['seg'])
            elif op=='Move':segs[info['dest_seg']].append(ion);loc[ion]=('segment',info['dest_seg'])
            else:
                trap=info['trap'];reserved[trap]-=1
                # Linear topology: incoming connection is L for right trap and R for left trap.
                if trap>info['seg']//2:traps[trap].insert(0,ion)
                else:traps[trap].append(ion)
                loc[ion]=('trap',trap)
        for trap,ions in traps.items():
            assert len(ions)+reserved[trap]<=doc['capacity'];peak[trap]=max(peak[trap],len(ions)+reserved[trap])
        assert all(len(ions)<=1 for ions in segs.values()),('segment_occupancy',ts,dict(segs))
        allions=[q for ions in traps.values() for q in ions]+[q for ions in segs.values() for q in ions]+list(transit)
        assert len(allions)==len(set(allions)) and set(allions)==initial_ions,('ion_conservation',ts)
    assert not transit and not any(segs.values())
    return dict(valid=True,physical_capacity_checked=True,peak_trap_occupancy=peak,ion_count=len(initial_ions))
