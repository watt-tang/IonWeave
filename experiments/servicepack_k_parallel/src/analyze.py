#!/usr/bin/env python3
"""Paired statistics and figures for ServicePack-K results."""
from __future__ import annotations
import csv, gzip, json, math, random, statistics
from collections import defaultdict
from pathlib import Path
import numpy as np

HERE=Path(__file__).resolve().parents[1]
RES=HERE/"results"
FIG=HERE/"figures"
BOOTSTRAP=4000
RNG_SEED=82513

def read_csv(path):
    with path.open(encoding="utf-8",newline="") as f:return list(csv.DictReader(f))

def write_csv(path,rows):
    rows=list(rows)
    if not rows:return
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def summarize_pairs(rows, base, test, group_fields=()):
    bycase=defaultdict(dict)
    meta={}
    for r in rows:
        key=(r["case"],int(r["k"]))
        bycase[key][r["method"]]=float(r["makespan_us"])
        meta[key]=r
    groups=defaultdict(list)
    for key,vals in bycase.items():
        if base not in vals or test not in vals:continue
        r=meta[key]
        g=tuple((x, r[x]) for x in ("k",)+tuple(group_fields))
        groups[g].append((r["seed"], (vals[base]-vals[test])/vals[base], vals[base]-vals[test], vals[base], vals[test]))
    output=[]
    for group,items in sorted(groups.items(),key=lambda x:str(x[0])):
        rel=[x[1] for x in items]; absolute=[x[2] for x in items]
        seed_to=defaultdict(list)
        for item in items:seed_to[item[0]].append(item[1])
        seeds=sorted(seed_to)
        boots=[]
        if seeds:
            seed_sums=np.asarray([sum(seed_to[s]) for s in seeds],dtype=float)
            seed_counts=np.asarray([len(seed_to[s]) for s in seeds],dtype=float)
            draws=np.random.default_rng(RNG_SEED).integers(0,len(seeds),size=(BOOTSTRAP,len(seeds)))
            boots=np.sort(seed_sums[draws].sum(axis=1)/seed_counts[draws].sum(axis=1))
        ci_lo=float(boots[int(.025*(len(boots)-1))]) if len(boots) else math.nan
        ci_hi=float(boots[int(.975*(len(boots)-1))]) if len(boots) else math.nan
        win=sum(x>0 for x in rel);loss=sum(x<0 for x in rel);tie=len(rel)-win-loss
        row={"base":base,"test":test,"queues":len(items),"seed_clusters":len(seeds),
            "mean_relative_improvement_percent":100*statistics.mean(rel),
            "median_relative_improvement_percent":100*statistics.median(rel),
            "bootstrap95_lo_percent":100*ci_lo,"bootstrap95_hi_percent":100*ci_hi,
            "mean_absolute_saving_us":statistics.mean(absolute),
            "median_absolute_saving_us":statistics.median(absolute),
            "wins":win,"ties":tie,"losses":loss}
        row.update(dict(group));output.append(row)
    return output

def main():
    FIG.mkdir(parents=True,exist_ok=True)
    e1=read_csv(RES/"e1_queue_metrics.csv")
    e2=read_csv(RES/"e2_queue_metrics.csv") if (RES/"e2_queue_metrics.csv").exists() else []
    pair_rows=[]
    if e1:
        pairs=[("B0_CircPack","B1_CircPack_OptTrap"),("B0_CircPack","B2b_GateLPT_Cutoff"),
               ("B0_CircPack","A1_FastF_NoRefine"),("B0_CircPack","A2_FastF_Full"),
               ("B1_CircPack_OptTrap","A1_FastF_NoRefine"),
               ("A1_FastF_NoRefine","A2_FastF_Full"),
               ("B2b_GateLPT_Cutoff","A2_FastF_Full")]
        for a,b in pairs:pair_rows.extend(summarize_pairs(e1,a,b,("n","profile")))
        for a,b in pairs:pair_rows.extend(summarize_pairs(e1,a,b,()))
        write_csv(RES/"e1_paired_comparisons.csv",pair_rows)
    if e2:
        pair_rows=[]
        pairs=[("B0-K","B1-K"),("B0-K","B2-K"),("B0-K","B3-K"),
               ("B0-K","A1-K"),("B0-K","A2-K"),("B1-K","A1-K"),
               ("B1-K","A2-K"),("A1-K","A2-K"),("B2-K","A2-K"),("B3-K","A2-K"),
               ("Legacy-Gate-LPT","A2-K"),("Legacy-Fast-F","A2-K")]
        for a,b in pairs:pair_rows.extend(summarize_pairs(e2,a,b,("n","profile")))
        for a,b in pairs:pair_rows.extend(summarize_pairs(e2,a,b,("n",)))
        for a,b in pairs:pair_rows.extend(summarize_pairs(e2,a,b,("profile",)))
        for a,b in pairs:pair_rows.extend(summarize_pairs(e2,a,b,()))
        write_csv(RES/"e2_paired_comparisons.csv",pair_rows)
        groups=defaultdict(list)
        for r in e2:groups[(r["k"],r["n"],r["profile"],r["method"])].append(float(r["algorithm_cpu_ms"]))
        cpu=[]
        for (k,n,p,m),v in sorted(groups.items()):
            cpu.append({"k":k,"n":n,"profile":p,"method":m,"queues":len(v),
                        "median_cpu_ms":statistics.median(v),"p95_cpu_ms":sorted(v)[math.ceil(.95*len(v))-1],
                        "mean_cpu_ms":statistics.mean(v)})
        write_csv(RES/"e2_cpu_summary.csv",cpu)
        aggregate=[]
        for (k,m),v in sorted(defaultdict(list, {key:[float(x["makespan_us"]) for x in e2 if int(x["k"])==key[0] and x["method"]==key[1]] for key in set((int(x["k"]),x["method"]) for x in e2)}).items()):
            aggregate.append({"k":k,"method":m,"queues":len(v),"mean_makespan_us":statistics.mean(v),
                              "median_makespan_us":statistics.median(v),"mean_slot_utilization_percent":statistics.mean(float(x["slot_utilization_percent"]) for x in e2 if int(x["k"])==k and x["method"]==m),
                              "mean_batch_count":statistics.mean(int(x["batch_count"]) for x in e2 if int(x["k"])==k and x["method"]==m)})
        write_csv(RES/"e2_method_summary.csv",aggregate)
        inter=defaultdict(list)
        for r in e2:
            if r.get("estimated_interleave_saving_us","")!="":
                inter[(r["k"],r["method"],r["n"],r["profile"])].append(
                    float(r["estimated_interleave_saving_us"]))
        inter_rows=[]
        for (k,m,n,p),v in sorted(inter.items()):
            inter_rows.append({"k":k,"method":m,"n":n,"profile":p,"queues":len(v),
                "mean_no_interleave_saving_us":statistics.mean(v),
                "median_no_interleave_saving_us":statistics.median(v),
                "positive_queues":sum(x>0 for x in v),"zero_queues":sum(x==0 for x in v),
                "negative_queues":sum(x<0 for x in v)})
        write_csv(RES/"e2_interleaving_summary.csv",inter_rows)
        batches=read_csv(RES/"e2_batch_records.csv")
        idle=defaultdict(lambda:defaultdict(int))
        for r in batches:
            payload=json.loads(r["idle_reason_slots_us_json"])
            for trap,reasons in payload.items():
                for reason,value in reasons.items():idle[(r["k"],r["method"])][reason]+=int(value)
        idle_rows=[]
        for (k,m),reasons in sorted(idle.items()):
            total=sum(reasons.values())
            row={"k":k,"method":m,"total_idle_slot_us":total}
            for reason,value in sorted(reasons.items()):
                row[f"{reason}_slot_us"]=value
                row[f"{reason}_percent"]=100*value/total if total else 0
            idle_rows.append(row)
        write_csv(RES/"e2_idle_reason_summary.csv",idle_rows)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.rcParams.update({"font.family":"serif","font.serif":["DejaVu Serif"],"font.size":9,
            "axes.titlesize":10,"axes.titleweight":"bold","axes.labelsize":9,
            "legend.fontsize":7.5,"legend.frameon":False,"figure.dpi":300,"savefig.dpi":300,
            "savefig.bbox":"tight","axes.spines.top":False,"axes.spines.right":False,
            "axes.grid":True,"grid.alpha":.18,"grid.linewidth":.5})
        palette={"B1_CircPack_OptTrap":"#0072B2","B2b_GateLPT_Cutoff":"#009E73",
                 "A1_FastF_NoRefine":"#D55E00","A2_FastF_Full":"#CC79A7"}
        if e1:
            fig,ax=plt.subplots(1,2,figsize=(7.0,3.0))
            e1_comps=read_csv(RES/"e1_paired_comparisons.csv")
            methods=[("B0_CircPack","B1_CircPack_OptTrap","OptTrap"),
                     ("B0_CircPack","B2b_GateLPT_Cutoff","Gate-LPT"),
                     ("B0_CircPack","A1_FastF_NoRefine","Fast-F-K NoRefine"),
                     ("B0_CircPack","A2_FastF_Full","Fast-F-K Full")]
            for base,test,label in methods:
                vals=[];los=[];his=[]
                for k in (1,2,3,4):
                    row=next(x for x in e1_comps if x["base"]==base and x["test"]==test and x["k"]==str(k) and x["n"]=="" and x["profile"]=="")
                    vals.append(float(row["mean_relative_improvement_percent"]))
                    los.append(vals[-1]-float(row["bootstrap95_lo_percent"]))
                    his.append(float(row["bootstrap95_hi_percent"])-vals[-1])
                ax[0].errorbar((1,2,3,4),vals,yerr=[los,his],marker="o",capsize=2,
                    linewidth=1.5,label=label,color=palette[test])
            ax[0].axhline(0,color="#555555",lw=.8);ax[0].set(xlabel="K slots per Trap (abstract)",ylabel="Paired makespan improvement vs CircPack (%)",title="Frozen schedules: impact of raising K")
            ax[0].legend(ncol=2,loc="best")
            for k in (1,2,3,4):
                rs=[r for r in e1 if int(r["k"])==k and r["method"]=="A2_FastF_Full"]
                if rs:
                    b0={r["case"]:float(r["makespan_us"]) for r in e1 if int(r["k"])==k and r["method"]=="B0_CircPack"}
                    for p,marker in (("uniform","o"),("homogeneous","s"),("heterogeneous","^") ,("paper_small","D")):
                        vv=[100*(1-float(r["makespan_us"])/b0[r["case"]]) for r in rs if r["profile"]==p]
                        if vv:ax[1].scatter([k]*len(vv),vv,alpha=.32,s=11,marker=marker,label=p if k==1 else None)
            ax[1].axhline(0,color="#555555",lw=.8);ax[1].set(xlabel="K slots per Trap",ylabel="Fast-F improvement vs CircPack (%)",title="Queue-level outcomes by workload profile")
            ax[1].legend(ncol=1,loc="best");fig.tight_layout()
            fig.savefig(FIG/"e1_frozen_sensitivity.pdf");fig.savefig(FIG/"e1_frozen_sensitivity.png",dpi=300);plt.close(fig)
        if e2:
            methods=["B0-K","B1-K","B2-K","B3-K","A1-K","A2-K"]
            ks=[k for k in (1,2,3,4) if any(int(r["k"])==k for r in e2)]
            fig,axes=plt.subplots(1,len(ks),figsize=(3.2*len(ks),3.1),squeeze=False)
            for ax,k in zip(axes[0],ks):
                base={r["case"]:float(r["makespan_us"]) for r in e2 if int(r["k"])==k and r["method"]=="B0-K"}
                for i,m in enumerate(methods):
                    vals=[float(r["makespan_us"])/base[r["case"]] for r in e2 if int(r["k"])==k and r["method"]==m and r["case"] in base]
                    if vals:ax.boxplot(vals,positions=[i],widths=.55)
                ax.axhline(1,color="black",lw=.8);ax.set_xticks(range(len(methods)),methods,rotation=55,ha="right");ax.set_title(f"K={k}");ax.set_ylabel("Makespan / CircPack")
            fig.tight_layout();fig.savefig(FIG/"e2_method_boxplots.pdf");fig.savefig(FIG/"e2_method_boxplots.png",dpi=300);plt.close(fig)
            idle_rows=read_csv(RES/"e2_idle_reason_summary.csv")
            fig,axes=plt.subplots(1,3,figsize=(10.2,3.5),sharey=True)
            reason_colors={"dependency_wait":"#D55E00","no_remaining_trap_work":"#0072B2","ion_conflict":"#CC79A7"}
            display_methods=["B0-K","B1-K","B2-K","B3-K","A1-K","A2-K"]
            for ax,k in zip(axes,(2,3,4)):
                selected=[next(r for r in idle_rows if int(r["k"])==k and r["method"]==m) for m in display_methods]
                left=np.zeros(len(selected))
                for reason in ("dependency_wait","no_remaining_trap_work","ion_conflict"):
                    vals=np.array([float(r.get(f"{reason}_percent",0)) for r in selected])
                    ax.barh(np.arange(len(selected)),vals,left=left,label=reason.replace("_"," "),
                            color=reason_colors[reason],height=.72)
                    left+=vals
                ax.set_title(f"K={k}");ax.set_xlabel("idle slot time (%)");ax.set_xlim(0,100)
                ax.set_yticks(np.arange(len(selected)),display_methods)
                ax.invert_yaxis()
            fig.suptitle("Why K execution slots are idle (80 frozen queues)")
            handles,labels=axes[0].get_legend_handles_labels()
            fig.legend(handles,labels,loc="upper center",bbox_to_anchor=(.5,.92),ncol=3,fontsize=8)
            fig.tight_layout(rect=[0,0,1,.84]);fig.savefig(FIG/"e2_idle_reasons.pdf");fig.savefig(FIG/"e2_idle_reasons.png",dpi=300);plt.close(fig)
            # Paired joint-choice gain over a fixed-batch K-aware assignment.
            fig,ax=plt.subplots(figsize=(5.5,3.2))
            for i,k in enumerate(ks):
                base={r["case"]:float(r["makespan_us"]) for r in e2 if int(r["k"])==k and r["method"]=="B1-K"}
                vals=[100*(1-float(r["makespan_us"])/base[r["case"]]) for r in e2
                      if int(r["k"])==k and r["method"]=="A1-K" and r["case"] in base]
                if vals:ax.boxplot(vals,positions=[i],widths=.55,patch_artist=True,
                    boxprops={"facecolor":"#56B4E9","alpha":.55},medianprops={"color":"#222222"})
            ax.axhline(0,color="#555555",lw=.8);ax.set_xticks(range(len(ks)),[f"K={k}" for k in ks]);ax.set_ylabel("A1-K improvement over B1-K (%)");ax.set_title("Joint batch selection beyond fixed-batch assignment")
            fig.tight_layout();fig.savefig(FIG/"e2_joint_choice_gain.pdf");fig.savefig(FIG/"e2_joint_choice_gain.png",dpi=300);plt.close(fig)
            # Actual first-case gate-level trace, shown only as an illustrative instance.
            trace_path=RES/"e2_event_traces_sample.csv.gz"
            if trace_path.exists():
                with gzip.open(trace_path,"rt",encoding="utf-8",newline="") as f:tr=list(csv.DictReader(f))
                case=next((r["case"] for r in tr if int(r["k"])==2 and r["method"] in ("B0-K","A2-K")),None)
                if case:
                    fig,axes=plt.subplots(2,1,figsize=(7.5,5.8),sharex=True)
                    selected=[r for r in tr if r["case"]==case and int(r["k"])==2
                              and r["method"] in ("B0-K","A2-K") and int(r["batch"])==0]
                    tenants=sorted(set(r["tenant"] for r in selected))
                    cmap=plt.get_cmap("tab20")
                    colors={t:cmap(i%20) for i,t in enumerate(tenants)}
                    for ax,m in zip(axes,("B0-K","A2-K")):
                        vals=[r for r in tr if r["case"]==case and r["method"]==m and int(r["k"])==2 and int(r["batch"])==0]
                        lane_end={0:[0,0],1:[0,0]}
                        for r in sorted(vals,key=lambda x:(int(x["start_us"]),x["event_id"])):
                            trap=int(r["trap"]);start=int(r["start_us"])
                            lane=min(range(2),key=lambda i:lane_end[trap][i])
                            if lane_end[trap][lane]>start:raise AssertionError("trace exceeds K=2 slot capacity")
                            lane_end[trap][lane]=int(r["end_us"])
                            lane=trap*2+lane
                            dur=int(r["end_us"])-start
                            ax.barh(lane,dur,left=start,height=.72,color=colors[r["tenant"]],edgecolor="white",linewidth=.2)
                        ax.set_yticks([0,1,2,3],["T0 slot 0","T0 slot 1","T1 slot 0","T1 slot 1"]);ax.set_title(m)
                    fig.suptitle(f"Illustrative real frozen workload: {case}, Batch 0")
                    from matplotlib.patches import Patch
                    handles=[Patch(facecolor=colors[t],label=t.rsplit("_c",1)[-1]) for t in tenants]
                    if handles:fig.legend(handles=handles,loc="upper center",ncol=4,
                                          bbox_to_anchor=(.5,.93),title="tenant ID suffix")
                    fig.supxlabel("time (μs; CX-only ListScheduler(K=2))",y=.035)
                    fig.tight_layout(rect=[0,.08,1,.82]);fig.savefig(FIG/"representative_gantt.pdf");fig.savefig(FIG/"representative_gantt.png",dpi=300);plt.close(fig)
    except ImportError as exc:
        (RES/"plot_status.txt").write_text(f"matplotlib unavailable: {exc}\n",encoding="utf-8")
    summary={"e1_rows":len(e1),"e2_rows":len(e2),"bootstrap_replicates":BOOTSTRAP,
             "bootstrap_seed":RNG_SEED,"e1_comparison_rows":len(read_csv(RES/"e1_paired_comparisons.csv")) if (RES/"e1_paired_comparisons.csv").exists() else 0,
             "e2_comparison_rows":len(read_csv(RES/"e2_paired_comparisons.csv")) if (RES/"e2_paired_comparisons.csv").exists() else 0}
    (RES/"analysis_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))

if __name__=="__main__":main()
