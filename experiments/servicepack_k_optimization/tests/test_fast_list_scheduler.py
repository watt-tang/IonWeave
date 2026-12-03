import sys
import unittest
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"src"))
sys.path.insert(0,str(HERE.parent/"servicepack_k_parallel"/"src"))
from common import list_schedule  # noqa
from fast_list_scheduler import fast_list_schedule  # noqa


def graph(nodes):
    byid={n["id"]:n for n in nodes}
    for n in nodes:
        n.setdefault("depends",set())
        n.setdefault("ions",(n["trap"]*10,n["trap"]*10+1))
        n.setdefault("duration_us",100)
        n.setdefault("tenant",n["id"].split(":")[0])
        n.setdefault("sequence_index",int(n["id"].split("g")[-1]))
        n.setdefault("benchmark","test")
    return list(byid.values())


class FastKernelTests(unittest.TestCase):
    def compare(self,nodes,k):
        ref=list_schedule(nodes,k,keep_events=True)
        got=fast_list_schedule(nodes,k,keep_events=True)
        self.assertEqual(ref["makespan_us"],got["makespan_us"])
        self.assertEqual([(x["id"],x["start_us"],x["end_us"],x["trap"],x["ions"]) for x in ref["events"]],
                         [(x["id"],x["start_us"],x["end_us"],x["trap"],x["ions"]) for x in got["events"]])

    def test_serial_chain_and_disjoint_gates(self):
        nodes=graph([
            {"id":"a:g0","trap":0,"ions":(0,1),"depends":set()},
            {"id":"a:g1","trap":0,"ions":(0,2),"depends":{"a:g0"}},
            {"id":"b:g0","trap":0,"ions":(3,4),"depends":set()},
            {"id":"c:g0","trap":1,"ions":(10,11),"depends":set()},
        ])
        for k in (1,2,3):self.compare(nodes,k)

    def test_same_physical_ion_and_priority_ties(self):
        nodes=graph([
            {"id":"a:g0","trap":0,"ions":(0,1),"depends":set()},
            {"id":"b:g0","trap":0,"ions":(0,2),"depends":set()},
            {"id":"c:g0","trap":0,"ions":(3,4),"depends":set()},
            {"id":"d:g0","trap":1,"ions":(10,11),"depends":set()},
            {"id":"a:g1","trap":0,"ions":(1,2),"depends":{"a:g0"}},
        ])
        for k in (1,2,4):self.compare(nodes,k)


if __name__=="__main__":unittest.main()
