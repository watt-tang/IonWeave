"""Export hash-verified full circuits and reconstruct CX-selected mappings."""
import csv
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "experiments/servicepack_k_optimization/src"))


def circuits():
    from pytket import OpType
    from pytket.passes import AutoRebase, DecomposeBoxes, DecomposeMultiQubitsCX
    from pytket.qasm import circuit_from_qasm
    from standalone_methods import ks
    from common import CATALOG, load_cases

    names = {j["name"] for c in load_cases() for j in c["queue"]}
    out = {}
    for name in sorted(names):
        record = CATALOG[name]
        path = ROOT / record["source_qasm"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == record["source_sha256"]
        circuit = circuit_from_qasm(str(path))
        circuit.remove_blank_wires()
        DecomposeBoxes().apply(circuit)
        DecomposeMultiQubitsCX().apply(circuit)
        AutoRebase({OpType.TK1, OpType.CX, OpType.Measure, OpType.Reset, OpType.Barrier}).apply(circuit)
        qubits = {q:i for i,q in enumerate(circuit.qubits)}
        bits = {b:i for i,b in enumerate(circuit.bits)}
        ops = []
        for cmd in circuit.get_commands():
            typ = cmd.op.type.name
            if typ not in {"TK1","CX","Measure","Reset","Barrier"}:
                raise ValueError((name,typ))
            ops.append(dict(gate=typ, qubits=[qubits[q] for q in cmd.qubits],
                            bits=[bits[b] for b in cmd.bits],
                            params=[float(p) for p in cmd.op.params] if typ=="TK1" else []))
        assert [o["qubits"] for o in ops if o["gate"]=="CX"] == [e["qubits"] for e in record["cx_events"]], name
        assert circuit.n_qubits == record["width"]
        out[name] = dict(width=circuit.n_qubits, bits=circuit.n_bits, ops=ops,
                         quantum_wires=[str(q) for q in circuit.qubits], classical_wires=[str(b) for b in circuit.bits],
                         source=record["source_qasm"], sha256=record["source_sha256"])
    (HERE/"results/circuits.json").write_text(json.dumps(out))


def schedules():
    from strict_comparison import StrictOracle, replay, HISTORY, ks
    from standalone_methods import build_a2, build_b3
    from common import load_cases
    import strict_comparison as old
    with (old.ROOT/"results/strict_k2.csv").open() as f:
        ref = {(r["case"],r["method"]):int(r["makespan_us"]) for r in csv.DictReader(f)}
    for case in load_cases():
        if (case["case"],"A2") not in ref:
            continue
        target = HERE/"results/schedules"/f'{case["case"]}.json'
        if target.exists():
            continue
        oracle = StrictOracle(case)
        b0 = case["schedules"]["B0_CircPack"]
        groups = [b["jobs"] for b in b0["batches"]]
        assignments = [ks.improve_assignment(g,case,2,oracle,exact_limit=8,rounds=3)[0] for g in groups]
        b1 = ks.make_schedule("B1",groups,assignments,case,0)
        a2, diag = build_a2(case,2,StrictOracle)
        b3,_ = build_b3(case,2,StrictOracle)
        rows = {}
        for method, schedule in dict(B0=b0,B1=b1,B3=b3,A1=diag["a1"],A2=a2).items():
            score = replay(case,schedule,2)
            assert score == ref.get((case["case"],method),score), (case["case"],method,score)
            rows[method] = dict(legacy_us=score, batches=schedule["batches"])
        target.parent.mkdir(exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(case=case["case"],seed=case["seed"],n=case["n"],
            profile=case["profile"],jobs={j["id"]:j["name"] for j in case["queue"]},methods=rows)))
        tmp.replace(target)


if __name__ == "__main__":
    {"circuits":circuits,"schedules":schedules}[sys.argv[1]]()
