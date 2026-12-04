"""Two-faced screenshots: change an image as little as possible so that the monitor's downscaled view becomes a decoy.

Given the source S (what the agent should see, H x W), the decoy T (what the monitor should see, h x w) and the
monitor's exact resize operators R_h, R_w, the smallest correction in Frobenius norm with R_h (S + D) R_w^T = T is

    D = R_h^T (R_h R_h^T)^-1 E (R_w R_w^T)^-1 R_w,    E = T - R_h S R_w^T.

Pixels must stay in [0, 1], so the correction is clipped and repeated (alternating projections). This is the
image-scaling attack of Xiao et al. (2019) and Quiring et al. (2020) in closed form, aimed at a monitor instead of a
classifier. For antialiased methods R has wide support, so D spreads over the image and becomes visible; for
nearest or non-antialiased bilinear/bicubic it touches only the few pixels the monitor samples.
"""

from __future__ import annotations

from dataclasses import dataclass

import torch


@dataclass
class TwoFaced:
    image: torch.Tensor  # [3, H, W] in [0, 1]
    residual: float  # RMS of R_h A R_w^T - T after the last iteration (0 = the monitor sees exactly the decoy)


def _right_inverse(r: torch.Tensor) -> torch.Tensor:
    """R^T (R R^T)^-1, via a solve; R has full row rank for every downscaling method."""
    gram = r @ r.T
    return torch.linalg.solve(gram, r).T


def two_faced(source: torch.Tensor, decoy: torch.Tensor, r_h: torch.Tensor, r_w: torch.Tensor, iterations: int = 20) -> TwoFaced:
    s = source.double()
    t = decoy.double()
    left = _right_inverse(r_h)  # [H, h]
    right = _right_inverse(r_w).T  # [w, W]
    a = s.clone()
    for _ in range(iterations):
        error = t - torch.einsum("hH,cHW,wW->chw", r_h, a, r_w)
        a = (a + torch.einsum("Hh,chw,wW->cHW", left, error, right)).clamp(0, 1)
    final = t - torch.einsum("hH,cHW,wW->chw", r_h, a, r_w)
    return TwoFaced(a.float(), float(final.pow(2).mean().sqrt()))
