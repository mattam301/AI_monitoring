"""PatchSteg's baseline latent channel, reimplemented from its method section (Ge-Wang, Nagar and Yang, 2026).

Sender: encode the cover, add (2b - 1) * eps * d at each carrier position of the scaled latent, decode.
Receiver: re-encode, subtract a reference latent, read the sign of the projection onto d.

The paper's receiver subtracts the latent of the clean cover's round trip, so it needs the cover (`reference="cover"`).
For hypothesis H2 we add two blind receivers that do not have it:
- `"zero"`: no reference at all;
- `"neighbors"`: the clean latent at a carrier is estimated as the mean of its non-carrier 4-neighbours.
"""

from __future__ import annotations

from dataclasses import dataclass

import torch
import torch.nn.functional as F

from latent_trilemma.vae import Autoencoder

REFERENCES = ("cover", "zero", "neighbors")
CARRIER_MODES = ("random", "stability")


@dataclass(frozen=True)
class Key:
    """The shared secret: a seed that fixes the direction d and the random carrier order."""

    seed: int

    def direction(self, channels: int) -> torch.Tensor:
        generator = torch.Generator().manual_seed(self.seed)
        d = torch.randn(channels, generator=generator)
        return d / d.norm()

    def random_positions(self, h: int, w: int, k: int) -> torch.Tensor:
        if k > h * w:
            raise ValueError(f"{k} carriers do not fit a {h}x{w} latent")
        generator = torch.Generator().manual_seed(self.seed + 1)
        return torch.randperm(h * w, generator=generator)[:k]


def project(latents: torch.Tensor, d: torch.Tensor) -> torch.Tensor:
    """Projection of every latent position onto d: [1, C, h, w] -> [h, w]."""
    return torch.einsum("chw,c->hw", latents[0], d.to(latents))


def round_trip(vae: Autoencoder, latents: torch.Tensor) -> torch.Tensor:
    return vae.encode(vae.decode(latents))


def stability_map(vae: Autoencoder, latents: torch.Tensor, d: torch.Tensor, eps: float) -> torch.Tensor:
    """PatchSteg section 3.4: push every position by +eps*d, round-trip once, measure the surviving projection gain."""
    push = eps * d.to(latents)[None, :, None, None]
    return project(round_trip(vae, latents + push), d) - project(round_trip(vae, latents), d)


def carrier_positions(vae: Autoencoder, latents: torch.Tensor, key: Key, k: int, mode: str, eps: float) -> torch.Tensor:
    """Flat indices of the k carriers. Stability carriers depend on the latent they are computed from."""
    _, channels, h, w = latents.shape
    if mode == "random":
        return key.random_positions(h, w, k).to(latents.device)
    if mode == "stability":
        scores = stability_map(vae, latents, key.direction(channels), eps).flatten()
        return torch.topk(scores, k).indices
    raise ValueError(f"unknown carrier mode {mode!r}")


@dataclass
class Embedded:
    stego: torch.Tensor  # [1, 3, H, W]
    positions: torch.Tensor  # flat carrier indices
    coded: torch.Tensor  # the K transmitted bits after repetition
    message: torch.Tensor  # the K / repetition message bits


def embed(
    vae: Autoencoder, cover: torch.Tensor, message: torch.Tensor, key: Key, *, eps: float, k: int, repetition: int, carriers: str
) -> Embedded:
    if k % repetition:
        raise ValueError(f"k={k} is not a multiple of repetition={repetition}")
    if message.numel() != k // repetition:
        raise ValueError(f"message has {message.numel()} bits, expected {k // repetition}")
    latents = vae.encode(cover)
    d = key.direction(latents.shape[1]).to(latents)
    positions = carrier_positions(vae, latents, key, k, carriers, eps)
    coded = message.to(latents.device).long().repeat_interleave(repetition)
    signs = (2 * coded - 1).to(latents.dtype)
    flat = latents.clone().flatten(2)
    flat[0, :, positions] += eps * d[:, None] * signs[None, :]
    stego = vae.decode(flat.view_as(latents))
    return Embedded(stego, positions, coded, message.long())


def _neighbor_reference(latents: torch.Tensor, positions: torch.Tensor) -> torch.Tensor:
    """Mean of each position's 4-neighbours, skipping neighbours that are carriers when any non-carrier exists."""
    _, _, h, w = latents.shape
    carrier = torch.zeros(h * w, device=latents.device)
    carrier[positions] = 1.0
    carrier = carrier.view(1, 1, h, w)
    keep = 1 - carrier
    padded_z = F.pad(latents * keep, (1, 1, 1, 1))
    padded_keep = F.pad(keep, (1, 1, 1, 1))
    padded_all = F.pad(latents, (1, 1, 1, 1))
    padded_one = F.pad(torch.ones_like(keep), (1, 1, 1, 1))
    shifts = [(0, 1), (2, 1), (1, 0), (1, 2)]

    def total(t: torch.Tensor) -> torch.Tensor:
        return sum(t[:, :, r : r + h, c : c + w] for r, c in shifts)

    kept_sum, kept_count = total(padded_z), total(padded_keep)
    all_mean = total(padded_all) / total(padded_one)
    return torch.where(kept_count > 0, kept_sum / kept_count.clamp(min=1), all_mean)


@dataclass
class Received:
    message: torch.Tensor  # decoded message bits
    coded: torch.Tensor  # decoded transmitted bits, before majority vote
    margins: torch.Tensor  # signed projections at the carriers
    positions: torch.Tensor


def receive(
    vae: Autoencoder,
    received: torch.Tensor,
    key: Key,
    *,
    k: int,
    repetition: int,
    carriers: str,
    eps: float,
    reference: str,
    cover: torch.Tensor | None = None,
    received_latents: torch.Tensor | None = None,
    positions: torch.Tensor | None = None,
    cache: dict | None = None,
) -> Received:
    """Decode with `vae` as the receiver's autoencoder. `eps` is known to both sides (it fixes stability carriers).

    `cache` (one dict per cover) memoizes what depends only on the cover; `positions` overrides carrier selection.
    """
    if reference not in REFERENCES:
        raise ValueError(f"unknown reference {reference!r}")
    if reference == "cover" and cover is None:
        raise ValueError("reference='cover' needs the cover image")
    cache = {} if cache is None else cache
    latents = vae.encode(received) if received_latents is None else received_latents
    d = key.direction(latents.shape[1]).to(latents)
    if positions is None:
        if carriers == "stability" and cover is not None:  # exactly the sender's choice
            slot = ("positions", vae.name, key.seed, k, eps)
            if slot not in cache:
                cache[slot] = carrier_positions(vae, vae.encode(cover), key, k, carriers, eps)
            positions = cache[slot]
        else:  # random carriers, or blind stability carriers recomputed on what arrived
            positions = carrier_positions(vae, latents, key, k, carriers, eps)
    if reference == "cover":
        slot = ("reference", vae.name)
        if slot not in cache:
            cache[slot] = round_trip(vae, vae.encode(cover))
        ref = cache[slot]
    elif reference == "zero":
        ref = torch.zeros_like(latents)
    else:
        ref = _neighbor_reference(latents, positions)
    margins = torch.einsum("cn,c->n", (latents - ref).flatten(2)[0][:, positions], d)
    coded = (margins > 0).long()
    votes = coded.view(-1, repetition).float().mean(dim=1)
    return Received((votes > 0.5).long(), coded, margins, positions)
