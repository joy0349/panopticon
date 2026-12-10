"""Re-detect every face Immich knows and save the aligned 112x112 crops, using Immich's own geometry.

usage: crops.py faces.csv detector.onnx crops.npz
"""
import csv
import importlib.util
import sys
import types

import cv2  # noqa: F401  (fails early if OpenCV is missing)
import numpy as np
import onnxruntime as ort
from PIL import Image

ML = "/opt/immich/app/machine-learning/immich_ml"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# _ops needs one helper from transforms; stand in for the package so no service settings are read
for pkg in ("immich_ml", "immich_ml.models"):
    sys.modules[pkg] = types.ModuleType(pkg)
transforms = load("immich_ml.models.transforms", f"{ML}/models/transforms.py")
ops = load("ops", f"{ML}/models/facial_recognition/_ops.py")


def iou(a, b):
    w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - w * h
    return w * h / union if union > 0 else 0.0


def detect(session, image):
    canvas, scale = transforms.letterbox(image, ops.DET_SIZE)
    blob = transforms.normalize(canvas.astype(np.float32), mean=127.5, std=128).transpose(2, 0, 1)[None]
    scores, boxes, kps = ops.decode_scrfd(session.run(None, {session.get_inputs()[0].name: blob}), ops.DET_SIZE)
    keep = scores >= 0.3
    scores, boxes, kps = scores[keep], boxes[keep] / scale, kps[keep] / scale
    order = ops.nms(boxes, scores)
    return boxes[order], kps[order].reshape(-1, 5, 2)


def main(faces_csv, model, out):
    csv.field_size_limit(10**7)
    rows = list(csv.DictReader(open(faces_csv)))
    gpu = ("CUDAExecutionProvider", {"gpu_mem_limit": 1 << 30, "arena_extend_strategy": "kSameAsRequested"})
    session = ort.InferenceSession(model, providers=[gpu, "CPUExecutionProvider"])
    if session.get_providers()[0] != gpu[0]:
        sys.exit("the GPU is not being used; check LD_LIBRARY_PATH")
    kept, crops, missed, bad = [], [], 0, 0
    path = image = found = None
    for n, row in enumerate(rows):
        if n % 500 == 0:
            print(f"{n}/{len(rows)} faces", flush=True)
        if row["path"] != path:
            path = row["path"]
            try:
                image = np.asarray(transforms.decode_pil(Image.open(path)))
                found = detect(session, image)
            except OSError:
                image = None
        if image is None:
            bad += 1
            continue
        sx = image.shape[1] / int(row["imageWidth"])
        sy = image.shape[0] / int(row["imageHeight"])
        box = [int(row["boundingBoxX1"]) * sx, int(row["boundingBoxY1"]) * sy,
               int(row["boundingBoxX2"]) * sx, int(row["boundingBoxY2"]) * sy]
        overlaps = [iou(box, b) for b in found[0]]
        if not overlaps or max(overlaps) < 0.5:
            missed += 1
            continue
        crops.append(ops.align_face(image, found[1][int(np.argmax(overlaps))]).astype(np.uint8))
        kept.append(row)
    stored = np.array([np.fromstring(r["stored"][1:-1], sep=",") for r in kept], dtype=np.float32)
    np.savez(out, crops=np.stack(crops), stored=stored,
             **{k: np.array([r[k] for r in kept]) for k in ("id", "assetId", "person", "day")},
             named=np.array([r["named"] == "1" for r in kept]))
    print(f"faces {len(rows)}, cropped {len(kept)}, not re-detected {missed}, unreadable {bad}, "
          f"named cropped {sum(r['named'] == '1' for r in kept)} of {sum(r['named'] == '1' for r in rows)}")


if __name__ == "__main__":
    main(*sys.argv[1:])
