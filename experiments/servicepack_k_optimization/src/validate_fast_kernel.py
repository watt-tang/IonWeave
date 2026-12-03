#!/usr/bin/env python3
"""Compare fast and reference scheduler event-by-event on frozen queue DAGs."""
from __future__ import annotations
import json, random, sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/"experiments/servicepack_k_parallel"/"src"))
from common import build_batch_graph, list_schedule, load_cases  # noqa
from fast_list_scheduler import fast_list_schedule  # noqa

def main():
    rng=random.Random(209114)
    case_ids={"holdout_s70008_n20_uniform","holdout_s70008_n50_heterogeneous",
              "holdout_s70008_n100_heterogeneous","holdout_s70008_n200_heterogeneous",
              "paper_small_s90001_n20"}
    cases=[c for c in load_cases() if c["case"] in case_ids]
    checks=[]; graph_count=0; event_count=0
    for case in cases:
        eligible=[j["id"] for j in case["queue"] if int(j["width"])<=10 and int(j["cx"])>0]
        batches=case["schedules"]["B0_CircPack"]["batches"]
        samples=[b["jobs"] for b in batches[:3]]
        for _ in range(100):
            size=rng.randint(1,min(14,len(eligible)))
            samples.append(rng.sample(eligible,size))
        for sample in samples:
            assignment={jid:rng.randrange(2) for jid in sample}
            try:nodes,placements=build_batch_graph(sample,assignment,case)
            except ValueError:continue
            for k in (1,2,3,4):
                ref=list_schedule(nodes,k,keep_events=True)
                fast=fast_list_schedule(nodes,k,keep_events=True)
                left=[(e["id"],e["start_us"],e["end_us"],e["trap"],e["ions"]) for e in ref["events"]]
                right=[(e["id"],e["start_us"],e["end_us"],e["trap"],e["ions"]) for e in fast["events"]]
                if left!=right or ref["makespan_us"]!=fast["makespan_us"]:
                    raise AssertionError({"case":case["case"],"sample":sample,"k":k,
                                         "ref_ms":ref["makespan_us"],"fast_ms":fast["makespan_us"]})
                graph_count+=1;event_count+=len(left)
        checks.append({"case":case["case"],"sampled_subsets":len(samples),"valid":True})
    result={"status":"PASS","seed":209114,"graphs":graph_count,"events":event_count,
            "checks":checks,"comparison":"per-event id/start/end/trap/ions plus makespan exact match"}
    (HERE/"results/fast_kernel_validation.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
