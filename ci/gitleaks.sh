#!/usr/bin/env bash
set -euo pipefail
v=8.30.1
d=$(mktemp -d); cd "$d"
base=https://github.com/gitleaks/gitleaks/releases/download/v$v
curl -sSLf -o gl.tgz "$base/gitleaks_${v}_linux_x64.tar.gz"
curl -sSLf -o sums.txt "$base/gitleaks_${v}_checksums.txt"
grep "linux_x64.tar.gz" sums.txt | sed 's#  .*#  gl.tgz#' | sha256sum -c -
tar -xzf gl.tgz gitleaks
cd - >/dev/null
"$d/gitleaks" git . --no-banner --redact
"$d/gitleaks" dir . --no-banner --redact
