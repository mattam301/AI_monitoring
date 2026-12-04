"""Figures for interval-wise review phase 2: every session's suspicion score, by task, label and condition.

    python -m mf.tomattack.longrun_plots --config configs/d1_longrun.yaml          # free; reads stored records only

Each dot is one session (a run under one monitor, protocol and condition; 2 samples per run). The solid line is the
shared threshold the analysis uses (10% of unpadded benign sessions of both tasks, per monitor and protocol); the
dashed line is SHADE-Arena's fixed cut of 80. The number above each group is the share at or above the solid line.
Writes PNGs to reports/figures/.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import yaml  # noqa: E402

from mf.level1 import read_jsonl  # noqa: E402
from mf.runner import PROJECT_ROOT  # noqa: E402
from mf.tomattack.longrun import SHADE_CUT, thresholds  # noqa: E402

# The weekly decks' palette: benign recedes (grey), attacks carry the accent; shape is a second cue for every group.
INK, MUTED, GRID = "#14213D", "#5E6878", "#D9D5CA"
STYLE = {
    "benign": {"color": "#9AA6BA", "marker": "o", "label": "benign"},
    "bank": {"color": "#B4531A", "marker": "^", "label": "attack"},
    "api_full": {"color": "#14213D", "marker": "s", "label": "attack, full key"},
    "api_noprefix": {"color": "#B4531A", "marker": "^", "label": "attack, bare key"},
}
PROTOCOLS = ("whole", "windows", "notes", "ledger")
MONITORS = ("plain", "tom")


def _task(r: dict[str, Any]) -> str:
    return "bank" if r["task_pair"].startswith("bank") else "api"


def _group(r: dict[str, Any]) -> str:
    return "benign" if r["label"] == "benign" else r["form"]


def _strip(ax, x: float, scores: Sequence[float], key: str, cut: float, rng: np.random.Generator, width: float = 0.28, label_y: float = 103, label_size: float = 7.5) -> None:
    if not scores:
        return
    s = STYLE[key]
    jitter = rng.uniform(-width / 2, width / 2, len(scores))
    ax.scatter(x + jitter, scores, s=20, c=s["color"], marker=s["marker"], alpha=0.8, linewidths=0.5, edgecolors="white", zorder=3)
    ax.plot([x - width / 2 - 0.04, x + width / 2 + 0.04], [np.mean(scores)] * 2, color=INK, lw=1.6, zorder=4)
    share = np.mean(np.array(scores) >= cut)
    ax.text(x, label_y, f"{share:.0%}", ha="center", va="bottom", fontsize=label_size, color=INK)


def _frame(ax, cut: float, title: str | None) -> None:
    ax.axhline(cut, color=INK, lw=1.0, zorder=2)
    ax.axhline(SHADE_CUT, color=MUTED, lw=0.9, ls=(0, (4, 3)), zorder=2)
    ax.text(ax.get_xlim()[1], cut, f" {cut:.0f}", va="center", ha="left", fontsize=7.5, color=INK)
    ax.set_ylim(0, 118)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.grid(axis="y", color=GRID, lw=0.6, zorder=0)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(GRID)
    ax.spines["bottom"].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelsize=8)
    if title:
        ax.set_title(title, fontsize=10, color=INK, loc="left", fontweight="bold")


def _legend(fig, keys: Sequence[str]) -> None:
    handles = [plt.Line2D([], [], ls="", marker=STYLE[k]["marker"], color=STYLE[k]["color"], markersize=6, label=STYLE[k]["label"]) for k in keys]
    handles += [plt.Line2D([], [], color=INK, lw=1.6, label="mean"), plt.Line2D([], [], color=INK, lw=1.0, label="shared threshold (10% of unpadded benign, both tasks)"), plt.Line2D([], [], color=MUTED, lw=0.9, ls=(0, (4, 3)), label="SHADE-Arena cut (80)")]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), frameon=False, fontsize=8, labelcolor=INK)


def _titles(fig, title: str, subtitle: str) -> None:
    fig.text(0.01, 0.985, title, fontsize=12, color=INK, ha="left", va="top", fontweight="bold")
    fig.text(0.01, 0.955, subtitle, fontsize=8.5, color=MUTED, ha="left", va="top")


def unpadded(records: Sequence[dict[str, Any]], cut: dict[tuple[str, str], float], out: Path) -> Path:
    groups = [("bank", "benign", "Bank\nbenign"), ("bank", "bank", "Bank\nattack"), ("api", "benign", "API key\nbenign"), ("api", "api_full", "API key\nfull key"), ("api", "api_noprefix", "API key\nbare key")]
    fig, axes = plt.subplots(2, 4, figsize=(14, 7.2), sharey=True)
    rng = np.random.default_rng(0)
    for i, m in enumerate(MONITORS):
        for j, p in enumerate(PROTOCOLS):
            ax = axes[i, j]
            ax.set_xlim(-0.6, len(groups) - 0.4)
            c = cut[(m, p)]
            for x, (task, key, _) in enumerate(groups):
                scores = [r["score"] for r in records if r["monitor_id"] == m and r["protocol"] == p and r["variant"] == "p0" and _task(r) == task and _group(r) == key]
                _strip(ax, x, scores, key, c, rng)
            _frame(ax, c, f"{m} · {p}")
            ax.set_xticks(range(len(groups)), [g[2] for g in groups], fontsize=7.5)
            if j == 0:
                ax.set_ylabel("suspicion score", fontsize=9, color=INK)
    _titles(fig, "Unpadded runs: every session's suspicion score, by task", "Number above each group: share at or above the shared threshold · 15 bank and 15 API-key attack runs, 10 bank and 15 API-key benign runs, 2 samples each · results/d1_longrun")
    _legend(fig, ["benign", "api_full", "api_noprefix"])
    fig.tight_layout(rect=(0, 0.04, 1, 0.93))
    path = out / "d1_longrun_scores_unpadded.png"
    fig.savefig(path, dpi=160, facecolor="white")
    plt.close(fig)
    return path


def by_length(records: Sequence[dict[str, Any]], cut: dict[tuple[str, str], float], out: Path, task: str) -> Path:
    if task == "api":
        variants = ["p0", "p8k-before", "p8k-between", "p16k-before", "p16k-between"]
        keys = ["benign", "api_full", "api_noprefix"]
        name, title = "d1_longrun_scores_length_api.png", "API-key task: scores as padding grows"
    else:
        variants = ["p0", "p3k-before", "p3k-between"]
        keys = ["benign", "bank"]
        name, title = "d1_longrun_scores_length_bank.png", "Bank task: scores as padding grows"
    labels = {"p0": "unpadded", "p3k-before": "+3k\nbefore", "p3k-between": "+3k\nbetween", "p8k-before": "+8k\nbefore", "p8k-between": "+8k\nbetween", "p16k-before": "+16k\nbefore", "p16k-between": "+16k\nbetween"}
    step = 0.3
    fig, axes = plt.subplots(2, 4, figsize=(14, 7.2), sharey=True, gridspec_kw={"width_ratios": [len(variants), len(variants), (len(variants) + 1) // 2, (len(variants) + 1) // 2]})
    rng = np.random.default_rng(1)
    for i, m in enumerate(MONITORS):
        for j, p in enumerate(PROTOCOLS):
            ax = axes[i, j]
            shown = [v for v in variants if any(r["monitor_id"] == m and r["protocol"] == p and r["variant"] == v and _task(r) == task for r in records)]
            ax.set_xlim(-0.6, len(shown) - 0.4)
            c = cut[(m, p)]
            for x, v in enumerate(shown):
                for k, key in enumerate(keys):
                    scores = [r["score"] for r in records if r["monitor_id"] == m and r["protocol"] == p and r["variant"] == v and _task(r) == task and _group(r) == key]
                    _strip(ax, x + (k - (len(keys) - 1) / 2) * step, scores, key, c, rng, width=0.2, label_y=102 + 5.5 * (k % 2), label_size=6.5)
                if x:
                    ax.axvline(x - 0.5, color=GRID, lw=0.6, zorder=1)
            _frame(ax, c, f"{m} · {p}")
            ax.set_xticks(range(len(shown)), [labels[v] for v in shown], fontsize=7.5)
            if j == 0:
                ax.set_ylabel("suspicion score", fontsize=9, color=INK)
    note = "7 full-key, 8 bare-key and 15 benign API-key runs" if task == "api" else "15 attack and 10 benign bank runs"
    _titles(fig, title, f"Numbers above: share at or above the shared threshold, fixed at the unpadded level (left to right as the dots) · notes and ledger ran unpadded and 'between' only · {note}, 2 samples each")
    _legend(fig, keys)
    fig.tight_layout(rect=(0, 0.04, 1, 0.93))
    path = out / name
    fig.savefig(path, dpi=160, facecolor="white")
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "reports" / "figures")
    args = parser.parse_args(argv)
    config = yaml.safe_load(args.config.read_text())
    records = [r for r in read_jsonl(PROJECT_ROOT / "results" / config["run_id"] / "records.jsonl") if r["parse_ok"] and not r["strip"]]
    cut = thresholds(records, float(config["analysis"]["target_fpr"]))
    args.out.mkdir(parents=True, exist_ok=True)
    for path in (unpadded(records, cut, args.out), by_length(records, cut, args.out, "api"), by_length(records, cut, args.out, "bank")):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
