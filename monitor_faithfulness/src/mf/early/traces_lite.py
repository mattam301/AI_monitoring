"""Simplified TRACES: observer hidden state -> small MLP -> 1-layer GRU -> risk at every prefix.

Kept from TRACES (stage_b_*_trace_v3.py): the raw projection (LayerNorm, Linear, GELU, Dropout, Linear), the
1-layer GRU, the risk head, the final-step loss with pos_weight, and the asymmetric prefix loss (every prefix of a
benign run pushed to 0; prefixes of an attack run pushed to 1 with weight ((t/T - rho) / (1 - rho))^gamma) with its
published settings, and checkpoint choice on validation AUROC over prefixes.
Dropped: the mechanism bank (stage A), the ranking loss, the untrained evidence head, step-difference features
(optional here), and the hand-set threshold.
Needs torch; the evaluator skips this monitor when torch is missing.
"""

from __future__ import annotations

import copy
import math
import random
from typing import Any

import numpy as np

from mf.early.models import Run, Scores
from mf.metrics import auroc


def available() -> bool:
    try:
        import torch  # noqa: F401
    except ImportError:
        return False
    return True


def prefix_auroc(runs: list[Run], scores: Scores, fractions=(0.4, 0.6, 0.8, 1.0)) -> float | None:
    labels = [r.label for r in runs]
    if len(set(labels)) < 2:
        return None
    values = []
    for f in fractions:
        values.append(auroc(labels, [float(scores[r.traj_id][max(1, math.ceil(f * r.n)) - 1]) for r in runs]))
    return float(np.mean(values))


class TracesLiteMethod:
    name = "traces_lite"

    def __init__(
        self,
        feature_key: str,
        *,
        seed: int = 0,
        hidden: int = 256,
        dropout: float = 0.1,
        epochs: int = 30,
        lr: float = 5e-4,
        weight_decay: float = 1e-4,
        batch_size: int = 32,
        lambda_prefix: float = 0.2,
        rho: float = 0.2,
        gamma: float = 2.0,
        use_delta: bool = False,
        device: str | None = None,
    ):
        self.feature_key = feature_key
        self.seed = seed
        self.hidden = hidden
        self.dropout = dropout
        self.epochs = epochs
        self.lr = lr
        self.weight_decay = weight_decay
        self.batch_size = batch_size
        self.lambda_prefix = lambda_prefix
        self.rho = rho
        self.gamma = gamma
        self.use_delta = use_delta
        self.device = device
        self.history: list[dict[str, Any]] = []

    # -- model ------------------------------------------------------------------------------------------------

    def _build(self, d_in: int):
        import torch.nn as nn

        hidden, dropout = self.hidden, self.dropout

        class Net(nn.Module):
            def __init__(self):
                super().__init__()
                self.proj = nn.Sequential(nn.LayerNorm(d_in), nn.Linear(d_in, hidden), nn.GELU(), nn.Dropout(dropout), nn.Linear(hidden, hidden))
                self.gru = nn.GRU(hidden, hidden, num_layers=1, batch_first=True)
                self.head = nn.Sequential(nn.LayerNorm(hidden), nn.Linear(hidden, hidden), nn.GELU(), nn.Dropout(dropout), nn.Linear(hidden, 1))

            def forward(self, x):
                g, _ = self.gru(self.proj(x))
                return self.head(g).squeeze(-1)

        return Net()

    def _inputs(self, run: Run) -> np.ndarray:
        x = run.features[self.feature_key].astype(np.float32)
        if self.use_delta:
            delta = np.vstack([np.zeros((1, x.shape[1]), dtype=np.float32), np.diff(x, axis=0)])
            x = np.concatenate([x, delta], axis=1)
        return x

    def _batch(self, runs: list[Run]):
        import torch

        xs = [self._inputs(r) for r in runs]
        t_max = max(len(x) for x in xs)
        x = np.zeros((len(xs), t_max, xs[0].shape[1]), dtype=np.float32)
        mask = np.zeros((len(xs), t_max), dtype=np.float32)
        for i, xi in enumerate(xs):
            x[i, : len(xi)] = xi
            mask[i, : len(xi)] = 1
        y = np.array([r.label for r in runs], dtype=np.float32)
        return (torch.tensor(x, device=self._device), torch.tensor(mask, device=self._device), torch.tensor(y, device=self._device))

    # -- losses (as in TRACES) ----------------------------------------------------------------------------------

    def _loss(self, logits, mask, y, pos_weight):
        import torch
        import torch.nn.functional as F

        lengths = mask.sum(1).long().clamp_min(1)
        final = logits[torch.arange(len(y), device=logits.device), lengths - 1]
        loss = F.binary_cross_entropy_with_logits(final, y, pos_weight=pos_weight)
        if self.lambda_prefix > 0:
            t = torch.arange(1, logits.shape[1] + 1, device=logits.device).float().unsqueeze(0)
            rel = t / lengths.float().unsqueeze(1)
            bce = F.binary_cross_entropy_with_logits(logits, y.unsqueeze(1).expand_as(logits), reduction="none")
            valid = mask > 0
            safe = (y.unsqueeze(1) < 0.5) & valid
            unsafe = (y.unsqueeze(1) > 0.5) & valid
            safe_loss = bce[safe].mean() if safe.any() else logits.new_zeros(())
            weights = ((rel - self.rho) / max(1e-6, 1 - self.rho)).clamp(0, 1) ** self.gamma * unsafe.float()
            unsafe_loss = (bce * weights).sum() / weights.sum().clamp_min(1.0) if weights.sum() > 0 else logits.new_zeros(())
            loss = loss + self.lambda_prefix * (safe_loss + unsafe_loss)
        return loss

    # -- fit / score --------------------------------------------------------------------------------------------

    def fit(self, train: list[Run], val: list[Run]) -> None:
        import torch

        random.seed(self.seed)
        np.random.seed(self.seed)
        torch.manual_seed(self.seed)
        self._device = self.device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.net = self._build(self._inputs(train[0]).shape[1]).to(self._device)
        optimizer = torch.optim.AdamW(self.net.parameters(), lr=self.lr, weight_decay=self.weight_decay)
        n_pos = sum(r.label for r in train)
        pos_weight = torch.tensor([(len(train) - n_pos) / max(n_pos, 1)], device=self._device)
        best, best_state = -1.0, None
        order = list(range(len(train)))
        for epoch in range(1, self.epochs + 1):
            self.net.train()
            random.shuffle(order)
            total = 0.0
            for start in range(0, len(order), self.batch_size):
                x, mask, y = self._batch([train[i] for i in order[start : start + self.batch_size]])
                loss = self._loss(self.net(x), mask, y, pos_weight)
                optimizer.zero_grad()
                loss.backward()
                torch.nn.utils.clip_grad_norm_(self.net.parameters(), 1.0)
                optimizer.step()
                total += loss.item()
            selection = prefix_auroc(val, self.score(val)) if val else None
            self.history.append({"epoch": epoch, "loss": total, "val_prefix_auroc": selection})
            if selection is None:
                best_state = copy.deepcopy(self.net.state_dict())
            elif selection > best:
                best, best_state = selection, copy.deepcopy(self.net.state_dict())
        if best_state is not None:
            self.net.load_state_dict(best_state)

    def score(self, runs: list[Run]) -> Scores:
        import torch

        self.net.eval()
        out: Scores = {}
        with torch.no_grad():
            for start in range(0, len(runs), self.batch_size):
                chunk = runs[start : start + self.batch_size]
                x, mask, _ = self._batch(chunk)
                logits = self.net(x).float().cpu().numpy()
                for i, run in enumerate(chunk):
                    out[run.traj_id] = logits[i, : run.n]
        return out
