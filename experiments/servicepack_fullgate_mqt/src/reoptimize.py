"""Small pilot with equal full-gate cost evaluator for all search policies."""
import json
import sys
import time
from pathlib import Path

from evaluate import RESULTS, ROOT, evaluate, graph, write_csv

sys.path.insert(0,str(ROOT.parent/"servicepack_k_optimization/src"))
from standalone_methods import ks, build_a2, build_b3

DURATION={"rx":1,"ry":1,"rz":0,"rzz":2,"barrier":0,"measure":0}


class FullGateOracle(ks.KCostOracle):
    native = {}
    resource = "shared"

    def trap_cost(self,ids,k):
        ids=tuple(sorted(ids))
        if not ids:
            return 0
        placements=ks._pack_ids(ids,dict.fromkeys(ids,0),self.case,ks.CAPACITY)
        jobs={j:self.case["job_by_id"][j]["name"] for j in ids}
        # Relative tenant order and exact placement determine the node tie break.
        signature=tuple((jobs[p["circuit_id"]],tuple(p["mapping"]),p["local_start_layer"],
                         p["local_end_layer"]) for p in placements)
        key=(k,self.resource,signature)
        if key in self.cache:
            self.hits+=1
            return self.cache[key]
        self.calls+=1
        value=evaluate(*graph({"placements":placements},jobs,self.native),DURATION,self.resource)[0]
        self.cache[key]=value
        return value

    def lower_bound_all_traps(self,ids,k):
        # No pruning uses this proxy; zero is an admissible tail lower bound.
        return 0

    def proxy_lpt_cost(self,ids,k):
        demand=sorted((self.singleton_cost(j,k) for j in ids),reverse=True)
        load=[0,0]
        for d in demand:
            load[min(range(2),key=load.__getitem__)]+=d
        return max(load)


def main():
    from common import load_cases
    FullGateOracle.native=json.loads((RESULTS/"native_operations.json").read_text())
    ids={"holdout_s70008_n20_uniform","holdout_s70008_n20_homogeneous",
         "holdout_s70008_n20_heterogeneous","paper_small_s90008_n20"}
    rows=[]
    for case in load_cases():
        if case["case"] not in ids:
            continue
        jobs={j["id"]:j["name"] for j in case["queue"]}
        frozen=json.loads((RESULTS/"schedules"/f'{case["case"]}.json').read_text())
        for method in ("B1","B2","B3","A2"):
            start=time.process_time()
            oracle=FullGateOracle(case)
            if method=="B3":
                plan,_=build_b3(case,2,FullGateOracle)
            elif method=="A2":
                plan,_=build_a2(case,2,FullGateOracle)
            else:
                groups=([b["jobs"] for b in frozen["methods"]["B0"]["batches"]] if method=="B1"
                        else ks.make_k_lpt_groups(case,2,oracle))
                if method=="B1":
                    assignments=[ks.improve_assignment(g,case,2,oracle,exact_limit=8,rounds=3)[0] for g in groups]
                else:
                    assignments,_=ks.assign_groups(groups,case,2,oracle)
                plan=ks.make_schedule(method,groups,assignments,case,0)
            cpu=time.process_time()-start
            ks.validate_schedule(case,plan)
            score=sum(evaluate(*graph(b,jobs,oracle.native),DURATION,oracle.resource)[0] for b in plan["batches"])
            dest=RESULTS/f'reoptimized_{case["case"]}_{method}.json'
            dest.write_text(json.dumps(plan))
            rows.append(dict(case=case["case"],method=method,makespan=score,batches=len(plan["batches"]),cpu_s=cpu))
            write_csv("reoptimize_pilot.csv",rows)
            print(case["case"],method,score,flush=True)


if __name__=="__main__":
    main()
