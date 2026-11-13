from __future__ import annotations

import re
from pathlib import Path

from .model import Circuit, Gate

QBIT = re.compile(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*\]")
QREG = re.compile(r"\bqreg\s+(\w+)\s*\[\s*(\d+)\s*\]")
CREG = re.compile(r"\bcreg\s+(\w+)\s*\[\s*(\d+)\s*\]")
GATE = re.compile(r"^([A-Za-z_]\w*)(?:\s*\((.*?)\))?\s+(.+?)\s*$")


def load_qasm(path: str | Path, circuit_id: str | None = None) -> Circuit:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    qregs: dict[str, tuple[int, int]] = {}
    cregs: dict[str, tuple[int, int]] = {}
    qoffset = coffset = 0
    for line in text.splitlines():
        line = line.split("//", 1)[0].strip()
        m = QREG.search(line)
        if m:
            qregs[m.group(1)] = (qoffset, int(m.group(2)))
            qoffset += int(m.group(2))
        m = CREG.search(line)
        if m:
            cregs[m.group(1)] = (coffset, int(m.group(2)))
            coffset += int(m.group(2))
    if not qregs or qoffset <= 0:
        raise ValueError(f"No qreg declaration found in {path}")

    def resolve(token: str, regs: dict[str, tuple[int, int]]) -> list[int]:
        token = token.strip()
        if token in regs:
            offset, size = regs[token]
            return list(range(offset, offset + size))
        m = QBIT.fullmatch(token)
        if not m or m.group(1) not in regs:
            raise ValueError(f"Unsupported register reference {token!r} in {path}")
        offset, size = regs[m.group(1)]
        idx = int(m.group(2))
        if idx >= size:
            raise ValueError(f"Out-of-range register reference {token!r} in {path}")
        return [offset + idx]

    last_layer = [-1] * qoffset
    raw_gates: list[Gate] = []
    twoq = 0
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line or line.startswith(("OPENQASM", "include", "qreg", "creg", "gate ", "opaque ")):
            continue
        if line.endswith("{") or line == "}" or line.startswith("if "):
            continue
        for stmt in (s.strip() for s in line.split(";") if s.strip()):
            if stmt.startswith("barrier"):
                refs = [x.strip() for x in stmt[len("barrier"):].split(",")]
                qs = [q for ref in refs for q in resolve(ref, qregs)]
                layer = max((last_layer[q] for q in qs), default=-1) + 1
                for q in qs:
                    last_layer[q] = layer
                continue
            if stmt.startswith("measure"):
                lhs, rhs = stmt[len("measure"):].split("->", 1)
                qvalues = resolve(lhs.strip(), qregs)
                cvalues = resolve(rhs.strip(), cregs)
                if len(qvalues) != len(cvalues):
                    raise ValueError(f"Mismatched measure registers in {path}: {stmt}")
                for q, c in zip(qvalues, cvalues):
                    layer = last_layer[q] + 1
                    last_layer[q] = layer
                    raw_gates.append(Gate("measure", (q,), (c,), layer, None, stmt))
                continue
            m = GATE.match(stmt)
            if not m:
                raise ValueError(f"Unsupported OpenQASM statement in {path}: {stmt}")
            name, params, argstr = m.groups()
            args = [a.strip() for a in argstr.split(",")]
            if name.lower() == "reset":
                qargs = [resolve(a, qregs) for a in args]
                for qgroup in qargs:
                    for q in qgroup:
                        layer = last_layer[q] + 1
                        last_layer[q] = layer
                        raw_gates.append(Gate("reset", (q,), (), layer, None, stmt))
                continue
            qargs = [resolve(a, qregs) for a in args]
            count = max(len(v) for v in qargs)
            if any(len(v) not in (1, count) for v in qargs):
                raise ValueError(f"Incompatible vector gate arguments in {path}: {stmt}")
            for i in range(count):
                qs = tuple(v[0] if len(v) == 1 else v[i] for v in qargs)
                layer = max(last_layer[q] for q in qs) + 1
                for q in qs:
                    last_layer[q] = layer
                raw_gates.append(Gate(name.lower(), qs, (), layer, params, stmt))
                if len(qs) == 2:
                    twoq += 1
                elif name.lower() == "ccx":
                    twoq += 6
                elif name.lower() in {"cswap", "fredkin"}:
                    twoq += 8
    source_qubits = tuple(sorted({q for g in raw_gates for q in g.qubits}))
    # The RevLib unitary benchmarks in Table 3 have no explicit readout. A
    # circuit job needs a result, so model the conventional terminal readout of
    # every active wire. The merged-QASM writer then inserts a reset after each
    # measurement, matching the paper's execution-handler behavior.
    if not any(g.name == "measure" for g in raw_gates):
        for i, q in enumerate(source_qubits):
            raw_gates.append(Gate("measure", (q,), (coffset + i,),
                                  last_layer[q] + 1, None, "appended terminal readout"))
    source_classical = tuple(sorted({c for g in raw_gates for c in g.classical}))
    qmap = {q: i for i, q in enumerate(source_qubits)}
    cmap = {c: i for i, c in enumerate(source_classical)}
    gates = tuple(Gate(g.name, tuple(qmap[q] for q in g.qubits),
                       tuple(cmap[c] for c in g.classical), g.layer, g.params, g.source)
                  for g in raw_gates)
    depth = max((g.layer for g in gates), default=-1) + 1
    return Circuit(circuit_id or path.stem, path.stem, path, len(source_qubits), depth,
                   twoq, gates, source_qubits, len(source_classical), source_classical)

