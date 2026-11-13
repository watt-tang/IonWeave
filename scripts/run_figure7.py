import sys,random,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dataclasses import asdict
from circpack.benchmarks import load_small_benchmarks
from circpack.model import Circuit
from circpack.schedulers import schedule
from run_mts_physical import main
out=Path('results/figure7');out.mkdir(parents=True,exist_ok=True)
for seed in (20554,20555,20556):
 rng=random.Random(seed);runs=[]
 for size in (10,30,50,75,100,125,150):
  queue=[]
  for i in range(size):
   c=rng.choice(load_small_benchmarks());queue.append(Circuit(f'{i}',c.name,c.qasm_path,c.width,c.depth,c.two_qubit_gates,c.gates,c.source_qubit_ids,c.classical_width,c.source_classical_ids))
  runs.append({'size':size,'methods':{m:{'workers':[asdict(w) for w in schedule(queue,m).workers]} for m in ('serial','fifo','rectpack','circpack')}})
 p=out/f'seed{seed}.json';p.write_text(json.dumps({'runs':runs}))
 sys.argv=['run_mts_physical','--schedule',str(p),'--out',str(out/f'seed{seed}')];main()
