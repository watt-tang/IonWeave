#!/usr/bin/env python3
"""Placement sweep over the public 14-circuit Table-3 CX interaction graphs."""
from __future__ import annotations
import csv, itertools, json, sys, time, statistics, random, platform, subprocess, hashlib
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
PILOT=Path(__file__).resolve().parent
OUT=PILOT/'results'
TRACES=OUT/'single_circuit_traces_v2'
sys.path.insert(0,str(ROOT/'experiments/pccs_gonogo'))
from compiler import CATALOG,compile_jobs
from engine import execute,validate

CAP=10

with (ROOT/'results'/'reference_table3.csv').open(newline='',encoding='utf-8') as _f:
    TABLE3={r['benchmark']:r for r in csv.DictReader(_f)}

def graph(name):
    return [tuple(map(int,e['qubits'])) for e in CATALOG[name]['cx_events']]

def counts_and_cut(name,trap1):
    t1=set(trap1);t0=set(range(CATALOG[name]['width']))-t1
    load=[0,0];cut=0
    for a,b in graph(name):
        ta=int(a in t1);tb=int(b in t1)
        if ta!=tb:cut+=1
        else:load[ta]+=1
    return cut,load

def assign_map(name,trap1,junction_aware=False):
    w=CATALOG[name]['width'];t1=set(trap1);t0=set(range(w))-t1
    if len(t0)>CAP or len(t1)>CAP:raise ValueError('Trap capacity exceeded')
    if not junction_aware:
        slots=[list(range(CAP)),list(range(CAP,2*CAP))]
        result=[None]*w
        for q in sorted(t0):result[q]=slots[0].pop(0)
        for q in sorted(t1):result[q]=slots[1].pop(0)
        return result
    cross_degree=Counter()
    full_degree=Counter()
    for a,b in graph(name):
        full_degree[a]+=1;full_degree[b]+=1
        if (a in t1)!=(b in t1):cross_degree[a]+=1;cross_degree[b]+=1
    result=[None]*w
    for trap,qs in ((0,t0),(1,t1)):
        order=sorted(qs,key=lambda q:(-cross_degree[q],-full_degree[q],q))
        slots=list(range(9,-1,-1)) if trap==0 else list(range(10,20))
        for q,slot in zip(order,slots):result[q]=slot
    return result

def cut_partition(name):
    """Exact balanced cut under each trap's 10-ion capacity, with q0 fixing symmetry."""
    w=CATALOG[name]['width'];edges=graph(name)
    min_t1=max(1,w-CAP);max_t1=min(CAP,w-1)
    best_primary=None;winners=[]
    # q0 is fixed on Trap 0, eliminating symmetric duplicates.
    for k in range(min_t1,max_t1+1):
        for tup in itertools.combinations(range(1,w),k):
            t1=set(tup);cut,loads=counts_and_cut(name,t1)
            primary=(cut,max(loads),abs(loads[0]-loads[1]),abs((w-k)-k))
            key=(*primary,tup)
            if best_primary is None or primary<best_primary:
                best_primary=primary;winners=[(key,t1,loads)]
            elif primary==best_primary:
                winners.append((key,t1,loads))
    winners.sort(key=lambda x:x[0])
    return (*winners[0],winners)

def limited_partition(name,base_trap1,max_remote=2):
    w=CATALOG[name]['width'];base=set(base_trap1);n0=w-len(base);n1=len(base)
    candidates=[]
    # D only changes up to two logical-qubit trap memberships from its base map.
    for src,dst in ((0,1),(1,0)):
        src_q=sorted((set(range(w))-base) if src==0 else base)
        dst_count=n1 if dst==1 else n0
        for k in range(1,min(max_remote,CAP-dst_count,len(src_q),w-1)+1):
            for moved in itertools.combinations(src_q,k):
                t1=set(base)
                if src==0:t1.update(moved)
                else:t1.difference_update(moved)
                cut,loads=counts_and_cut(name,t1)
                key=(cut,max(loads),abs(loads[0]-loads[1]),k,tuple(sorted(t1)))
                candidates.append((key,t1,loads,moved,src,dst))
    if not candidates:return None
    return min(candidates,key=lambda x:x[0])

def evaluate(name,method,mapping,detail,cache):
    key=(name,tuple(mapping))
    if key in cache:
        return {**cache[key], 'method':method,'algorithm_cpu_s':0.0}
    tag=f'{name}_{method}'
    jobs=[dict(id='t0',name=name,mapping=mapping)]
    start=time.process_time()
    doc=compile_jobs(jobs,2,CAP,tag,TRACES/'compiled')
    result=execute(doc,mode='constrained',policy='greedy')
    check=validate(doc,result)
    assert check['valid'] and check['physical_capacity_checked']
    elapsed=time.process_time()-start
    counts=Counter(e['operation'] for e in doc['events'])
    if counts['Gate']!=len(graph(name)):
        raise AssertionError(f"MTS did not preserve the source CX list for {tag}")
    if len(set(mapping))!=len(mapping):
        raise AssertionError(f"non-injective mapping for {tag}")
    alpha_gates=len(graph(name))
    row=dict(benchmark=name,width=CATALOG[name]['width'],logical_depth_layers=int(TABLE3[name]['depth']),
        logical_packing_utilization_percent=100*CATALOG[name]['width']/20,
        cx_gates=alpha_gates,alpha_170_feasible=alpha_gates<=170,alpha_limit=170,method=method,
        mapping=mapping,trap0_peak_ions=check['peak_trap_occupancy'].get(0,0),trap1_peak_ions=check['peak_trap_occupancy'].get(1,0),
        cross_trap_cx_gates=sum(mapping[a]//CAP!=mapping[b]//CAP for a,b in graph(name)),
        physical_makespan_model_us=result['physical_makespan_us'],gate_events=counts['Gate'],split_events=counts['Split'],
        move_events=counts['Move'],merge_events=counts['Merge'],
        embedded_gateswap_count=sum(int(e['info'].get('swap_cnt',0)) for e in doc['events'] if e['operation']=='Split'),
        transport_routine_us=sum(e['duration_us'] for e in doc['events'] if e['operation'] in ('Split','Move','Merge')),
        resource_utilization=json.dumps(result['resource_utilization'],sort_keys=True),
        algorithm_cpu_s=elapsed,physical_valid=True,validation=json.dumps(check,sort_keys=True),
        strategy_detail=json.dumps(detail,sort_keys=True),trace_tag=tag)
    dest=TRACES/'execution'/f'{tag}.json';dest.parent.mkdir(parents=True,exist_ok=True)
    dest.write_text(json.dumps({'doc':doc,'result':result,'validation':check},indent=2))
    cache[key]=row
    return row

def write_csv(path,rows):
    fields=list(dict.fromkeys(k for r in rows for k in r))
    with path.open('w',newline='',encoding='utf-8') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)

def main():
    TRACES.mkdir(parents=True,exist_ok=True)
    rows=[];failures=[];cache={};decisions=[];wide_baselines={}
    for name,rec in CATALOG.items():
        w=rec['width'];maps={};details={}
        if w<=CAP:
            maps['A_original_local']=(list(range(w)),{'mapping':'original CircPack local contiguous placement'})
            # B searches a graph-based qubit order but preserves the local-Trap constraint.
            maps['B_improved_local']=(list(reversed(range(w))),{'mapping':'reverse logical qubit order inside the same Trap'})
            base_t1=set()
        else:
            # Width >10 is a separately reported cross-Trap extension; original CircPack cannot place it.
            base_t1=set(range(CAP,w))
            base_map=assign_map(name,base_t1)
            maps['A_wide_naive_contiguous']=(base_map,{'status':'extension baseline only; CircPack single-Trap constraint rejects this width'})
        # C deliberately ignores the interaction cut and alternates logical qubits.
        t1={q for q in range(w) if q%2==1}
        if w>CAP:
            # Make the C extension capacity legal by filling the smaller side up to 10.
            if len(t1)>CAP:t1=set(sorted(t1)[:CAP])
            while w-len(t1)>CAP:
                t1.add(max(set(range(w))-t1))
        maps['C_global_boundary_blind']=(assign_map(name,t1),{'trap1_logical_qubits':sorted(t1),'rule':'alternating logical indices; capacity-corrected for wide extension'})
        d=limited_partition(name,base_t1 if w>CAP else set(),2)
        if d:
            _,dt1,dloads,moved,src,dst=d
            maps['D_limited_cross']=(assign_map(name,dt1),{'moved_logical_qubits':list(moved),'source_trap':src,'destination_trap':dst,'cut_gates':d[0][0],'trap_cx_loads':dloads,'max_remote_qubits':2})
        e=cut_partition(name)
        _,et1,eloads,cut_ties=e
        maps['E_interaction_aware']=(assign_map(name,et1,junction_aware=True),{'trap1_logical_qubits':sorted(et1),'cut_gates':e[0][0],'trap_cx_loads':eloads,'exact_balanced_partition_search':True})
        method_rows={}
        for method,(mapping,detail) in maps.items():
            try:
                row=evaluate(name,method,mapping,detail,cache)
                if w>CAP:row['comparison_scope']='wide extension; no CircPack A baseline exists'
                else:row['comparison_scope']='paired with original single-Trap placement; same compiled CX DAG and MTS config'
                if len(CATALOG[name]['cx_events'])>170:
                    row['comparison_scope']='alpha-overrun diagnostic: one circuit exceeds 170 CX; no inter-circuit cutoff boundary; excluded from strict comparisons'
                rows.append(row);method_rows[method]=row
                if method=='A_wide_naive_contiguous':wide_baselines[name]=row
            except Exception as exc:
                failures.append({'benchmark':name,'method':method,'mapping':mapping,'error':repr(exc)})
        # F physically compiles the candidates above and picks the minimum valid cost.
        valid=[r for m,r in method_rows.items() if m!='B_not_supported_wide_reference']
        if valid:
            selected=min(valid,key=lambda r:(r['physical_makespan_model_us'],r['move_events'],r['method']))
            f={**selected,'method':'F_shuttle_cost_aware_greedy','algorithm_cpu_s':sum(float(r['algorithm_cpu_s']) for r in valid),
               'strategy_detail':json.dumps({'selected_candidate':selected['method'],'candidate_makespans_us':{r['method']:r['physical_makespan_model_us'] for r in valid}},sort_keys=True)}
            rows.append(f);method_rows['F_shuttle_cost_aware_greedy']=f
        candidates=[r for m,r in method_rows.items() if m.startswith(('C_','D_','E_')) and r.get('cross_trap_cx_gates',0)>0]
        local=[r for m,r in method_rows.items() if m in {'A_original_local','B_improved_local'}]
        best_cross=min(candidates,key=lambda r:r['physical_makespan_model_us']) if candidates else None
        local_ref=min((r['physical_makespan_model_us'] for r in local),default=method_rows.get('A_wide_naive_contiguous',{}).get('physical_makespan_model_us'))
        activated=bool(best_cross and local_ref is not None and best_cross['physical_makespan_model_us']<local_ref)
        # G is a bounded mapping-neighborhood search, activated only after a
        # physically valid cross-Trap map beats the supported local baseline
        # (or, for wide extension inputs, the explicitly labelled naive split).
        if activated:
            seed_row=method_rows['F_shuttle_cost_aware_greedy']
            source_method=seed_row['strategy_detail']
            source_doc=json.loads(source_method)
            seed_method=source_doc['selected_candidate']
            seed_mapping=method_rows[seed_method]['mapping']
            best_g=seed_row;probes=[]
            for ix,(a,b) in enumerate(itertools.islice(itertools.combinations(range(w),2),12)):
                trial=list(seed_mapping);trial[a],trial[b]=trial[b],trial[a]
                try:
                    gr=evaluate(name,f'G_probe{ix:02d}',trial,{'neighbor_of':seed_method,'swapped_logical_qubits':[a,b]},cache)
                    gr['comparison_scope']='bounded local mapping search after observed legal cross-Trap improvement'
                    if len(graph(name))>170:
                        gr['comparison_scope']='alpha-overrun diagnostic local-search result; excluded from strict comparisons'
                    rows.append(gr);probes.append(gr)
                    if gr['physical_makespan_model_us']<best_g['physical_makespan_model_us']:
                        best_g=gr
                except Exception as exc:
                    failures.append({'benchmark':name,'method':f'G_probe{ix:02d}','mapping':trial,'error':repr(exc)})
            if probes:
                grow={**best_g,'method':'G_local_search','algorithm_cpu_s':sum(float(r['algorithm_cpu_s']) for r in probes),
                      'strategy_detail':json.dumps({'seed_method':seed_method,'probes':len(probes),
                         'best_makespan_us':best_g['physical_makespan_model_us']},sort_keys=True)}
                rows.append(grow);method_rows['G_local_search']=grow
        decisions.append({'benchmark':name,'width':w,'cx_gates':len(graph(name)),'alpha_170_feasible':len(graph(name))<=170,
                          'interaction_components':interaction_components(name,w),'best_partition_cut':e[0][0],
                          'best_partition_trap1':sorted(et1),'best_cross_makespan_us':best_cross['physical_makespan_model_us'] if best_cross else None,
                          'best_local_or_wide_reference_makespan_us':local_ref,
                          'cross_beats_reference':activated,'f_selected':method_rows.get('F_shuttle_cost_aware_greedy',{}).get('method'),
                          'g_probes':len(probes) if activated else 0})
        print(f"{name}: width={w}, exact_cut={e[0][0]}, best_cross={best_cross['physical_makespan_model_us'] if best_cross else '-'}, local_or_wide_ref={local_ref}, valid_rows={len(method_rows)}",flush=True)
        # Five predeclared seeds sample tie-equivalent exact graph cuts. These
        # runs measure placement tie sensitivity; none is selected as the headline.
        if w>CAP and len(cut_ties)>1:
            for seed in (7401,7402,7403,7404,7405):
                chosen=random.Random(seed).choice(cut_ties)
                tie_key,tie_t1,tie_loads=chosen
                mapping=assign_map(name,tie_t1,junction_aware=True)
                try:
                    tie_row=evaluate(name,f'tie_s{seed}',mapping,{'seed':seed,'tie_count':len(cut_ties),
                        'exact_cut_objective':tie_key[:4],'trap1_logical_qubits':sorted(tie_t1),'trap_cx_loads':tie_loads},cache)
                    tie_row['comparison_scope']='tie-break sensitivity within exact minimum-cut solution set'
                    tie_row['tie_seed']=seed;tie_row['optimal_tie_count']=len(cut_ties)
                    tie_row['contiguous_reference_makespan_us']=wide_baselines[name]['physical_makespan_model_us']
                    tie_row['improvement_vs_contiguous_percent']=100*(wide_baselines[name]['physical_makespan_model_us']-tie_row['physical_makespan_model_us'])/wide_baselines[name]['physical_makespan_model_us']
                    rows.append(tie_row)
                except Exception as exc:
                    failures.append({'benchmark':name,'method':f'tie_s{seed}','mapping':mapping,'error':repr(exc)})
    write_csv(OUT/'single_circuit_placements.csv',rows)
    write_csv(OUT/'wide_partition_seed_sweep.csv',[r for r in rows if r.get('method','').startswith('tie_s')])
    (OUT/'single_circuit_decisions.json').write_text(json.dumps(decisions,indent=2))
    (OUT/'single_circuit_failures.json').write_text(json.dumps(failures,indent=2))
    def revision(path):
        p=subprocess.run(['git','-C',str(path),'rev-parse','HEAD'],capture_output=True,text=True)
        return p.stdout.strip() if p.returncode==0 else None
    metadata={'python':sys.version,'platform':platform.platform(),'cpu':platform.processor(),
        'circpack_git_commit':revision(ROOT),'qccdsim_git_commit':revision('/root/projects/external/QCCDSim'),
        'mts_git_commit':revision('/root/projects/external/MTS-QCCD-Compiler'),
        'seed_policy':'single-circuit partition tie-breaking seeds [7401,7402,7403,7404,7405]; random cohort seeds [20554..20561]',
        'device':{'topology':'linear chain T0-J0-T1','trap_capacity':[10,10],'comm_cap':0},
        'physical_model':'MTS-QCCD-Compiler CX+Split/Merge/Move, FM, GateSwap; all maps replayed at unchanged MTS times',
        'compiled_cx_catalog_sha256':hashlib.sha256((ROOT/'results/native_compilation/compiled_cx.json').read_bytes()).hexdigest(),
        'scope':'Table 3 single-circuit placement sweep; width > 10 rows are extension-only, not original CircPack comparisons',
        'limits':['1Q, measurement, reset, cooling and calibrated physical noise omitted',
                  'exact graph partition minimizes cut count, then gate-load imbalance; placement candidate evaluation uses actual MTS compiler output']}
    (OUT/'single_circuit_metadata.json').write_text(json.dumps(metadata,indent=2))
    # Summaries exclude unsupported-width pseudo-baseline labels.
    summary=[]
    methods=sorted({r['method'] for r in rows})
    for method in methods:
        use=[r for r in rows if r['method']==method and r.get('physical_valid') and int(r['cx_gates'])<=170]
        if not use:continue
        vals=[float(r['physical_makespan_model_us']) for r in use]
        summary.append({'method':method,'cases':len(use),'mean_physical_makespan_model_us':statistics.mean(vals),
                        'sd_physical_makespan_model_us':statistics.stdev(vals) if len(vals)>1 else 0,
                        'mean_move_events':statistics.mean(float(r['move_events']) for r in use),
                        'mean_cross_trap_cx':statistics.mean(float(r['cross_trap_cx_gates']) for r in use),
                        'supported_local_cases':sum(r['width']<=CAP for r in use),'wide_extension_cases':sum(r['width']>CAP for r in use)})
    write_csv(OUT/'single_circuit_summary.csv',summary)

def interaction_components(name,w):
    adj={q:set() for q in range(w)}
    for a,b in graph(name):adj[a].add(b);adj[b].add(a)
    seen=set();comps=[]
    for q in range(w):
        if q in seen:continue
        todo=[q];seen.add(q);comp=[]
        while todo:
            u=todo.pop();comp.append(u)
            for v in adj[u]-seen:seen.add(v);todo.append(v)
        comps.append(sorted(comp))
    return comps

if __name__=='__main__':main()
