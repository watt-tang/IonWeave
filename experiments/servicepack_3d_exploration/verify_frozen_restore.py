#!/usr/bin/env python3
"""Copy the immutable snapshot to a temporary restore root and compare hashes."""
import hashlib
import shutil
import tempfile
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
SNAP=HERE/"frozen_snapshot"/"prior"
NAMES=("servicepack_v2","servicepack_fast","servicepack_fidelity","circpack_paper_alignment")

def manifest(root:Path):
    result={}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h=hashlib.sha256(p.read_bytes()).hexdigest()
            result[p.relative_to(root).as_posix()]=h
    return result

with tempfile.TemporaryDirectory(prefix="servicepack_3d_restore_") as td:
    target=Path(td)
    for name in NAMES:
        shutil.copytree(SNAP/name,target/name)
        before=manifest(SNAP/name);after=manifest(target/name)
        if before!=after:
            raise SystemExit(f"RESTORE_MISMATCH {name}")
        current=manifest(ROOT/"experiments"/name)
        if before!=current:
            raise SystemExit(f"WORKTREE_DIFFERS_FROM_FROZEN_COPY {name}")
        print(f"RESTORE_OK {name}: {len(before)} files, hashes identical")
    print("ALL_FROZEN_EXPERIMENTS_RESTORABLE_AND_CURRENTLY_IDENTICAL")
