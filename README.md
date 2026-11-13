# CircPack CPU reproduction

This project preserves the original logical implementation/results and adds audited compilation, actual MTS routing, original QCCDSim Analyzer runs, and independent QASM validation. Read [REPRODUCTION_REPORT.md](REPRODUCTION_REPORT.md) for the measured results and remaining gaps.

## Run

Use Python 3.10, CPU only. Two isolated environments avoid the incompatible NetworkX/NumPy/SciPy requirements of pytket 1.33.1 and MTS.

```bash
bash scripts/install_environments.sh
bash scripts/reproduce_all.sh
```

External sources are read from `/root/projects/external/{QCCDSim,MTS-QCCD-Compiler,QASMBench,PartIIProject}`; original files are not modified. Missing MTS can be downloaded from https://github.com/ashsaki/MTS-QCCD-Compiler and QASMBench from https://github.com/pnnl/QASMBench . Revisions/fingerprints are in `results/environment.json`. Original project checkpoint: `7a80f82`.

## Results

- `results/native_compilation/`: 14 Table 3 benchmarks, pinned CX/TK1 pipeline and native Quantinuum pass sensitivity.
- `results/table4_seed20554/`: all four methods and queue sizes, placements, merged QASM, physical CX shadow QASM, operation traces and logs.
- `results/table4_combined.csv`: measured logical metrics and explicitly labeled partial physical scores.
- `results/sampling_sweep/`: 30 queue seeds, means/SD and circuit frequencies.
- `results/multiworker_sweep/`: 10 seeds, 5 workers, 1000/2000/3000 jobs, plus Table 6 reference comparison. Uses the small-circuit pool; the original Table 6 input mix is unavailable.
- `results/figure7/` and `figures/`: actual MTS shuttle trends, three seeds, PDF/PNG.
- `results/cutoff_audit.json`: deterministic gate-accounting trace and exact sampling probability bound.
- `results/h2/`: credential evidence and prepared Figure 6 inputs. Cloud execution requires an authenticated, entitled Nexus account.
- `results/tests.log`, `results/invariants.log`, `results/table4_seed20554/validation/`: regression tests, physical invariants, Qiskit parsing and Aer equivalence checks.

## Interpretation

Makespan is logical layers, utilization is reserved rectangle area divided by qubit-time area, and LRF is `(serial_depth - makespan)/serial_depth`. CircPack closes batches after a whole circuit reaches/exceeds alpha=170. This follows Algorithm 2 and can overshoot the equation's strict threshold. Cutoffs exclude the final boundary, except Serial retains the paper's per-circuit count convention.

The real rectpack 0.2.2 MaxRectsBssf baseline uses area sorting, no rotation, and a single fixed-height strip. The paper does not publish its package configuration. Stable descending circuit width and earliest per-trap contiguous skyline placement implement Algorithm 2's prose; obvious pseudocode indexing/initialization errors are documented in the report.

MTS physically routes a CX interaction shadow with fixed initial physical mappings. Its default adds two communication buffer positions to each 10-data-ion trap. The trace validator checks this operational capacity of 12. It does not establish baseline legality on a strict capacity-10 device. MTS ignores 1Q/measurement/reset/cooling; its Analyzer scores and the original QCCDSim Analyzer outputs are explicitly partial legacy-model scores, distinct from end-to-end fidelity and shot-based PST. No calibrated H2 timing is inferred from logical layers.

RevLib unitary inputs lack readout; the loader appends terminal measurements and the merger resets measured wires. These added measurements repair actual qubit reuse semantics. For medium circuits that only measure output bits, a complete job-lifecycle adapter must additionally reset all reused unmeasured ancillas; the current Table 4 small circuits are covered by independent semantic checks.

## Individual commands

```bash
.venv-tket/bin/python scripts/compile_benchmarks_pytket.py
.venv-tket/bin/python scripts/compile_quantinuum_sensitivity.py
.venv-repro/bin/python -m circpack --seed 20554 --compiled-metrics results/native_compilation/compiled_metrics.csv --out results/table4_seed20554
.venv-repro/bin/python scripts/run_mts_physical.py --schedule results/table4_seed20554/schedule.json --out results/table4_seed20554/physical
.venv-repro/bin/python scripts/validate_independent_qasm.py --schedule results/table4_seed20554/schedule.json --out results/table4_seed20554/validation/qasm_all
.venv-repro/bin/python -m unittest discover -s tests -v
```

Detailed setup locks are `requirements-physical.lock` and `requirements-tket.lock`. Tests include boundary accounting, placement counterexamples, RevLib readout/reset, isolated root CX preservation and intentional physical resource-conflict rejection. The old `results/run-seed-20554/` artifacts remain intact.
