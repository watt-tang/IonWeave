"""Print the main reported aggregates directly from raw result tables."""
import csv
import statistics
from evaluate import RESULTS


def read(name):
    with (RESULTS/name).open() as f:
        return list(csv.DictReader(f))


def main():
    summary=read("timing_sensitivity.csv")
    for r in summary:
        if r["group"]!="all":
            continue
        pair=f'{r["baseline"]}->{r["proposed"]}'
        if pair!="B3->A2" and not (r["timing"]=="MQT-Normalized" and r["h"]=="0"):
            continue
        if r["h"]!="0" and not (r["timing"]=="MQT-Normalized" and r["resource"]=="shared"):
            continue
        print(pair,r["timing"],r["ratio"],r["resource"],r["h"],r["count"],
              *(f'{100*float(r[key]):.2f}' for key in ("mean","median","lo","hi")),
              "/".join(r[k] for k in ("wins","ties","losses")))
    rows=read("frozen_fullgate_metrics.csv")
    for method in ("B3","A2"):
        take=[r for r in rows if r["method"]==method and r["profile_time"]=="MQT-Normalized" and r["resource"]=="shared"]
        print(method,{k:round(statistics.mean(float(r[k]) for r in take),3)
                      for k in ("batches","gate_time","work_1q","work_2q","critical_path","waiting_sum")})
    thresholds=[r for r in read("batch_break_even.csv") if r["timing"]=="MQT-Normalized" and r["resource"]=="shared"]
    for sign in (-1,0,1):
        take=[r for r in thresholds if (int(r["delta_n"])>0)-(int(r["delta_n"])<0)==sign]
        roots=[float(r["threshold_h_over_tau2"]) for r in take if r["nonnegative_crossing"]=="True"]
        print("thresholds",sign,len(take),len(roots),sorted(roots))


if __name__=="__main__":
    main()
