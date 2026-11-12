# Benchmark provenance

The eight inputs are the circuits identified as IDs 1–8 in Table 3 of the CircPack paper. The check-in contains the upstream OpenQASM files without modifications.

| Circuit | Source file URL | Upstream |
|---|---|---|
| grover_n2 | https://github.com/pnnl/QASMBench/blob/master/small/grover_n2/grover_n2.qasm | PNNL QASMBench, BSD license |
| fredkin_n3 | https://github.com/pnnl/QASMBench/blob/master/small/fredkin_n3/fredkin_n3.qasm | PNNL QASMBench, BSD license |
| toffoli_n3 | https://github.com/pnnl/QASMBench/blob/master/small/toffoli_n3/toffoli_n3.qasm | PNNL QASMBench, BSD license |
| adder_n4 | https://github.com/pnnl/QASMBench/blob/master/small/adder_n4/adder_n4.qasm | PNNL QASMBench, BSD license |
| 3_17_13 | https://github.com/Veriqc/TDD/blob/main/Benchmarks/3_17_13.qasm | Veriqc/TDD benchmark mirror; source/license provenance should be confirmed before redistribution |
| 4mod5-v1_22 | https://github.com/chuanluocs/EffectiveQM/blob/main/benchmarks/RevLib/4mod5-v1_22.qasm | EffectiveQM RevLib benchmark mirror; repository is GPL-3.0 |
| 4gt13_92 | https://github.com/chuanluocs/EffectiveQM/blob/main/benchmarks/RevLib/4gt13_92.qasm | EffectiveQM RevLib benchmark mirror; repository is GPL-3.0 |
| mod5mils_65 | https://github.com/chuanluocs/EffectiveQM/blob/main/benchmarks/RevLib/mod5mils_65.qasm | EffectiveQM RevLib benchmark mirror; repository is GPL-3.0 |

The three RevLib mirror files declare 16 qubits but only touch 3 or 5. This implementation compacts the set of used wires for width/mapping; `Gate.qubits` in the schedule uses compact logical wire IDs, and `source_qubit_ids` preserves the source indices. SHA-256 checksums are recorded in `SHA256SUMS`.
