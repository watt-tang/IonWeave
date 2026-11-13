import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from engine import validate
root=Path(__file__).resolve().parent/'results';rows=[]
for p in (root/'compiled').glob('B*.json'):
 d=json.loads(p.read_text())
 events=[dict(e,start_us=e['original_start_us'],end_us=e['original_end_us'],model_resources=e['resources']) for e in d['events']]
 try:validate(d,dict(events=events));r='valid'
 except Exception as e:r=repr(e)[:200]
 rows.append(dict(case=d['tag'],source_mts_trace_legality=r))
(root/'source_mts_legality.json').write_text(json.dumps(rows,indent=2));print(rows[:8])
