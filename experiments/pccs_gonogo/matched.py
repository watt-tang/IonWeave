"""Controlled B follow-up: nearest 2Q-work gate-heavy benchmark vs observed shuttle-heavy one."""
import sys,json,csv,random,math
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from run import compile_jobs,CATALOG,OUT,profile,execute,validate,run_case,dump_csv

def main():
 p=list(csv.DictReader((OUT/'standalone_profiles.csv').open()))
 shuttle=[r for r in p if r['proxy_category']=='transport-associated-heavy']
 if not shuttle:return
 s=shuttle[0];sg=int(s['cx_gates'])
 gate=min([r for r in p if r['proxy_category']=='gate-associated-heavy' and int(r['width'])>=10],key=lambda r:(abs(math.log(int(r['cx_gates'])/sg)),abs(int(r['width'])-int(s['width']))))
 rows=[];profiles=[];failures=[]
 for seed in (20554,20555,20556):
  for count in (2,3):
   for mix in ('GG','GS','SS','random'):
    rng=random.Random(seed);names=[]
    for i in range(count):
     r=gate if mix=='GG' else s if mix=='SS' else (gate if i%2==0 else s) if mix=='GS' else rng.choice([gate,s]);names.append(r['benchmark'])
    rng.shuffle(names)
    traps,capacity=6,10
    # Reflect/rotate the location of the entire contiguous allocation by seed,
    # keeping the exact same mapping within a policy comparison.
    trap_order=list(range(traps))
    if seed%2:trap_order.reverse()
    slots=[t*capacity+q for t in trap_order for q in range(capacity-1)]
    jobs=[];i=0
    for k,n in enumerate(names):
     w=CATALOG[n]['width'];jobs.append(dict(id=f't{k}',name=n,mapping=slots[i:i+w]));i+=w
    tag=f'matched_s{seed}_k{count}_{mix}'
    try:
     d=compile_jobs(jobs,traps,capacity,tag,OUT/'compiled');validate(d,execute(d))
     profiles.extend(profile(d));run_case(d,'B_matched_proxy',seed,count,mix,rows,provenance='legacy_matched_work_sensitivity')
     # Independent reference uses same ion addresses and actual compiler output.
     solo_total=0
     for job in jobs:
      sd=compile_jobs([job],traps,capacity,tag+'_'+job['id'],OUT/'single_tenant');x=execute(sd);validate(sd,x);solo_total+=x['physical_makespan_us']
     for row in rows:
      if row['case']==tag:row['single_tenant_serial_sum_us']=solo_total
    except Exception as exc:
     failures.append(dict(case=tag,error=repr(exc)))
 (OUT/'matched_failures.json').write_text(json.dumps(failures,indent=2))
 dump_csv(OUT/'matched.csv',rows);dump_csv(OUT/'matched_profiles.csv',profiles)
 (OUT/'matched_selection.json').write_text(json.dumps(dict(selection='closest log 2Q count, then width, among observed wide gate-heavy profiles',gate=gate,shuttle=s,warning='Controls topology, tenant count, placements per policy and approximately 2Q work. Width/depth/transport work remain measured confounders, not equalized or synthesized.'),indent=2))
 print('Matched workload rows',len(rows))
if __name__=='__main__':main()
