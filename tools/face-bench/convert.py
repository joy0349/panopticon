"""Convert a CVLFace recogniser (safetensors + its model code) to a one-input ONNX file.

usage: convert.py repo_dir out.onnx
Runs as an unprivileged user. Imports Python from repo_dir, which must have been reviewed first.
The few training-only imports are replaced by stand-ins so nothing extra is installed or built.
"""
import os
import sys
import types

import numpy as np
import torch
from omegaconf import OmegaConf
from safetensors.torch import load_file

# where the five landmarks sit in an ArcFace-aligned 112x112 crop (the alignment Immich uses)
TEMPLATE = [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]]


def stand_in(name, **members):
    module = types.ModuleType(name)
    module.__dict__.update(members)
    sys.modules[name] = module
    return module


def stand_ins():
    stand_in("torchvision", transforms=stand_in("torchvision.transforms"))
    stand_in("fvcore")
    stand_in("fvcore.nn", flop_count=None)  # only used to report model size
    for name in ("timm", "timm.models"):
        stand_in(name)
    stand_in("timm.models.layers", DropPath=lambda rate: torch.nn.Identity(), to_2tuple=lambda x: (x, x),
             trunc_normal_=torch.nn.init.trunc_normal_)
    # without this the model package tries to compile a training-only extension with setup.py
    base = "models.vit_kprpe.RPE.rpe_ops"
    stand_in(base + ".rpe_index", RPEIndexFunction=None)


class OneInput(torch.nn.Module):
    def __init__(self, model, keypoints):
        super().__init__()
        self.model = model
        self.register_buffer("keypoints", torch.tensor(TEMPLATE) / 112 if keypoints else None)

    def forward(self, x):
        if self.keypoints is None:
            return self.model(x)
        return self.model(x, keypoints=self.keypoints.unsqueeze(0).expand(x.shape[0], -1, -1))


def main(repo, out):
    stand_ins()
    os.chdir(repo)
    sys.path.insert(0, repo)
    from models import get_model

    config = OmegaConf.load("pretrained_model/model.yaml")
    model = get_model(config)
    state = {k.removeprefix("model."): v for k, v in load_file("model.safetensors").items()}
    model.load_state_dict(state, strict=True)  # a silently half-loaded network would score nonsense
    kprpe = "kprpe" in config.yaml_path
    net = OneInput(model, kprpe).eval()
    # the keypoint network traces with the batch size baked in, so it is exported for one face at a time
    first, axes = (1, None) if kprpe else (2, {"input": {0: "batch"}, "embedding": {0: "batch"}})
    sample = torch.from_numpy(np.random.default_rng(0).uniform(-1, 1, (4, 3, 112, 112)).astype(np.float32))
    with torch.no_grad():
        expected = net(sample)
        expected = expected[0] if isinstance(expected, (tuple, list)) else expected
        torch.onnx.export(net, (sample[:first],), out, input_names=["input"], output_names=["embedding"],
                          dynamic_axes=axes, opset_version=17, dynamo=False)
    np.savez(out + ".check.npz", sample=sample.numpy(), expected=expected[:, :512].numpy())
    print("converted", out, os.path.getsize(out))


if __name__ == "__main__":
    main(*map(os.path.abspath, sys.argv[1:3]))
