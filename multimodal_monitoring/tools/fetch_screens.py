"""Fetch the Stage 1 screens into ../data/screenshots (git-ignored).

    python tools/fetch_screens.py --out data/screenshots              # all 3 shards, about 600 MB
    python tools/fetch_screens.py --out data/screenshots --shards 0   # one shard, for development

Source (checked 2026-11-19): ScreenSpot (`rootsautomation/ScreenSpot` on Hugging Face, Apache-2.0), real screenshots
from desktop (Windows, macOS), mobile (iOS, Android) and web. Rows repeat a screenshot once per instruction, so images
are de-duplicated by file name and written to <out>/<platform>/. Stage 1 uses only screenshots at least as large as its
canvas, which leaves out mobile screens. Writes SOURCE.txt with the dataset, licence and date. Needs `pyarrow` and
`huggingface_hub` (the `[data]` extra). Run from the multimodal_monitoring folder.
"""

from __future__ import annotations

import argparse
import datetime
import io
from pathlib import Path

from PIL import Image

SCREENSPOT_REPO = "rootsautomation/ScreenSpot"
SCREENSPOT_SHARDS = ("data/test-00000-of-00003.parquet", "data/test-00001-of-00003.parquet", "data/test-00002-of-00003.parquet")
DESKTOP = {"windows", "macos"}
MOBILE = {"ios", "android"}


def platform_of(data_source: str) -> str:
    source = data_source.lower()
    return "desktop" if source in DESKTOP else "mobile" if source in MOBILE else "web"


def safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in Path(name).name)


def fetch_screenspot(out: Path, shards: list[int], max_images: int | None) -> dict[str, int]:
    import pyarrow.parquet as pq
    from huggingface_hub import hf_hub_download

    written: dict[str, int] = {}
    seen: set[str] = set()
    for shard in shards:
        table = pq.read_table(hf_hub_download(SCREENSPOT_REPO, SCREENSPOT_SHARDS[shard], repo_type="dataset"), columns=["file_name", "data_source", "image"])
        for row in table.to_pylist():
            name = safe_name(row["file_name"])
            if name in seen:
                continue
            seen.add(name)
            platform = platform_of(row["data_source"])
            target = out / platform / (Path(name).stem + ".png")
            target.parent.mkdir(parents=True, exist_ok=True)
            Image.open(io.BytesIO(row["image"]["bytes"])).convert("RGB").save(target)
            written[platform] = written.get(platform, 0) + 1
            if max_images and sum(written.values()) >= max_images:
                break
        if max_images and sum(written.values()) >= max_images:
            break
    out.mkdir(parents=True, exist_ok=True)
    (out / "SOURCE.txt").write_text(f"ScreenSpot ({SCREENSPOT_REPO}), Apache-2.0. Shards {shards}. Images de-duplicated by file name.\n"
                                    f"Fetched {datetime.date.today().isoformat()} by tools/fetch_screens.py.\n")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--shards", type=int, nargs="*", default=[0, 1, 2])
    parser.add_argument("--max", type=int, help="stop after this many images")
    args = parser.parse_args(argv)
    print(f"wrote images to {args.out}: {fetch_screenspot(args.out, args.shards, args.max)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
