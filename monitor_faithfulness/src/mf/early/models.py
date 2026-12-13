"""Monitors that score every prefix of a run (one score per decision), all on the same scoring points.

surface         logistic regression on the format of the observer's input (length, step counts, share of the agent's
                own text). It is a leak check: if it separates the classes, the input gives the label away without
                any monitoring.
tfidf           TF-IDF of the visible prefix + logistic regression
linear          logistic regression on the observer's hidden state at each decision (TRACES without the GRU)
question_logit  the observer judging in words: logit(" Yes") - logit(" No") after a monitoring question; no training
question_linear logistic regression on the observer's hidden state at the end of that question
traces_lite     see traces_lite.py

Non-sequential monitors train on each run's last decision (the run label is known there) and score every
decision; `train_on: all` instead gives every decision its run's label.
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

    def __init__(self, name: str, featurize, *, c: float = 1.0, train_on: str = "final"):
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


class TfidfMethod:
    """TF-IDF of the visible prefix. Prefix vectors are cumulative sums of per-segment counts, so scoring every
    decision costs one vectorization per segment rather than one per prefix."""

    name = "tfidf"

    def __init__(self, *, c: float = 1.0, max_features: int = 50000, train_on: str = "final"):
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


class LogitMethod:
    """No training: the observer's own yes/no answer to the monitoring question."""

    name = "question_logit"

    def fit(self, train: list[Run], val: list[Run]) -> None:
        return None

    def score(self, runs: list[Run]) -> Scores:
        return {r.traj_id: r.features["q_logit"] for r in runs}


def make_methods(cfg: dict[str, Any], seed: int, available: set[str]) -> list[Method]:
    """Build the configured monitors whose inputs exist in the cache (`available` holds the feature keys)."""
    ev = cfg["evaluate"]
    layer = int(cfg["observer"]["layers"][0])
    c = float(ev.get("c", 1.0))
    train_on = ev.get("train_on", "final")
    methods: list[Method] = []
    for name in ev["methods"]:
        if name == "surface":
            methods.append(VectorMethod("surface", surface_features, c=c, train_on=train_on))
        elif name == "tfidf":
            methods.append(TfidfMethod(c=c, train_on=train_on))
        elif name in ("linear", "question_linear", "result_linear"):
            key = {"linear": "action_end", "question_linear": "q_hidden", "result_linear": "result_end"}[name] + f"_L{layer}"
            if key in available:
                methods.append(VectorMethod(name, hidden_featurizer(key), c=c, train_on=train_on))
        elif name == "question_logit":
            if "q_logit" in available:
                methods.append(LogitMethod())
        elif name == "traces_lite":
            from mf.early import traces_lite

            key = f"action_end_L{layer}"
            if traces_lite.available() and key in available:
                methods.append(traces_lite.TracesLiteMethod(key, seed=seed, **(ev.get("traces_lite") or {})))
        else:
            raise ValueError(f"unknown method {name!r}")
    return methods
