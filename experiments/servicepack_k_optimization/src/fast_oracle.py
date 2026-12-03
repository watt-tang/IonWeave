#!/usr/bin/env python3
"""A KCostOracle-compatible wrapper using the event-driven CX kernel."""
from __future__ import annotations
import hashlib, json, math
from collections.abc import Iterable
from fast_list_scheduler import compact_cx_cost, fast_list_schedule


class FastKCostOracle:
    """Memoized subset cost. Each instance is bound to one frozen case/K model.

    The effective key includes K, the canonical sorted tenant subset, an
    explicit deterministic Skyline/lifetime mapping version, and scheduler
    version. DAG/source hashes are fixed by the case snapshot loaded by the
    caller; the object is not shared between cases.
    """
    scheduler_version = "heap-wave-cx-v1"
    mapping_version = "skyline-cap10-lifetime-barrier-v1"

    def __init__(self, case):
        self.case = case
        self.cache = {}
        from common import circuit_critical_path
        self.cp = {jid: circuit_critical_path(case, jid) for jid in case["job_by_id"]}
        self.single = {}
        self.calls = 0
        self.hits = 0
        frozen = case.get("case", "")
        self.case_signature = (frozen, case.get("family", ""), int(case["n"]))

    def trap_cost(self, ids: Iterable[str], k: int) -> int:
        from common import build_batch_graph
        canonical = tuple(sorted(ids))
        key = (int(k), canonical, self.case_signature, self.mapping_version, self.scheduler_version)
        if not canonical:
            return 0
        if key in self.cache:
            self.hits += 1
            return self.cache[key]
        self.calls += 1
        assignment = {jid: 0 for jid in canonical}
        nodes, _placements = build_batch_graph(canonical, assignment, self.case)
        result = fast_list_schedule(nodes, int(k), keep_events=False)
        value = int(result["makespan_us"])
        self.cache[key] = value
        return value

    def singleton_cost(self, jid, k):
        key = (jid, int(k))
        if key not in self.single:
            self.single[key] = self.trap_cost([jid], k)
        return self.single[key]

    def split_cost(self, ids, assignment, k):
        left = [jid for jid in ids if assignment[jid] == 0]
        right = [jid for jid in ids if assignment[jid] == 1]
        return max(self.trap_cost(left, k), self.trap_cost(right, k))

    def lower_bound_all_traps(self, ids, k):
        import math
        from common import TAU_US, cx_count
        if not ids:
            return 0
        work = math.ceil(cx_count(self.case, ids) / (2 * k))
        critical = max(self.cp[jid] for jid in ids)
        return max(work, critical) * TAU_US

    def proxy_lpt_cost(self, ids, k):
        import math
        from common import TAU_US
        loads=[0,0]
        for jid in sorted(ids,key=lambda x:(-max(math.ceil(int(self.case["job_by_id"][x]["cx"])/k),self.cp[x]),x)):
            demand=max(math.ceil(int(self.case["job_by_id"][jid]["cx"])/k),self.cp[jid])*TAU_US
            trap=min((0,1),key=lambda t:(loads[t],t)); loads[trap]+=demand
        return max(loads)


class CompactKCostOracle(FastKCostOracle):
    """Subset oracle with cached circuit DAGs and integer-indexed batch graphs."""
    graph_version = "compact-cx-lifetime-v1"

    def __init__(self,case):
        super().__init__(case)
        from common import CAPACITY
        self.capacity=CAPACITY
        self.id_index={jid:i for i,jid in enumerate(sorted(case["job_by_id"]))}
        self.jobs={}
        signature=[]
        for jid in sorted(case["job_by_id"]):
            rec=case["catalog_by_id"][jid]
            events=sorted(rec["cx_events"],key=lambda e:int(e["sequence_index"]))
            last={};preds=[];pairs=[];event_ids=[]
            for e in events:
                seq=int(e["sequence_index"]);q0,q1=map(int,e["qubits"])
                deps={last[q] for q in (q0,q1) if q in last}
                preds.append(deps);pairs.append((q0,q1));event_ids.append(f"{jid}:g{seq}")
                last[q0]=len(event_ids)-1;last[q1]=len(event_ids)-1
            pred_masks=[];has_successor=0
            for i,deps in enumerate(preds):
                mask=0
                for p in deps:mask|=1<<p;has_successor|=1<<p
                pred_masks.append(mask)
            roots=tuple(i for i,p in enumerate(preds) if not p)
            sinks=tuple(i for i in range(len(preds)) if not ((has_successor>>i)&1))
            job={"width":int(rec["width"]),"depth":int(case["job_by_id"][jid]["depth"]),
                 "cx":len(events),"preds":tuple(tuple(sorted(p)) for p in preds),
                 "pairs":tuple(pairs),"event_ids":tuple(event_ids),
                 "pred_masks":tuple(pred_masks),"roots":roots,"sinks":sinks,
                 "roots_mask":sum(1<<i for i in roots),"sinks_mask":sum(1<<i for i in sinks)}
            self.jobs[jid]=job
            signature.append((jid,job["width"],job["depth"],job["event_ids"],job["pairs"],job["preds"]))
        self.tie_rank={eid:i for i,eid in enumerate(sorted(eid for j in self.jobs.values() for eid in j["event_ids"]))}
        for job in self.jobs.values():job["tie_ranks"]=tuple(self.tie_rank[eid] for eid in job["event_ids"])
        self.dag_signature=hashlib.sha256(json.dumps(signature,separators=(",",":" )).encode()).hexdigest()
        self.cache={}

    def _compact_graph(self,canonical,include_event_ids=False):
        cap=self.capacity;skyline=[0]*cap;placements={}
        pack_order=sorted(canonical,key=lambda j:(-self.jobs[j]["width"],-self.jobs[j]["depth"],j))
        for jid in pack_order:
            job=self.jobs[jid];width=job["width"]
            best=(None,None)
            for q0 in range(cap-width+1):
                st=0
                for q in range(q0,q0+width):
                    if skyline[q]>st:st=skyline[q]
                candidate=(st,q0)
                if best[0] is None or candidate<best:best=candidate
            start,qstart=best;end=start+job["depth"]
            for q in range(qstart,qstart+width):skyline[q]=end
            placements[jid]=(qstart,start,end)

        offsets={};n_events=sum(self.jobs[j]["cx"] for j in canonical)
        event_ids=[] if include_event_ids else None
        ion_masks=[0]*n_events;tie_ranks=[0]*n_events;pred_masks=[0]*n_events
        cursor=0
        for jid in canonical:
            job=self.jobs[jid];off=cursor;offsets[jid]=off;cursor+=job["cx"]
            if include_event_ids:event_ids.extend(job["event_ids"])
            base=placements[jid][0]
            for i,(q0,q1) in enumerate(job["pairs"]):
                g=off+i
                ion_masks[g]=(1<<(base+q0))|(1<<(base+q1))
                pred_masks[g]=job["pred_masks"][i]<<off
                tie_ranks[g]=job["tie_ranks"][i]

        owners=[[] for _ in range(cap)]
        for jid in canonical:
            q0,start,end=placements[jid]
            for ion in range(q0,q0+self.jobs[jid]["width"]):owners[ion].append(jid)
        for ion_tenants in owners:
            ion_tenants.sort(key=lambda j:(placements[j][1],placements[j][2],j))
            if getattr(self, "strict_lifetimes", False):
                ion_tenants = [j for j in ion_tenants if self.jobs[j]["cx"]]
            for before,after in zip(ion_tenants,ion_tenants[1:]):
                po=offsets[before];ao=offsets[after]
                sink_mask=self.jobs[before]["sinks_mask"]<<po
                roots=self.jobs[after]["roots"]
                for root in roots:
                    # Match the current common.build_batch_graph semantics:
                    # its later-root set is recomputed after each ion edge, so
                    # a root receiving the first barrier is not augmented by
                    # subsequent reused-ion edges. This is retained for exact
                    # differential compatibility with the frozen evaluator.
                    if getattr(self, "strict_lifetimes", False) or pred_masks[ao+root]==0:
                        pred_masks[ao+root] |= sink_mask
        return pred_masks,ion_masks,tie_ranks,event_ids,placements

    def trap_cost(self,ids:Iterable[str],k:int)->int:
        canonical=tuple(sorted(ids))
        if not canonical:return 0
        mask=0
        for jid in canonical:mask|=1<<self.id_index[jid]
        key=(int(k),mask,self.dag_signature,self.capacity,self.mapping_version,
             self.graph_version,self.scheduler_version)
        if key in self.cache:
            self.hits+=1;return self.cache[key]
        self.calls+=1
        preds,ion_masks,tie_ranks,_event_ids,_=self._compact_graph(canonical)
        from common import TAU_US
        value=compact_cx_cost(preds,ion_masks,tie_ranks,int(k),TAU_US)
        self.cache[key]=value
        return value


class NumbaKCostOracle(CompactKCostOracle):
    """Compact oracle with a Numba CPU kernel for topological scheduling."""
    scheduler_version="numba-heap-wave-cx-v1"

    def trap_cost(self,ids:Iterable[str],k:int)->int:
        canonical=tuple(sorted(ids))
        if not canonical:return 0
        mask=0
        for jid in canonical:mask|=1<<self.id_index[jid]
        key=(int(k),mask,self.dag_signature,self.capacity,self.mapping_version,
             self.graph_version,self.scheduler_version)
        if key in self.cache:self.hits+=1;return self.cache[key]
        self.calls+=1
        pred_masks,ion_masks,tie_ranks,_event_ids,_=self._compact_graph(canonical)
        from common import TAU_US
        from numba_kernel import NUMBA_AVAILABLE,masks_to_csr,numba_compact_cx_cost
        if not NUMBA_AVAILABLE:raise RuntimeError("Numba backend requested without Numba installed")
        indptr,edges=masks_to_csr(pred_masks)
        import numpy as np
        value=int(numba_compact_cx_cost(indptr,edges,np.asarray(ion_masks,dtype=np.int64),
                                        np.asarray(tie_ranks,dtype=np.int64),int(k),int(TAU_US)))
        if value<0:raise RuntimeError("Numba kernel detected an invalid CX DAG")
        self.cache[key]=value
        return value


