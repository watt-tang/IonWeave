import sys
sys.path.insert(0,"/root/projects/circpack/scripts")
from run_mts_physical import import_mts,_make_machine,DEFAULT_MTS
nx,A,E,P,I,S,M=import_mts(DEFAULT_MTS)
g=nx.DiGraph();g.add_node(0)
e=E(g,{0:[0,10]},_make_machine(P,M),{0:list(range(10)),1:list(range(10,20))},1,0,0,gate_order=[],lookahead=1,comm_cap=0,layers=[[0]])
e.neighbors={0:[1],1:[0]}
e.run()
