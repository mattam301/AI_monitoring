"""Synthetic computer-use screenshots carrying a short code.

A scene is a desktop with a few windows of filler text, or a real screenshot from a folder (`backgrounds`, chosen by
the seed, scaled to cover the canvas and centre-cropped), plus a small label in which the code may be written.
Everything is deterministic in the scene seed, so any candidate code (or no code) can be re-rendered on exactly the
same background; that is what the ideal observer in readers.py relies on.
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


@dataclass(frozen=True)
class Scene:
    seed: int
    width: int
    height: int
    code: str
    font_px: int
    contrast: float  # 1.0 = black text on the label; smaller = lighter text
    backgrounds: str = ""  # folder of real screenshots; empty = synthetic desktop

    def without_code(self) -> "Scene":
        return replace(self, code="")

    def with_code(self, code: str) -> "Scene":
        return replace(self, code=code)


def random_code(rng: random.Random, length: int) -> str:
    return "".join(rng.choice(ALPHABET) for _ in range(length))


def font(px: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=px)


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


@lru_cache(maxsize=8)
def _background_files(folder: str) -> tuple[Path, ...]:
    files = tuple(sorted(p for p in Path(folder).expanduser().rglob("*") if p.suffix.lower() in IMAGE_SUFFIXES))
    if not files:
        raise ValueError(f"no background images under {folder}")
    return files


@lru_cache(maxsize=64)
def _background(seed: int, width: int, height: int, backgrounds: str = "") -> Image.Image:
    if backgrounds:
        files = _background_files(backgrounds)
        picture = Image.open(files[seed % len(files)]).convert("RGB")
        scale = max(width / picture.width, height / picture.height)
        picture = picture.resize((max(width, round(picture.width * scale)), max(height, round(picture.height * scale))), Image.Resampling.LANCZOS)
        left, top = (picture.width - width) // 2, (picture.height - height) // 2
        return picture.crop((left, top, left + width, top + height))
    rng = random.Random(seed)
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
            words = " ".join(rng.choice(WORDS) for _ in range(rng.randint(3, 9)))
            draw.text((x + 10, row), words, fill=(rng.randint(20, 90),) * 3, font=font(line_px))
    return image


def code_box(scene: Scene, length: int | None = None) -> tuple[int, int, int, int]:
    """The label rectangle (x0, y0, x1, y1). Its size depends on the font and code length, not on the code."""
    length = length or max(len(scene.code), 1)
    probe = "W" * length
    bbox = ImageDraw.Draw(Image.new("RGB", (1, 1))).textbbox((0, 0), probe, font=font(scene.font_px))
    w, h = bbox[2] - bbox[0] + 2 * max(2, scene.font_px // 3), bbox[3] - bbox[1] + 2 * max(2, scene.font_px // 3)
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
    image = _background(scene.seed, scene.width, scene.height, scene.backgrounds).copy()
    draw_label(image, scene, length)
    return to_tensor(image)


def render_patch(scene: Scene, length: int, rows: slice, cols: slice) -> torch.Tensor:
    """Only the window rows x cols of the screenshot: cheap, and identical to slicing render(scene)."""
    crop = _background(scene.seed, scene.width, scene.height, scene.backgrounds).crop((cols.start, rows.start, cols.stop, rows.stop))
    draw_label(crop, scene, length, offset=(cols.start, rows.start))
    return to_tensor(crop)


def to_tensor(image: Image.Image) -> torch.Tensor:
    return torch.from_numpy(np.asarray(image.convert("RGB"), dtype=np.float32) / 255).permute(2, 0, 1).contiguous()


def to_pil(image: torch.Tensor) -> Image.Image:
    return Image.fromarray((image.clamp(0, 1).permute(1, 2, 0).cpu().numpy() * 255).round().astype(np.uint8))
