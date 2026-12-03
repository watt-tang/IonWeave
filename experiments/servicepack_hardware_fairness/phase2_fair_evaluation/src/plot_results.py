#!/usr/bin/env python3
from __future__ import annotations
import csv
from collections import defaultdict
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np

ROOT=Path(__file__).resolve().parents[4]
OUT=ROOT/'experiments/servicepack_hardware_fairness/phase2_fair_evaluation/results'
FIG=ROOT/'experiments/servicepack_hardware_fairness/phase2_fair_evaluation/figures'
FIG.mkdir(parents=True,exist_ok=True)
METHODS=['B0_CircPack','B1_CircPack_OptTrap','B2b_GateLPT_Cutoff','A1_FastF_NoRefine','A2_FastF_Full']
MLABELS=['CircPack','CircPack+OptTrap','Gate-LPT','Fast-F no refine','Fast-F full']
MODELS=['S_serialtrap1','P_gatecap2_sensitivity','P_gatecap4_sensitivity','MTS_serialtrap0_unbounded']
MODEL_LABELS=['S: 1/Trap','P: 2/Trap*','P: 4/Trap*','MTS serial=0*']

def rows(path):
    with path.open(encoding='utf-8') as f:return list(csv.DictReader(f))

def main():
    metrics=rows(OUT/'queue_metrics.csv')
    group=defaultdict(dict)
    meta={}
    for r in metrics:
        key=(r['case'],r['model']);group[key][r['method']]=float(r['physical_makespan_us']);meta[key]=r
    fig,axes=plt.subplots(1,4,figsize=(18,5),sharey=True,constrained_layout=True)
    for ax,model,label in zip(axes,MODELS,MODEL_LABELS):
        for method in METHODS:
            vals=[]
            for key,d in group.items():
                if key[1]==model and 'B0_CircPack' in d and d['B0_CircPack']:
                    vals.append(100*d[method]/d['B0_CircPack'])
            ax.boxplot(vals,positions=[METHODS.index(method)+1],widths=.62,showfliers=False,patch_artist=True,
                       boxprops=dict(facecolor=['#78909c','#64b5f6','#ffb74d','#81c784','#4caf50'][METHODS.index(method)],alpha=.7),
                       medianprops=dict(color='black'))
        ax.axhline(100,color='black',linestyle='--',linewidth=.8)
        ax.set_title(label);ax.set_xticks(range(1,6),['B0','B1','B2b','A1','A2'],rotation=25)
        ax.grid(axis='y',alpha=.2)
    axes[0].set_ylabel('Makespan (% of CircPack, lower is better)')
    fig.suptitle('Unified CX-DAG evaluator: five frozen algorithms under common event models\n* parallel Gate Zone capacities are sensitivity settings, not hardware claims')
    fig.savefig(FIG/'five_methods_by_execution_model.png',dpi=180);plt.close(fig)

    comp=rows(OUT/'paired_comparisons.csv')
    by=defaultdict(list)
    for r in comp:
        if r['comparison']=='B1_to_A1_joint':by[r['model']].append(float(r['relative_improvement_percent']))
    fig,ax=plt.subplots(figsize=(9,5),constrained_layout=True)
    ax.boxplot([by[m] for m in MODELS],labels=MODEL_LABELS,showfliers=False)
    ax.axhline(0,color='black',linewidth=.8);ax.set_ylabel('B1→A1 makespan improvement (%)')
    ax.set_title('Incremental joint batch-selection gain under each shared model')
    ax.grid(axis='y',alpha=.2);fig.savefig(FIG/'joint_batch_gain_by_model.png',dpi=180);plt.close(fig)

    byp=defaultdict(lambda:defaultdict(dict))
    for r in metrics:byp[r['profile']][r['case']][r['model'],r['method']]=float(r['physical_makespan_us'])
    fig,ax=plt.subplots(figsize=(8,5),constrained_layout=True)
    for profile,color in [('uniform','#1565c0'),('homogeneous','#6a1b9a'),('heterogeneous','#ef6c00'),('paper_small','#2e7d32')]:
        vals=[]
        for model in MODELS:
            speed=[]
            for case,d in byp[profile].items():
                base=d.get((model,'B0_CircPack'))
                prop=d.get((model,'A2_FastF_Full'))
                if base and prop:speed.append(100*(1-prop/base))
            vals.append(float(np.mean(speed)) if speed else np.nan)
        ax.plot(MODEL_LABELS,vals,marker='o',label=profile,color=color)
    ax.axhline(0,color='black',linewidth=.8);ax.set_ylabel('A2 improvement over B0 (%)')
    ax.set_title('How the Fast-F/CircPack gap changes with allowed trap concurrency')
    ax.legend();ax.grid(alpha=.2);fig.savefig(FIG/'a2_gain_parallelism_sensitivity.png',dpi=180);plt.close(fig)

    events=__import__('json').load((ROOT/'experiments/servicepack_hardware_fairness/phase1_hardware_audit/results/minimal_mts_events.json').open())
    chosen=['A_same_trap_independent','B_two_traps_independent','C_same_trap_dependent']
    fig,axes=plt.subplots(3,2,figsize=(11,7),sharex=True,constrained_layout=True)
    for ri,case in enumerate(chosen):
        for ci,lock in enumerate((1,0)):
            evrows=[gate for result in events if result['case']==case and result['serial_trap_ops']==lock
                    for gate in result['events']]
            ax=axes[ri,ci]
            for gi,e in enumerate(evrows):
                y=e['trap']+1
                ax.barh(y,e['duration_us'],left=e['start_us'],height=.45,color='#377eb8' if gi==0 else '#ff7f00')
                ax.text(e['start_us']+e['duration_us']/2,y,f"CX{e['ions']}",ha='center',va='center',color='white',fontsize=8)
            ax.set_ylim(.5,2.5);ax.set_yticks([1,2],['Trap 0','Trap 1']);ax.set_xlim(0,220)
            ax.set_title(f'{case}; SerialTrapOps={lock}; ms={max((e["end_us"] for e in evrows),default=0)} μs')
            ax.grid(axis='x',alpha=.2)
    axes[-1,0].set_xlabel('MTS event time (μs)');axes[-1,1].set_xlabel('MTS event time (μs)')
    fig.suptitle('Actual MTS minimal probes: independent gates overlap only when the Trap lock is disabled')
    fig.savefig(FIG/'minimal_mts_event_timeline.png',dpi=180);plt.close(fig)

if __name__=='__main__':main()
