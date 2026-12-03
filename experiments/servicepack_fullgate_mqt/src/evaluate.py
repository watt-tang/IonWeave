"""Normalize frozen benchmark circuits and replay fixed placements."""
import csv
import gzip
import heapq
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from qiskit import QuantumCircuit, transpile
from qiskit.quantum_info import Operator
from mqt.ionshuttler.linear.config import HardwareTiming

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
BASIS = ["rx", "ry", "rz", "rzz"]


def normalize(circuits):
    cx = QuantumCircuit(2)
    cx.cx(0, 1)
    native_cx = transpile(cx, basis_gates=BASIS, optimization_level=0)
    assert Operator(native_cx).equiv(Operator(cx))
    native = {}
    inventory = []
    validation = {}
    for name, circuit in circuits.items():
        width = circuit["width"]
        original = QuantumCircuit(width, circuit["bits"])
        lowered = QuantumCircuit(width, circuit["bits"])
        ops = []
        measured = set()
        for index, op in enumerate(circuit["ops"]):
            q, gate = op["qubits"], op["gate"]
            if gate not in ("Measure", "Barrier") and measured.intersection(q):
                raise ValueError(f"Nonterminal measurement in {name}")
            if gate == "CX":
                original.cx(*q)
                seq = [(i.operation.name, [q[native_cx.find_bit(x).index] for x in i.qubits],
                        [float(p) for p in i.operation.params]) for i in native_cx.data]
                lowered.compose(native_cx, qubits=q, inplace=True)
            elif gate == "TK1":
                a,b,c = [math.pi*p for p in op["params"]]
                seq = [("rz",q,[c]),("rx",q,[b]),("rz",q,[a])]
                original.u(b,a-math.pi/2,c+math.pi/2,q[0])
                for g, wires, args in seq:
                    getattr(lowered,g)(*args,*wires)
            elif gate == "Measure":
                original.measure(q,op["bits"])
                lowered.measure(q,op["bits"])
                measured.update(q)
                seq = [("measure",q,[])]
            elif gate == "Barrier":
                original.barrier(*q)
                lowered.barrier(*q)
                seq = [("barrier",q,[])]
            else:
                raise ValueError(f"Unsupported gate {gate} in {name}")
            for g, wires, params in seq:
                ops.append(dict(gate=g,qubits=wires,params=params,source_id=index,bits=op["bits"]))
        assert Operator(original.remove_final_measurements(inplace=False)).equiv(
            Operator(lowered.remove_final_measurements(inplace=False)))
        validation[name] = dict(operator_equivalent=True, terminal_measurements=len(measured))
        native[name] = ops
        for g,count in Counter(o["gate"] for o in ops).items():
            inventory.append(dict(benchmark=name,gate=g,count=count,source=circuit["source"],sha256=circuit["sha256"]))
    write_csv("gate_inventory.csv",inventory)
    (RESULTS/"normalization_validation.json").write_text(json.dumps(validation,indent=2))
    (RESULTS/"native_operations.json").write_text(json.dumps(native))
    return native


def write_csv(name, rows):
    with (RESULTS/name).open("w",newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def graph(batch, jobs, native):
    nodes = []
    ids = {}
    for p in batch["placements"]:
        jid, mapping, trap = p["circuit_id"], p["mapping"], int(p["trap"])
        assert len(set(mapping)) == len(mapping) == int(p["width"])
        assert all(q//10==trap and 0<=q<20 for q in mapping)
        ids[jid] = []
        last = {}
        last_bit = {}
        for op in native[jobs[jid]]:
            i = len(nodes)
            ions = tuple(mapping[q] for q in op["qubits"])
            deps = {last[q] for q in ions if q in last}
            deps.update(last_bit[b] for b in op["bits"] if b in last_bit)
            nodes.append(dict(op, tenant=jid, trap=trap, ions=ions, deps=deps))
            ids[jid].append(i)
            last.update(dict.fromkeys(ions,i))
            last_bit.update(dict.fromkeys(op["bits"],i))
    roots, sinks = {}, {}
    for jid, group in ids.items():
        roots[jid] = [i for i in group if not nodes[i]["deps"]]
        sinks[jid] = set(group)-{d for i in group for d in nodes[i]["deps"]}
    reuse = []
    ps = batch["placements"]
    for i, p in enumerate(ps):
        for q in ps[i+1:]:
            if set(p["mapping"]).isdisjoint(q["mapping"]):
                continue
            a,b = sorted((p,q),key=lambda x:x["local_start_layer"])
            assert a["local_end_layer"] <= b["local_start_layer"]
            x,y = a["circuit_id"], b["circuit_id"]
            reuse.append((x,y))
            for v in roots[y]:
                nodes[v]["deps"].update(sinks[x])
    return nodes,ids,reuse


def evaluate(nodes, ids, reuse, durations, resource):
    size = len(nodes)
    succ = [[] for _ in nodes]
    degree = [len(o["deps"]) for o in nodes]
    tau = [durations[o["gate"]] for o in nodes]
    for i,o in enumerate(nodes):
        for d in o["deps"]:
            succ[d].append(i)
    order = [i for i in range(size) if degree[i]==0]
    tmp = degree.copy()
    for i in order:
        for child in succ[i]:
            tmp[child]-=1
            if not tmp[child]:
                order.append(child)
    assert len(order)==size
    cp = [0]*size
    keys = [(o["trap"], "1q" if resource=="split" and o["gate"]!="rzz" else "shared") for o in nodes]
    cap = 1 if resource=="serial" else 2
    for i in reversed(order):
        cp[i] = tau[i]+max((cp[x] for x in succ[i]),default=0)
    ready = [(-cp[i],i) for i in order if not degree[i]]
    heapq.heapify(ready)
    active = []
    busy = set()
    slots = Counter()
    spans = [None]*size
    now = 0
    while ready or active:
        while active and active[0][0]==now:
            _,i=heapq.heappop(active)
            slots[keys[i]]-=1
            busy.difference_update(nodes[i]["ions"])
            for child in succ[i]:
                degree[child]-=1
                if not degree[child]:
                    heapq.heappush(ready,(-cp[child],child))
        skipped = []
        while ready:
            item = heapq.heappop(ready)
            i = item[1]
            ions = nodes[i]["ions"]
            if busy.intersection(ions) or (tau[i] and slots[keys[i]]>=cap):
                skipped.append(item)
                continue
            spans[i]=(now,now+tau[i])
            if tau[i]:
                busy.update(ions)
                slots[keys[i]]+=1
                heapq.heappush(active,(now+tau[i],i))
            else:
                for child in succ[i]:
                    degree[child]-=1
                    if not degree[child]:
                        heapq.heappush(ready,(-cp[child],child))
        # A zero-time operation can release a higher-priority event at this same time.
        for item in skipped:
            heapq.heappush(ready,item)
        if active:
            now=active[0][0]
        else:
            assert not ready
    assert all(span is not None for span in spans)
    # Independent interval sweep and lifecycle checks.
    sweep = defaultdict(list)
    wait = 0
    for i,(start,end) in enumerate(spans):
        release = max((spans[d][1] for d in nodes[i]["deps"]),default=0)
        assert start>=release and end-start==tau[i]
        wait += start-release
        if start<end:
            for key in (keys[i], *nodes[i]["ions"]):
                sweep[key].extend(((start,1),(end,-1)))
    for key,events in sweep.items():
        count=0
        for _, delta in sorted(events):
            count+=delta
            assert 0<=count<=(1 if isinstance(key,int) else cap)
        assert count==0
    for a,b in reuse:
        assert max((spans[i][1] for i in ids[a]),default=0)<=min(
            (spans[i][0] for i in ids[b]),default=math.inf)
    work=Counter()
    for i,o in enumerate(nodes):
        work[o["gate"]]+=tau[i]
    return max((end for _,end in spans),default=0),max(cp,default=0),work,wait,spans


def run_case(task):
    index, path, circuits, native, default = task
    rows, breakdown, traces = [], [], []
    case=json.loads(path.read_text())
    for method,schedule in case["methods"].items():
        base={k:case[k] for k in ("case","seed","n","profile")}
        batches=schedule["batches"]
        ids=[j for b in batches for j in b["jobs"]]
        assert len(set(ids))==len(ids) and set(ids)==set(case["jobs"])
        for b in batches:
            counts=[sum(o["gate"]=="CX" for o in circuits[case["jobs"][j]]["ops"]) for j in b["jobs"]]
            assert sum(counts)==b["gate_total"]
            assert sum(counts)-counts[-1]<170
            if b["cutoff_after"]:
                assert sum(counts)>=170
        rows.append(dict(base,method=method,profile_time="Legacy-CX",resource="shared",
                         ratio=0,unit="us",batches=len(batches),gate_time=schedule["legacy_us"],
                         tau2=100,critical_path="",waiting_sum="",work_1q=0,work_2q="",work_readout=0))
        graphs=[graph(b,case["jobs"],native) for b in batches]
        configs=[("MQT-Normalized",.5,default,"shared",1)]
        configs += [("MQT-Normalized",.5,default,r,1) for r in ("serial","split")]
        configs += [("All-Gate-Sensitivity",r,dict(rx=round(100*r),ry=round(100*r),rz=0,rzz=100),"shared",50)
                    for r in (.02,.05,.1,.25,.5)]
        if any(o["gate"]=="measure" for ns,_,_ in graphs for o in ns):
            configs += [("Measurement-Sensitivity",.5,dict(default,measure=m),"shared",1)
                        for m in (2,10)]
        for label,ratio,duration,resource,scale in configs:
            duration={"measure":0,"barrier":0,**duration}
            sums=Counter()
            for bi,(ns,groups,reuse) in enumerate(graphs):
                value,cp,work,wait,spans=evaluate(ns,groups,reuse,duration,resource)
                sums.update(gate_time=value,critical_path=cp,waiting_sum=wait,work_1q=work["rx"]+work["ry"],
                            work_2q=work["rzz"],work_readout=work["measure"])
                breakdown.append(dict(base,method=method,profile_time=label,ratio=ratio,resource=resource,
                                      readout_duration=duration["measure"],batch=bi,time=value/scale,
                                      critical_path=cp/scale,wait=wait/scale,work_1q=(work["rx"]+work["ry"])/scale,
                                      work_2q=work["rzz"]/scale,work_readout=work["measure"]/scale))
                if index==0 and label=="MQT-Normalized" and resource=="shared":
                    for i,(op,span) in enumerate(zip(ns,spans)):
                        traces.append(dict(base,method=method,batch=bi,id=i,start=span[0],end=span[1],
                                                   **dict(op,deps=sorted(op["deps"]))))
            suffix=f"-{duration['measure']}" if label=="Measurement-Sensitivity" else ""
            rows.append(dict(base,method=method,profile_time=label+suffix,resource=resource,
                             ratio=ratio,unit="timestep",batches=len(batches),tau2=2,
                             **{k:v/scale for k,v in sums.items()}))
    return path.stem, rows, breakdown, traces


def main():
    import os
    from concurrent.futures import ProcessPoolExecutor
    circuits = json.loads((RESULTS/"circuits.json").read_text())
    native = normalize(circuits)
    t = HardwareTiming().gates
    default = {g:t.duration_for(g) for g in BASIS}
    assert default == {"rx":1,"ry":1,"rz":0,"rzz":2}
    paths = sorted((RESULTS/"schedules").glob("*.json"))
    assert len(paths) == 80, len(paths)
    rows, breakdown = [], []
    tasks = ((i,p,circuits,native,default) for i,p in enumerate(paths))
    with ProcessPoolExecutor(max_workers=int(os.getenv("MQT_WORKERS","12"))) as pool, gzip.open(
            RESULTS/"sample_event_trace.jsonl.gz","wt") as trace:
        for name, metrics, details, events in pool.map(run_case,tasks):
            rows.extend(metrics)
            breakdown.extend(details)
            trace.writelines(json.dumps(e)+"\n" for e in events)
            print(name, flush=True)
    write_csv("frozen_fullgate_metrics.csv",rows)
    write_csv("event_breakdown.csv",breakdown)


if __name__=="__main__":
    main()
