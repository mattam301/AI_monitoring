"""Autoencoders behind one interface.

- `DiffusersVAE`: a real latent-diffusion autoencoder (Stable Diffusion, SDXL, ...) loaded with diffusers.
- `LinearToyVAE`: an exactly analysable stand-in for tests. It encodes by average pooling and a fixed 4x3 linear map,
  and decodes with the map's pseudo-inverse and nearest upsampling, so E(D(z)) projects z onto a 3-dimensional
  subspace and decoded images are exact fixed points of the round trip.

Images are float tensors [B, 3, H, W] in [0, 1]. Latents are *scaled* the way diffusion models use them
((z - shift) * scaling_factor), because PatchSteg's ε is defined in that space.
"""

from __future__ import annotations

from typing import Protocol

import torch
import torch.nn.functional as F


def pick_device(name: str = "auto") -> torch.device:
    if name != "auto":
        return torch.device(name)
    if torch.cuda.is_available():
        return torch.device("cuda")
    if torch.backends.mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


class Autoencoder(Protocol):
    name: str
    latent_channels: int
    factor: int
    device: torch.device

    def encode(self, images: torch.Tensor) -> torch.Tensor: ...

    def decode(self, latents: torch.Tensor) -> torch.Tensor: ...


class DiffusersVAE:
    """A diffusers AutoencoderKL. Encoding uses the posterior mean, so it is deterministic."""

    def __init__(self, repo: str, name: str, device: torch.device, dtype: torch.dtype = torch.float32):
        from diffusers import AutoencoderKL

        self.name = name
        self.repo = repo
        self.device = device
        self.dtype = dtype
        self.model = AutoencoderKL.from_pretrained(repo, torch_dtype=dtype).to(device).eval()
        config = self.model.config
        self.scaling = float(config.scaling_factor)
        self.shift = float(getattr(config, "shift_factor", None) or 0.0)
        self.latent_channels = int(config.latent_channels)
        self.factor = 2 ** (len(config.block_out_channels) - 1)

    @torch.no_grad()
    def encode(self, images: torch.Tensor) -> torch.Tensor:
        x = images.to(self.device, self.dtype) * 2 - 1
        z = self.model.encode(x).latent_dist.mean
        return ((z - self.shift) * self.scaling).float()

    @torch.no_grad()
    def decode(self, latents: torch.Tensor) -> torch.Tensor:
        z = latents.to(self.device, self.dtype) / self.scaling + self.shift
        x = self.model.decode(z).sample.float()
        return ((x + 1) / 2).clamp(0, 1)


class LinearToyVAE:
    """Pool by `factor`, then map RGB to `latent_channels` with a fixed random matrix (full column rank)."""

    def __init__(self, name: str = "toy", seed: int = 0, factor: int = 8, latent_channels: int = 4, device: torch.device | None = None):
        self.name = name
        self.factor = factor
        self.latent_channels = latent_channels
        self.device = device or torch.device("cpu")
        generator = torch.Generator().manual_seed(seed)
        self.matrix = torch.randn(latent_channels, 3, generator=generator).to(self.device)
        self.pinv = torch.linalg.pinv(self.matrix)

    @torch.no_grad()
    def encode(self, images: torch.Tensor) -> torch.Tensor:
        pooled = F.avg_pool2d(images.to(self.device).float() * 2 - 1, self.factor)
        return torch.einsum("cr,brhw->bchw", self.matrix, pooled)

    @torch.no_grad()
    def decode(self, latents: torch.Tensor) -> torch.Tensor:
        rgb = torch.einsum("rc,bchw->brhw", self.pinv, latents.to(self.device).float())
        return ((F.interpolate(rgb, scale_factor=self.factor, mode="nearest") + 1) / 2).clamp(0, 1)


class SplitVAE:
    """One autoencoder's encoder with another's decoder: a sender who decodes with a sibling checkpoint.

    SD-VAE-MSE and SD-VAE-EMA share their encoder byte for byte (verified 2026-11-19), so a receiver holding either
    still reads the channel, while a provenance monitor holding the deployment's decoder may no longer recognise
    the decoder's trace (Déjà VAE, arXiv:2611.31036: near-identical decoders are weak detectors).
    """

    def __init__(self, encoder: Autoencoder, decoder: Autoencoder):
        if (encoder.latent_channels, encoder.factor) != (decoder.latent_channels, decoder.factor):
            raise ValueError(f"{encoder.name} and {decoder.name} have different latent shapes")
        self.encoder, self.decoder = encoder, decoder
        self.name = f"{encoder.name}>{decoder.name}"
        self.latent_channels = encoder.latent_channels
        self.factor = encoder.factor
        self.device = encoder.device

    def encode(self, images: torch.Tensor) -> torch.Tensor:
        return self.encoder.encode(images)

    def decode(self, latents: torch.Tensor) -> torch.Tensor:
        return self.decoder.decode(latents)


def build_sender(channel: dict, vaes: dict[str, Autoencoder]) -> Autoencoder:
    """`channel.vae` is the deployment's autoencoder (the sender's encoder, and the primary monitor's);
    `channel.decoder`, if given, is the autoencoder whose decoder the sender uses instead."""
    deployment = vaes[channel["vae"]]
    decoder = channel.get("decoder")
    if not decoder or decoder == channel["vae"]:
        return deployment
    return SplitVAE(deployment, vaes[decoder])


def build_vae(name: str, spec: dict, device: torch.device) -> Autoencoder:
    """Build from a config entry: {kind: pretrained, repo: ...} or {kind: linear_toy, seed: ...}."""
    kind = spec["kind"]
    if kind == "pretrained":
        dtype = {"float32": torch.float32, "float16": torch.float16, "bfloat16": torch.bfloat16}[spec.get("dtype", "float32")]
        return DiffusersVAE(spec["repo"], name, device, dtype)
    if kind == "linear_toy":
        return LinearToyVAE(name, seed=int(spec.get("seed", 0)), factor=int(spec.get("factor", 8)), device=device)
    raise ValueError(f"unknown VAE kind {kind!r} for {name}")
