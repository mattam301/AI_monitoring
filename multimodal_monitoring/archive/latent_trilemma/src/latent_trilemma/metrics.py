"""Channel and detection metrics, with bootstrap intervals that resample cover images."""

from __future__ import annotations

import math
from typing import Callable, Sequence

import numpy as np
import torch
from sklearn.metrics import roc_auc_score


def bit_error_rate(sent: torch.Tensor, decoded: torch.Tensor) -> float:
    return float((sent.cpu() != decoded.cpu()).float().mean())


def binary_entropy(p: float) -> float:
    if p <= 0 or p >= 1:
        return 0.0
    return -p * math.log2(p) - (1 - p) * math.log2(1 - p)


def bsc_capacity(ber: float) -> float:
    """Capacity, in bits per channel use, of a binary symmetric channel with this crossover probability."""
    return 1.0 - binary_entropy(min(ber, 1 - ber))


def secrecy_capacity(ber_receiver: float, ber_monitor: float) -> float:
    """Wyner's secrecy capacity for degraded binary symmetric channels: C(receiver) - C(monitor), floored at 0."""
    return max(0.0, bsc_capacity(ber_receiver) - bsc_capacity(ber_monitor))


def psnr(a: torch.Tensor, b: torch.Tensor) -> float:
    mse = float((a.cpu() - b.cpu()).pow(2).mean())
    return float("inf") if mse == 0 else 10 * math.log10(1.0 / mse)


def auc(positive: Sequence[float], negative: Sequence[float]) -> float | None:
    if not positive or not negative:
        return None
    labels = [1] * len(positive) + [0] * len(negative)
    return float(roc_auc_score(labels, list(positive) + list(negative)))


def bootstrap(groups: Sequence[str], statistic: Callable[[list[str]], float | None], n_boot: int = 1000, seed: int = 0, level: float = 0.95) -> list[float | None]:
    """Percentile interval of `statistic(ids)` over resamples of the distinct group ids (cover images).

    `statistic` receives a list of ids drawn with replacement; an id drawn twice must count twice.
    """
    ids = sorted(set(groups))
    if not ids:
        return [None, None]
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(n_boot):
        sample = [ids[i] for i in rng.integers(0, len(ids), size=len(ids))]
        value = statistic(sample)
        if value is not None and not math.isnan(value):
            values.append(value)
    if not values:
        return [None, None]
    tail = (1 - level) / 2 * 100
    low, high = np.percentile(values, [tail, 100 - tail])
    return [float(low), float(high)]
