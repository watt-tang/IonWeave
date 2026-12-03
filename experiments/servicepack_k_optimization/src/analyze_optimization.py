#!/usr/bin/env python3
"""Recompute paired stats and plots from the optimization experiment CSVs."""
from __future__ import annotations
import csv,json,math,random,statistics
from collections import defaultdict
from pathlib import Path
HERE=Path(__file__).resolve().parents[1];KDIR=HERE.parents[1]/"experiments/servicepack_k_parallel";R=HERE/"results";F=HERE/"figures"
F.mkdir(exist_ok=True)

def read(path):
    with path.open(newline="",encoding="utf-8") as f:return list(csv.DictReader(f))
def write(path,rows):
    with path.open("w",newline="",encoding="utf-8") as f:
        if rows:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def mean_ci_cluster(rows,value,seed,boots=4000,seed0=82513):
    clusters=defaultdict(list)
    for r in rows:clusters[str(r[seed])].append(float(r[value]))
    keys=sorted(clusters);flat=[v for vs in clusters.values() for v in vs]
    if not flat:return {"n":0,"mean":None,"median":None,"ci95":[None,None],"clusters":0}
    rng=random.Random(seed0);samples=[]
    for _ in range(boots):
        draw=[rng.choice(keys) for _ in keys]
        vals=[v for key in draw for v in clusters[key]]
        samples.append(statistics.mean(vals))
    samples.sort();return {"n":len(flat),"clusters":len(keys),"mean":statistics.mean(flat),"median":statistics.median(flat),
        "ci95":[samples[int(.025*boots)],samples[min(boots-1,int(.975*boots))]],
        "wins":sum(v>0 for v in flat),"ties":sum(v==0 for v in flat),"losses":sum(v<0 for v in flat)}
def pearson(x,y):
    mx=statistics.mean(x);my=statistics.mean(y);sx=sum((v-mx)**2 for v in x);sy=sum((v-my)**2 for v in y)
    return sum((a-mx)*(b-my) for a,b in zip(x,y))/math.sqrt(sx*sy) if sx and sy else None
def ranks(values):
    order=sorted(range(len(values)),key=lambda i:values[i]);out=[0.]*len(values);i=0
    while i<len(order):
        j=i+1
        while j<len(order) and values[order[j]]==values[order[i]]:j+=1
        rank=(i+1+j)/2
        for pos in order[i:j]:out[pos]=rank
        i=j
    return out
def regress(rows):
    import numpy as np
    # Outcome is pair-level actual shared-time advantage; predictors are complementarity
    # plus predeclared differences in critical depth, width, tenant count and ion reuse.
    names=["complementarity_diff_us","max_cx_depth_diff_us","tenant_width_sum_diff","reused_ion_count_diff","imbalance_abs_diff"]
    X=np.asarray([[1.]+[float(r[n]) for n in names] for r in rows],float)
    y=np.asarray([float(r["shared_makespan_improvement_us"]) for r in rows],float)
    beta=np.linalg.lstsq(X,y,rcond=None)[0]
    clusters=defaultdict(list)
    case_seed={r["case"]:int(r["case"].rsplit("_s",1)[1].split("_")[0]) for r in rows}
    for r in rows:clusters[case_seed[r["case"]]].append(r)
    rng=random.Random(57331);boot=[];keys=list(clusters)
    for _ in range(1000):
        draw=[rng.choice(keys) for _ in keys];bs=[r for s in draw for r in clusters[s]]
        xb=np.asarray([[1.]+[float(r[n]) for n in names] for r in bs],float);yb=np.asarray([float(r["shared_makespan_improvement_us"]) for r in bs],float)
        try:boot.append(np.linalg.lstsq(xb,yb,rcond=None)[0])
        except Exception:pass
    arr=np.asarray(boot)
    return {"predictors":names,"coefficients":{name:float(beta[i+1]) for i,name in enumerate(names)},
        "complementarity_coefficient_ci95":[float(np.quantile(arr[:,1],.025)),float(np.quantile(arr[:,1],.975))] if len(arr) else None,
        "n_pairs":len(rows),"clusters":len(keys),"interpretation":"observational association; not causal"}

def main():
    e2=read(KDIR/"results/e2_queue_metrics.csv")
    # Pair A2 against B3 per queue/K.
    idx={(r["case"],int(r["k"]),r["method"]):r for r in e2}
    paired=[]
    for (case,k,method),a in idx.items():
        if method!="A2-K" or (case,k,"B3-K") not in idx:continue
        b=idx[(case,k,"B3-K")];base=float(b["makespan_us"]);prop=float(a["makespan_us"])
        paired.append({"case":case,"seed":a["seed"],"n":a["n"],"profile":a["profile"],"k":k,"baseline_us":base,"proposed_us":prop,
            "relative_improvement":(base-prop)/base,"absolute_improvement_us":base-prop,
            "cpu_a2_ms":float(a["algorithm_cpu_ms"]),"cpu_b3_ms":float(b["algorithm_cpu_ms"])})
    write(R/"a2_vs_b3_paired_recomputed.csv",paired)
    overall={}
    for k in sorted({r["k"] for r in paired}):
        rr=[r for r in paired if r["k"]==k];overall[str(k)]=mean_ci_cluster(rr,"relative_improvement","seed")|{
            "mean_absolute_saving_us":statistics.mean(r["absolute_improvement_us"] for r in rr),
            "median_a2_cpu_ms":statistics.median(r["cpu_a2_ms"] for r in rr),"median_b3_cpu_ms":statistics.median(r["cpu_b3_ms"] for r in rr)}
    grouped={}
    for key in sorted({(r["k"],int(r["n"]),r["profile"]) for r in paired}):
        k,n,p=key;rr=[r for r in paired if r["k"]==k and int(r["n"])==n and r["profile"]==p]
        grouped[f"K{k}_N{n}_{p}"]=mean_ci_cluster(rr,"relative_improvement","seed")
    m1=read(R/"interleaving_paired.csv");m1_summary={}
    for k in sorted({int(r["k"]) for r in m1}):
        rr=[r for r in m1 if int(r["k"])==k]
        for field,label in (("difference_a2_minus_b3_us","A2 minus B3 interleave saving"),("a2_interleave_saving_us","A2 interleave saving"),("b3_interleave_saving_us","B3 interleave saving")):
            # seed cluster from case identifier
            for row in rr:row["seed"]=int(row["case"].rsplit("_s",1)[1].split("_")[0])
            m1_summary.setdefault(str(k),{})[label]=mean_ci_cluster(rr,field,"seed")
    matches=read(R/"matched_batch_compositions.csv")
    for r in matches:r["seed"]=int(r["case"].rsplit("_s",1)[1].split("_")[0])
    m2={"matched_pairs":len(matches),"matches_per_k":{},
        "complementarity_diff_us":{},"shared_makespan_improvement_us":{},"regression":regress(matches) if len(matches)>20 else None}
    for k in sorted({int(r["k"]) for r in matches}):
        rr=[r for r in matches if int(r["k"])==k];m2["matches_per_k"][str(k)]=len(rr)
        m2["complementarity_diff_us"][str(k)]=mean_ci_cluster(rr,"complementarity_diff_us","seed")
        m2["shared_makespan_improvement_us"][str(k)]=mean_ci_cluster(rr,"shared_makespan_improvement_us","seed")
    dif=[float(r["complementarity_diff_us"]) for r in matches];out=[float(r["shared_makespan_improvement_us"]) for r in matches]
    m2["pearson_complementarity_vs_shared_improvement"]=pearson(dif,out) if dif else None
    m2["spearman_complementarity_vs_shared_improvement"]=pearson(ranks(dif),ranks(out)) if dif else None
    m3rows=read(R/"dag_ablation_k2_all80.csv") if (R/"dag_ablation_k2_all80.csv").exists() else []
    m3summary={"rows":len(m3rows),"dagaware_signature_matches_production_a1":len(m3rows)==240}
    m3idx={(r["case"],r["mode"]):r for r in m3rows}
    m3paired=[]
    for case in sorted({r["case"] for r in m3rows}):
        for mode in ("workload","cpbound"):
            if (case,mode) in m3idx and (case,"dag") in m3idx:
                b=m3idx[(case,mode)];p=m3idx[(case,"dag")];base=float(b["makespan_us"]);prop=float(p["makespan_us"])
                m3paired.append({"case":case,"seed":b["seed"],"n":b["n"],"profile":b["profile"],"control":mode,
                    "dag_improvement":(base-prop)/base,"absolute_improvement_us":base-prop,
                    "control_cpu_s":float(b["cpu_s"]),"dag_cpu_s":float(p["cpu_s"]),
                    "control_calls":int(b["oracle_calls"]),"dag_calls":int(p["oracle_calls"])})
    m3summary["DAG_vs_controls"]={}
    for mode in ("workload","cpbound"):
        rr=[r for r in m3paired if r["control"]==mode]
        m3summary["DAG_vs_controls"][mode]=mean_ci_cluster(rr,"dag_improvement","seed")
        m3summary["DAG_vs_controls"][mode]["median_control_cpu_s"]=statistics.median(r["control_cpu_s"] for r in rr) if rr else None
        m3summary["DAG_vs_controls"][mode]["median_dag_cpu_s"]=statistics.median(r["dag_cpu_s"] for r in rr) if rr else None
        m3summary["DAG_vs_controls"][mode]["median_control_calls"]=statistics.median(r["control_calls"] for r in rr) if rr else None
        m3summary["DAG_vs_controls"][mode]["median_dag_calls"]=statistics.median(r["dag_calls"] for r in rr) if rr else None
    write(R/"dag_ablation_paired.csv",m3paired)
    cpu=read(R/"kernel_benchmark_k2.csv");cpu_summary={}
    for n in sorted({int(r["n"]) for r in cpu}):
        cpu_summary[str(n)]={}
        for method in ("A2-K","B3-K"):
            vals={kern:sorted(float(r["cpu_process_s"]) for r in cpu if int(r["n"])==n and r["method"]==method and r["kernel"]==kern) for kern in ("reference","compact","numba")}
            cpu_summary[str(n)][method]={"median_s":{ker:statistics.median(v) for ker,v in vals.items()},"max_s":{ker:max(v) for ker,v in vals.items()},
                "numba_speedup_vs_reference":statistics.median(vals["reference"])/statistics.median(vals["numba"]),
                "quality_signature_equal":all(r["signature_equal"]=="True" for r in cpu if int(r["n"])==n and r["method"]==method)}
    summary={"a2_vs_b3":overall,"by_n_profile":grouped,"m1_interleaving":m1_summary,"m2_matched":m2,"m3_dag_ablation":m3summary,"cpu_kernel_benchmark":cpu_summary,
        "sampling":"80 frozen E2 queues; 5 seed clusters per stratum; cluster bootstrap uses seed parsed from frozen case ID; 4000 reps for paired means"}
    (R/"optimization_analysis_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    make_figures(paired,m1,matches,cpu,m3paired)
    print(json.dumps({"paired_rows":len(paired),"m1_rows":len(m1),"m2_matches":len(matches),"summary":str(R/"optimization_analysis_summary.json"),"figures":str(F)},indent=2))

def make_figures(paired,m1,matches,cpu,m3paired):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    # M1 interleaving loss/savings
    fig,ax=plt.subplots(figsize=(7,4))
    ks=sorted({int(r["k"]) for r in m1});data=[];labels=[]
    for k in ks:
        for method,field in (("B3","b3_interleave_saving_us"),("A2","a2_interleave_saving_us")):
            data.append([float(r[field])/1000 for r in m1 if int(r["k"])==k]);labels.append(f"K={k}\n{method}")
    ax.boxplot(data,labels=labels,showfliers=False);ax.set_ylabel("Interleaving benefit (ms per queue)");ax.set_title("Same placement: allowing legal cross-tenant gate interleaving")
    fig.tight_layout();fig.savefig(F/"m1_interleaving_benefit.png",dpi=180);plt.close(fig)
    # matched-batch contrast
    fig,ax=plt.subplots(figsize=(6,5));x=[float(r["complementarity_diff_us"])/1000 for r in matches];y=[float(r["shared_makespan_improvement_us"])/1000 for r in matches]
    ax.scatter(x,y,s=9,alpha=.35);ax.axhline(0,color="black",lw=.8);ax.axvline(0,color="black",lw=.8)
    ax.set_xlabel("A2 − B3 complementarity (ms)");ax.set_ylabel("B3 − A2 shared-trap makespan (ms)");ax.set_title("Matched batches: same Trap CX count, near-equal imbalance")
    fig.tight_layout();fig.savefig(F/"m2_matched_complementarity.png",dpi=180);plt.close(fig)
    # CPU/quality Pareto points at N=200 K2
    fig,ax=plt.subplots(figsize=(6,4));colors={"A2-K":"tab:blue","B3-K":"tab:orange"}
    for method in colors:
        for kernel,marker in (("reference","o"),("compact","s"),("numba","^") ):
            rr=[r for r in cpu if int(r["n"])==200 and r["method"]==method and r["kernel"]==kernel]
            if rr:ax.scatter([float(r["cpu_process_s"]) for r in rr],[int(r["makespan_model_us"])/1000 for r in rr],label=f"{method}/{kernel}",color=colors[method],marker=marker,alpha=.7)
    ax.set_xscale("log");ax.set_xlabel("Scheduler CPU time (s, warm kernel)");ax.set_ylabel("CX-DAG makespan (ms)");ax.set_title("N=200, K=2: equivalent kernels preserve schedule quality");ax.legend(fontsize=7)
    fig.tight_layout();fig.savefig(F/"cpu_quality_pareto.png",dpi=180);plt.close(fig)
    # paired A2-B3 improvement distribution
    fig,ax=plt.subplots(figsize=(7,4))
    for k in sorted({int(r["k"]) for r in paired}):
        vals=[100*float(r["relative_improvement"]) for r in paired if int(r["k"])==k]
        ax.hist(vals,bins=20,alpha=.45,label=f"K={k}")
    ax.axvline(0,color="black",lw=.8);ax.set_xlabel("A2−K relative improvement over B3−K (%)");ax.set_ylabel("Frozen queues");ax.legend();ax.set_title("A2 vs. K-aware local-search baseline")
    fig.tight_layout();fig.savefig(F/"a2_b3_paired_distribution.png",dpi=180);plt.close(fig)
    if m3paired:
        fig,ax=plt.subplots(figsize=(6,4));modes=("workload","cpbound")
        data=[[100*float(r["dag_improvement"]) for r in m3paired if r["control"]==mode] for mode in modes]
        ax.boxplot(data,labels=["DAG vs WorkloadOnly","DAG vs CPBound"],showfliers=False)
        ax.axhline(0,color="black",lw=.8);ax.set_ylabel("DAG-aware improvement (%)");ax.set_title("M3: same top-8 candidate budget, no refinement")
        fig.tight_layout();fig.savefig(F/"m3_dag_ablation.png",dpi=180);plt.close(fig)

if __name__=="__main__":main()
