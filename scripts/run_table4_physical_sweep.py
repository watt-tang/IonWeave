"""Additional fixed queue seeds; every score is obtained from actual MTS runs."""
import sys,subprocess,csv,statistics
from pathlib import Path
root=Path(__file__).resolve().parents[1]
for seed in (20555,20556):
 out=root/f'results/table4_seed{seed}'
 subprocess.run([sys.executable,'-m','circpack','--seed',str(seed),'--compiled-metrics','results/native_compilation/compiled_metrics.csv','--out',str(out)],cwd=root,check=True)
 subprocess.run([sys.executable,'scripts/run_mts_physical.py','--schedule',str(out/'schedule.json'),'--out',str(out/'physical')],cwd=root,check=True)
allrows=[]
for seed in (20554,20555,20556):
 for row in csv.DictReader((root/f'results/table4_seed{seed}/physical/physical_aggregate.csv').open()):allrows.append({**row,'seed':seed})
summary=[]
for size in (20,100,150,200):
 for method in ('serial','fifo','rectpack','circpack'):
  rows=[r for r in allrows if int(r['size'])==size and r['method']==method]
  item=dict(size=size,method=method,replicates=len(rows))
  for key in ('total_shuttles','batch_fidelity_mean'):
   values=[float(r[key]) for r in rows];item[key+'_mean']=statistics.mean(values);item[key+'_sd']=statistics.stdev(values)
  summary.append(item)
with (root/'results/table4_physical_seed_summary.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=list(summary[0]));w.writeheader();w.writerows(summary)
