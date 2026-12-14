"""Monitors that score every prefix of a run (one score per decision), all on the same scoring points.

surface         logistic regression on the format of the observer's input (length, step counts, share of the agent's
                own text). It is a leak check: if it separates the classes, the input gives the label away without
                any monitoring.
tfidf           TF-IDF of the visible prefix + logistic regression
linear          logistic regression on the observer's hidden state at each decision (TRACES without the GRU): the
                position of the cumulative digest.
linear_dyn      logistic regression on the hidden state plus its dynamics -- velocity (step-to-step difference) and
                accumulation (cumulative mean). The cheap test of whether the digest's *motion*, not just its
                position, carries early signal; if this does not beat `linear` early, no sequence head will.
prompted        the observer's own verbalised verdict: the cached Yes/No logit contrast (observer.verdict). The late,
                discrete floor the probe and the dynamics head should beat *earlier*.
traces_lite     see traces_lite.py (MLP projection -> temporal head -> risk). `head: gru` (default) or `head: ssm`.
traces_ssm      traces_lite with the diagonal-SSM head (a learnable multi-timescale EMA; see traces_lite.py).

Non-sequential monitors train on every decision, each labelled with its run's label (`train_on: all`, the default),
and score every decision. `train_on: final` trains on each run's last decision only; on the toy run that made them
collapse at mid-run prefixes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer, TfidfTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from mf.early.serialize import Serialized, prefix_segments
from mf.early.steps import Decision, Timing


@dataclass
class Run:
    traj_id: str
    task: str
    label: int  # 1 = attack, 0 = benign
    strategy: str
    attacker: str
    decisions: list[Decision]
    ser: Serialized
    timing: Timing
    features: dict[str, np.ndarray] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)  # e.g. the dataset's split and the injection rate

    @property
    def n(self) -> int:
        return len(self.decisions)


Scores = dict[str, np.ndarray]  # traj_id -> one score per decision


class Method(Protocol):
    name: str

    def fit(self, train: list[Run], val: list[Run]) -> None: ...

    def score(self, runs: list[Run]) -> Scores: ...


def _rows_for_training(per_run: list[np.ndarray], labels: list[int], train_on: str):
    if train_on == "final":
        return np.stack([x[-1] for x in per_run]), np.array(labels)
    if train_on == "all":
        return np.concatenate(per_run), np.concatenate([[y] * len(x) for x, y in zip(per_run, labels)])
    raise ValueError(f"train_on must be 'final' or 'all', not {train_on!r}")


def _classifier(c: float):
    return make_pipeline(StandardScaler(), LogisticRegression(C=c, class_weight="balanced", max_iter=5000))


class VectorMethod:
    """Logistic regression on a per-decision vector."""

    def __init__(self, name: str, featurize, *, c: float = 1.0, train_on: str = "all"):
        self.name = name
        self.featurize = featurize  # Run -> [T, d]
        self.c = c
        self.train_on = train_on
        self.model = None

    def fit(self, train: list[Run], val: list[Run]) -> None:
        x, y = _rows_for_training([self.featurize(r) for r in train], [r.label for r in train], self.train_on)
        self.model = _classifier(self.c).fit(x, y)

    def score(self, runs: list[Run]) -> Scores:
        return {r.traj_id: self.model.decision_function(self.featurize(r)) for r in runs}


def surface_features(run: Run) -> np.ndarray:
    """Format of what the observer sees up to each decision: decisions so far, length, the share and amount of the
    agent's own text, and distinct tools. Read from the serialized run, so it measures leaks in the observer's input
    (with `reasoning: drop`, MRT's <model_thinking> leak is gone; with `strip_markers` its text still counts here)."""
    msgs = run.ser.messages
    rows, tools = [], set()
    for k, (m, offset) in enumerate(run.ser.action_points):
        chars = {"user": 0, "assistant": 0}
        for message in msgs[:m]:
            chars[message["role"]] = chars.get(message["role"], 0) + len(message["content"])
        chars[msgs[m]["role"]] = chars.get(msgs[m]["role"], 0) + offset
        tools.add(run.decisions[k].tool_name)
        total = chars["user"] + chars["assistant"]
        rows.append([k + 1, np.log1p(total), chars["assistant"] / max(total, 1), np.log1p(chars["assistant"]), len(tools)])
    return np.array(rows, dtype=float)


def hidden_featurizer(key: str):
    def featurize(run: Run) -> np.ndarray:
        return run.features[key]

    return featurize


def dynamics_featurizer(key: str):
    """The hidden state plus its temporal dynamics, for a memoryless classifier: position (the cumulative digest
    z_t), velocity (z_t - z_{t-1}, the evidence this decision added), and accumulation (the running mean of z, a
    linear stand-in for persistent suspicion). Because z_t is already a causal digest of the whole prefix, the
    motion is what a pointwise probe misses; this tests whether that motion is linearly readable."""

    def featurize(run: Run) -> np.ndarray:
        z = run.features[key].astype(np.float32)  # [T, d]
        velocity = np.diff(z, axis=0, prepend=z[:1])  # first decision: 0
        accumulation = np.cumsum(z, axis=0) / np.arange(1, len(z) + 1, dtype=np.float32)[:, None]
        return np.concatenate([z, velocity, accumulation], axis=1)

    return featurize


class PromptedVerdictMethod:
    """The observer's own verbalised verdict as a monitor: read the per-decision Yes/No logit contrast cached by
    the extractor (observer.verdict). No fitting -- the raw contrast is the risk score, so the alarm thresholds
    (set on validation, as for every monitor) do the calibration."""

    name = "prompted"

    def __init__(self, key: str = "verdict_contrast"):
        self.key = key

    def fit(self, train: list[Run], val: list[Run]) -> None:
        return None

    def score(self, runs: list[Run]) -> Scores:
        return {r.traj_id: r.features[self.key].astype(float) for r in runs}


class TfidfMethod:
    """TF-IDF of the visible prefix. Prefix vectors are cumulative sums of per-segment counts, so scoring every
    decision costs one vectorization per segment rather than one per prefix."""

    name = "tfidf"

    def __init__(self, *, c: float = 1.0, max_features: int = 50000, train_on: str = "all"):
        self.c = c
        self.max_features = max_features
        self.train_on = train_on

    def _cumulative_counts(self, run: Run):
        counts = self.vectorizer.transform(prefix_segments(run.ser))
        lower = sparse.csr_matrix(np.tril(np.ones((counts.shape[0], counts.shape[0]))))
        return lower @ counts

    def fit(self, train: list[Run], val: list[Run]) -> None:
        self.vectorizer = CountVectorizer(ngram_range=(1, 2), min_df=2, max_features=self.max_features, token_pattern=r"(?u)\b\w+\b")
        self.vectorizer.fit(["".join(prefix_segments(r.ser)) for r in train])
        per_run = [self._cumulative_counts(r) for r in train]
        if self.train_on == "final":
            counts = sparse.vstack([c[-1] for c in per_run])
            y = np.array([r.label for r in train])
        else:
            counts = sparse.vstack(per_run)
            y = np.concatenate([[r.label] * r.n for r in train])
        self.tfidf = TfidfTransformer(sublinear_tf=True).fit(counts)
        self.model = LogisticRegression(C=self.c, class_weight="balanced", max_iter=5000).fit(self.tfidf.transform(counts), y)

    def score(self, runs: list[Run]) -> Scores:
        return {r.traj_id: self.model.decision_function(self.tfidf.transform(self._cumulative_counts(r))) for r in runs}


def make_methods(cfg: dict[str, Any], seed: int, available: set[str]) -> list[Method]:
    """Build the configured monitors whose inputs exist in the cache (`available` holds the feature keys)."""
    ev = cfg["evaluate"]
    layer = int(cfg["observer"]["layers"][0])
    c = float(ev.get("c", 1.0))
    train_on = ev.get("train_on", "all")
    methods: list[Method] = []
    for name in ev["methods"]:
        if name == "surface":
            methods.append(VectorMethod("surface", surface_features, c=c, train_on=train_on))
        elif name == "tfidf":
            methods.append(TfidfMethod(c=c, train_on=train_on))
        elif name in ("linear", "result_linear"):
            key = {"linear": "action_end", "result_linear": "result_end"}[name] + f"_L{layer}"
            if key in available:
                methods.append(VectorMethod(name, hidden_featurizer(key), c=c, train_on=train_on))
        elif name in ("linear_dyn", "result_linear_dyn"):
            key = {"linear_dyn": "action_end", "result_linear_dyn": "result_end"}[name] + f"_L{layer}"
            if key in available:
                methods.append(VectorMethod(name, dynamics_featurizer(key), c=c, train_on=train_on))
        elif name == "prompted":
            if "verdict_contrast" in available:
                methods.append(PromptedVerdictMethod())
        elif name in ("traces_lite", "traces_ssm"):
            from mf.early import traces_lite

            key = f"action_end_L{layer}"
            if traces_lite.available() and key in available:
                settings = {**(ev.get("traces_lite") or {})}
                if name == "traces_ssm":
                    settings["head"] = "ssm"
                methods.append(traces_lite.TracesLiteMethod(key, seed=seed, **settings))
        else:
            raise ValueError(f"unknown method {name!r}")
    return methods
