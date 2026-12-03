"""Recompute paired strict-lifetime statistics from completed queues."""
import json
from collections import defaultdict
from analyze_optimization import R, read, write, mean_ci_cluster


def main():
    strict = read(R / "strict_k2.csv")
    lookup = {(r["case"],r["method"]):r for r in strict}
    paired = []
    for baseline, proposed in (("B3","A2"),("A1","A2"),("workload","A1"),("cpbound","A1")):
        for case in sorted({r["case"] for r in strict}):
            if any((case,m) not in lookup for m in (baseline,proposed)):
                continue
            b, a = [lookup[case,m] for m in (baseline,proposed)]
            gain = int(b["makespan_us"])-int(a["makespan_us"])
            paired.append(dict(case=case, seed=b["seed"], n=b["n"], profile=b["profile"],
                               comparison=f"{baseline}->{proposed}", saving_us=gain,
                               gain=gain/int(b["makespan_us"])))
    write(R / "strict_paired.csv", paired)
    summary = {}
    for comparison in sorted({r["comparison"] for r in paired}):
        group = [r for r in paired if r["comparison"] == comparison]
        summary[comparison] = mean_ci_cluster(group,"gain","seed")
        for field in ("profile","n"):
            for level in sorted({r[field] for r in group}):
                subset = [r for r in group if r[field] == level]
                summary[f"{comparison}/{field}={level}"] = mean_ci_cluster(subset,"gain","seed")
    corrected = defaultdict(int)
    trap_cost = {}
    for row in read(R / "lifetime_audit.csv"):
        corrected[row["case"],row["method"],row["k"]] += int(row["strict_us"])
        if "strict_trap0_us" in row:
            for t in (0,1):
                trap_cost[row["case"],row["method"],row["k"],row["batch"],str(t)] = int(row[f"strict_trap{t}_us"])
    off = {(r["case"],r["method"],r["k"]):int(r["makespan_off_us"])
           for r in read(R / "interleaving_queue_metrics.csv")}
    m1 = []
    for (case,method,k), value in corrected.items():
        if method != "A2-K" or (case,"B3-K",k) not in corrected:
            continue
        b = corrected[case,"B3-K",k]
        gain_a = off[case,method,k]-value
        gain_b = off[case,"B3-K",k]-b
        m1.append(dict(case=case,k=k,seed=case.rsplit("_s",1)[1].split("_")[0],
                       a2_on_us=value,b3_on_us=b,a2_interleave_us=gain_a,
                       b3_interleave_us=gain_b,extra_interleave_us=gain_a-gain_b))
    write(R / "strict_frozen_interleaving.csv", m1)
    for k in ("2","3","4"):
        sample = [r for r in m1 if r["k"]==k]
        summary[f"frozen_interleaving_K{k}"] = mean_ci_cluster(sample,"extra_interleave_us","seed")
    if trap_cost:
        matches = read(R / "matched_batch_compositions.csv")
        for r in matches:
            case,k,t = r["case"],r["k"],r["trap"]
            a = trap_cost[case,"A2-K",k,r["a2_batch"],t]
            b = trap_cost[case,"B3-K",k,r["b3_batch"],t]
            r.update(strict_a2_us=a, strict_b3_us=b, strict_gain_us=b-a,
                     seed=case.rsplit("_s",1)[1].split("_")[0])
        write(R / "strict_matched_compositions.csv", matches)
        for k in ("2","3","4"):
            sample = [r for r in matches if r["k"]==k]
            summary[f"strict_matching_K{k}"] = mean_ci_cluster(sample,"strict_gain_us","seed")
    (R / "strict_summary.json").write_text(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
