# -*- coding: utf-8 -*-
"""Sprite-Codex seamless tile nodes for ComfyUI (local, dependency-free).

The Sprite-Codex harness copies this file into ComfyUI/custom_nodes.
FLUX.2 is a transformer with fixed positional encoding, so every denoising
step is shown the latent rolled by a different wrap-around offset and the
prediction is rolled back. The image border therefore never settles in one
place, and the VAE decodes with circular padding.
"""
import random

import torch
import torch.nn.functional as F


def roll_offsets(seed, step, h, w):
    """Deterministic per-step wrap offset, kept away from zero."""
    rng = random.Random((int(seed) * 1000003) ^ (int(step) * 7919))
    dy = rng.randrange(max(1, h // 8), max(2, h - h // 8))
    dx = rng.randrange(max(1, w // 8), max(2, w - w // 8))
    return dy % h, dx % w


def wrap_pad(x, pad):
    """Circular padding on the last two dims."""
    return F.pad(x, (pad, pad, pad, pad), mode="circular")


class SpriteCodexTileModel:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "model": ("MODEL",),
            "seed": ("INT", {"default": 0, "min": 0, "max": 0xffffffffffffffff}),
        }}

    RETURN_TYPES = ("MODEL",)
    FUNCTION = "patch"
    CATEGORY = "sprite_codex"

    def patch(self, model, seed):
        m = model.clone()
        prev = m.model_options.get("model_function_wrapper")

        def wrapper(apply_model, args):
            x = args["input"]
            h, w = x.shape[-2], x.shape[-1]
            t = float(args["timestep"].flatten()[0])
            dy, dx = roll_offsets(seed, int(round(t * 10000)), h, w)
            a = dict(args)
            a["input"] = torch.roll(x, (dy, dx), dims=(-2, -1))
            if prev is not None:
                out = prev(apply_model, a)
            else:
                out = apply_model(a["input"], a["timestep"], **a["c"])
            return torch.roll(out, (-dy, -dx), dims=(-2, -1))

        m.set_model_unet_function_wrapper(wrapper)
        return (m,)


class SpriteCodexWrapDecode:
    """VAE decode with circular latent padding, cropped back to size."""

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "samples": ("LATENT",),
            "vae": ("VAE",),
            "pad": ("INT", {"default": 6, "min": 1, "max": 32}),
        }}

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "decode"
    CATEGORY = "sprite_codex"

    def decode(self, samples, vae, pad):
        x = samples["samples"]
        h, w = x.shape[-2], x.shape[-1]
        p = min(int(pad), h - 1, w - 1)
        img = vae.decode(wrap_pad(x, p))
        if len(img.shape) == 5:
            img = img.reshape(-1, img.shape[-3], img.shape[-2], img.shape[-1])
        s = img.shape[1] // (h + 2 * p)
        img = img[:, p * s:(p + h) * s, p * s:(p + w) * s, :]
        return (img.contiguous(),)


NODE_CLASS_MAPPINGS = {
    "SpriteCodexTileModel": SpriteCodexTileModel,
    "SpriteCodexWrapDecode": SpriteCodexWrapDecode,
}
