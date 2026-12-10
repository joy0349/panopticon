"""Does the ONNX file give the same embeddings as the original network? usage: check.py model.onnx"""
import sys

import numpy as np
import onnxruntime as ort

d = np.load(sys.argv[1] + ".check.npz")
session = ort.InferenceSession(sys.argv[1], providers=["CPUExecutionProvider"])
batch = session.get_inputs()[0].shape[0]
step = batch if isinstance(batch, int) else len(d["sample"])
out = np.concatenate([session.run(None, {"input": d["sample"][i:i + step]})[0]
                      for i in range(0, len(d["sample"]), step)])[:, :512]
a, b = out, d["expected"]
cos = (a * b).sum(1) / np.linalg.norm(a, axis=1) / np.linalg.norm(b, axis=1)
print("cosine to original", cos.min().round(6))
sys.exit(0 if cos.min() > 0.9999 else 1)
