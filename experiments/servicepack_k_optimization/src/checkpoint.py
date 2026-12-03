#!/usr/bin/env python3
"""Record immutable inputs and source hashes before optimizer experiments."""
from __future__ import annotations
import hashlib, json, platform, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parents[1]
KDIR = ROOT / "experiments/servicepack_k_parallel"
RES = HERE / "results"

def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

def main():
    RES.mkdir(parents=True, exist_ok=True)
    status = subprocess.check_output(["git", "status", "--short"], cwd=ROOT, text=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    (RES / "initial_git_status.txt").write_text(status, encoding="utf-8")
    paths = sorted([*KDIR.glob("src/*.py"), *KDIR.glob("tests/*.py"),
                    KDIR / "README.md", KDIR / "FINAL_REPORT.md", KDIR / "run_all.sh",
                    KDIR / "requirements.txt"])
    frozen = [KDIR / "results/all_schedules_frozen.json.gz",
              KDIR / "results/input_queue_manifest_frozen.json.gz",
              KDIR / "results/compiled_cx_frozen.json",
              KDIR / "results/e2_queue_metrics.csv",
              KDIR / "results/e2_batch_records.csv",
              KDIR / "results/e2_placements.csv",
              KDIR / "results/e2_event_traces_sample.csv.gz",
              KDIR / "results/e2_cpu_benchmark_repeats.csv",
              KDIR / "results/e2_search_diagnostics.json"]
    missing = [str(p) for p in frozen if not p.is_file()]
    if missing:
        raise FileNotFoundError(missing)
    meta = {
        "git_head": head,
        "git_status_snapshot": "results/initial_git_status.txt",
        "python": sys.version,
        "platform": platform.platform(),
        "frozen_source_hashes": {str(p.relative_to(ROOT)): digest(p) for p in paths},
        "frozen_data_hashes": {str(p.relative_to(ROOT)): digest(p) for p in frozen},
        "input_policy": "read-only references to existing frozen data; no queue regeneration",
        "baseline_commit": head,
    }
    (RES / "checkpoint.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps({"git_head": head, "source_files": len(paths),
                      "data_files": len(frozen), "checkpoint": "PASS"}, indent=2))

if __name__ == "__main__": main()
