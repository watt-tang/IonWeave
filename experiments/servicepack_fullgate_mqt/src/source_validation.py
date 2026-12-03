"""Cross-check complete source semantics with Qiskit's independent QASM parser."""
import json
from qiskit import QuantumCircuit, qasm2
from qiskit.quantum_info import Operator
from evaluate import ROOT, RESULTS, normalize


def main():
    circuits=json.loads((RESULTS/"circuits.json").read_text())
    native=normalize(circuits)
    rows={}
    for name,c in circuits.items():
        source=qasm2.load(ROOT.parents[1]/c["source"],custom_instructions=qasm2.LEGACY_CUSTOM_INSTRUCTIONS)
        wire={q:f"{reg.name}[{i}]" for reg in source.qregs for i,q in enumerate(reg)}
        bit={b:f"{reg.name}[{i}]" for reg in source.cregs for i,b in enumerate(reg)}
        original=QuantumCircuit(c["width"])
        readout=set()
        for inst in source.data:
            g=inst.operation.name
            if g=="barrier":
                continue
            qs=[c["quantum_wires"].index(wire[q]) for q in inst.qubits]
            if g=="measure":
                readout.add((qs[0],c["classical_wires"].index(bit[inst.clbits[0]])))
                continue
            assert not inst.clbits and g!="reset"
            original.append(inst.operation,qs)
        lower=QuantumCircuit(c["width"])
        expected=set()
        for op in native[name]:
            if op["gate"]=="measure":
                expected.add((op["qubits"][0],op["bits"][0]))
            elif op["gate"]!="barrier":
                getattr(lower,op["gate"])(*op["params"],*op["qubits"])
        assert expected==readout, name
        assert Operator(lower).equiv(Operator(original)), name
        rows[name]=dict(qasm_operator_equivalent=True,measurement_map_verified=True,
                        source_operations=len(source.data),native_operations=len(native[name]))
    (RESULTS/"source_validation.json").write_text(json.dumps(rows,indent=2))


if __name__=="__main__":
    main()
