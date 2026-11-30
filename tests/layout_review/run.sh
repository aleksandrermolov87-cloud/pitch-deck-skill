#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
python3 -m unittest discover -s tests/layout_review -v
if [[ "${LAYOUT_REVIEW_BROWSER_TEST:-0}" == "1" ]]; then
  QA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/layout-review-qa.XXXXXX")"
  trap 'rm -rf "$QA_DIR"' EXIT
  python3 tests/layout_review/make_fixture.py "$QA_DIR"
  node tests/layout_review/test_board.cjs "$QA_DIR/out/choice-site"
fi
