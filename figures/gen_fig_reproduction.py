"""Reproducible numerical figures; all local curves are generated compiler output."""
from pathlib import Path
import csv,statistics
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
ROOT=Path(__file__).resolve().parents[1]
plt.rcParams.update({'font.family':'DejaVu Serif','font.size':10,'axes.spines.top':False,'axes.spines.right':False,'savefig.bbox':'tight','pdf.fonttype':42})
colors={'serial':'#0072B2','fifo':'#E69F00','rectpack':'#009E73','circpack':'#D55E00'}
data=[]
for p in (ROOT/'results/figure7').glob('seed*/physical_aggregate.csv'):
 data+=list(csv.DictReader(p.open()))
summary=[]
fig,ax=plt.subplots(figsize=(6.7,3.5))
for method,color in colors.items():
 sizes=sorted({int(r['size']) for r in data if r['method']==method})
 means=[];sds=[]
 for size in sizes:
  vals=[int(r['total_shuttles']) for r in data if r['method']==method and int(r['size'])==size]
  summary.append(dict(size=size,method=method,replicates=len(vals),mean=statistics.mean(vals),sd=statistics.stdev(vals) if len(vals)>1 else 0))
  means.append(statistics.mean(vals));sds.append(statistics.stdev(vals) if len(vals)>1 else 0)
 ax.errorbar(sizes,means,yerr=sds,label=method,c=color,marker='o',capsize=2)
with (ROOT/'results/figure7/summary.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=list(summary[0]));w.writeheader();w.writerows(summary)
ax.set(xlabel='Circuit queue size',ylabel='MTS Move events (mean ± SD)',title='Figure 7 replication attempt: 3 fixed queue seeds')
ax.legend(ncol=4);ax.grid(alpha=.2)
for ext in ('pdf','png'):fig.savefig(ROOT/f'figures/fig_shuttles.{ext}',dpi=300)
rows=list(csv.DictReader((ROOT/'results/sampling_sweep/summary.csv').open()))
fig,axes=plt.subplots(1,2,figsize=(8,3.2))
for method,color in colors.items():
 rr=sorted([r for r in rows if r['method']==method],key=lambda r:int(r['size']))
 for ax,key,label in [(axes[0],'makespan_layers','Makespan (layers)'),(axes[1],'average_utilization_percent','Utilization (%)')]:
  ax.errorbar([int(r['size']) for r in rr],[float(r[key+'_mean']) for r in rr],yerr=[float(r[key+'_sd']) for r in rr],label=method,c=color,marker='o',capsize=2)
  ax.set(xlabel='Circuit queue size',ylabel=label);ax.grid(alpha=.2)
axes[0].legend();fig.suptitle('Table 4 local schedules: 30 seeds, mean ± SD')
for ext in ('pdf','png'):fig.savefig(ROOT/f'figures/fig_table4.{ext}',dpi=300)
print('Saved Figure 7 and Table 4 PDF/PNG artifacts')
