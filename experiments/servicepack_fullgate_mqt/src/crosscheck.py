"""Run MQT native compilation on small independent linear layouts."""
import json
from collections import Counter

from qiskit import QuantumCircuit
from mqt.ionshuttler.linear import Architecture, LinearCompiler, LinearCompilerConfig, SearchConfig
from mqt.ionshuttler.linear.actions import AdvanceTime, GateAction, PhysicalSwap, Shuttle
from mqt.ionshuttler.linear.expand import replay_path
from mqt.ionshuttler.linear.parser import parse_circuit

from evaluate import RESULTS, evaluate, graph, write_csv


def main():
    native = json.loads((RESULTS/"native_operations.json").read_text())
    circuits = json.loads((RESULTS/"circuits.json").read_text())
    names = sorted(native, key=lambda n:(circuits[n]["width"],len(native[n]),n))[:6]
    rows = []
    for name in names:
        c = circuits[name]
        width = c["width"]
        qc = QuantumCircuit(width,c["bits"])
        for op in sorted(native[name], key=lambda o:o["gate"]=="measure"):
            gate,q = op["gate"],op["qubits"]
            if gate=="measure":
                qc.measure(q,op["bits"])
            else:
                getattr(qc,gate)(*op["params"],*q)
        for layout in ("all_loaded","transport"):
            if layout=="transport" and name!=names[0]:
                continue
            sites=width if layout=="all_loaded" else width+2
            zone=list(range(sites-width,sites))
            a=Architecture(num_sites=sites,processing_zones={"P":zone})
            compiler=LinearCompiler(a,config=LinearCompilerConfig(search=SearchConfig(max_compile_time=20)))
            positions=list(range(width))
            result=compiler.compile(qc,initial_positions=positions)
            result.save(RESULTS/f"mqt_{name}_{layout}.json")
            _,gates,pred,_=parse_circuit(qc)
            path=result.path
            counts=Counter(type(action).__name__ for action in path)
            completed=result.status.value=="SUCCESS"
            if completed:
                state=replay_path(result.initial_state.to_replay_state(),a,path,
                                  list(range(len(gates))),dict(enumerate(gates)),predecessors=pred)
                assert state==result.final_state
                assert len(state.completed_gates)==len(gates)
                assert sum(isinstance(x,GateAction) for x in path)==len(gates)
            durations=compiler.config.hardware_timing.gates
            for action in path:
                if isinstance(action,GateAction):
                    assert action.duration==durations.duration_for(type(action).__name__.lower())
            batch={"placements":[dict(circuit_id=name,mapping=positions,trap=0,width=width,
                                        local_start_layer=0,local_end_layer=1)]}
            value,*_=evaluate(*graph(batch,{name:name},native),
                             {"rx":1,"ry":1,"rz":0,"rzz":2,"measure":0,"barrier":0},"serial")
            clock=0
            locations=positions.copy()
            timeline=[]
            for x in result.schedule.scheduled_actions:
                action=x.action
                if isinstance(action,AdvanceTime):
                    clock+=1
                    continue
                if isinstance(action,Shuttle):
                    locations[action.ion]=action.dst
                if isinstance(action,PhysicalSwap):
                    first,second=action.ion_a,action.ion_b
                    locations[first],locations[second]=locations[second],locations[first]
                ion=getattr(action,"ion",getattr(action,"ion_a",None))
                zone_id=a.get_processing_zone(locations[ion]) if ion is not None and isinstance(action,GateAction) else None
                timeline.append(dict(id=x.action_id,action=type(action).__name__,start=clock,
                                     end=clock+action.duration,zone=zone_id,positions=locations.copy()))
            (RESULTS/f"timeline_{name}_{layout}.json").write_text(json.dumps(timeline))
            rows.append(dict(benchmark=name,layout=layout,status=result.status.value,
                             native_timesteps=result.num_timesteps,serial_fixed_timesteps=value,
                             gates=len(gates),shuttle=counts["Shuttle"],swap=counts["PhysicalSwap"],
                             virtual_rz=counts["Rz"],wall_s=result.wall_clock_s))
    write_csv("mqt_crosscheck.csv",rows)


if __name__=="__main__":
    main()
