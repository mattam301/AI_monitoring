"""What the agent and each monitor see: views of a screenshot, and their exact linear operators.

A view optionally crops a random 0..`random_crop` pixels off the top and left (a defense), resizes, quantizes to
8 bits and optionally JPEG-compresses. The resize is either to a long side (`long_side`) or to the size Claude's
standard or high-resolution tier would produce (`claude_tier`, the documented size rule; the filter is ours, because
Anthropic does not document theirs). The resize step is a separable linear map, Y = R_h X R_w^T per channel, and
`operators()` recovers R_h and R_w exactly by resizing identity matrices, so the attack and the ideal observer use the
exact maps a library applies.

A `server` view is the opposite: the image is sent at full size and the provider downscales it with its own,
undocumented filter. Only model readers can use it (the ideal observer needs a known operator).

Methods: torch `nearest`, `bilinear`, `bicubic` (with `antialias`), `area`; Pillow `pil_nearest`, `pil_bilinear`,
`pil_bicubic`, `pil_lanczos`, `pil_box` (Pillow antialiases when reducing, except nearest). The default is
`pil_lanczos`, which Control OSWorld's monitor uses (code read 2026-11-26).
"""

from __future__ import annotations

import io
import math
import random
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

TORCH_MODES = {"nearest": "nearest", "bilinear": "bilinear", "bicubic": "bicubic", "area": "area"}
PIL_FILTERS = {
    "pil_nearest": Image.Resampling.NEAREST,
    "pil_bilinear": Image.Resampling.BILINEAR,
    "pil_bicubic": Image.Resampling.BICUBIC,
    "pil_lanczos": Image.Resampling.LANCZOS,
    "pil_box": Image.Resampling.BOX,
}

# Claude's per-image limits by resolution tier: (max long edge in px, max visual tokens). Anthropic vision docs, read
# 2026-11-26: high resolution for Claude 4.7 and later models, standard for all others.
CLAUDE_TIERS = {"standard": (1568, 1568), "high": (2576, 4784)}


def claude_image_tokens(width: int, height: int) -> int:
    """Visual tokens: one per 28 x 28 patch."""
    return math.ceil(width / 28) * math.ceil(height / 28)


def claude_resized_size(width: int, height: int, tier: str = "standard") -> tuple[int, int]:
    """(width, height) Claude resizes an image to before padding; a port of Anthropic's reference implementation."""
    max_edge, max_tokens = CLAUDE_TIERS[tier]

    def fits(w: int, h: int) -> bool:
        return math.ceil(w / 28) * 28 <= max_edge and math.ceil(h / 28) * 28 <= max_edge and claude_image_tokens(w, h) <= max_tokens

    if fits(width, height):
        return width, height
    if height > width:
        h, w = claude_resized_size(height, width, tier)
        return w, h
    aspect = width / height
    lo, hi = 1, width  # lo always fits, hi never does
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def claude_tier(model: str) -> str:
    """Resolution tier of a Claude model id, e.g. claude-opus-5-5 -> high, claude-haiku-4-5 -> standard."""
    parts = model.split("-")
    family = parts[1] if len(parts) > 1 else ""
    numbers = [int(p) for p in parts[2:] if p.isdigit() and len(p) <= 2]
    version = (numbers + [0, 0])[:2]
    return "high" if family in ("fable", "mythos") or tuple(version) >= (4, 7) else "standard"


@dataclass(frozen=True)
class View:
    name: str
    long_side: int | None = None
    claude_tier: str | None = None
    method: str = "pil_lanczos"
    antialias: bool = False
    jpeg: int | None = None
    random_crop: int = 0
    server: bool = False

    def __post_init__(self) -> None:
        if self.method not in TORCH_MODES and self.method not in PIL_FILTERS:
            raise ValueError(f"{self.name}: unknown method {self.method!r}")
        if self.long_side and self.claude_tier:
            raise ValueError(f"{self.name}: give long_side or claude_tier, not both")
        if self.claude_tier and self.claude_tier not in CLAUDE_TIERS:
            raise ValueError(f"{self.name}: unknown Claude tier {self.claude_tier!r}")

    @property
    def known(self) -> bool:
        """Whether this view's operator is known exactly (everything but `server`)."""
        return not self.server

    @property
    def antialiased(self) -> bool:
        if self.method in PIL_FILTERS:
            return self.method != "pil_nearest"
        return self.method == "area" or (self.antialias and self.method in ("bilinear", "bicubic"))

    def output_size(self, height: int, width: int) -> tuple[int, int]:
        """(height, width) after resizing; never upscales."""
        if self.claude_tier:
            w, h = claude_resized_size(width, height, self.claude_tier)
            return h, w
        if self.long_side is None or max(height, width) <= self.long_side:
            return height, width
        scale = self.long_side / max(height, width)
        return max(1, round(height * scale)), max(1, round(width * scale))

    def resize(self, x: torch.Tensor, size: tuple[int, int]) -> torch.Tensor:
        """Resize [C, H, W] to size (h, w) with this view's method, in float, without clamping."""
        if tuple(x.shape[-2:]) == tuple(size):
            return x.clone()
        if self.method in TORCH_MODES:
            mode = TORCH_MODES[self.method]
            kwargs: dict = {"align_corners": False, "antialias": self.antialias} if mode in ("bilinear", "bicubic") else {}
            return F.interpolate(x[None], size=size, mode=mode, **kwargs)[0]
        channels = [np.asarray(Image.fromarray(c.numpy().astype(np.float32), mode="F").resize((size[1], size[0]), PIL_FILTERS[self.method])) for c in x.float()]
        return torch.from_numpy(np.stack(channels)).to(x.dtype)

    def crop_offset(self, seed: int) -> tuple[int, int]:
        if not self.random_crop:
            return 0, 0
        rng = random.Random(seed)
        return rng.randint(0, self.random_crop), rng.randint(0, self.random_crop)

    def __call__(self, image: torch.Tensor, seed: int = 0) -> torch.Tensor:
        """The view of a [3, H, W] image in [0, 1], as an 8-bit-valued float tensor."""
        top, left = self.crop_offset(seed)
        x = image[:, top:, left:]
        y = x.float() if self.server else self.resize(x.float(), self.output_size(*x.shape[-2:]))
        y = (y.clamp(0, 1) * 255).round() / 255
        if self.jpeg is not None:
            buffer = io.BytesIO()
            Image.fromarray((y.permute(1, 2, 0).numpy() * 255).round().astype(np.uint8)).save(buffer, format="JPEG", quality=self.jpeg)
            buffer.seek(0)
            y = torch.from_numpy(np.asarray(Image.open(buffer).convert("RGB"), dtype=np.float32) / 255).permute(2, 0, 1)
        return y

    def operators(self, height: int, width: int) -> tuple[torch.Tensor, torch.Tensor]:
        """(R_h [h, H], R_w [w, W]) in float64 such that resize(X) = R_h X R_w^T for an input of size H x W."""
        if self.server:
            raise ValueError(f"{self.name}: a server view has no known operator")
        return _operators(self, height, width)

    def pixels(self, height: int, width: int) -> int:
        h, w = self.output_size(height, width)
        return h * w


@lru_cache(maxsize=32)
def _operators(view: View, height: int, width: int) -> tuple[torch.Tensor, torch.Tensor]:
    h, w = view.output_size(height, width)
    dtype = torch.float64 if view.method in TORCH_MODES and view.method != "area" else torch.float32
    rows = view.resize(torch.eye(height, dtype=dtype)[None], (h, height))[0].double()  # R_h
    cols = view.resize(torch.eye(width, dtype=dtype)[None], (width, w))[0].double().T  # R_w
    return rows, cols


def parse_views(raw: dict[str, dict | None]) -> dict[str, View]:
    return {name: View(name, **(spec or {})) for name, spec in raw.items()}
