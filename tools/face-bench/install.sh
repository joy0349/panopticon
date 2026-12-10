#!/bin/bash
# On the Immich host, as root. Puts AdaFace ViT-B in Immich's "antelopev2" slot and restarts the ML service.
# Immich keeps using whatever model its settings name until apply.sh changes them.
set -euo pipefail
cache=/opt/immich/cache/facial-recognition
slot=$cache/antelopev2
[ ! -e $slot ] || { echo "$slot already exists"; exit 1; }
install -d -o immich -g immich $slot $slot/detection $slot/recognition
# the antelopev2 detector is byte for byte the buffalo_l one
install -o immich -g immich -m 644 $cache/buffalo_l/detection/model.onnx $slot/detection/model.onnx
install -o immich -g immich -m 644 /opt/face-convert/out/vit_base_kprpe.onnx $slot/recognition/model.onnx
cat > $slot/README.panopticon <<'TXT'
NOT the real antelopev2. recognition/model.onnx is AdaFace ViT-B KP-RPE WebFace12M (batch of one).
Needs MACHINE_LEARNING_MAX_BATCH_SIZE__FACIAL_RECOGNITION=1 in /opt/immich/.env.
Source and rollback: tools/face-bench.
TXT
printf '\n# AdaFace ViT-B in the antelopev2 slot takes one face at a time\nMACHINE_LEARNING_MAX_BATCH_SIZE__FACIAL_RECOGNITION=1\n' >> /opt/immich/.env
systemctl restart immich-ml
systemctl start immich-web
sleep 20
systemctl is-active immich-ml immich-web
