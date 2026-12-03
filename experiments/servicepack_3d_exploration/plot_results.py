#!/usr/bin/env python3
"""Draw the two minimal results used in the report."""
import csv
from pathlib import Path

import matplotlib.pyplot as plt

HERE=Path(__file__).resolve().parent
RES=HERE/"results"/"reproduction"
FIG=RES/"figures"
FIG.mkdir(parents=True,exist_ok=True)

def read(path):
    with path.open(newline="") as f:return list(csv.DictReader(f))

route=read(RES/"route_candidate_search.csv")
route={r["candidate"]:r for r in route}
pattern_rows=read(RES/"fixed_route_oracle.csv")
pattern={r["case"]:r for r in pattern_rows}
pattern_labels=["A+A\ncross-trap","A+B\ncross-trap","B+B\ncross-trap","A+B\nCircPack local","A+B\nFast-F local"]
pattern_keys=["pattern_AA_cross","pattern_AB_cross","pattern_BB_cross","pattern_AB_trap_local","pattern_AB_fastf_local"]
colors=["#4878A8","#72A0C1","#D65F5F","#7A9E54","#4D7B45"]

fig,(ax0,ax1)=plt.subplots(1,2,figsize=(12.2,4.7),constrained_layout=True)
vals=[int(pattern[k]["exact_makespan_us"])/1000 for k in pattern_keys]
bars=ax0.bar(range(len(vals)),vals,color=colors,width=.68)
ax0.set_xticks(range(len(vals)),pattern_labels,fontsize=8)
ax0.set_ylabel("MTS-model makespan (ms)")
ax0.set_title("Same W=4, CX-depth=2, CX=3 per tenant")
ax0.set_ylim(0,2.5)
ax0.grid(axis="y",alpha=.25)
for b,v in zip(bars,vals):ax0.text(b.get_x()+b.get_width()/2,v+.025,f"{v:.2f}",ha="center",fontsize=8)
ax0.text(.03,.97,"A: local→local→cross; B: cross→local→local\nCross-trap cases use the same logical→physical partition.",
         transform=ax0.transAxes,va="top",fontsize=8,bbox={"facecolor":"white","alpha":.8,"edgecolor":"none"})

order=["qec_grover_default","mincut_qec_first","mincut_grover_first","maxcut_qec_first","maxcut_grover_first"]
labs=["default","min-cut\nQEC first","min-cut\nGrover first","max-cut\nQEC first","max-cut\nGrover first"]
ys=[int(route[k]["makespan_exact_us"])/1000 for k in order]
transport=[int(route[k]["move_events"]) for k in order]
bars=ax1.bar(range(len(ys)),ys,color=["#8c8c8c","#4878A8","#4D7B45","#D65F5F","#D9824B"],width=.68)
ax1.set_xticks(range(len(ys)),labs,fontsize=8)
ax1.set_ylabel("Fixed-route MTS-model optimum (ms)")
ax1.set_title("QEC-17 + Grover-2 route candidates")
ax1.set_ylim(0,13.2)
ax1.grid(axis="y",alpha=.25)
for idx,(b,v,m) in enumerate(zip(bars,ys,transport)):
    ax1.text(b.get_x()+b.get_width()/2,v+.1,f"{v:.2f}\n{m} moves",ha="center",fontsize=7)
ax1.text(.03,.97,"QEC width 17 exceeds a single 10-ion trap;\nthis is outside original CircPack/F's supported input domain.",
         transform=ax1.transAxes,va="top",fontsize=8,bbox={"facecolor":"white","alpha":.8,"edgecolor":"none"})
fig.suptitle("Time/resource signatures appear with legal QCCD transport events",fontsize=12)
fig.savefig(FIG/"dependency_and_route_sensitivity.png",dpi=180)
fig.savefig(FIG/"dependency_and_route_sensitivity.svg")
print(FIG/"dependency_and_route_sensitivity.png")
