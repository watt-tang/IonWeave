#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$repo_root"
mkdir -p experiments/servicepack_3d_exploration/results/reproduction
sha256sum -c experiments/servicepack_3d_exploration/frozen_snapshot/snapshot_manifest.sha256 \
  > experiments/servicepack_3d_exploration/results/reproduction/frozen_snapshot_check.log
.venv-repro/bin/python experiments/servicepack_3d_exploration/verify_frozen_restore.py \
  > experiments/servicepack_3d_exploration/results/reproduction/frozen_snapshot_restore_check.log
.venv-repro/bin/python experiments/servicepack_3d_exploration/probe_workloads.py
.venv-repro/bin/python -m unittest discover -s experiments/servicepack_3d_exploration/tests -v \
  2>&1 | tee experiments/servicepack_3d_exploration/results/reproduction/tests.log
.venv-repro/bin/python experiments/servicepack_3d_exploration/plot_results.py
