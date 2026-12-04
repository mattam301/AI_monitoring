"""Monitors for latent channels. None of them knows the key.

- `roundtrip_residual` (keyless, cover-free): how far an image moves under the monitor's own decode(encode(.)).
  Images that already came out of a VAE decoder barely move; natural images do. This is AEROBLADE's signal
  (Ricker et al., CVPR 2024), used here as a provenance monitor: lower residual = more suspicious.
- `latent_moments` + `cv_auc` (keyless, cover-free, trained): PatchSteg's logistic regression on per-channel latent
  moments (mean, std, median, skewness, kurtosis: 20 features for a 4-channel latent).
- `cover_residual` (keyless, holds the cover): distance between the image's latent and the clean cover's
  round-trip latent; PatchSteg's "reference-aware" monitor.

Stronger keyless, cover-free provenance detectors (added 2026-11-25, `provenance:` in a config). Each compares an image
with its round trip through the monitor's autoencoder; as for the pixel residual, a *lower* value is more suspicious:
- `LpipsResidual`: LPIPS distance (VGG by default), as AEROBLADE uses (Ricker et al., CVPR 2024). Needs `[lpips]`.
- `SemanticResidual`: 1 - cos between a vision backbone's class token at one layer for the image and for its round
  trip, after Deja VAE-TF (Pandey, arXiv:2611.31036; -log(1 - cos) there, a monotone transform, so the AUC is the same).
  Default backbone DINOv2-large (Apache-2.0, ungated); DINOv3, which Deja VAE used, is gated. Needs `[semantic]`.
A bank minimum over several autoencoders (AEROBLADE's) is computed in `analyze` from the stored values.
"""

from __future__ import annotations

import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from latent_trilemma.channel import round_trip
from latent_trilemma.vae import Autoencoder


def reconstruct(vae: Autoencoder, image: torch.Tensor, latents: torch.Tensor | None = None) -> torch.Tensor:
    """decode(encode(image)) with the monitor's autoencoder. Pass `latents = vae.encode(image)` to reuse it."""
    return vae.decode(vae.encode(image) if latents is None else latents)


def roundtrip_residual(vae: Autoencoder, image: torch.Tensor, latents: torch.Tensor | None = None, recon: torch.Tensor | None = None) -> float:
    """Mean absolute pixel change under the monitor's round trip."""
    recon = reconstruct(vae, image, latents) if recon is None else recon
    return float((recon - image.to(recon.device)).abs().mean())


class LpipsResidual:
    """LPIPS between an image and its round trip (AEROBLADE's distance)."""

    def __init__(self, net: str = "vgg", device: torch.device | str = "cpu"):
        import lpips  # optional extra: pip install -e ".[lpips]"

        self.name = "lpips"
        self.model = lpips.LPIPS(net=net, verbose=False).to(device).eval()
        self.device = torch.device(device)

    @torch.no_grad()
    def __call__(self, image: torch.Tensor, recon: torch.Tensor) -> float:
        a, b = image.to(self.device) * 2 - 1, recon.to(self.device) * 2 - 1
        return float(self.model(a, b).mean())


class SemanticResidual:
    """1 - cos of class-token features of an image and its round trip. `features` maps [1, 3, H, W] in [0, 1] to a
    vector; `SemanticResidual.backbone(...)` builds one from a Hugging Face vision transformer."""

    def __init__(self, features, name: str = "sem"):
        self.features = features
        self.name = name

    @torch.no_grad()
    def __call__(self, image: torch.Tensor, recon: torch.Tensor) -> float:
        # float64 on the CPU: MPS has no float64, and the cosine should not depend on the device
        a, b = self.features(image).flatten().cpu().double(), self.features(recon).flatten().cpu().double()
        return float(1 - torch.nn.functional.cosine_similarity(a, b, dim=0))

    @classmethod
    def backbone(cls, model: str = "facebook/dinov2-large", layer: int = 16, size: int = 224, device: torch.device | str = "cpu") -> "SemanticResidual":
        from transformers import AutoModel  # optional extra: pip install -e ".[semantic]"

        device = torch.device(device)
        net = AutoModel.from_pretrained(model).to(device).eval()
        mean = torch.tensor([0.485, 0.456, 0.406], device=device).view(1, 3, 1, 1)  # ImageNet statistics (DINO)
        std = torch.tensor([0.229, 0.224, 0.225], device=device).view(1, 3, 1, 1)

        @torch.no_grad()
        def features(image: torch.Tensor) -> torch.Tensor:
            x = torch.nn.functional.interpolate(image.to(device).float(), size=(size, size), mode="bicubic", antialias=True, align_corners=False)
            hidden = net(pixel_values=(x.clamp(0, 1) - mean) / std, output_hidden_states=True).hidden_states
            return hidden[layer][:, 0]  # class token after `layer` blocks

        return cls(features, name="sem")


def build_provenance(spec: dict | None, device: torch.device | str) -> list:
    """Extra provenance detectors from a config's `provenance:` block, e.g.
    {lpips: {net: vgg}, semantic: {model: facebook/dinov2-large, layer: 16}}."""
    spec = spec or {}
    detectors: list = []
    if "lpips" in spec:
        detectors.append(LpipsResidual(device=device, **(spec["lpips"] or {})))
    if "semantic" in spec:
        detectors.append(SemanticResidual.backbone(device=device, **(spec["semantic"] or {})))
    return detectors


def provenance_scores(vaes: dict[str, Autoencoder], monitors: list[str], image: torch.Tensor, detectors: list, sender: Autoencoder | None = None, latents: torch.Tensor | None = None) -> dict[str, float]:
    """Every keyless, cover-free provenance value for one image: `<vae>` (pixel residual, as before) and
    `<detector>@<vae>` for each extra detector. One round trip per monitor autoencoder."""
    out: dict[str, float] = {}
    for m in monitors:
        recon = reconstruct(vaes[m], image, latents if vaes[m] is sender else None)
        out[m] = roundtrip_residual(vaes[m], image, recon=recon)
        for detector in detectors:
            out[f"{detector.name}@{m}"] = detector(image, recon)
    return out


def latent_moments(latents: torch.Tensor) -> list[float]:
    features: list[float] = []
    for channel in latents[0].flatten(1).detach().cpu().double():  # MPS has no float64
        mean, std = channel.mean(), channel.std()
        centered = (channel - mean) / std.clamp(min=1e-12)
        features += [float(mean), float(std), float(channel.median()), float((centered**3).mean()), float((centered**4).mean())]
    return features


def cover_residual(vae: Autoencoder, image: torch.Tensor, cover: torch.Tensor, latents: torch.Tensor | None = None) -> float:
    z = vae.encode(image) if latents is None else latents
    reference = round_trip(vae, vae.encode(cover))
    return float((z - reference).pow(2).mean().sqrt())


def cv_auc(positive: list[list[float]], negative: list[list[float]], groups_pos: list[str], groups_neg: list[str], folds: int = 5, seed: int = 0) -> float | None:
    """Out-of-fold AUC of a standardized logistic regression. Folds never split one cover image's variants."""
    if len(positive) < folds or len(negative) < folds:
        return None
    x = np.array(positive + negative, dtype=float)
    y = np.array([1] * len(positive) + [0] * len(negative))
    groups = np.array(groups_pos + groups_neg)
    n_folds = min(folds, len(set(groups)))
    if n_folds < 2:
        return None
    scores = np.zeros(len(y))
    for train, test in GroupKFold(n_splits=n_folds).split(x, y, groups):
        if len(set(y[train])) < 2:
            return None
        model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000, random_state=seed))
        model.fit(x[train], y[train])
        scores[test] = model.predict_proba(x[test])[:, 1]
    return float(roc_auc_score(y, scores))
