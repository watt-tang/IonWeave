import unittest,tempfile
from pathlib import Path
from circpack.benchmarks import load_small_benchmarks
from circpack.model import Circuit
from circpack.schedulers import _circpack_worker
from circpack.export import _write_merged_qasm
class AuditTests(unittest.TestCase):
 def test_root_placement_and_equal_alpha(self):
  jobs=[Circuit(str(i),'x',Path('x'),5,7,g) for i,g in enumerate((85,85,1))]
  w=_circpack_worker(jobs,0)
  self.assertEqual([p.start_layer for p in w.placements],[0,0,0]);self.assertEqual(w.batch_makespans,[7,7]);self.assertEqual(w.cutoffs,1)
 def test_skyline_uses_second_trap(self):
  jobs=[Circuit(str(i),'x',Path('x'),10,10,1) for i in range(3)]
  w=_circpack_worker(jobs,0)
  self.assertEqual([(p.qubit_start,p.start_layer) for p in w.placements],[(0,0),(10,0),(0,10)])
 def test_revlib_has_output_and_reset(self):
  c=next(c for c in load_small_benchmarks() if c.name=='3_17_13')
  self.assertEqual(c.depth,23);self.assertEqual(sum(g.name=='measure' for g in c.gates),3)
  from circpack.schedulers import schedule
  with tempfile.TemporaryDirectory() as d:
   path=_write_merged_qasm(schedule([c],'fifo'),[c],Path(d),'a')[0]
   self.assertEqual(Path(path).read_text().count('reset q['),3)
 def test_no_boundary_after_last_circuit(self):
  w=_circpack_worker([Circuit('a','x',Path('x'),2,4,170)],0)
  self.assertEqual(w.cutoffs,0);self.assertEqual(w.makespan,4)
