"""Minimal upstream MTS failure probe: 20 ions, two strict capacity-10 traps."""
import sys,subprocess
from pathlib import Path
root=Path(__file__).resolve().parents[1];out=root/'results/strict_capacity_probe';out.mkdir(parents=True,exist_ok=True)
code='''import sys
sys.path.insert(0,"/root/projects/circpack/scripts")
from run_mts_physical import import_mts,_make_machine,DEFAULT_MTS
nx,A,E,P,I,S,M=import_mts(DEFAULT_MTS)
g=nx.DiGraph();g.add_node(0)
e=E(g,{0:[0,10]},_make_machine(P,M),{0:list(range(10)),1:list(range(10,20))},1,0,0,gate_order=[],lookahead=1,comm_cap=0,layers=[[0]])
e.neighbors={0:[1],1:[0]}
e.run()
'''
(out/'probe.py').write_text(code)
try:
 r=subprocess.run([sys.executable,str(out/'probe.py')],capture_output=True,text=True,timeout=10)
 (out/'probe.log').write_text(r.stdout+r.stderr+'\nexit_code='+str(r.returncode));print('strict capacity probe exit',r.returncode)
except subprocess.TimeoutExpired as exc:
 (out/'probe.log').write_text('Upstream MTS did not terminate within 10 seconds for a single cross-trap CX with both traps full. No legal result produced.');print('strict capacity probe timed out')
