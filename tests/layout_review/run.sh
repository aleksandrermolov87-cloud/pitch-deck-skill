#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
PY=${PITCH_PYTHON:-"$PWD/.venv/bin/python"}
"$PY" -m unittest discover -s tests/layout_review -v
if [[ "${LAYOUT_REVIEW_BROWSER_TEST:-0}" == "1" ]]; then
  QA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/layout-review-qa.XXXXXX")"
  trap 'rm -rf "$QA_DIR"' EXIT
  "$PY" tests/layout_review/make_fixture.py "$QA_DIR"
  PITCH_PYTHON="$PY" node tests/layout_review/test_board.cjs "$QA_DIR/out/choice-site"
  PITCH_PYTHON="$PY" node tests/layout_review/test_live_board.cjs
fi
