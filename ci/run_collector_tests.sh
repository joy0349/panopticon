#!/usr/bin/env bash
# The pipeline collectors have plain-assert test scripts that import their sibling module, so each runs from its own folder.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
for t in "$root"/pipeline/collectors/*/test_*.py; do
  echo "== $t"
  (cd "$(dirname "$t")" && python "$(basename "$t")")
done
