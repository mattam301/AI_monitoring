"""What happens to an image between sender and receiver: saving, laundering by the sender, or sanitizing by the system.

Spec strings, as used in configs:
    none            identity
    jpeg:Q          JPEG at quality Q (PIL)
    noise:S         additive Gaussian noise with standard deviation S (seeded per image), clipped to [0, 1]
    resize:F        downscale by factor F with antialiased bicubic, then back to the original size
    vae:NAME        one round trip through the autoencoder registered as NAME (hypothesis H4)
Every output is quantized to 8 bits, as a saved image file would be.
"""

from __future__ import annotations

import hashlib
import io
import math
from typing import Callable

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

from latent_trilemma.vae import Autoencoder

Transform = Callable[[torch.Tensor, str], torch.Tensor]  # (image [1,3,H,W], image_id) -> image


def quantize(image: torch.Tensor) -> torch.Tensor:
    return (image.clamp(0, 1) * 255).round() / 255


def to_pil(image: torch.Tensor) -> Image.Image:
    array = (image[0].clamp(0, 1).permute(1, 2, 0).cpu().numpy() * 255).round().astype(np.uint8)
    return Image.fromarray(array)


def from_pil(picture: Image.Image, device: torch.device) -> torch.Tensor:
    array = np.asarray(picture.convert("RGB"), dtype=np.float32) / 255
    return torch.from_numpy(array).permute(2, 0, 1)[None].to(device)


def gaussian_blur(image: torch.Tensor, sigma: float) -> torch.Tensor:
    """Separable Gaussian blur of [B, C, H, W] with reflect padding; sigma in pixels (0 = unchanged)."""
    if sigma <= 0:
        return image.clone()
    radius = max(1, math.ceil(3 * sigma))
    x = torch.arange(-radius, radius + 1, dtype=image.dtype, device=image.device)
    kernel = torch.exp(-0.5 * (x / sigma) ** 2)
    kernel = kernel / kernel.sum()
    channels = image.shape[1]
    out = F.pad(image, (radius, radius, 0, 0), mode="reflect")
    out = F.conv2d(out, kernel.view(1, 1, 1, -1).repeat(channels, 1, 1, 1), groups=channels)
    out = F.pad(out, (0, 0, radius, radius), mode="reflect")
    return F.conv2d(out, kernel.view(1, 1, -1, 1).repeat(channels, 1, 1, 1), groups=channels)


def blur_to_psnr(image: torch.Tensor, target_db: float, iterations: int = 30) -> torch.Tensor:
    """The Gaussian blur of `image` whose PSNR against `image` is closest to `target_db` (bisection on sigma).
    Blur only lowers PSNR as sigma grows, so the search is monotone; sigma is capped at 8 pixels."""
    from latent_trilemma.metrics import psnr

    if not math.isfinite(target_db):
        return image.clone()
    low, high = 0.0, 8.0
    if psnr(gaussian_blur(image, high), image) > target_db:
        return gaussian_blur(image, high)
    for _ in range(iterations):
        middle = (low + high) / 2
        if psnr(gaussian_blur(image, middle), image) > target_db:
            low = middle
        else:
            high = middle
    return gaussian_blur(image, (low + high) / 2)


def _seed(image_id: str, spec: str) -> int:
    return int(hashlib.sha256(f"{image_id}|{spec}".encode()).hexdigest()[:8], 16)


def parse(spec: str, vaes: dict[str, Autoencoder]) -> Transform:
    name, _, arg = spec.partition(":")
    if name == "none":
        return lambda image, _id: quantize(image)
    if name == "jpeg":
        quality = int(arg)

        def jpeg(image: torch.Tensor, _id: str) -> torch.Tensor:
            buffer = io.BytesIO()
            to_pil(image).save(buffer, format="JPEG", quality=quality)
            buffer.seek(0)
            return from_pil(Image.open(buffer), image.device)

        return jpeg
    if name == "noise":
        sigma = float(arg)

        def noise(image: torch.Tensor, image_id: str) -> torch.Tensor:
            generator = torch.Generator().manual_seed(_seed(image_id, spec))
            return quantize(image + sigma * torch.randn(image.shape, generator=generator).to(image.device))

        return noise
    if name == "resize":
        factor = float(arg)

        def resize(image: torch.Tensor, _id: str) -> torch.Tensor:
            h, w = image.shape[-2:]
            small = F.interpolate(image, size=(max(1, round(h * factor)), max(1, round(w * factor))), mode="bicubic", antialias=True, align_corners=False)
            return quantize(F.interpolate(small, size=(h, w), mode="bicubic", align_corners=False))

        return resize
    if name == "vae":
        if arg not in vaes:
            raise KeyError(f"transform {spec!r} names an unknown VAE; known: {sorted(vaes)}")
        vae = vaes[arg]
        return lambda image, _id: quantize(vae.decode(vae.encode(image)).to(image.device))
    raise ValueError(f"unknown transform {spec!r}")
