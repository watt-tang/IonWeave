"""Save and independently check every accepted single-tenant reference trace."""
import sys,json,csv
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from engine import execute,validate
from run import dump_csv
OUT=Path(__file__).resolve().parent/'results';target=OUT/'single_reference_execution';target.mkdir(exist_ok=True)
rows=list(csv.DictReader((OUT/'raw.csv').open()))
if (OUT/'matched.csv').exists():rows+=list(csv.DictReader((OUT/'matched.csv').open()))
accepted={r['case']:r for r in rows if r['mode']=='constrained'};index=[]
for tag,row in accepted.items():
 if row['experiment']=='sensitivity':continue
 doc=json.loads((OUT/'compiled'/f'{tag}.json').read_text())
 for job in doc['jobs']:
  if row['experiment']=='A':
   ids={e['id'] for e in doc['events'] if e['tenant']==job['id']}
   es=[{**e,'depends':[p for p in e['depends'] if p in ids]} for e in doc['events'] if e['id'] in ids]
   sub={**doc,'jobs':[job],'events':es};source='same covered gates/durations, other tenant dependencies removed'
  else:
   suffix='_solo' if row['experiment']=='BC_proxy' else ''
   p=OUT/'single_tenant'/f"{tag}_{job['id']}{suffix}.json";sub=json.loads(p.read_text());source=str(p.relative_to(OUT))
  result=execute(sub);check=validate(sub,result)
  (target/f"{tag}_{job['id']}.json").write_text(json.dumps(dict(source=source,doc=sub,result=result,validation=check),indent=2))
  index.append(dict(case=tag,tenant=job['id'],benchmark=job['name'],physical_makespan_us=result['physical_makespan_us'],events=len(result['events']),valid=check['valid']))
dump_csv(OUT/'single_reference_acceptance.csv',index);print('Single-tenant references checked:',len(index))
