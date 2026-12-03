#!/usr/bin/env python3
"""Write paired method and wide-extension statistics from generated CSVs."""
import csv,json,statistics
from collections import defaultdict
from pathlib import Path
OUT=Path(__file__).resolve().parent/'results'

def read(name):
    with (OUT/name).open(newline='',encoding='utf-8') as f:return list(csv.DictReader(f))
def stats(values):
    return {'n':len(values),'mean_improvement_percent':statistics.mean(values) if values else None,
        'sample_sd_percent':statistics.stdev(values) if len(values)>1 else 0.0,
        'median_percent':statistics.median(values) if values else None,
        'min_percent':min(values) if values else None,'max_percent':max(values) if values else None,
        'wins':sum(x>0 for x in values),'ties':sum(x==0 for x in values),'losses':sum(x<0 for x in values)}

cohorts=defaultdict(dict)
for r in read('raw_results.csv'):
    if r['method'] in {'A_original','B_trap_local_lookahead','C_global_boundary_blind','D_limited_cross','E_interaction_aware','F_shuttle_cost_aware_greedy'} and r.get('physical_makespan_model_us'):
        cohorts[r['case']][r['method']]=float(r['physical_makespan_model_us'])
paired=[]
for method in ('A_original','B_trap_local_lookahead','C_global_boundary_blind','D_limited_cross','E_interaction_aware','F_shuttle_cost_aware_greedy'):
    for baseline in ('A_original','B_trap_local_lookahead'):
        if method==baseline:continue
        vals=[100*(v[baseline]-v[method])/v[baseline] for v in cohorts.values() if baseline in v and method in v]
        paired.append({'domain':'co_resident_cohorts','method':method,'baseline':baseline,**stats(vals)})

singles=read('single_circuit_placements.csv')
bybench=defaultdict(dict)
for r in singles:
    if r['alpha_170_feasible']=='True' and r['method'] in {'A_original_local','B_improved_local','A_wide_naive_contiguous','C_global_boundary_blind','D_limited_cross','E_interaction_aware','F_shuttle_cost_aware_greedy','G_local_search'}:
        bybench[r['benchmark']][r['method']]=float(r['physical_makespan_model_us'])
for method in ('C_global_boundary_blind','D_limited_cross','E_interaction_aware','F_shuttle_cost_aware_greedy','G_local_search'):
    vals=[100*(v['A_wide_naive_contiguous']-v[method])/v['A_wide_naive_contiguous'] for v in bybench.values()
          if 'A_wide_naive_contiguous' in v and method in v]
    paired.append({'domain':'wide_extension','method':method,'baseline':'A_wide_naive_contiguous',**stats(vals)})
    vals_local=[100*(v['A_original_local']-v[method])/v['A_original_local'] for v in bybench.values()
                if 'A_original_local' in v and method in v]
    if vals_local:paired.append({'domain':'supported_single_circuit','method':method,'baseline':'A_original_local',**stats(vals_local)})
write=[]
for r in paired:write.append(r)
with (OUT/'paired_comparisons.csv').open('w',newline='',encoding='utf-8') as f:
    fields=list(dict.fromkeys(k for r in write for k in r));w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(write)

wide=read('wide_partition_seed_sweep.csv')
tie_stats=[]
for bench in sorted({r['benchmark'] for r in wide}):
    rows=[r for r in wide if r['benchmark']==bench]
    vals=[float(r['improvement_vs_contiguous_percent']) for r in rows]
    tie_stats.append({'benchmark':bench,'seed_count':len(rows),'optimal_cut_tie_count':int(rows[0]['optimal_tie_count']),**stats(vals)})

gains=[]
for bench,v in bybench.items():
    if 'G_local_search' in v and 'F_shuttle_cost_aware_greedy' in v:
        gains.append({'benchmark':bench,'F_makespan_us':v['F_shuttle_cost_aware_greedy'],'G_makespan_us':v['G_local_search'],
                      'G_improvement_percent':100*(v['F_shuttle_cost_aware_greedy']-v['G_local_search'])/v['F_shuttle_cost_aware_greedy']})

result={'cohort_count':len(cohorts),'cohort_cases':sorted(cohorts),'paired_comparisons':paired,
        'wide_min_cut_tie_sweep':tie_stats,'bounded_local_search':gains,
        'interpretation':'Positive improvement means the named method had lower physical makespan than the paired baseline. Wide inputs have no original CircPack placement and are not included in the supported-domain comparison.'}
(OUT/'paired_statistics.json').write_text(json.dumps(result,indent=2))
print(json.dumps({'cohort_count':len(cohorts),'comparisons':len(paired),'wide_tie_stats':tie_stats,'gains':gains},indent=2))
