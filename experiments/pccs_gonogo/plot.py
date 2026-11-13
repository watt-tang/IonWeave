"""Numerical figures; source CSVs only. Blueprints follow academic-plotting skill."""
from pathlib import Path
import csv,statistics,collections,json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
HERE=Path(__file__).resolve().parent;OUT=HERE/'results';FIG=OUT/'figures';FIG.mkdir(exist_ok=True)
plt.rcParams.update({'font.family':'DejaVu Serif','font.size':9,'axes.spines.top':False,'axes.spines.right':False,'pdf.fonttype':42,'savefig.bbox':'tight','legend.frameon':False})
colors=['#0072B2','#E69F00','#009E73','#D55E00']
def read(name):
 p=OUT/name
 return list(csv.DictReader(p.open())) if p.exists() else []
def save(fig,name):
 for ext in ('pdf','png'):fig.savefig(FIG/f'{name}.{ext}',dpi=300)
 plt.close(fig)
rows=read('raw.csv');matched=read('matched.csv');allrows=rows+matched
ar=[r for r in rows if r['experiment']=='A' and r['mode']=='constrained' and r['policy']=='circpack']
sizes=sorted({int(r['load']) for r in ar});fig,axes=plt.subplots(1,2,figsize=(8,3))
for ax,key,label in [(axes[0],'makespan_extra_us','Extra wall time vs ideal (µs)'),(axes[1],'cross_tenant_ready_stall_us','Sum of ready-operation cross waits (µs)')]:
 vals=[[float(r[key]) for r in ar if int(r['load'])==s] for s in sizes]
 ax.errorbar(sizes,[statistics.mean(x) for x in vals],yerr=[statistics.stdev(x) for x in vals],color=colors[0],marker='o',capsize=3)
 ax.set(xlabel='Queue size (same CircPack placements)',ylabel=label);ax.grid(alpha=.2)
fig.suptitle('A: historical CX-only model, 5 seeds, mean ± SD; no Shuttle events')
fig.tight_layout(rect=(0,0,1,.92));save(fig,'motivation')
pr=read('standalone_profiles.csv');fig,axes=plt.subplots(1,2,figsize=(10,3.8))
labels=[r['benchmark'] for r in pr];p=[float(r['transport_fraction']) for r in pr];proxy=[float(r['transport_associated_fraction']) for r in pr]
y=np.arange(len(labels));axes[0].barh(y,p,color=colors[0],label='Transport excluding GateSwap');axes[0].scatter(proxy,y,color=colors[3],marker='x',label='Compound transport routine')
axes[0].set_yticks(y,labels,fontsize=7);axes[0].axvline(.5,color='gray',ls=':',lw=1);axes[0].set(xlabel='Fraction of primitive operation work');axes[0].invert_yaxis();axes[0].legend(fontsize=7)
for i,mix in enumerate(('GG','GS','SS','random')):
 vals=[float(r['physical_makespan_us']) for r in matched if r['combination']==mix and r['mode']=='constrained' and r['policy']=='greedy' and r['load']=='2']
 if vals:axes[1].bar(i,statistics.mean(vals),yerr=statistics.stdev(vals) if len(vals)>1 else 0,color=colors[i],capsize=3)
axes[1].set_xticks(range(4),['Gᵣ+Gᵣ','Gᵣ+Tᵣ','Tᵣ+Tᵣ','Random']);axes[1].set(ylabel='Physical makespan in legacy model (µs)',title='Matched-CX-work proxy mixtures, 2 tenants')
axes[1].text(.5,-.22,'Routine labels only; all actual profiles are gate-heavy.',transform=axes[1].transAxes,ha='center',fontsize=8)
fig.tight_layout(rect=(0,0,1,.92));save(fig,'task_combinations')
fig,axes=plt.subplots(1,2,figsize=(8,3.1));policies=['circpack','greedy','phase']
for panel,(ex,load,title) in enumerate([('A','32','A: CircPack inputs, 32 jobs'),('B_matched_proxy','3','Wide proxy inputs, 3 tenants')]):
 for i,pol in enumerate(policies):
  actual='fixed_route_order' if panel and pol=='circpack' else pol
  vals=[float(r['physical_makespan_us']) for r in allrows if r['experiment']==ex and r['mode']=='constrained' and r['policy']==actual and r['load']==load]
  if vals:axes[panel].bar(i,statistics.mean(vals),yerr=statistics.stdev(vals) if len(vals)>1 else 0,color=colors[i],capsize=3)
 axes[panel].set_xticks(range(3),['CircPack' if not panel else 'Fixed order','Greedy','Phase']);axes[panel].set(title=title,ylabel='Makespan (µs)');axes[panel].grid(axis='y',alpha=.2)
fig.suptitle('C: identical operations, dependencies, capacities and legalizer')
fig.tight_layout(rect=(0,0,1,.92));save(fig,'baselines')
print('Saved motivation, task-combinations and baseline figures (PDF/PNG)')
