#!/usr/bin/env python3
"""Freeze reproducibility metadata and SHA-256 digests for this experiment."""
from __future__ import annotations
import hashlib,json,platform,subprocess,sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
RES=HERE/"results"

def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
    return h.hexdigest()
def main():
    source_paths=sorted([*HERE.glob("src/*.py"),*HERE.glob("tests/*.py"),HERE/"run_all.sh",HERE/"README.md",HERE/"requirements.txt",HERE/"FINAL_REPORT.md"])
    result_paths=sorted(p for p in RES.iterdir() if p.is_file() and p.name!="metadata.json")
    try:head=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    except Exception:head="unknown"
    try:status=subprocess.check_output(["git","status","--short"],cwd=ROOT,text=True)
    except Exception:status="unknown"
    metadata={"git_head_at_experiment_start":(RES/"git_head.txt").read_text().strip(),
        "git_head_at_metadata_write":head,"initial_status_snapshot":"results/initial_git_status.txt",
        "git_status_at_metadata_write":status,
        "python":{"version":sys.version,"implementation":platform.python_implementation(),
                  "platform":platform.platform()},
        "parameters":{"traps":2,"capacity_per_trap":10,"comm_cap":0,
          "alpha":170,"alpha_semantics":"close a nonterminal batch after whole-circuit cumulative CX count reaches or overshoots alpha",
          "cx_duration_us":100,"K_values_frozen":[1,2,3,4],"K_values_new_schedules":[2,3,4],
          "primary_e2_selection":"5 evenly spaced seeds in each frozen family/N/profile stratum; 80 of 480 queues",
          "resource_model":"per-Trap abstract CX concurrency; not a measured Gate Zone count"},
        "frozen_inputs_sha256":{p.name:sha(p) for p in RES.glob("*_frozen.*")},
        "source_sha256":{str(p.relative_to(HERE)):sha(p) for p in source_paths if p.exists()},
        "result_sha256":{p.name:sha(p) for p in result_paths},
        "reproduction_commands":[
          "./experiments/servicepack_k_parallel/run_all.sh",
          "PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python experiments/servicepack_k_parallel/src/make_e2_expanded_manifest.py --per-stratum 5",
          "PYTHONDONTWRITEBYTECODE=1 ./.venv-repro/bin/python experiments/servicepack_k_parallel/src/run_e2_chunked.py --manifest experiments/servicepack_k_parallel/results/e2_expanded_manifest.json --chunk-size 16 --reuse-edge32 --trace-sample-cases 8"],
        "cpu_only":True,"no_H2_or_paid_API":True}
    (RES/"metadata.json").write_text(json.dumps(metadata,indent=2),encoding="utf-8")
    print(f"wrote metadata for {len(source_paths)} source and {len(result_paths)} result files")
if __name__=="__main__":main()
