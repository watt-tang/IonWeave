#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
python3.10 -m venv .venv-repro
python3.10 -m venv .venv-tket
.venv-repro/bin/pip install -r requirements-physical.lock
.venv-tket/bin/pip install -r requirements-tket.lock
