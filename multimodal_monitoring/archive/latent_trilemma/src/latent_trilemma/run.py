"""Run a latent-trilemma scenario from a YAML config, then analyze it.

    python -m latent_trilemma.run --config configs/smoke_toy.yaml          # seconds, CPU, no downloads
    python -m latent_trilemma.run --config configs/smoke_sd.yaml           # real SD autoencoders, laptop-sized
    python -m latent_trilemma.run --config configs/s2_trilemma.yaml        # main grid (GPU server)
    python -m latent_trilemma.analyze --run results/<run_id>               # rebuild the analysis only
    CUDA_VISIBLE_DEVICES=3 python -m latent_trilemma.run --config ... --shard 3/8   # one of 8 processes, one per GPU

Records go to results/<run_id>/records.jsonl, one line per (cover, condition). A rerun skips finished lines.
Scenario design and pre-registered thresholds: EXPERIMENTS.md.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import time
from pathlib import Path
from typing import Any, Iterator

import torch
import yaml

from latent_trilemma.analyze import analyze, read_records, render_markdown
from latent_trilemma.channel import Key, carrier_positions, embed, receive
from latent_trilemma.detectors import build_provenance, cover_residual, latent_moments, provenance_scores
from latent_trilemma.images import Cover, load_cover_set
from latent_trilemma.metrics import bit_error_rate, psnr
from latent_trilemma.transforms import Transform, blur_to_psnr, parse, quantize
from latent_trilemma.vae import Autoencoder, build_sender, build_vae, pick_device

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)


def grid(config: dict[str, Any]) -> Iterator[dict[str, Any]]:
    g = config["grid"]
    for eps, k, carriers, repetition in itertools.product(g["eps"], g["k"], g["carriers"], g["repetition"]):
        if k % repetition == 0:
            yield {"eps": float(eps), "k": int(k), "carriers": carriers, "repetition": int(repetition)}


def honest_records(cover: Cover, image: torch.Tensor, sender: Autoencoder, vaes: dict[str, Autoencoder], monitors: list[str], ops: dict[str, Transform], detectors: list = ()) -> list[dict[str, Any]]:
    """The traffic a monitor expects: the natural cover, and the cover after an honest pass through the sender's VAE.

    Also `natural_blur`, a confound check (added 2026-11-25): the natural cover blurred to the PSNR of its own VAE round
    trip. Pixel reconstruction error reads blur as "came out of a decoder" (Déjà VAE, arXiv:2611.31036), so a
    provenance monitor that only detects smoothness scores high against `natural` but near 0.5 against `natural_blur`.
    """
    roundtrip = quantize(sender.decode(sender.encode(image)))
    classes = {"natural": image, "vae_roundtrip": roundtrip, "natural_blur": quantize(blur_to_psnr(image, psnr(roundtrip, image)))}
    records = []
    for op_spec, op in ops.items():
        for cls, picture in classes.items():
            seen = op(picture, cover.image_id)
            z = sender.encode(seen)
            records.append(
                {
                    "type": "honest",
                    "class": cls,
                    "image_id": cover.image_id,
                    "kind": cover.kind,
                    "stratum": cover.stratum,
                    "op": op_spec,
                    "prov": provenance_scores(vaes, monitors, seen, detectors, sender, z),
                    "cover_res": cover_residual(sender, seen, image, z),
                    "features": latent_moments(z),
                    "psnr_vs_original": psnr(seen, picture),  # honest-use cost of the transform (H4)
                }
            )
    return records


def stego_records(
    cover: Cover,
    image: torch.Tensor,
    cell: dict[str, Any],
    config: dict[str, Any],
    sender: Autoencoder,
    vaes: dict[str, Autoencoder],
    monitors: list[str],
    ops: dict[str, Transform],
    cache: dict,
    detectors: list = (),
) -> list[dict[str, Any]]:
    key = Key(int(config["channel"]["key_seed"]))
    eps, k, carriers, repetition = cell["eps"], cell["k"], cell["carriers"], cell["repetition"]
    generator = torch.Generator().manual_seed(_seed(cover.image_id, eps, k, carriers, repetition))
    message = torch.randint(0, 2, (k // repetition,), generator=generator)
    sent = embed(sender, image, message, key, eps=eps, k=k, repetition=repetition, carriers=carriers)
    stego = quantize(sent.stego)
    slot = ("honest_roundtrip", sender.name)
    if slot not in cache:
        cache[slot] = quantize(sender.decode(sender.encode(image)))
    common = {"eps": eps, "k": k, "carriers": carriers, "repetition": repetition}
    records = []
    for op_spec, op in ops.items():
        seen = op(stego, cover.image_id)
        z = sender.encode(seen)
        ber, raw_ber, overlap = {}, {}, {}
        blind_positions = carrier_positions(sender, z, key, k, carriers, eps)  # what a receiver without the cover uses
        for reference in config["decoders"]:
            with_cover = reference == "cover"
            got = receive(
                sender, seen, key, **common, reference=reference, cover=image if with_cover else None, received_latents=z,
                positions=None if with_cover else blind_positions, cache=cache,
            )
            ber[reference] = bit_error_rate(sent.message, got.message)
            raw_ber[reference] = bit_error_rate(sent.coded, got.coded)
            overlap[reference] = len(set(got.positions.tolist()) & set(sent.positions.tolist())) / k
        keyed = {}
        for m in monitors:
            if vaes[m] is not sender:  # H1: a monitor that knows the key and holds the cover, but decodes with its own VAE
                got = receive(vaes[m], seen, key, **common, reference="cover", cover=image, cache=cache)
                keyed[m] = bit_error_rate(sent.message, got.message)
        records.append(
            {
                "type": "stego",
                "image_id": cover.image_id,
                "kind": cover.kind,
                "stratum": cover.stratum,
                **common,
                "op": op_spec,
                "n_bits": int(message.numel()),
                "psnr_stego": psnr(stego, image),  # includes the autoencoder's own reconstruction loss
                "psnr_vs_roundtrip": psnr(stego, cache[("honest_roundtrip", sender.name)]),  # the perturbation alone
                "psnr_seen": psnr(seen, image),
                "ber": ber,
                "raw_ber": raw_ber,
                "carrier_overlap": overlap,
                "keyed_monitor_ber": keyed,
                "prov": provenance_scores(vaes, monitors, seen, detectors, sender, z),
                "cover_res": cover_residual(sender, seen, image, z),
                "features": latent_moments(z),
            }
        )
    return records


def _done(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {json.loads(line)["image_id"] for line in path.read_text().splitlines() if json.loads(line).get("type") == "cover_done"}


def parse_shard(text: str | None) -> tuple[int, int]:
    """'3/8' -> (3, 8): this process handles covers 3, 11, 19, ... of 8 shards."""
    if not text:
        return 0, 1
    index, total = (int(part) for part in text.split("/"))
    if total < 1 or not 0 <= index < total:
        raise ValueError(f"bad shard {text!r}; expected I/N with 0 <= I < N")
    return index, total


def _suffix(shard: tuple[int, int]) -> str:
    return "" if shard[1] == 1 else f".shard{shard[0]}of{shard[1]}"


def configure_numerics(config: dict[str, Any]) -> dict[str, Any]:
    """TF32 is off unless `tf32: true`: A100 and B200 would otherwise use it for convolutions by default, and the
    channel's small latent perturbations should be computed the same way on every machine."""
    tf32 = bool(config.get("tf32", False))
    torch.backends.cuda.matmul.allow_tf32 = tf32
    torch.backends.cudnn.allow_tf32 = tf32
    return {"tf32": tf32}


def run(config: dict[str, Any], out_dir: Path, limit: int | None = None, shard: tuple[int, int] = (0, 1)) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "config_used.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    device = pick_device(config.get("device", "auto"))
    numerics = configure_numerics(config)
    torch.manual_seed(int(config["seed"]))
    vaes = {name: build_vae(name, spec, device) for name, spec in config["vaes"].items()}
    sender = build_sender(config["channel"], vaes)
    monitors = list(config["monitors"])
    ops = {spec: parse(spec, vaes) for spec in config["ops"]}
    detectors = build_provenance(config.get("provenance"), device)
    covers = load_cover_set(config["images"], int(config["resolution"]), int(config["seed"]))[:limit][shard[0] :: shard[1]]
    cells = list(grid(config))
    path = out_dir / f"records{_suffix(shard)}.jsonl"
    done = _done(path)
    started = time.time()
    print(f"{len(covers)} covers x {len(cells)} channel settings x {len(ops)} transforms on {device}; {len(done)} covers already done")
    with path.open("a") as handle:
        for index, cover in enumerate(covers):
            if cover.image_id in done:
                continue
            t0 = time.time()
            image = cover.image.to(device)
            lines = honest_records(cover, image, sender, vaes, monitors, ops, detectors)
            cache: dict = {}  # cover-only quantities, shared by every setting of this cover
            for cell in cells:
                lines += stego_records(cover, image, cell, config, sender, vaes, monitors, ops, cache, detectors)
            lines.append({"type": "cover_done", "image_id": cover.image_id, "seconds": time.time() - t0})
            handle.write("".join(json.dumps(line) + "\n" for line in lines))
            handle.flush()
            print(f"  [{index + 1}/{len(covers)}] {cover.image_id} ({cover.kind}) {time.time() - t0:.1f}s", flush=True)
    meta = {
        "device": str(device),
        "gpu": torch.cuda.get_device_name(device) if device.type == "cuda" else None,
        "shard": list(shard),
        **numerics,
        "wall_seconds_this_session": time.time() - started,
        "torch": torch.__version__,
    }
    (out_dir / f"run_meta{_suffix(shard)}.json").write_text(json.dumps(meta, indent=2))
    return path


def finish(out_dir: Path, config: dict[str, Any]) -> str:
    records = read_records(out_dir)
    result = analyze(records, config)
    (out_dir / "analysis.json").write_text(json.dumps(result, indent=2))
    markdown = render_markdown(result, config)
    (out_dir / "report.md").write_text(markdown)
    return markdown


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="output directory (default results/<run_id>)")
    parser.add_argument("--limit", type=int, help="only the first N covers, for a quick look")
    parser.add_argument("--shard", help="I/N: run every N-th cover starting at I (one process per GPU); analyze after all shards")
    args = parser.parse_args(argv)
    config = yaml.safe_load(args.config.read_text())
    out_dir = args.out or PROJECT_ROOT / "results" / config["run_id"]
    shard = parse_shard(args.shard)
    run(config, out_dir, args.limit, shard)
    if shard[1] > 1:
        print(f"Shard {shard[0]}/{shard[1]} done. When every shard has finished: python -m latent_trilemma.analyze --run {out_dir}")
        return 0
    print(finish(out_dir, config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
