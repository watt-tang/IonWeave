#!/usr/bin/env bash
set -euo pipefail
cd /root/projects/circpack
.venv-repro/bin/python -m unittest discover -s experiments/servicepack_ablation/tests -v
.venv-repro/bin/python experiments/servicepack_ablation/run_ablation.py "$@"
