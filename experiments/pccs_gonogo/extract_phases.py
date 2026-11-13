"""Extract actual compiler component demand, including GateSwap inside Split."""
import csv,json,collections
from pathlib import Path
OUT=Path(__file__).resolve().parent/'results'
rows=list(csv.DictReader((OUT/'raw.csv').open()))+list(csv.DictReader((OUT/'matched.csv').open()))
names={r['case']+'_'+r['model_tier']+('_'+r['combination'] if r['experiment']=='sensitivity' else '')+'.json' for r in rows}
phases=[];peaks=[]
for name in sorted(names):
 data=json.loads((OUT/'execution'/name).read_text())
 for result in data['results']:
  pulses=collections.defaultdict(list)
  for event in result['events']:
   cursor=event['start_us']
   for i,phase in enumerate(event.get('resource_phases',[dict(kind=event['operation'],duration_us=event['duration_us'],resources=event['resources'])])):
    end=cursor+phase['duration_us']
    for resource in phase['resources']:pulses[resource].extend([(cursor,1),(end,-1)])
    phases.append(dict(trace=name,mode=result['mode'],policy=result['policy'],tenant=event['tenant'],event_id=event['id'],component=i,kind=phase['kind'],start_us=cursor,end_us=end,resources=json.dumps(phase['resources'])))
    cursor=end
   assert cursor==event['end_us']
  for resource,pp in pulses.items():
   occupied=0;peak=0;work=0;last=0
   for t,delta in sorted(pp,key=lambda x:(x[0],x[1])):
    work+=(t-last)*occupied;occupied+=delta;peak=max(peak,occupied);last=t
   if result['mode']!='ideal':assert peak<=1,(name,resource,peak)
   peaks.append(dict(trace=name,mode=result['mode'],policy=result['policy'],resource=resource,peak_component_demand=peak,component_busy_us=work,component_utilization=work/max(1,result['physical_makespan_us'])))
for name,rr in [('resource_phases.csv',phases),('component_resource_peaks.csv',peaks)]:
 with (OUT/name).open('w') as f:
  w=csv.DictWriter(f,fieldnames=list(rr[0]));w.writeheader();w.writerows(rr)
print('Actual resource components extracted:',len(phases),'resource rows:',len(peaks))
