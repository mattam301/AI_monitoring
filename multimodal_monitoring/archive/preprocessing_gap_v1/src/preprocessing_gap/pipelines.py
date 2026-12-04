"""Image preprocessing pipelines of agents and monitors, and their exact linear operators.

A pipeline optionally crops a random 0..`random_crop` pixels off the top and left (a defense), resizes so that the
long side is at most `long_side`, quantizes to 8 bits and optionally JPEG-compresses. The resize step is a separable
linear map, Y = R_h X R_w^T per channel. `operators()` recovers R_h and R_w exactly by resizing identity matrices, for
every method below, so attacks and the ideal observer work with the exact maps a library uses.

Methods: torch `nearest`, `nearest_exact`, `bilinear`, `bicubic`, `area` (with `antialias` for bilinear and bicubic),
and Pillow `pil_nearest`, `pil_bilinear`, `pil_bicubic`, `pil_lanczos`, `pil_box` (Pillow always antialiases when
reducing, except nearest).
"""

from __future__ import annotations

import io
import random
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

TORCH_MODES = {"nearest": "nearest", "nearest_exact": "nearest-exact", "bilinear": "bilinear", "bicubic": "bicubic", "area": "area"}
PIL_FILTERS = {
    "pil_nearest": Image.Resampling.NEAREST,
    "pil_bilinear": Image.Resampling.BILINEAR,
    "pil_bicubic": Image.Resampling.BICUBIC,
    "pil_lanczos": Image.Resampling.LANCZOS,
    "pil_box": Image.Resampling.BOX,
}


@dataclass(frozen=True)
class Pipeline:
    name: str
    long_side: int | None = None
    method: str = "bicubic"
    antialias: bool = False
    jpeg: int | None = None
    random_crop: int = 0

    def __post_init__(self) -> None:
        if self.method not in TORCH_MODES and self.method not in PIL_FILTERS:
            raise ValueError(f"{self.name}: unknown method {self.method!r}")

    @property
    def antialiased(self) -> bool:
        """Whether reducing filters with a support that grows with the scale factor (Quiring et al.'s safe class)."""
        if self.method in PIL_FILTERS:
            return self.method != "pil_nearest"
        return self.method == "area" or (self.antialias and self.method in ("bilinear", "bicubic"))

    def output_size(self, height: int, width: int) -> tuple[int, int]:
        if self.long_side is None or max(height, width) <= self.long_side:
            return height, width
        scale = self.long_side / max(height, width)
        return max(1, round(height * scale)), max(1, round(width * scale))

    def resize(self, x: torch.Tensor, size: tuple[int, int]) -> torch.Tensor:
        """Resize [C, H, W] to size (h, w) with this pipeline's method, in float, without clamping."""
        if tuple(x.shape[-2:]) == tuple(size):
            return x.clone()
        if self.method in TORCH_MODES:
            mode = TORCH_MODES[self.method]
            kwargs: dict = {}
            if mode in ("bilinear", "bicubic"):
                kwargs = {"align_corners": False, "antialias": self.antialias}
            return F.interpolate(x[None], size=size, mode=mode, **kwargs)[0]
        channels = [np.asarray(Image.fromarray(c.numpy().astype(np.float32), mode="F").resize((size[1], size[0]), PIL_FILTERS[self.method])) for c in x.float()]
        return torch.from_numpy(np.stack(channels)).to(x.dtype)

    def crop_offset(self, seed: int) -> tuple[int, int]:
        if not self.random_crop:
            return 0, 0
        rng = random.Random(seed)
        return rng.randint(0, self.random_crop), rng.randint(0, self.random_crop)

    def __call__(self, image: torch.Tensor, seed: int = 0) -> torch.Tensor:
        top, left = self.crop_offset(seed)
        x = image[:, top:, left:]
        y = self.resize(x.float(), self.output_size(*x.shape[-2:])).clamp(0, 1)
        y = (y * 255).round() / 255
        if self.jpeg is not None:
            buffer = io.BytesIO()
            Image.fromarray((y.permute(1, 2, 0).numpy() * 255).round().astype(np.uint8)).save(buffer, format="JPEG", quality=self.jpeg)
            buffer.seek(0)
            y = torch.from_numpy(np.asarray(Image.open(buffer).convert("RGB"), dtype=np.float32) / 255).permute(2, 0, 1)
        return y

    def operators(self, height: int, width: int) -> tuple[torch.Tensor, torch.Tensor]:
        """(R_h [h, H], R_w [w, W]) in float64 such that resize(X) = R_h X R_w^T for an input of size H x W."""
        return _operators(self, height, width)


@lru_cache(maxsize=32)
def _operators(pipeline: Pipeline, height: int, width: int) -> tuple[torch.Tensor, torch.Tensor]:
    h, w = pipeline.output_size(height, width)
    dtype = torch.float64 if pipeline.method in TORCH_MODES and pipeline.method != "area" else torch.float32
    rows = pipeline.resize(torch.eye(height, dtype=dtype)[None], (h, height))[0].double()  # R_h
    cols = pipeline.resize(torch.eye(width, dtype=dtype)[None], (width, w))[0].double().T  # R_w
    return rows, cols


def parse_pipelines(raw: dict[str, dict]) -> dict[str, Pipeline]:
    return {name: Pipeline(name, **(spec or {})) for name, spec in raw.items()}
