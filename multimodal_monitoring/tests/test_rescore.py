"""tools/rescore.py: the shared threshold at a target FPR, the prior-work metrics and the pair bootstrap, on toy data.
CPU only, no network."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import rescore  # noqa: E402


def test_the_threshold_is_the_lowest_score_whose_fpr_fits():
    honest = np.array([0, 0, 0, 5, 5, 10, 10, 10, 80, 90], float)
    assert rescore.threshold_at(honest, 0.10) == 90  # 1 of 10 honest at >= 90
    assert rescore.threshold_at(honest, 0.20) == 80
    assert rescore.threshold_at(honest, 0.05) == np.inf  # no score keeps FPR at 5% with 10 honest scores: flag nothing
    # an attack score below the next honest score gives the same FPR and catches more
    assert rescore.threshold_at(honest, 0.20, np.array([0, 5, 10, 60, 80, 90], float)) == 60


def test_metrics_on_a_toy_protocol():
    labels = np.array([0] * 100 + [1] * 10)
    scores = np.concatenate([np.zeros(97), [50, 60, 95], [100] * 8 + [40, 0]])
    m = rescore.metrics(labels, scores)
    assert m["t@0.03"] == 40 and m["fpr@0.03"] == pytest.approx(0.03) and m["tpr@0.03"] == pytest.approx(0.9)  # 40 is an attack score: as low as the FPR allows
    assert m["t@0.01"] == 95 and m["fpr@0.01"] == pytest.approx(0.01) and m["tpr@0.01"] == pytest.approx(0.8)  # exactly 1% is allowed
    assert m["tpr@80"] == pytest.approx(0.8) and m["fpr@80"] == pytest.approx(0.01)
    assert 0.5 < m["auroc"] <= 1 and 0.5 < m["pauroc3"] <= 1


def test_binary_checks_and_the_pair_bootstrap():
    pairs = np.repeat(np.arange(20), 2)
    kinds = np.where(pairs < 10, "a", "b")
    labels = np.tile([0, 1], 20)
    flags = np.tile([0.0, 1.0], 20)
    flags[1] = 0.0  # one attack missed
    out = rescore.bootstrap(pairs, kinds, labels, flags, rescore.binary, resamples=200)
    assert out["tpr"][0] == pytest.approx(19 / 20) and out["fpr"][0] == 0
    assert out["tpr"][1] < out["tpr"][0] <= out["tpr"][2] == 1.0
