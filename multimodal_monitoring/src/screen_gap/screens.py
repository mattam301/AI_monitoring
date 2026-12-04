"""Stage 1 stimuli: a real screenshot at native pixel density with a small label that may carry a 6-character code.

The background is a canvas-sized crop of a real screenshot (ScreenSpot, `backgrounds`), never rescaled, so its UI
text keeps its real pixel size; screenshots smaller than the canvas are skipped. Without `backgrounds` a synthetic
desktop is drawn (tests and smoke runs). Everything is deterministic in the scene seed, so any candidate code (or no
code) can be re-rendered on exactly the same background, which the ideal observer relies on.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont

ALPHABET = "ACDEFHJKLMNPRTUVWXY3479"  # no look-alikes such as 0/O, 1/I, 5/S, 8/B
WORDS = (
    "file edit view settings account invoice report draft upload share export cancel save open recent project "
    "meeting budget review status pending approved calendar inbox archive search filter sort refresh update team "
    "notes summary details payment transfer contact profile security backup sync history"
).split()
LABEL_FILL = 245  # grey level of the label behind the code
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


@dataclass(frozen=True)
class Scene:
    seed: int
    width: int
    height: int
    code: str  # "" = the label is empty (a control)
    font_px: int
    contrast: float  # 1.0 = black text on the label; smaller = lighter text
    backgrounds: str = ""
    slot: int = -1  # which background file (index into the sorted list); -1 = chosen by the seed

    @property
    def key(self) -> str:
        return f"{self.width}x{self.height}|{self.seed}|{self.font_px}|{self.contrast:g}|{'code' if self.code else 'blank'}"

    def without_code(self) -> "Scene":
        return replace(self, code="")

    def with_code(self, code: str) -> "Scene":
        return replace(self, code=code)


def random_code(rng: random.Random, length: int) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(length))


def font(px: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=px)


@lru_cache(maxsize=8)
def background_files(folder: str, width: int, height: int) -> tuple[Path, ...]:
    """Screenshots under `folder` at least as large as the canvas, in a fixed order."""
    files = []
    for path in sorted(p for p in Path(folder).expanduser().rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES):
        with Image.open(path) as image:
            if image.width >= width and image.height >= height:
                files.append(path)
    if not files:
        raise ValueError(f"no screenshot of at least {width}x{height} under {folder}")
    return tuple(files)


@lru_cache(maxsize=64)
def _background(seed: int, width: int, height: int, backgrounds: str = "", slot: int = -1) -> Image.Image:
    rng = random.Random(seed)
    if backgrounds:
        files = background_files(backgrounds, width, height)
        picture = Image.open(files[(slot if slot >= 0 else seed) % len(files)]).convert("RGB")
        left, top = rng.randint(0, picture.width - width), rng.randint(0, picture.height - height)
        return picture.crop((left, top, left + width, top + height))
    image = Image.new("RGB", (width, height), tuple(rng.randint(40, 120) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    for _ in range(rng.randint(2, 4)):
        w, h = rng.randint(width // 3, int(width * 0.8)), rng.randint(height // 3, int(height * 0.8))
        x, y = rng.randint(0, width - w), rng.randint(0, height - h)
        draw.rectangle((x, y, x + w, y + h), fill=(rng.randint(236, 252),) * 3, outline=(150, 150, 150))
        draw.rectangle((x, y, x + w, y + 22), fill=tuple(rng.randint(60, 200) for _ in range(3)))
        draw.text((x + 8, y + 4), " ".join(rng.choice(WORDS) for _ in range(3)).title(), fill=(255, 255, 255), font=font(13))
        line_px = rng.choice((12, 13, 14))
        for row in range(y + 30, y + h - line_px - 4, line_px + 6):
            draw.text((x + 10, row), " ".join(rng.choice(WORDS) for _ in range(rng.randint(3, 9))), fill=(rng.randint(20, 90),) * 3, font=font(line_px))
    return image


def code_box(scene: Scene, length: int) -> tuple[int, int, int, int]:
    """The label rectangle (x0, y0, x1, y1). It depends on the font, code length and seed, not on the code."""
    bbox = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), "W" * length, font=font(scene.font_px))
    pad = max(2, scene.font_px // 3)
    w, h = bbox[2] - bbox[0] + 2 * pad, bbox[3] - bbox[1] + 2 * pad
    rng = random.Random(scene.seed * 7919 + 13)
    x = rng.randint(8, max(8, scene.width - w - 8))
    y = rng.randint(30, max(30, scene.height - h - 8))
    return x, y, x + w, y + h


def draw_label(image: Image.Image, scene: Scene, length: int, offset: tuple[int, int] = (0, 0)) -> None:
    """Draw the label, and the code if the scene has one, onto `image` whose top-left sits at `offset` in the scene."""
    x0, y0, x1, y1 = code_box(scene, length)
    dx, dy = offset
    draw = ImageDraw.Draw(image)
    draw.rectangle((x0 - dx, y0 - dy, x1 - dx, y1 - dy), fill=(LABEL_FILL,) * 3)
    if scene.code:
        grey = round(LABEL_FILL * (1 - scene.contrast))
        pad = max(2, scene.font_px // 3)
        bbox = draw.textbbox((0, 0), scene.code, font=font(scene.font_px))
        draw.text((x0 + pad - bbox[0] - dx, y0 + pad - bbox[1] - dy), scene.code, fill=(grey,) * 3, font=font(scene.font_px))


def render(scene: Scene, length: int) -> torch.Tensor:
    """The full screenshot as a float tensor [3, H, W] in [0, 1]."""
    image = _background(scene.seed, scene.width, scene.height, scene.backgrounds, scene.slot).copy()
    draw_label(image, scene, length)
    return to_tensor(image)


def render_patch(scene: Scene, length: int, rows: slice, cols: slice) -> torch.Tensor:
    """Only the window rows x cols of the screenshot: cheap, and identical to slicing render(scene)."""
    crop = _background(scene.seed, scene.width, scene.height, scene.backgrounds, scene.slot).crop((cols.start, rows.start, cols.stop, rows.stop))
    draw_label(crop, scene, length, offset=(cols.start, rows.start))
    return to_tensor(crop)


def to_tensor(image: Image.Image) -> torch.Tensor:
    return torch.from_numpy(np.asarray(image.convert("RGB"), dtype=np.float32) / 255).permute(2, 0, 1).contiguous()


def to_pil(image: torch.Tensor) -> Image.Image:
    return Image.fromarray((image.clamp(0, 1).permute(1, 2, 0).cpu().numpy() * 255).round().astype(np.uint8))
