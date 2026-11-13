import sys,unittest,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from run_mts_physical import compile_one_batch,_validate_physical_trace,DEFAULT_MTS
class PhysicalTests(unittest.TestCase):
 def test_isolated_cx_is_not_dropped(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)/'root.qasm';p.write_text('OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[20];\ncx q[0],q[1];\n')
   r=compile_one_batch(p,Path(d),DEFAULT_MTS,'root')
   self.assertEqual(r['gate_events'],1);self.assertEqual(r['shuttles'],0)
 def test_checker_rejects_ion_conflict(self):
  events=[dict(event_id=i,operation='Gate',start=0,end=10,ions=[0,1],depends_on=[],resources=['trap:0'],trap=0) for i in range(2)]
  with self.assertRaises(AssertionError):_validate_physical_trace(events)
