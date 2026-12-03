#!/usr/bin/env python3
"""Differential-check compact subset costs against the untouched oracle."""
from __future__ import annotations
import json, random, sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/"experiments/servicepack_k_parallel"/"src"))
from common import _pack_ids, build_batch_graph, list_schedule, load_cases  # noqa
from k_schedulers import KCostOracle  # noqa
from fast_oracle import CompactKCostOracle  # noqa

def main():
    rng=random.Random(77219)
    wanted={"holdout_s70008_n20_uniform","holdout_s70008_n50_heterogeneous",
            "holdout_s70008_n100_heterogeneous","holdout_s70008_n200_heterogeneous",
            "paper_small_s90001_n20"}
    cases=[c for c in load_cases() if c["case"] in wanted]
    checked=0;placement_checks=0
    for case in cases:
        eligible=[j["id"] for j in case["queue"] if int(j["width"])<=10 and int(j["cx"])>0]
        old=KCostOracle(case);new=CompactKCostOracle(case)
        samples=[b["jobs"] for b in case["schedules"]["B0_CircPack"]["batches"][:5]]
        for _ in range(200):
            n=rng.randint(1,min(20,len(eligible)));samples.append(rng.sample(eligible,n))
        for ids in samples:
            canonical=tuple(sorted(ids))
            assignment={jid:0 for jid in canonical}
            refp=_pack_ids(canonical,assignment,case,batch_id=0)
            _preds,_ions,_ties,_event_ids,placements=new._compact_graph(canonical,include_event_ids=True)
            compact_p=[(jid,q0,st,en) for jid,(q0,st,en) in placements.items()]
            refmap={p["circuit_id"]:(p["qubit_start"],p["local_start_layer"],p["local_end_layer"]) for p in refp}
            if any(refmap[jid]!=(q0,st,en) for jid,q0,st,en in compact_p):
                raise AssertionError((case["case"],ids,"placement mismatch"))
            for k in (1,2,3,4):
                a=old.trap_cost(canonical,k);b=new.trap_cost(canonical,k)
                if a!=b:raise AssertionError((case["case"],ids,k,a,b))
                checked+=1
            placement_checks+=1
    result={"status":"PASS","seed":77219,"cost_queries":checked,
            "placement_subsets":placement_checks,
            "cases":[c["case"] for c in cases],
            "checks":["all K=1..4 subset makespans vs untouched KCostOracle",
                      "Skyline q-start/start/end vs reference packer"]}
    (HERE/"results/compact_oracle_validation.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
