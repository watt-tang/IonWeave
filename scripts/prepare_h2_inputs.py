import sys,json,random
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qiskit import qasm2,transpile
from circpack.qasm import load_qasm
from circpack.schedulers import schedule
from circpack.export import _write_merged_qasm
root=Path(__file__).resolve().parents[1];out=root/'results/h2/inputs';out.mkdir(parents=True,exist_ok=True)
names=list(__import__('csv').DictReader((root/'results/reference_table3.csv').open()))
catalog=[]
for item in names:
 n=item['benchmark'];qc=qasm2.load(root/f'data/benchmarks/{n}.qasm');qc=transpile(qc,basis_gates=['u3','cx','measure','reset'],optimization_level=0)
 p=out/f'{n}.qasm';p.write_text(qc.qasm());catalog.append(load_qasm(p,circuit_id=n))
rng=random.Random(20554)
from dataclasses import replace
queues={'small20':[replace(rng.choice(catalog[:8]),circuit_id=f'job{i}') for i in range(20)],'mixed14':catalog}
manifest=[]
for label,queue in queues.items():
 for method in ('serial','fifo','rectpack','circpack'):
  try:
   result=schedule(queue,method);files=_write_merged_qasm(result,queue,out/label,method)
   manifest.append(dict(scenario=label,method=method,qasm=files,shots=1024,status='prepared'))
  except ValueError as exc:manifest.append(dict(scenario=label,method=method,status='blocked',reason=str(exc)))
(out/'manifest.json').write_text(json.dumps(manifest,indent=2));print('Prepared H2 inputs with explicit mixed14 CircPack width limitation')
