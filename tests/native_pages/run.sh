#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
"${PITCH_PYTHON:-$PWD/.venv/bin/python}" -m unittest discover -s tests/native_pages -v
