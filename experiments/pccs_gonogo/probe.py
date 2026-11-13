import sys,json,traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from compiler import compile_jobs,CATALOG
from engine import execute,validate
out=Path(__file__).resolve().parent/'results/probes'
for name in ('grover_n2','adder_n10','multiply_n13','bv_n14','qec9xz_n17','bigadder_n18','multiplier_n15'):
 try:
  d=compile_jobs([dict(id='t0',name=name,mapping=list(range(CATALOG[name]['width'])))],tag=name,out=out)
  x=execute(d);v=validate(d,x)
  times={op:sum(e['duration_us'] for e in d['events'] if e['operation']==op) for op in ('Gate','Split','Move','Merge')}
  print(name,len(d['events']),times,v,flush=True)
 except Exception as e:print('FAILED',name,type(e).__name__,str(e)[:400],flush=True);traceback.print_exc()
