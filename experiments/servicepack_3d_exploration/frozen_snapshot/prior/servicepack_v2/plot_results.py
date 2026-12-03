#!/usr/bin/env python3
"""Produce CircPack-centred ServicePack v2 evaluation figures."""
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt

HERE=Path(__file__).resolve().parent
OUT=HERE/"results"
FIG=OUT/"figures"
FIG.mkdir(parents=True,exist_ok=True)


def load(name):
    with (OUT/name).open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def mean_ci(vals):
    m=statistics.mean(vals)
    if len(vals)<2:return m,m,m
    h=1.96*statistics.stdev(vals)/math.sqrt(len(vals))
    return m,m-h,m+h


def paired_map(filename,metric="total_cost_us"):
    out=defaultdict(dict)
    for r in load(filename):
        if not r.get(metric):continue
        out[r["case"]][r["method"]]=float(r[metric])
    return out


def improvement_plot():
    by=paired_map("primary_results.csv")
    profiles=("uniform","homogeneous","heterogeneous")
    x=(20,50,100,200)
    fig,axs=plt.subplots(1,2,figsize=(10,4.4),layout="constrained")
    # Main paper-style scale result: paired F relative to local CircPack.
    ax=axs[0]
    for profile in profiles:
        series=[]
        for n in x:
            vals=[]
            for case,d in by.items():
                if f"_n{n}_{profile}" in case and "A_original_circpack" in d and "F_batch_local_search" in d:
                    vals.append(100*(d["A_original_circpack"]-d["F_batch_local_search"])/d["A_original_circpack"])
            series.append(mean_ci(vals))
        ax.plot(x,[z[0] for z in series],marker="o",label=profile)
        ax.fill_between(x,[z[1] for z in series],[z[2] for z in series],alpha=.14)
    ax.axhline(0,color="black",lw=.8)
    ax.set_xticks(x);ax.set_xlabel("Tenant count N (30 paired seeds each)")
    ax.set_ylabel("Makespan improvement over local CircPack (%)")
    ax.set_title("ServicePack F vs. CircPack")
    ax.grid(alpha=.25);ax.legend(title="Workload profile",fontsize=8)
    # Same inputs, compare the reported proposal to strongest simple baseline.
    ax=axs[1]
    series=[]
    for n in x:
        vals=[]
        for case,d in by.items():
            if f"_n{n}_" in case and "B_gate_lpt" in d and "F_batch_local_search" in d:
                vals.append(100*(d["B_gate_lpt"]-d["F_batch_local_search"])/d["B_gate_lpt"])
        series.append(mean_ci(vals))
    ax.plot(x,[z[0] for z in series],marker="o",color="#b44",label="F vs LPT")
    ax.fill_between(x,[z[1] for z in series],[z[2] for z in series],color="#b44",alpha=.15)
    ax.axhline(0,color="black",lw=.8);ax.set_xticks(x)
    ax.set_xlabel("Tenant count N (90 paired queues)")
    ax.set_ylabel("Makespan improvement over LPT (%)")
    ax.set_title("Compared with auxiliary LPT baseline")
    ax.grid(alpha=.25)
    fig.savefig(FIG/"circpack_speedup_by_scale.png",dpi=180)
    plt.close(fig)


def paper_pool_plot():
    by=paired_map("paper_table_comparison.csv")
    ns=(20,100,150,200);vals=[]
    for n in ns:
        gs=[]
        for case,d in by.items():
            if case.rsplit("_n",1)[-1]==str(n) and "A_original_circpack" in d and "F_batch_local_search" in d:
                gs.append(100*(d["A_original_circpack"]-d["F_batch_local_search"])/d["A_original_circpack"])
        vals.append(mean_ci(gs))
    fig,ax=plt.subplots(figsize=(7.3,4.3),layout="constrained")
    ax.errorbar(ns,[v[0] for v in vals],yerr=[[v[0]-v[1] for v in vals],[v[2]-v[0] for v in vals]],
        marker="o",capsize=4,color="#247a67")
    ax.axhline(0,color="black",lw=.8);ax.set_xticks(ns)
    ax.set_xlabel("N (published queue sizes)")
    ax.set_ylabel("Makespan improvement over local CircPack (%)")
    ax.set_title("Paired queues sampled from the eight small paper benchmarks")
    ax.grid(alpha=.25)
    fig.savefig(FIG/"paper_benchmark_pool_gain.png",dpi=180)
    plt.close(fig)


def alpha_plot():
    files=(("alpha_overshoot_sweep.csv","Original whole-circuit crossing"),
           ("alpha_strict_cap_sweep.csv","Strict alpha cap"))
    fig,axs=plt.subplots(1,2,figsize=(10.2,4.3),layout="constrained",sharey=True)
    for ax,(filename,title) in zip(axs,files):
        rows=[r for r in load(filename) if r.get("total_cost_us") and r["method"] in
              ("A_original_circpack","A_circpack_strict_cap","F_batch_local_search","F_batch_local_search_strict")]
        by=defaultdict(dict)
        for r in rows:by[(r["case"],int(r["n"]),int(r["alpha"]))][r["method"]]=float(r["total_cost_us"])
        for n in (20,50,100,200):
            points=[]
            for alpha in (80,170,250):
                gs=[]
                for (case,nn,a),d in by.items():
                    if nn!=n or a!=alpha:continue
                    aa=next((v for k,v in d.items() if k.startswith("A_")),None)
                    ff=next((v for k,v in d.items() if k.startswith("F_")),None)
                    if aa and ff:gs.append(100*(aa-ff)/aa)
                points.append(mean_ci(gs)[0] if gs else float("nan"))
            ax.plot((80,170,250),points,marker="o",label=f"N={n}")
        ax.axhline(0,color="black",lw=.8);ax.set_xticks((80,170,250))
        ax.set_xlabel("Alpha (two-qubit gates)");ax.set_title(title);ax.grid(alpha=.25)
    axs[0].set_ylabel("F improvement over CircPack (%)")
    axs[1].legend(fontsize=8,ncol=2)
    fig.suptitle("Alpha sensitivity; the two cutoff semantics are separate")
    fig.savefig(FIG/"alpha_sensitivity.png",dpi=180)
    plt.close(fig)


def overhead_plot():
    by=defaultdict(dict)
    for r in load("overhead_sweep.csv"):
        by[(r["case"],int(r["overhead_us"]))][r["method"]]=float(r["total_cost_us"])
    fig,ax=plt.subplots(figsize=(7.8,4.4),layout="constrained")
    for n in (20,100,200):
        points=[]
        for h in (0,100,500,1000,5000,10000):
            vals=[]
            for (case,hh),d in by.items():
                if hh==h and f"_n{n}_" in case and "A_original_circpack" in d and "F_batch_local_search" in d:
                    vals.append(100*(d["A_original_circpack"]-d["F_batch_local_search"])/d["A_original_circpack"])
            points.append(mean_ci(vals)[0] if vals else float("nan"))
        ax.plot((0,100,500,1000,5000,10000),points,marker="o",label=f"N={n}")
    ax.axhline(0,color="black",lw=.8);ax.set_xscale("symlog",linthresh=100)
    ax.set_xlim(0,11000);ax.set_xticks((0,100,500,1000,5000,10000))
    ax.set_xlabel("Per-batch sensitivity overhead (us; not calibrated)")
    ax.set_ylabel("F improvement over CircPack makespan (%)")
    ax.set_title("Net ServicePack gain under batch overhead")
    ax.grid(alpha=.25);ax.legend()
    fig.savefig(FIG/"batch_overhead_vs_circpack.png",dpi=180)
    plt.close(fig)


def ablation_plot():
    by=paired_map("primary_results.csv")
    methods=("B_gate_lpt","C_best_fit_decreasing","P2_original_v1","D_batch_cost_p2",
             "I_adaptive_p2","E_joint_beam","F_batch_local_search","H_adaptive_joint")
    labels=("LPT","BFD","P2","Batch cost","Adaptive","Beam","F local search","Portfolio")
    gains=[];cpus=[]
    primary={r["case"]:r for r in load("primary_results.csv") if r["case"].startswith("holdout_")}
    raw=load("primary_results.csv")
    cpu=defaultdict(list)
    for r in raw:
        if r["case"].startswith("holdout_"):cpu[r["method"]].append(float(r["algorithm_cpu_s"]))
    for m in methods:
        v=[]
        for d in by.values():
            if "A_original_circpack" in d and m in d:
                v.append(100*(d["A_original_circpack"]-d[m])/d["A_original_circpack"])
        gains.append(statistics.mean(v) if v else 0)
        cpus.append(statistics.mean(cpu[m]) if cpu[m] else 0)
    fig,axs=plt.subplots(1,2,figsize=(10.5,4.4),layout="constrained")
    axs[0].bar(labels,gains,color=["#bbb","#bbb","#aaa","#999","#888","#777","#247a67","#aaa"])
    axs[0].axhline(0,color="black",lw=.8);axs[0].set_ylabel("Improvement over CircPack (%)")
    axs[0].set_title("Method and mechanism comparison");axs[0].tick_params(axis="x",rotation=30,labelsize=8)
    axs[1].bar(labels,cpus,color="#6087a7");axs[1].set_yscale("log")
    axs[1].set_ylabel("Mean scheduler CPU time (s, log scale)")
    axs[1].set_title("Scheduler overhead");axs[1].tick_params(axis="x",rotation=30,labelsize=8)
    fig.savefig(FIG/"mechanisms_and_cpu.png",dpi=180)
    plt.close(fig)


def exact_gap_plot():
    rows=[r for r in load("joint_exact_comparison.csv") if r.get("valid")=="True" and
          int(r["alpha"])==170 and int(r["overhead_us"])==0 and r["alpha_mode"]=="overshoot_crossing"]
    by=defaultdict(list)
    for r in rows:
        if r["method"] in ("A_original_circpack","B_gate_lpt","P2_original_v1","F_batch_local_search"):
            by[r["method"]].append(float(r["gap_to_joint_exact_percent"]))
    order=("A_original_circpack","B_gate_lpt","P2_original_v1","F_batch_local_search")
    labels=("CircPack","LPT","P2","ServicePack F")
    data=[by[m] for m in order if by[m]];labs=[labels[i] for i,m in enumerate(order) if by[m]]
    fig,ax=plt.subplots(figsize=(7.6,4.2),layout="constrained")
    ax.boxplot(data,labels=labs,showfliers=False)
    ax.set_ylabel("Gap to joint exact optimum (%)")
    ax.set_title("N=8: joint batch partition and Trap assignment oracle")
    ax.grid(axis="y",alpha=.25)
    fig.savefig(FIG/"joint_exact_gap.png",dpi=180)
    plt.close(fig)


if __name__=="__main__":
    improvement_plot();paper_pool_plot();alpha_plot();overhead_plot();ablation_plot();exact_gap_plot()
