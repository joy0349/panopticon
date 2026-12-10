"""Raw embeddings for every cropped face, as Immich's ML service would return them.

usage: embed.py crops.npz recogniser.onnx out.csv
"""
import sys

import numpy as np
import onnxruntime as ort

d = np.load(sys.argv[1])
gpu = ("CUDAExecutionProvider", {"gpu_mem_limit": 2 << 30, "arena_extend_strategy": "kSameAsRequested"})
session = ort.InferenceSession(sys.argv[2], providers=[gpu, "CPUExecutionProvider"])
if session.get_providers()[0] != gpu[0]:
    sys.exit("the GPU is not being used; check LD_LIBRARY_PATH")
first = session.get_inputs()[0]
size = first.shape[0] if isinstance(first.shape[0], int) else 32
crops = d["crops"]
out = np.concatenate([
    session.run(None, {first.name: np.ascontiguousarray(
        ((crops[i:i + size].astype(np.float32) - 127.5) / 127.5).transpose(0, 3, 1, 2))})[0][:, :512]
    for i in range(0, len(crops), size)])
if not np.isfinite(out).all() or (np.linalg.norm(out, axis=1) == 0).any():
    sys.exit("bad embeddings")
with open(sys.argv[3], "w") as f:
    for face, vector in zip(d["id"], out):
        f.write(f'{face},"[{",".join(f"{v:.8g}" for v in vector)}]"\n')
print("embedded", len(out))
