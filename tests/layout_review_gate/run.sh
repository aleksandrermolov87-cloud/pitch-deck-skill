#!/bin/bash
set -euo pipefail
SKILL=$(cd "$(dirname "$0")/../.." && pwd)
GATE_PYTHON=${PITCH_PYTHON:-"$SKILL/.venv/bin/python"}
if [ ! -x "$GATE_PYTHON" ]; then GATE_PYTHON=python3; fi
"$GATE_PYTHON" -I -m unittest discover -s "$SKILL/tests/layout_review_gate" -p 'test_*.py' -v
