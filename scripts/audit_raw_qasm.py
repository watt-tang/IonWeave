import csv,hashlib
from pathlib import Path
from qiskit import qasm2
root=Path(__file__).resolve().parents[1];rows=[]
for p in sorted((root/'data/benchmarks').glob('*.qasm')):
 c=qasm2.load(p);active={c.find_bit(q).index for inst in c.data for q in inst.qubits}
 rows.append(dict(benchmark=p.stem,source_declared_width=c.num_qubits,source_active_width=len(active),source_top_level_depth=c.depth(),source_explicit_two_qubit_ops=sum(len(inst.qubits)==2 and inst.operation.name!='barrier' for inst in c.data),source_composite_or_multi_qubit_ops=sum(len(inst.qubits)>2 and inst.operation.name!='barrier' for inst in c.data),source_measurements=sum(inst.operation.name=='measure' for inst in c.data),source_sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
with (root/'results/native_compilation/raw_source_metrics.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
