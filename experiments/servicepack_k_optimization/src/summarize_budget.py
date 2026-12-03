"""Summarize complete paired budget runs and render the CPU quality curve."""
import statistics
from analyze_optimization import R, F, read, write, mean_ci_cluster


def main():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import sys
    prefix = "strict_" if "--strict" in sys.argv else ""
    rows = read(R / (prefix + "anytime_stratified.csv"))
    lookup = {(r["case"], r["repeat"], r["unit"], r["limit"], r["method"]): r
              for r in rows}
    comparisons = []
    for (case, repeat, unit, limit, method), r in lookup.items():
        if method != "A2":
            continue
        for baseline in ("B3", "B3-Multistart", "A1"):
            other = lookup.get((case, repeat, unit, limit, baseline))
            if not other:
                continue
            b, a = int(other["makespan_us"]), int(r["makespan_us"])
            comparisons.append(dict(case=case, seed=r["seed"], repeat=repeat,
                                    baseline=baseline, unit=unit, limit=limit,
                                    improvement=(b-a)/b, saving_us=b-a))
    write(R / (prefix + "equal_budget_comparisons.csv"), comparisons)
    summary = []
    for key in sorted({(r["baseline"],r["unit"],float(r["limit"])) for r in comparisons}):
        baseline, unit, limit = key
        matched = [r for r in comparisons if (r["baseline"],r["unit"],float(r["limit"]))==key]
        stats = mean_ci_cluster(matched, "improvement", "seed")
        summary.append(dict(baseline=baseline, unit=unit, limit=limit, **stats))
    write(R / (prefix + "equal_budget_summary.csv"), summary)
    fig, ax = plt.subplots(figsize=(6.4, 4))
    for method in ("B3", "B3-Multistart", "A1", "A2"):
        x,y = [],[]
        for limit in sorted({float(r["limit"]) for r in rows if r["unit"]=="cpu"}):
            group = [r for r in rows if r["method"]==method and r["unit"]=="cpu"
                     and float(r["limit"])==limit]
            if group:
                x.append(statistics.median(float(r["cpu_s"]) for r in group))
                y.append(statistics.mean(int(r["makespan_us"])/int(r["initial_us"]) for r in group))
        ax.plot(x,y,marker="o",label=method)
    ax.set(xscale="log", xlabel="Median CPU time (s)", ylabel="Mean makespan / initial makespan")
    ax.legend()
    fig.tight_layout()
    fig.savefig(F / (prefix + "anytime_quality.png"), dpi=220)


if __name__=="__main__":
    main()
