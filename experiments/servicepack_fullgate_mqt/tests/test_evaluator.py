import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from evaluate import evaluate, graph


class FullGateTests(unittest.TestCase):
    def test_mixed_durations_and_zero_time(self):
        nodes=[dict(gate="rx",trap=0,ions=(0,),deps=set()),
               dict(gate="rz",trap=0,ions=(0,),deps={0}),
               dict(gate="rzz",trap=0,ions=(0,1),deps={1}),
               dict(gate="ry",trap=0,ions=(2,),deps=set())]
        tau=dict(rx=1,rz=0,rzz=2,ry=1)
        time,cp,_,_,spans=evaluate(nodes,{},[],tau,"shared")
        self.assertEqual((time,cp,spans),(3,3,[(0,1),(1,1),(1,3),(0,1)]))
        self.assertEqual(evaluate(nodes,{},[],tau,"serial")[0],4)

    def test_multiple_reused_ion_predecessors(self):
        def placement(name, mapping, start, end):
            return dict(circuit_id=name,mapping=mapping,trap=0,width=len(mapping),
                        local_start_layer=start,local_end_layer=end)
        batch=dict(placements=[placement("a",[0],0,2),placement("b",[1],0,2),
                               placement("c",[0,1],2,3)])
        circuits={name:[dict(gate="rx",qubits=[0],bits=[],source_id=0)] for name in "abc"}
        nodes,ids,reuse=graph(batch,dict(zip("abc","abc")),circuits)
        self.assertEqual(nodes[2]["deps"],{0,1})
        self.assertEqual(evaluate(nodes,ids,reuse,{"rx":1},"shared")[0],2)

    def test_measurement_is_an_event(self):
        nodes=[dict(gate="rx",trap=0,ions=(0,),deps=set()),
               dict(gate="measure",trap=0,ions=(0,),deps={0})]
        self.assertEqual(evaluate(nodes,{},[],{"rx":1,"measure":3},"shared")[0],4)


if __name__=="__main__":
    unittest.main()
