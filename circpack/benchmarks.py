from pathlib import Path

from .qasm import load_qasm

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "benchmarks"
SMALL_BENCHMARKS = (
    "grover_n2", "fredkin_n3", "toffoli_n3", "3_17_13", "adder_n4",
    "4mod5-v1_22", "4gt13_92", "mod5mils_65",
)


def load_small_benchmarks():
    circuits = []
    for name in SMALL_BENCHMARKS:
        path = DATA_DIR / f"{name}.qasm"
        if not path.is_file():
            raise FileNotFoundError(f"Required paper benchmark input missing: {path}")
        circuits.append(load_qasm(path, circuit_id=name))
    return circuits
