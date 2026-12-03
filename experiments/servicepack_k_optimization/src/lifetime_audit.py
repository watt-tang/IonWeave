"""Audit every reused ion independently of the legacy dependency builder."""
import csv
import json
from collections import defaultdict
from pathlib import Path

from mechanism_analysis import KDIR, HERE, read_csv
from common import build_batch_graph, list_schedule, load_cases, validate_batch_events


def main():
    cases = {c["case"]: c for c in load_cases()}
    placements = defaultdict(list)
    for p in read_csv(KDIR / "results/e2_placements.csv"):
        if p["method"] not in ("A2-K", "B3-K"):
            continue
        key = tuple(p[f] for f in ("case", "method", "k", "batch"))
        placements[key].append(dict(circuit_id=p["circuit_id"], trap=int(p["trap"]),
                                    mapping=json.loads(p["mapping_json"]), width=int(p["width"]),
                                    local_start_layer=int(p["local_start_layer"]),
                                    local_end_layer=int(p["local_end_layer"])))
    path = HERE / "results/lifetime_audit.csv"
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(("case","method","k","batch","missing_direct_edges","violated_pairs",
                         "legacy_us","strict_us","strict_trap0_us","strict_trap1_us"))
        for key, ps in placements.items():
            case, method, k, batch = key
            nodes, _ = build_batch_graph([p["circuit_id"] for p in ps], None, cases[case],
                                         placements_override=ps)
            groups = defaultdict(list)
            for node in nodes:
                groups[node["tenant"]].append(node)
            old = list_schedule(nodes, int(k))
            by_tenant = defaultdict(list)
            for ev in old["events"]:
                by_tenant[ev["tenant"]].append(ev)
            missing = violations = 0
            for i, a in enumerate(ps):
                for b in ps[i+1:]:
                    if not set(a["mapping"]).intersection(b["mapping"]):
                        continue
                    early, late = sorted((a,b), key=lambda p:p["local_start_layer"])
                    x,y = early["circuit_id"],late["circuit_id"]
                    if not groups[x] or not groups[y]:
                        continue
                    violations += max(e["end_us"] for e in by_tenant[x]) > min(
                        e["start_us"] for e in by_tenant[y])
                    own = {n["id"] for n in groups[x]}
                    sinks = own - {d for n in groups[x] for d in n["depends"]}
                    later = {n["id"] for n in groups[y]}
                    for n in groups[y]:
                        if later.isdisjoint(n["depends"]):
                            missing += len(sinks - n["depends"])
                            n["depends"].update(sinks)
            strict = list_schedule(nodes, int(k)) if missing else old
            validate_batch_events(nodes, ps, strict["events"], int(k))
            ends = [max((e["end_us"] for e in strict["events"] if e["trap"] == trap),
                        default=0) for trap in (0, 1)]
            writer.writerow((*key,missing,violations,old["makespan_us"],strict["makespan_us"],*ends))
    temporary.replace(path)


if __name__ == "__main__":
    main()
