#!/bin/bash
# runs inside the Immich host as root: throwaway CPU environment under /opt/face-convert, then converts and checks
set -euo pipefail
cd /opt/face-convert
if [ ! -x venv/bin/python ]; then
  /opt/immich/app/machine-learning/ml-venv/bin/python -m venv venv
  venv/bin/pip install -q --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
  venv/bin/pip install -q --no-cache-dir onnx safetensors omegaconf easydict numpy
fi
venv/bin/pip list 2>/dev/null | grep -i -E '^(torch|onnx|safetensors|omegaconf|easydict|numpy) '
mkdir -p out && chown nobody out
chmod -R a+rX repos venv /opt/face-convert
for name in ${1:-ir101 vit_base_kprpe}; do
  repo=$(echo repos/cvlface_adaface_${name}_webface12m)
  runuser -u nobody -- env HOME=/tmp nice -n 10 venv/bin/python -I /opt/face-convert/convert.py "$repo" "out/$name.onnx"
  runuser -u nobody -- /opt/immich/app/machine-learning/ml-venv/bin/python -I /opt/face-convert/check.py "out/$name.onnx"
done
