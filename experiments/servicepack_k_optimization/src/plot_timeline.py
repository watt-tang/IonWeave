"""Plot an actual saved CX event timeline from a frozen experiment."""
import csv
import gzip
from collections import defaultdict
from analyze_optimization import F, R


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    case = "holdout_s70001_n20_uniform"
    with gzip.open(R / "interleaving_sample_events.csv.gz", "rt") as file:
        rows = [r for r in csv.DictReader(file) if r["case"] == case and r["k"] == "2"]
    if not rows:
        raise ValueError("Expected frozen trace is missing")
    tenants = sorted({r["tenant"] for r in rows})
    color = {tenant: plt.get_cmap("tab20")(i % 20) for i, tenant in enumerate(tenants)}
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(8, 3.6))
    for axis, method in zip(axes, ("B3-K", "A2-K")):
        events = [r for r in rows if r["method"] == method and r["batch"] == "0"]
        slots = defaultdict(lambda: [0, 0])
        for event in sorted(events, key=lambda r:(int(r["start_us"]),r["event_id"])):
            t = int(event["trap"])
            start, end = int(event["start_us"]), int(event["end_us"])
            slot = next(i for i, finish in enumerate(slots[t]) if finish <= start)
            slots[t][slot] = end
            axis.broken_barh([(start/1000,(end-start)/1000)],
                             (t*2+slot-0.4,0.8), facecolors=color[event["tenant"]])
        axis.set(yticks=range(4), yticklabels=["T0: 1","T0: 2","T1: 1","T1: 2"],
                 title=method)
    axes[-1].set_xlabel("Time (ms), legacy evaluator")
    fig.tight_layout()
    fig.savefig(F / "frozen_cx_timeline.png", dpi=220)


if __name__ == "__main__":
    main()
