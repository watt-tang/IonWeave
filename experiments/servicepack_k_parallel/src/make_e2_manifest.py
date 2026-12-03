#!/usr/bin/env python3
"""Select first/last frozen seeds in every family/size/profile stratum."""
import json,sys
from collections import defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/"src"))
from common import load_cases

def main():
    groups=defaultdict(list)
    for case in load_cases():groups[(case["family"],case["n"],case["profile"])].append(case)
    chosen=[];strata=[]
    for key,cases in sorted(groups.items(),key=lambda x:str(x[0])):
        ordered=sorted(cases,key=lambda c:(int(c["seed"]),c["case"]))
        selected=[ordered[0]] if len(ordered)==1 else [ordered[0],ordered[-1]]
        chosen.extend(selected)
        strata.append({"family":key[0],"n":key[1],"profile":key[2],
                       "available_seeds":len(ordered),"selected_case_ids":[x["case"] for x in selected],
                       "selected_seeds":[x["seed"] for x in selected]})
    out={"selection_rule":"first and last seed in each frozen (family,n,profile) stratum",
         "source_queue_count":480,"strata":strata,"case_ids":[x["case"] for x in chosen],
         "selected_queue_count":len(chosen),"purpose":"fixed E2 K=2/3/4 feasibility and paired algorithm study; not a random resample"}
    path=HERE/"results"/"e2_sample_manifest.json"
    path.write_text(json.dumps(out,indent=2),encoding="utf-8")
    print(f"selected {len(chosen)} queues in {len(strata)} strata")
if __name__=="__main__":main()
