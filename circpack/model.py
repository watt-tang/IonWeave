from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Gate:
    name: str
    qubits: tuple[int, ...]
    classical: tuple[int, ...] = ()
    layer: int = 0
    params: str | None = None
    source: str = ""


@dataclass(frozen=True)
class Circuit:
    circuit_id: str
    name: str
    qasm_path: Path
    width: int
    depth: int
    two_qubit_gates: int
    gates: tuple[Gate, ...] = ()
    source_qubit_ids: tuple[int, ...] = ()
    classical_width: int = 0
    source_classical_ids: tuple[int, ...] = ()


@dataclass
class Placement:
    circuit_id: str
    circuit_name: str
    worker_id: int
    batch: int
    start_layer: int
    end_layer: int
    global_start_layer: int
    global_end_layer: int
    qubit_start: int
    source_qubit_ids: list[int]
    qubit_mapping: list[int]
    trap_ids: list[int]
    two_qubit_gates: int
    width: int
    depth: int
    qasm_path: str


@dataclass
class WorkerSchedule:
    worker_id: int
    placements: list[Placement] = field(default_factory=list)
    makespan: int = 0
    batch_makespans: list[int] = field(default_factory=list)
    cutoffs: int = 0
    scheduling_seconds: float = 0.0


@dataclass
class MethodResult:
    method: str
    workers: list[WorkerSchedule]
    serial_depth: int
    makespan: int
    average_utilization: float
    lrf_percent: float | None
    cutoffs: int
    scheduling_seconds: float
    shuttles: int | None = None
    fidelity: float | None = None

