#!/usr/bin/env bash
# Lint every bash script in the repository. Most scripts have no .sh suffix, so they are found by shebang.
set -euo pipefail
cd "$(dirname "$0")/.."
list() { git ls-files 2>/dev/null || find . -type f -not -path './.git*' -not -path './web/*' -not -path './clients/*' | sed 's#^\./##'; }
files=$(list | while read -r f; do
  case "$f" in web/*|clients/*) continue;; esac
  [ -f "$f" ] || continue
  head -c 64 "$f" | head -n1 | grep -qE '^#!.*\b(ba)?sh\b' && echo "$f"
  case "$f" in *.sh) echo "$f";; esac
done | sort -u)
echo "$files" | sed 's/^/  /'
# SC1091: sourced files are not followed; SC2016/SC2034 are noisy for env-file templates
# shellcheck disable=SC2086
shellcheck -S warning -e SC1091 -x $files
