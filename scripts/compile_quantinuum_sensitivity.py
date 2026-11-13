import csv,sys
from pathlib import Path
from pytket.extensions.quantinuum import QuantinuumBackend
from pytket.qasm import circuit_from_qasm
from pytket import OpType
root=Path(__file__).resolve().parents[1];b=QuantinuumBackend('H2-1E',machine_debug=True);rows=[]
for r in csv.DictReader((root/'results/reference_table3.csv').open()):
 for level in (0,1,2):
  c=circuit_from_qasm(str(root/'data/benchmarks'/f"{r['benchmark']}.qasm"));c.remove_blank_wires()
  if not any(x.op.type==OpType.Measure for x in c.get_commands()):
   bits=c.add_c_register('out',c.n_qubits)
   for q,bit in zip(c.qubits,bits):c.Measure(q,bit)
  b.default_compilation_pass(level).apply(c)
  rows.append(dict(benchmark=r['benchmark'],optimisation_level=level,width=c.n_qubits,depth=c.depth(),gates_2q=c.n_2qb_gates(),paper_depth=r['depth']))
with (root/'results/native_compilation/quantinuum_native_sensitivity.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
