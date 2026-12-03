#!/usr/bin/env python3
"""Small exact Trap/DAG/batch oracle using SciPy HiGHS MILP.

For each fixed one-Trap tenant subset, a time-indexed MILP proves the optimal
unit-duration CX schedule subject to DAG edges, shared-ion exclusion and K
per-Trap capacity. A subset DP then exactly chooses legal alpha-crossing
batches and Trap splits. This is exact for the saved CX-only model and fixed
Skyline placement rule, not a full QCCD physical optimum.
"""
from __future__ import annotations
import functools, math, time
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

from common import (ALPHA, TAU_US, build_batch_graph, crossing_valid,
                    circuit_critical_path, list_schedule, terminal_valid,
                    validate_batch_events)


def exact_trap_schedule(ids, case, k, time_limit_s=5.0, trap=0):
    """Solve a fixed one-Trap set exactly; returns OPTIMAL status or timeout."""
    ids=tuple(sorted(ids))
    if not ids:
        return {"status":"OPTIMAL","makespan_us":0,"cx_count":0,"cpu_s":0.0,"solver":"empty"}
    assignment={jid:int(trap) for jid in ids}
    nodes,placements=build_batch_graph(ids,assignment,case)
    n=len(nodes)
    if n==0:
        return {"status":"OPTIMAL","makespan_us":0,"cx_count":0,"cpu_s":0.0,"solver":"empty"}
    # Most small subsets are work- or critical-path-bound.  A valid list
    # schedule that meets this lower bound is already a proof of optimality
    # and avoids creating a MILP for that subset.
    greedy=list_schedule(nodes,k,keep_events=True)
    validate_batch_events(nodes,placements,greedy["events"],k)
    if greedy["makespan_us"]==greedy["lower_bound_us"]:
        return {"status":"OPTIMAL","makespan_us":greedy["makespan_us"],
                "makespan_slots":greedy["makespan_us"]//TAU_US,
                "cx_count":n,"cpu_s":0.0,"proof":"list schedule meets work/critical-path lower bound",
                "solver":"lower_bound_certificate",
                "placement":placements,
                "gate_schedule":[{"id":e["id"],"tenant":e["tenant"],"trap":e["trap"],
                    "ions":e["ions"],"depends":e["depends"],"start_slot":e["start_us"]//TAU_US,
                    "start_us":e["start_us"],"end_us":e["end_us"]} for e in greedy["events"]]}
    # One CX occupies one integer time slot. H=n is a feasible serial horizon.
    H=n
    # x[i,s] indicates the start slot of event i; final variable is makespan T.
    xcount=n*H; tvar=xcount; nvars=xcount+1
    rows=[]; lows=[]; highs=[]
    # Each operation starts exactly once.
    for i in range(n):
        rows.append({i*H+s:1.0 for s in range(H)})
        lows.append(1.0);highs.append(1.0)
    index={node["id"]:i for i,node in enumerate(nodes)}
    # Precedence constraints S_j - S_i >= 1.
    for j,node in enumerate(nodes):
        for dep in node["depends"]:
            i=index[dep]
            coeff={j*H+s:float(s) for s in range(H)}
            for s in range(H):coeff[i*H+s]=coeff.get(i*H+s,0.0)-float(s)
            rows.append(coeff);lows.append(1.0);highs.append(math.inf)
    # Per-time Trap capacity and physical-ion unary resource constraints.
    ion_users={}
    for i,node in enumerate(nodes):
        for ion in node["ions"]:ion_users.setdefault(int(ion),[]).append(i)
    for s in range(H):
        rows.append({i*H+s:1.0 for i in range(n)})
        lows.append(-math.inf);highs.append(float(k))
        for users in ion_users.values():
            selected=[i for i in users if nodes[i]["trap"]==nodes[0]["trap"]]
            if len(selected)>1:
                rows.append({i*H+s:1.0 for i in selected})
                lows.append(-math.inf);highs.append(1.0)
    # T >= S_i + 1 for each event.
    for i in range(n):
        coeff={tvar:1.0}
        for s in range(H):coeff[i*H+s]=coeff.get(i*H+s,0.0)-float(s)
        rows.append(coeff);lows.append(1.0);highs.append(math.inf)
    A=lil_matrix((len(rows),nvars),dtype=float)
    for ri,row in enumerate(rows):
        for col,value in row.items():A[ri,col]=value
    lower=Bounds([0.0]*xcount+[0.0],[1.0]*xcount+[float(H)])
    integrality=[1]*nvars
    objective=[0.0]*xcount+[1.0]
    start=time.process_time()
    res=milp(c=objective,integrality=integrality,bounds=lower,
             constraints=LinearConstraint(A.tocsr(),lows,highs),
             options={"time_limit":float(time_limit_s),"mip_rel_gap":0.0})
    elapsed=time.process_time()-start
    if res.status!=0 or not res.success:
        return {"status":"TIME_LIMIT" if res.status==1 else f"STATUS_{res.status}",
                "makespan_us":None,"cx_count":n,"cpu_s":elapsed,
                "solver":"HiGHS_MILP","message":str(res.message)}
    slots=int(round(res.x[tvar]))
    # Independently replay the returned start slots and verify its objective.
    starts=[]
    for i in range(n):
        vals=res.x[i*H:(i+1)*H]
        s=max(range(H),key=lambda z:vals[z])
        assert vals[s]>.5 and abs(sum(vals)-1)<1e-5
        starts.append(s)
    assert max(starts,default=-1)+1==slots
    for j,node in enumerate(nodes):
        assert all(starts[index[d]]+1<=starts[j] for d in node["depends"])
    for s in range(H):
        assert sum(v==s for v in starts)<=k
        for ion,users in ion_users.items():
            gates=[i for i in users if nodes[i]["trap"]==int(trap) and starts[i]==s]
            assert len(gates)<=1
    gate_schedule=[{"id":node["id"],"tenant":node["tenant"],"trap":int(trap),
        "ions":list(node["ions"]),"depends":sorted(node["depends"]),
        "start_slot":int(starts[i]),"start_us":int(starts[i])*TAU_US,
        "end_us":(int(starts[i])+1)*TAU_US} for i,node in enumerate(nodes)]
    return {"status":"OPTIMAL","makespan_us":slots*TAU_US,
            "makespan_slots":slots,"cx_count":n,"cpu_s":elapsed,"solver":"HiGHS_MILP",
            "placement":placements,"start_slots":starts,"gate_schedule":gate_schedule}


def exact_joint_oracle(case, ids, k, time_limit_s=5.0):
    """Exact batch partition + Trap split + per-trap time-indexed gate schedule."""
    oracle_started=time.process_time()
    ids=tuple(ids);n=len(ids)
    if not 1<=n<=8:raise ValueError("exact joint oracle supports 1..8 tenants")
    allmask=(1<<n)-1
    sub_ids=[tuple(ids[i] for i in range(n) if (mask>>i)&1) for mask in range(1<<n)]
    trap_cost=[None]*(1<<n);trap_solve_count=0;mip_run_count=0;solver_cpu=0.0
    for mask,subset in enumerate(sub_ids):
        row=exact_trap_schedule(subset,case,k,time_limit_s)
        if row["status"]!="OPTIMAL":
            return {"status":"NOT_PROVEN","failed_subset":subset,"failed_solver":row,
                    "trap_subset_solve_count":trap_solve_count+1,
                    "mip_run_count":mip_run_count+int(row.get("solver")=="HiGHS_MILP"),
                    "solver_cpu_s":solver_cpu+row["cpu_s"],
                    "oracle_cpu_s":time.process_time()-oracle_started}
        trap_cost[mask]=row["makespan_us"];trap_solve_count+=1;solver_cpu+=row["cpu_s"]
        mip_run_count+=int(row.get("solver")=="HiGHS_MILP")
    batch_cost=[None]*(1<<n);batch_split=[None]*(1<<n)
    for mask in range(1,1<<n):
        anchor=mask&-mask;sub=mask
        best=None
        while sub:
            if sub&anchor:
                value=max(trap_cost[sub],trap_cost[mask^sub])
                split=tuple(sub_ids[sub])
                candidate=(value,split)
                if best is None or candidate<best:best=candidate
            sub=(sub-1)&mask
        batch_cost[mask]=best[0];batch_split[mask]=best[1]

    @functools.lru_cache(None)
    def crossing_partition(mask):
        if mask==0:return (0,())
        anchor=mask&-mask;sub=mask;best=None
        while sub:
            if sub&anchor and crossing_valid(sub_ids[sub],case):
                tail_cost,tail_batches=crossing_partition(mask^sub)
                if tail_cost is not None:
                    candidate=(batch_cost[sub]+tail_cost,(sub,)+tail_batches)
                    if best is None or candidate<best:best=candidate
            sub=(sub-1)&mask
        return best if best is not None else (None,())

    best=None;terminal=allmask
    while terminal:
        if terminal_valid(sub_ids[terminal],case):
            tail_cost,tail_batches=crossing_partition(allmask^terminal)
            if tail_cost is not None:
                candidate=(batch_cost[terminal]+tail_cost,tail_batches+(terminal,))
                if best is None or candidate<best:best=candidate
        terminal=(terminal-1)&allmask
    if best is None:raise AssertionError("no legal alpha partition")
    total_us,masks=best
    batches=[]
    for mask in masks:
        group=list(sub_ids[mask]);left=set(batch_split[mask]);assignment={jid:(0 if jid in left else 1) for jid in group}
        left_mask=sum(1<<i for i,jid in enumerate(ids) if jid in left)
        right_mask=mask^left_mask
        gate_events=[]
        for trap in (0,1):
            trap_ids=[jid for jid in group if assignment[jid]==trap]
            exact=exact_trap_schedule(trap_ids,case,k,time_limit_s,trap=trap)
            assert exact["status"]=="OPTIMAL" and exact["makespan_us"]==trap_cost[left_mask if trap==0 else right_mask]
            gate_events.extend(exact["gate_schedule"])
        batches.append({"jobs":group,"assignment":assignment,"makespan_us":batch_cost[mask],
                        "trap0_exact_us":trap_cost[left_mask],"trap1_exact_us":trap_cost[right_mask],
                        "gate_total":sum(int(case["job_by_id"][j]["cx"]) for j in group),
                        "terminal":mask==masks[-1],"gate_schedule":gate_events})
    # Global lower bound from total capacity and each tenant's CX critical path.
    tenant_cp=max((circuit_critical_path(case,jid) for jid in ids),default=0)
    total_lb=max(math.ceil(sum(int(case["job_by_id"][j]["cx"]) for j in ids)/(2*k)),
                 tenant_cp)*TAU_US
    return {"status":"OPTIMAL","oracle_kind":"exact batch+trap+MILP gate schedule",
            "k":k,"tenant_count":n,"makespan_us":total_us,"lower_bound_us":total_lb,
            "gap_over_lower_bound_percent":100*(total_us-total_lb)/total_lb if total_lb else 0,
            "batches":batches,
            "trap_subset_solve_count":trap_solve_count,"mip_run_count":mip_run_count,
            "milp_cpu_s":solver_cpu,"oracle_cpu_s":time.process_time()-oracle_started,
            "dp_states":crossing_partition.cache_info().currsize,
            "runtime_note":"Exact under fixed Skyline placement and CX-only alpha model."}

