"""Cover images.

Sources (config `images.source`):
    synthetic   procedural images generated offline: textures, colour patches, noise, checkerboards, gradients
    folder      every image file under `path` (for example photos or screenshots fetched by tools/fetch_images.py);
                `include` limits it to some subfolders (e.g. [desktop, web]); `mode: resize` (default) centre-crops
                and resizes, `mode: crop` takes a random native-resolution crop, re-drawn up to 20 times while its
                pixel standard deviation is below `min_std` (a blank crop carries nothing)
    cifar10     the CIFAR-10 test set via torchvision (optional dependency), upsampled as PatchSteg did
`images.strata` instead lists several named sources; each cover then records its stratum, and the analysis reports
every stratum separately. All covers are RGB, square, `resolution` pixels, float [1, 3, R, R] in [0, 1], 8-bit.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

SYNTHETIC_KINDS = ("texture", "patches", "noise", "checker", "gradient")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


@dataclass(frozen=True)
class Cover:
    image_id: str
    kind: str
    image: torch.Tensor  # [1, 3, R, R] on CPU
    stratum: str = "all"


def _quantize(x: torch.Tensor) -> torch.Tensor:
    return (x.clamp(0, 1) * 255).round() / 255


def synthetic(kind: str, resolution: int, seed: int) -> torch.Tensor:
    g = torch.Generator().manual_seed(seed)
    r = resolution
    if kind == "texture":  # smoothed multi-scale noise: a crude stand-in for natural texture
        image = torch.zeros(1, 3, r, r)
        for octave in range(2, int(math.log2(r)) + 1):
            size = 2**octave
            layer = torch.rand(1, 3, size, size, generator=g)
            image += F.interpolate(layer, size=(r, r), mode="bicubic", align_corners=False) / (1.6 ** (octave - 1))
        image = (image - image.amin()) / (image.amax() - image.amin()).clamp(min=1e-6)
    elif kind == "patches":
        cells = 8
        colours = torch.rand(1, 3, cells, cells, generator=g)
        image = F.interpolate(colours, size=(r, r), mode="nearest")
    elif kind == "noise":
        image = torch.rand(1, 3, r, r, generator=g)
    elif kind == "checker":
        block = max(1, r // 8)
        grid = ((torch.arange(r)[:, None] // block + torch.arange(r)[None, :] // block) % 2).float()
        image = grid.expand(1, 3, r, r).clone()
    elif kind == "gradient":
        ramp = torch.linspace(0, 1, r)
        tint = torch.rand(3, generator=g)
        image = (ramp[None, None, None, :] * tint[None, :, None, None]).expand(1, 3, r, r).clone()
    else:
        raise ValueError(f"unknown synthetic kind {kind!r}")
    return _quantize(image)


def _square(picture: Image.Image, resolution: int) -> torch.Tensor:
    picture = picture.convert("RGB")
    w, h = picture.size
    side = min(w, h)
    picture = picture.crop(((w - side) // 2, (h - side) // 2, (w - side) // 2 + side, (h - side) // 2 + side))
    picture = picture.resize((resolution, resolution), Image.Resampling.BICUBIC)
    array = np.asarray(picture, dtype=np.float32) / 255
    return torch.from_numpy(array).permute(2, 0, 1)[None]


def _native_crop(picture: Image.Image, resolution: int, rng: np.random.Generator, min_std: float) -> torch.Tensor:
    picture = picture.convert("RGB")
    w, h = picture.size
    if min(w, h) < resolution:  # too small for a native crop: scale the short side up to the resolution first
        scale = resolution / min(w, h)
        picture = picture.resize((max(resolution, round(w * scale)), max(resolution, round(h * scale))), Image.Resampling.BICUBIC)
        w, h = picture.size
    crop = None
    for _ in range(20):
        x, y = int(rng.integers(0, w - resolution + 1)), int(rng.integers(0, h - resolution + 1))
        crop = torch.from_numpy(np.asarray(picture.crop((x, y, x + resolution, y + resolution)), dtype=np.float32) / 255).permute(2, 0, 1)[None]
        if float(crop.std()) >= min_std:
            break
    assert crop is not None
    return crop


def load_cover_set(spec: dict, resolution: int, seed: int) -> list[Cover]:
    """Covers from one source, or from named `strata`; ids are prefixed with the stratum so they stay unique."""
    if "strata" not in spec:
        return [replace(c, stratum=spec.get("name", "all")) for c in load_covers(spec, resolution, seed)]
    covers: list[Cover] = []
    for index, stratum in enumerate(spec["strata"]):
        name = stratum["name"]
        covers += [replace(c, image_id=f"{name}/{c.image_id}", stratum=name) for c in load_covers(stratum, resolution, seed + 1000 * index)]
    return covers


def load_covers(spec: dict, resolution: int, seed: int) -> list[Cover]:
    source, n = spec["source"], int(spec["n"])
    if source == "synthetic":
        kinds = spec.get("kinds", list(SYNTHETIC_KINDS))
        return [Cover(f"syn{i:04d}", kinds[i % len(kinds)], synthetic(kinds[i % len(kinds)], resolution, seed + i)) for i in range(n)]
    if source == "folder":
        root = Path(spec["path"]).expanduser()
        include = spec.get("include")
        files = sorted(
            p for p in root.rglob("*")
            if p.suffix.lower() in IMAGE_SUFFIXES and (not include or p.relative_to(root).parts[0] in include)
        )
        if len(files) < n:
            raise ValueError(f"{root} has {len(files)} usable images (include={include}), need {n}")
        rng = np.random.default_rng(seed)
        chosen = sorted(rng.choice(len(files), size=n, replace=False))
        mode, min_std = spec.get("mode", "resize"), float(spec.get("min_std", 0.0))
        covers = []
        for i in chosen:
            picture = Image.open(files[i])
            pixels = _native_crop(picture, resolution, rng, min_std) if mode == "crop" else _square(picture, resolution)
            covers.append(Cover(files[i].stem, files[i].parent.name, _quantize(pixels)))
        return covers
    if source == "cifar10":
        try:
            from torchvision.datasets import CIFAR10
        except ImportError as exc:  # optional dependency
            raise ImportError("source 'cifar10' needs torchvision: pip install -e '.[cifar]'") from exc
        data = CIFAR10(spec.get("root", "data/cifar10"), train=False, download=bool(spec.get("download", False)))
        per_class = n // 10
        taken: dict[int, int] = {}
        covers: list[Cover] = []
        for index, (picture, label) in enumerate(data):
            if taken.get(label, 0) < per_class:
                taken[label] = taken.get(label, 0) + 1
                covers.append(Cover(f"cifar{index:05d}", data.classes[label], _quantize(_square(picture, resolution))))
            if len(covers) == per_class * 10:
                break
        return covers
    raise ValueError(f"unknown image source {source!r}")
