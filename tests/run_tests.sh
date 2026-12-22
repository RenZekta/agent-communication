#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export AC_STATE_DIR="$(mktemp -d)"
export PYTHONPATH="$PWD"
python3 -m unittest discover -s tests -v

