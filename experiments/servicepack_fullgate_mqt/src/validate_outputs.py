"""Verify completed matrix, legacy reference, work conservation and handoff accounting."""
import csv
import json
import math
from collections import defaultdict
from evaluate import ROOT, RESULTS


def load(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def main():
    rows = load(RESULTS/"frozen_fullgate_metrics.csv")
    historical = load(ROOT.parent/"servicepack_k_optimization/results/strict_k2.csv")
    ref = {(r["case"],r["method"]):float(r["makespan_us"]) for r in historical
           if r["method"] in ("A1","A2","B3")}
    groups = defaultdict(list)
    checked = 0
    for r in rows:
        if r["profile_time"]=="Legacy-CX":
            if (r["case"],r["method"]) in ref:
                assert float(r["gate_time"])==ref[r["case"],r["method"]]
                checked += 1
            continue
        assert float(r["gate_time"]) >= float(r["critical_path"]) - 1e-9
        groups[r["case"],r["profile_time"],r["ratio"],r["resource"]].append(r)
    assert checked==240
    assert len({r["case"] for r in rows})==80
    for case,plan in groups.items():
        assert {r["method"] for r in plan}=={"A1","A2","B0","B1","B3"},case
        for field in ("work_1q","work_2q","work_readout"):
            assert all(math.isclose(float(r[field]),float(plan[0][field]),abs_tol=1e-8)
                       for r in plan), (case,field)
    rows_by_key={(r["case"],r["profile_time"],r["ratio"],r["resource"],r["method"]):r for r in rows}
    paired=load(RESULTS/"paired_comparisons.csv")
    for p in paired:
        a,b=[rows_by_key[p["case"],p["timing"],p["ratio"],p["resource"],p[m]]
             for m in ("proposed","baseline")]
        h=float(p["h"])*float(a["tau2"])
        assert math.isclose(float(p["absolute"]),float(b["gate_time"])-float(a["gate_time"])+
                            h*(int(b["batches"])-int(a["batches"])),abs_tol=1e-8)
    result=dict(queues=80,legacy_history_matches=checked,queue_configuration_groups=len(groups),
                queue_rows=len(rows),handoff_pairs=len(paired),status="PASS")
    (RESULTS/"validation.json").write_text(json.dumps(result,indent=2))
    print(result)


if __name__=="__main__":
    main()
