#!/usr/bin/env python3
"""PCCS falsification experiments A/B/C. All numerical experiments are legacy-model scoped."""
from __future__ import annotations
import sys,json,csv,random,time,statistics,traceback,hashlib,subprocess,os
from pathlib import Path
from dataclasses import replace,asdict
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(HERE));os.environ.setdefault('OMP_NUM_THREADS','1')
from compiler import CATALOG,compile_jobs
from engine import execute,validate
from circpack.benchmarks import load_small_benchmarks
from circpack.schedulers import schedule
OUT=HERE/'results'

def dump_csv(path,rows):
    if not rows:return
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def profile(doc):
    rows=[]
    for job in doc['jobs']:
        es=[e for e in doc['events'] if e['tenant']==job['id']]
        gate=sum(e['duration_us'] for e in es if e['operation']=='Gate');transport=sum(e['duration_us'] for e in es if e['operation']!='Gate')
        associated=transport
        embedded=sum(e['info'].get('embedded_gate_swap_us',0) for e in es)
        gate+=embedded;transport-=embedded
        fraction=transport/max(1,gate+transport)
        proxy_fraction=associated/max(1,gate+transport)
        # Majority of actual primitive-operation work defines classification.
        rows.append(dict(case=doc['tag'],tenant=job['id'],benchmark=job['name'],width=len(job['mapping']),depth=CATALOG[job['name']]['depth'],cx_gates=sum(e['operation']=='Gate' for e in es),moves=sum(e['operation']=='Move' for e in es),gate_work_us=gate,transport_work_us=transport,transport_fraction=fraction,embedded_gate_swap_us=embedded,transport_associated_work_us=associated,transport_associated_fraction=proxy_fraction,proxy_category='transport-associated-heavy' if proxy_fraction>.5 else 'gate-associated-heavy',category='shuttle-heavy' if fraction>.5 else 'gate-heavy'))
    return rows

def phase_with_offsets(doc,config):
    tic=time.process_time();best=execute(doc,policy='phase',config=config);best_offsets={}
    # Optional start shifts are drawn from actual resource-phase boundaries,
    # never from a made-up gate/transport constant. At most 2 candidates/job.
    for job in doc['jobs']:
        es=sorted([e for e in doc['events'] if e['tenant']!=job['id']],key=lambda e:e['original_start_us'])
        boundaries=[e['original_end_us'] for i,e in enumerate(es[:-1]) if (e['operation']=='Gate')!=(es[i+1]['operation']=='Gate')][:2]
        for shift in boundaries:
            offsets={job['id']:shift};candidate=execute(doc,policy='phase',config=config,offsets=offsets)
            validate(doc,candidate,config)
            if candidate['physical_makespan_us']<best['physical_makespan_us']:
                best=candidate;best_offsets=offsets
    best['scheduler_cpu_s']=time.process_time()-tic;best['chosen_release_offsets_us']=best_offsets
    return best

def run_case(doc,experiment,seed,load,label,rows,config=None,provenance='legacy_default',logical_util=None):
    config=config or {};ideal=execute(doc,mode='ideal',config=config);validate(doc,ideal,config,physical=False)
    variants=[ideal,execute(doc,policy='circpack',config=config),execute(doc,policy='greedy',config=config),phase_with_offsets(doc,config)]
    output=[]
    for x in variants:
        assert x['physical_makespan_us']>=ideal['physical_makespan_us'], 'Ideal lower-bound scheduling anomaly'
        x['validation']=validate(doc,x,config,physical=x['mode']!='ideal')
        output.append(x)
        rows.append(dict(experiment=experiment,case=doc['tag'],seed=seed,load=load,combination=label,model_tier=provenance,traps=doc['traps'],capacity=doc['capacity'],comm_cap=0,tenants=len(doc['jobs']),policy=('fixed_route_order' if experiment.startswith('B') and x['policy']=='circpack' else x['policy']),mode=x['mode'],logical_utilization=logical_util,physical_makespan_us=x['physical_makespan_us'],ideal_makespan_us=ideal['physical_makespan_us'],makespan_extra_us=x['physical_makespan_us']-ideal['physical_makespan_us'],cross_tenant_ready_stall_us=x['cross_tenant_ready_stall_us'],own_resource_ready_stall_us=x['own_resource_ready_stall_us'],throughput_jobs_per_ms=x['throughput_jobs_per_ms'],scheduler_cpu_s=x['scheduler_cpu_s'],moves=sum(e['operation']=='Move' for e in doc['events']),cross_resource_wait_us=json.dumps(x['cross_resource_wait_us']),resource_utilization=json.dumps(x['resource_utilization']),peak_resource_demand=json.dumps(x['peak_resource_demand']),conflict_counts=json.dumps(x['conflict_counts']),tenant_completion_us=json.dumps(x['tenant_completion_us']),valid=x['validation']['valid']))
    (OUT/'execution'/f'{doc["tag"]}_{provenance}{"_"+label if experiment=="sensitivity" else ""}.json').write_text(json.dumps(dict(config=config,scope=doc['scope'],source=doc['tag'],results=output),indent=2))
    return output

def build_circpack(seed,size):
    rng=random.Random(seed);catalog=load_small_benchmarks()
    queue=[replace(rng.choice(catalog),circuit_id=f't{i}') for i in range(size)]
    result=schedule(queue,'circpack')
    ps=sorted(result.workers[0].placements,key=lambda p:(p.global_start_layer,p.batch,p.qubit_start,p.circuit_id))
    jobs=[]
    for p in ps:
        predecessors=[j['id'] for j in jobs if j['batch']<p.batch or (j['batch']==p.batch and set(j['mapping'])&set(p.qubit_mapping))]
        jobs.append(dict(id=p.circuit_id,name=p.circuit_name,mapping=p.qubit_mapping,depends_jobs=predecessors,batch=p.batch))
    d=compile_jobs(jobs,tag=f'A_s{seed}_n{size}',out=OUT/'compiled')
    d['circpack_placements']=[asdict(p) for p in ps]
    return d,result

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    for folder in ('compiled','execution','single_tenant'): (OUT/folder).mkdir(exist_ok=True)
    rows=[];profiles=[];failures=[];single=[]
    # Experiment A reuses unmodified CircPack placements and exact job-wire reuse
    # order. Logical start coordinates are ordering evidence, never microseconds.
    for seed in (20554,20555,20556,20557,20558):
        for size in (2,4,8,16,32):
            d,r=build_circpack(seed,size)
            run_case(d,'A',seed,size,'CircPack-small',rows,logical_util=r.average_utilization)
            profiles.extend(profile(d))
            # Separate single-tenant jobs: use identical gate durations and local
            # resource limits, removing only other tenants/lifetime dependencies.
            total=0
            for job in d['jobs']:
                ids={e['id'] for e in d['events'] if e['tenant']==job['id']}
                es=[{**e,'depends':[p for p in e['depends'] if p in ids]} for e in d['events'] if e['id'] in ids]
                sub={**d,'jobs':[job],'events':es};x=execute(sub);validate(sub,x)
                single.append(dict(case=d['tag'],tenant=job['id'],benchmark=job['name'],single_tenant_makespan_us=x['physical_makespan_us'],duration_scope='identical gate-only events'));total+=x['physical_makespan_us']
            for row in rows:
                if row['case']==d['tag']:row['single_tenant_serial_sum_us']=total
    dump_csv(OUT/'experiment_A.csv',[r for r in rows if r['experiment']=='A'])
    # Obtain standalone profiles from actual compiler output before labelling or
    # selecting any mixed workload. Include all 14 paper circuits.
    discovered=[]
    for name,rec in CATALOG.items():
        try:
            d=compile_jobs([dict(id='t0',name=name,mapping=list(range(rec['width'])))],tag=f'profile_{name}',out=OUT/'compiled')
            x=execute(d);validate(d,x);p=profile(d)[0];discovered.append(p);profiles.append(p)
            single.append(dict(case=d['tag'],tenant='t0',benchmark=name,single_tenant_makespan_us=x['physical_makespan_us'],duration_scope='independently recompiled CX+transport'))
        except Exception as exc:failures.append(dict(case='profile_'+name,error=repr(exc)))
    dump_csv(OUT/'standalone_profiles.csv',discovered)
    (OUT/'formal_B_identifiability.json').write_text(json.dumps(dict(gate_heavy=[p['benchmark'] for p in discovered if p['category']=='gate-heavy'],shuttle_heavy=[p['benchmark'] for p in discovered if p['category']=='shuttle-heavy'],definition='GateSwap component counted as gate work, not transport',proxy_exploration='BC_proxy uses compound transportation-associated routines and is NOT proof of Gate-heavy vs Shuttle-heavy complementarity'),indent=2))
    # Use observed categories. Restrict gate group to genuine wide circuits to
    # reduce footprint mismatch; width/depth/work remain explicit covariates.
    gates=[p for p in discovered if p['proxy_category']=='gate-associated-heavy' and p['width']>=10]
    shuttles=[p for p in discovered if p['proxy_category']=='transport-associated-heavy']
    if not shuttles:
        failures.append(dict(case='B',error='No transport-associated-heavy benchmark observed; proxy GS/SS unidentifiable'))
    for traps,capacity in ((2,10),(2,12),(3,10),(4,10),(6,10)):
        for seed in (20554,20555,20556):
            rng=random.Random(seed)
            for count in (2,3):
                for mix in ('GG','GS','SS','random'):
                    pool=[]
                    for i in range(count):
                        group=gates if mix=='GG' else shuttles if mix=='SS' else (gates if i%2==0 else shuttles) if mix=='GS' else discovered
                        if not group:break
                        pool.append(rng.choice(group)['benchmark'])
                    tag=f'B_t{traps}c{capacity}_s{seed}_k{count}_{mix}'
                    if len(pool)!=count:continue
                    width=sum(CATALOG[n]['width'] for n in pool)
                    # Require two empty physical slots across the device; no
                    # implicit comm_cap enlargement and no width truncation.
                    slots=[t*capacity+q for t in range(traps) for q in range(capacity-1)]
                    if width>len(slots):
                        failures.append(dict(case=tag,error=f'infeasible co-resident width {width} > {len(slots)} (one explicit transport vacancy per trap)'));continue
                    jobs=[];q=0
                    for i,name in enumerate(pool):
                        w=CATALOG[name]['width'];jobs.append(dict(id=f't{i}',name=name,mapping=slots[q:q+w]));q+=w
                    try:
                        d=compile_jobs(jobs,traps,capacity,tag,out=OUT/'compiled')
                        # Only traces which pass independent layout/ion replay
                        # may enter B/C comparisons.
                        validate(d,execute(d));profiles.extend(profile(d))
                        for job in jobs:
                            solo=compile_jobs([job],traps,capacity,tag+'_'+job['id']+'_solo',out=OUT/'single_tenant')
                            sx=execute(solo);validate(solo,sx)
                            single.append(dict(case=tag,tenant=job['id'],benchmark=job['name'],single_tenant_makespan_us=sx['physical_makespan_us'],duration_scope='independently recompiled CX+transport, same mapping/topology'))
                        run_case(d,'BC_proxy',seed,count,mix,rows,provenance='legacy_topology_sensitivity')
                    except Exception as exc:
                        failures.append(dict(case=tag,error=repr(exc)));(OUT/'compiled'/f'{tag}_failure.txt').write_text(traceback.format_exc())
    # Exact same A placements; extra hypothetical global controllers are kept
    # separately and never presented as measured hardware restrictions.
    for gatecap in (1,2):
        d,r=build_circpack(20554,16)
        run_case(d,'sensitivity',20554,16,'global_laser_cap_'+str(gatecap),rows,config={'global_gate_cap':gatecap},provenance='hypothetical_controller',logical_util=r.average_utilization)
    d,r=build_circpack(20554,16)
    run_case(d,'sensitivity',20554,16,'global_gate_transport_lock',rows,config={'global_no_gate_transport_overlap':True},provenance='hypothetical_controller',logical_util=r.average_utilization)
    # Normalize row schemas after independently recompiled reference cases.
    for row in rows:row.setdefault('single_tenant_serial_sum_us','')
    dump_csv(OUT/'raw.csv',rows);dump_csv(OUT/'profiles.csv',profiles);dump_csv(OUT/'single_tenant.csv',single)
    (OUT/'failures.json').write_text(json.dumps(failures,indent=2))
    groups={}
    for row in rows:
        key=tuple(row[k] for k in ('experiment','traps','capacity','load','combination','model_tier','policy','mode'))
        groups.setdefault(key,[]).append(row)
    summary=[]
    for key,rr in sorted(groups.items()):
        item=dict(zip(('experiment','traps','capacity','load','combination','model_tier','policy','mode'),key));item['replicates']=len(rr)
        for metric in ('physical_makespan_us','makespan_extra_us','cross_tenant_ready_stall_us','throughput_jobs_per_ms','scheduler_cpu_s'):
            vals=[r[metric] for r in rr];item[metric+'_mean']=statistics.mean(vals);item[metric+'_sd']=statistics.stdev(vals) if len(vals)>1 else 0
        summary.append(item)
    dump_csv(OUT/'summary.csv',summary)
    (OUT/'run_metadata.json').write_text(json.dumps(dict(seeds_A=[20554,20555,20556,20557,20558],seeds_BC=[20554,20555,20556],scope='legacy CX+transport model; no complete hardware primary numeric result',source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),physical_rows=len(rows),profiles=len(profiles),failures=len(failures),policies=['CircPack order + common legalizer','resource-ready shortest-operation greedy','phase footprint priority + <=2 phase-boundary shift candidates per tenant'],units='microseconds from original MTS event durations',comm_cap=0),indent=2))
    print(f'Completed {len(rows)} execution rows, {len(failures)} blocked/rejected cases',flush=True)

if __name__=='__main__':main()
