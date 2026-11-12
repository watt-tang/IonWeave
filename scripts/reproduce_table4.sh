#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m circpack --sizes 20 100 150 200 --seed "${SEED:-20554}" --workers 1 --out "${OUT:-results/run-seed-${SEED:-20554}}"
