#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m circpack --sizes 1000 2000 3000 --seed "${SEED:-20554}" --workers 5 --methods circpack --out "${OUT:-results/multiworker-seed-${SEED:-20554}}"
