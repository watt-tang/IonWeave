"""Exact fixed-route event scheduler for the legacy MTS CX+transport model.

The route, operation set, per-operation duration, dependencies, and required
resources come directly from the unmodified MTS bridge. scipy.milp chooses only
operation start times and serial-resource orderings. Every solution is replayed
by the pccs_gonogo physical validator before it is reported.
"""
from __future__ import annotations

import time
from collections import defaultdict

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from engine import cap, execute, keys, validate


def _precedence_closure(events):
    by_id = {e["id"]: e for e in events}
    succ = defaultdict(list)
    for e in events:
        for d in e["depends"]:
            succ[d].append(e["id"])
    reach = {}
    for src in by_id:
        todo = list(succ[src]); seen = set()
        while todo:
            x = todo.pop()
            if x not in seen:
                seen.add(x); todo.extend(succ[x])
        reach[src] = seen
    return by_id, reach


def exact_event_schedule(doc: dict, time_limit_s: float = 30.0) -> dict:
    """Minimize makespan for a fixed MTS event DAG using disjunctive MILP.

    MTS resource tokens are unary under the configured legacy model. The
    physical replay is the authority: a solver result that violates a route,
    dependency, capacity, ion, or resource invariant is rejected.
    """
    wall0 = time.perf_counter(); cpu0 = time.process_time()
    source = doc["events"]; n = len(source)
    if n == 0:
        return {"mode": "constrained", "policy": "milp_exact", "physical_makespan_us": 0,
                "events": [], "solver_status": "empty", "solver_cpu_s": 0.0}
    # Certified shortcut for the exact CX-only subproblem: if every event is a
    # gate, dependencies never cross Gate Zones, and each zone is unary, then
    # each finite DAG always has a ready gate until its zone's work is done.
    # A work-conserving schedule reaches the per-zone workload lower bound.
    if all(e["operation"] == "Gate" for e in source):
        zone_by_id = {e["id"]: f"gate_zone:{e['info']['trap']}" for e in source}
        local_deps = all(zone_by_id[d] == zone_by_id[e["id"]]
                         for e in source for d in e["depends"])
        if local_deps:
            schedule = execute(doc, mode="constrained", policy="greedy")
            loads = defaultdict(int)
            for e in source:
                loads[zone_by_id[e["id"]]] += int(e["duration_us"])
            lower_bound = max(loads.values(), default=0)
            if schedule["physical_makespan_us"] != lower_bound:
                raise AssertionError("work-conserving gate-only schedule missed its workload lower bound")
            verdict = validate(doc, schedule, config={}, physical=True)
            if not verdict.get("valid"):
                raise AssertionError("gate-only lower-bound certificate failed physical replay")
            return {"mode": "constrained", "policy": "certified_gate_only_workload_bound",
                "physical_makespan_us": lower_bound, "events": schedule["events"],
                "solver_status": "certified_by_per_zone_workload_lower_bound",
                "solver_message": "All dependencies stay within a unary Gate Zone; a ready gate exists until local work is exhausted.",
                "solver_optimal": True, "solver_gap": 0.0, "solver_nodes": 0,
                "solver_cpu_s": 0.0, "scheduler_cpu_s": schedule["scheduler_cpu_s"],
                "scheduler_wall_s": schedule.get("scheduler_wall_s"),
                "binary_order_variables": 0, "precedence_events": n,
                "resource_token_count": sum(len(keys(e, "constrained", {})) for e in source),
                "certified_lower_bound_us": lower_bound,
                "validation": verdict}
    by_id, reach = _precedence_closure(source)
    ids = [e["id"] for e in source]; pos = {eid: i for i, eid in enumerate(ids)}
    durations = [int(e["duration_us"]) for e in source]
    horizon = sum(durations)
    # Resource conflicts already ordered by a circuit/route dependency need no
    # binary. Only incomparable event pairs consume a disjunctive variable.
    resource_users = defaultdict(list)
    for e in source:
        for r in keys(e, "constrained", {}):
            resource_users[r].append(e["id"])
    pairs = set()
    for resource, users in resource_users.items():
        if cap(resource, {}) != 1:
            raise NotImplementedError("MILP currently expects unary MTS resources")
        for ai, a in enumerate(users):
            for b in users[ai + 1:]:
                if b not in reach[a] and a not in reach[b]:
                    i, j = sorted((pos[a], pos[b]))
                    pairs.add((i, j))
    pair_list = sorted(pairs)
    n_start = n + 1  # one continuous start per event plus makespan T
    z_index = {pair: n_start + k for k, pair in enumerate(pair_list)}
    n_vars = n_start + len(pair_list)
    c = np.zeros(n_vars); c[n] = 1.0
    integrality = np.zeros(n_vars, dtype=np.uint8)
    for k in z_index.values(): integrality[k] = 1
    lb = np.zeros(n_vars); ub = np.full(n_vars, horizon, dtype=float)
    for k in z_index.values(): ub[k] = 1.0
    row_i=[]; col_i=[]; data=[]; lows=[]; highs=[]

    def add(coeffs, lower=-np.inf, upper=np.inf):
        row = len(lows)
        for col, val in coeffs.items():
            if val:
                row_i.append(row); col_i.append(col); data.append(float(val))
        lows.append(lower); highs.append(upper)

    for e in source:
        i = pos[e["id"]]
        for dep_id in e["depends"]:
            d = pos[dep_id]
            # start(e) - start(dep) >= duration(dep)
            add({i: 1, d: -1}, lower=durations[d])
        # T - start(e) >= duration(e)
        add({n: 1, i: -1}, lower=durations[i])

    M = float(horizon)
    for i, j in pair_list:
        z = z_index[(i, j)]
        # If z=0, i precedes j. If z=1, j precedes i.
        add({i: 1, j: -1, z: M}, upper=M - durations[i])
        add({j: 1, i: -1, z: -M}, upper=-durations[j])

    A = coo_matrix((data, (row_i, col_i)), shape=(len(lows), n_vars)).tocsr()
    solver0 = time.process_time()
    result = milp(c=c, integrality=integrality, bounds=Bounds(lb, ub),
                  constraints=LinearConstraint(A, np.asarray(lows), np.asarray(highs)),
                  options={"time_limit": float(time_limit_s), "presolve": True,
                           "mip_rel_gap": 0.0})
    solver_cpu = time.process_time() - solver0
    if result.x is None:
        raise RuntimeError(f"exact event MILP found no incumbent: {result.message}")
    starts = [int(round(float(result.x[i]))) for i in range(n)]
    scheduled=[]
    for i, e in enumerate(source):
        x = dict(e)
        x["start_us"] = starts[i]
        x["end_us"] = starts[i] + durations[i]
        x["model_resources"] = keys(e, "constrained", {})
        scheduled.append(x)
    scheduled.sort(key=lambda e: (e["start_us"], e["id"]))
    makespan = max((e["end_us"] for e in scheduled), default=0)
    answer = {"mode": "constrained", "policy": "milp_exact_fixed_route",
        "physical_makespan_us": int(makespan), "events": scheduled,
        "solver_status": int(result.status), "solver_message": str(result.message),
        "solver_optimal": bool(result.status == 0),
        "solver_gap": getattr(result, "mip_gap", None),
        "solver_nodes": getattr(result, "mip_node_count", None),
        "solver_cpu_s": solver_cpu,
        "scheduler_cpu_s": time.process_time() - cpu0,
        "scheduler_wall_s": time.perf_counter() - wall0,
        "binary_order_variables": len(pair_list), "precedence_events": n,
        "resource_token_count": sum(len(keys(e, "constrained", {})) for e in source)}
    answer["validation"] = validate(doc, answer, config={}, physical=True)
    if not answer["validation"].get("valid"):
        raise AssertionError("MILP output failed MTS physical event replay")
    return answer

