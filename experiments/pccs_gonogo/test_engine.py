import unittest,sys,copy,tempfile,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from engine import execute,validate
from compiler import compile_jobs,CATALOG

def fixture(tenants=('a','b'),trap=0,duration=10):
 jobs=[dict(id=t,name='fixture',mapping=[2*i,2*i+1]) for i,t in enumerate(tenants)]
 events=[dict(id=i,tenant=t,operation='Gate',duration_us=duration,original_start_us=i*duration,original_end_us=(i+1)*duration,ions=[2*i,2*i+1],touched_ions=[2*i,2*i+1],info={'trap':trap},resources=[f'trap:{trap}',f'gate_zone:{trap}'],depends=[]) for i,t in enumerate(tenants)]
 return dict(tag='unit-fixture-not-benchmark',jobs=jobs,events=events,initial_map={trap:list(range(2*len(tenants)))},traps=1,capacity=10)
class SchedulerTests(unittest.TestCase):
 def test_shared_zone_hand_calculation(self):
  d=fixture();x=execute(d);ideal=execute(d,mode='ideal')
  self.assertEqual((x['physical_makespan_us'],ideal['physical_makespan_us']),(20,10))
  self.assertEqual(x['cross_tenant_ready_stall_us'],10);validate(d,x)
 def test_own_wait_is_not_cross_tenant_stall(self):
  d=fixture(('a','a'));x=execute(d)
  self.assertEqual(x['cross_tenant_ready_stall_us'],0);self.assertEqual(x['own_resource_ready_stall_us'],10)
 def test_dependency_wait_is_not_resource_wait(self):
  d=fixture();d['events'][1]['depends']=[0];x=execute(d)
  self.assertEqual(x['cross_tenant_ready_stall_us'],0);self.assertEqual(x['physical_makespan_us'],20)
 def test_independent_traps_overlap(self):
  d=fixture();d['initial_map']={0:[0,1],1:[2,3]};d['traps']=2
  d['events'][1]['info']['trap']=1;d['events'][1]['resources']=['trap:1','gate_zone:1']
  x=execute(d);self.assertEqual(x['physical_makespan_us'],10);validate(d,x)
 def test_rejects_resource_overlap(self):
  d=fixture();x=execute(d)
  for e in x['events']:e['start_us']=0;e['end_us']=10
  with self.assertRaises(AssertionError):validate(d,x)
 def test_rejects_ion_overlap_even_without_shared_resources(self):
  d=fixture();d['events'][1]['touched_ions']=[0,1]
  x=execute(d,mode='ideal')
  with self.assertRaises(AssertionError):validate(d,x,physical=False)
 def test_rejects_dependency_violation(self):
  d=fixture();d['events'][1]['depends']=[0];x=execute(d);x['events'][1]['start_us']=0;x['events'][1]['end_us']=10
  with self.assertRaises(AssertionError):validate(d,x)
 def test_no_zero_duration_or_cycle(self):
  d=fixture();d['events'][0]['depends']=[1];d['events'][1]['depends']=[0]
  with self.assertRaises(ValueError):execute(d)
 def test_actual_wide_benchmark_transport_and_exact_capacity(self):
  with tempfile.TemporaryDirectory() as td:
   d=compile_jobs([dict(id='a',name='multiply_n13',mapping=list(range(13)))],tag='integration',out=Path(td))
   x=execute(d);v=validate(d,x)
   self.assertTrue(v['valid']);self.assertEqual(d['comm_cap'],0)
   self.assertGreater(sum(e['operation']=='Move' for e in d['events']),0)
   self.assertTrue(all(n<=10 for n in v['peak_trap_occupancy'].values()))
   self.assertEqual(sum(e['operation']=='Gate' for e in d['events']),CATALOG['multiply_n13']['two_qubit_gates'])
 def test_embedded_gates_are_not_counted_as_transport(self):
  from run import profile
  with tempfile.TemporaryDirectory() as td:
   d=compile_jobs([dict(id='a',name='qec9xz_n17',mapping=list(range(17)))],tag='profile',out=Path(td))
   p=profile(d)[0]
   self.assertGreater(p['embedded_gate_swap_us'],0)
   self.assertEqual(p['category'],'gate-heavy')
   self.assertEqual(p['proxy_category'],'transport-associated-heavy')
   self.assertAlmostEqual(p['gate_work_us']+p['transport_work_us'],sum(e['duration_us'] for e in d['events']))
   for e in d['events']:self.assertEqual(sum(phase['duration_us'] for phase in e['resource_phases']),e['duration_us'])
 def test_preserves_benchmark_operations_across_policies(self):
  d=fixture();signatures=[]
  for policy in ('circpack','greedy','phase'):
   x=execute(d,policy=policy);validate(d,x)
   signatures.append(sorted((e['id'],e['duration_us'],e['operation']) for e in x['events']))
  self.assertTrue(all(s==signatures[0] for s in signatures))
if __name__=='__main__':unittest.main()
