import csv
import random
import statistics
from collections import defaultdict

from evaluate import RESULTS, ROOT, write_csv


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with (RESULTS/"frozen_fullgate_metrics.csv").open() as f:
        rows=list(csv.DictReader(f))
    idx={(r["case"],r["profile_time"],r["resource"],r["ratio"],r["method"]):r for r in rows}
    pairs=[]
    thresholds=[]
    for key,a in idx.items():
        for baseline, proposed in (("B3","A2"),("B1","A1"),("A1","A2"),("B0","A2")):
            if key[-1]!=proposed:
                continue
            b=idx[(*key[:-1],baseline)]
            ta,tb=float(a["gate_time"]),float(b["gate_time"])
            na,nb=int(a["batches"]),int(b["batches"])
            tau=float(a["tau2"])
            if (baseline,proposed)==("B3","A2"):
                delta_n=na-nb
                root=(tb-ta)/delta_n/tau if delta_n else None
                thresholds.append(dict(case=a["case"],timing=a["profile_time"],resource=a["resource"],
                    ratio=a["ratio"],delta_n=delta_n,delta_gate=tb-ta,
                    threshold_h_over_tau2=root,
                    slope="decreasing" if delta_n>0 else "increasing" if delta_n<0 else "flat",
                    nonnegative_crossing=root is not None and root>=0))
            for h in (0,.5,1,2,5,10):
                if h and a["unit"]=="us":
                    continue
                x,y=ta+(na-1)*h*tau,tb+(nb-1)*h*tau
                pairs.append(dict(case=a["case"],seed=a["seed"],n=a["n"],profile=a["profile"],
                    timing=a["profile_time"],ratio=a["ratio"],resource=a["resource"],
                    baseline=baseline,proposed=proposed,h=h,absolute=y-x,improvement=(y-x)/y))
    write_csv("paired_comparisons.csv",pairs)
    write_csv("batch_break_even.csv",thresholds)
    groups=defaultdict(list)
    keys=("timing","ratio","resource","baseline","proposed","h")
    for p in pairs:
        key=tuple(p[k] for k in keys)
        for level,value in (("all","all"),("n",p["n"]),("profile",p["profile"])):
            groups[(*key,level,value)].append(p)
    summary=[]
    for key,group in groups.items():
        clusters=defaultdict(list)
        for r in group:
            clusters[r["seed"]].append(r["improvement"])
        totals=[(sum(v),len(v)) for v in clusters.values()]
        vals=[r["improvement"] for r in group]
        rng=random.Random(12320)
        boot=[]
        for _ in range(1000):
            draw=rng.choices(totals,k=len(totals))
            boot.append(sum(x for x,_ in draw)/sum(n for _,n in draw))
        boot.sort()
        summary.append(dict(zip((*keys,"group","level"),key),count=len(vals),clusters=len(totals),
            mean=statistics.mean(vals),median=statistics.median(vals),lo=boot[25],hi=boot[974],
            wins=sum(v>0 for v in vals),ties=sum(v==0 for v in vals),losses=sum(v<0 for v in vals)))
    write_csv("timing_sensitivity.csv",summary)
    selected=[r for r in summary if r["group"]=="all" and r["baseline"]=="B3"
              and r["proposed"]=="A2" and r["resource"]=="shared"]
    (ROOT/"figures").mkdir(exist_ok=True)
    fig,axes=plt.subplots(1,2,figsize=(9,3.5))
    for label, field, axis, xlabel in (
        ("MQT-Normalized","h",axes[0],"Batch handoff / Rzz time"),
        ("All-Gate-Sensitivity","ratio",axes[1],"Physical 1Q / Rzz time")):
        data=sorted((r for r in selected if r["timing"]==label and (field=="h" or r["h"]==0)),
                    key=lambda r:float(r[field]))
        x=[float(r[field]) for r in data]
        axis.plot(x,[100*r["mean"] for r in data],marker="o")
        axis.fill_between(x,[100*r["lo"] for r in data],[100*r["hi"] for r in data],alpha=.22)
        axis.axhline(0,ls="--",color="gray")
        axis.set(xlabel=xlabel,ylabel="A2 improvement over B3 (%)")
    fig.tight_layout()
    fig.savefig(ROOT/"figures/sensitivity.pdf")
    fig.savefig(ROOT/"figures/sensitivity.png",dpi=180)


if __name__=="__main__":
    main()
