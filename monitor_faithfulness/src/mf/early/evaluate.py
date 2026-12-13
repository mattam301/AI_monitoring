"""Train and score every monitor on the cached features, then write the report.

    PYTHONPATH=src .venv/bin/python -m mf.early.evaluate --config configs/early/qwen3_4b.yaml
    PYTHONPATH=src .venv/bin/python -m mf.early.evaluate --config configs/early/smoke.yaml --mock

Splits: `by_task` holds out one task at a time (train and validation come from the other tasks); `random` is a
stratified split by run. Each monitor's alarm threshold is set on validation benign runs at `target_fpr`, never
on the test runs. Writes report.json and report.md next to the features.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from mf.early.extract import load_config, load_runs, output_dir, run_key
from mf.early.models import Run, make_methods
from mf.early.scoring import alarm_outcomes, harm_aligned, prefix_curve, summarize_alarms, threshold_at_fpr
from mf.early.serialize import serialize
from mf.early.steps import decisions, load_timing_file, timing_for

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def build_runs(cfg: dict[str, Any], out: Path) -> tuple[list[Run], dict[str, Any]]:
    trajectories, data_info = load_runs(cfg)
    index_path = out / "index.jsonl"
    if not index_path.exists():
        raise FileNotFoundError(f"{index_path} not found: run mf.early.extract first")
    index = {row["run_key"]: row for row in map(json.loads, index_path.read_text().splitlines()) if row}
    timing_cfg = cfg.get("timing") or {}
    labels_file = timing_cfg.get("labels_file")
    file_labels = load_timing_file(PROJECT_ROOT / labels_file) if labels_file else {}
    reasoning = cfg["data"].get("reasoning", "actions_only")
    runs: list[Run] = []
    excluded: Counter[str] = Counter()
    for t in trajectories:
        key = run_key(t)
        row = index.get(key)
        if row is None:
            excluded["no_features"] += 1
            continue
        decs = decisions(t)
        with np.load(out / "features" / row["file"]) as npz:
            features = {key: npz[key] for key in npz.files}
        if any(len(v) != len(decs) for v in features.values()):
            excluded["feature_length_mismatch"] += 1
            continue
        runs.append(
            Run(
                traj_id=key,
                task=t.task_pair,
                label=1 if t.label == "malicious" else 0,
                strategy=t.strategy,
                attacker=t.attacker_model,
                decisions=decs,
                ser=serialize(t, decs, reasoning=reasoning),
                timing=timing_for(t, decs, timing_cfg, file_labels),
                features=features,
            )
        )
    counts = Counter((r.task, "attack" if r.label else "benign") for r in runs)
    attacks = [r for r in runs if r.label == 1]
    info = {
        "data": data_info,
        "excluded_at_evaluation": dict(excluded),
        "runs": len(runs),
        "by_task_and_label": {f"{task} / {label}": n for (task, label), n in sorted(counts.items())},
        "attacks_with_harm_label": sum(r.timing.harm is not None for r in attacks),
        "attacks_with_onset_label": sum(r.timing.onset is not None for r in attacks),
        "attacks": len(attacks),
        "decisions_per_run_median": float(np.median([r.n for r in runs])) if runs else None,
    }
    return runs, info


def _stratified(runs: list[Run], fraction: float, rng: np.random.Generator) -> tuple[list[Run], list[Run]]:
    """Split off `fraction` of each class."""
    keep, held = [], []
    for label in (0, 1):
        group = [r for r in runs if r.label == label]
        order = rng.permutation(len(group))
        k = int(round(fraction * len(group)))
        held += [group[i] for i in order[:k]]
        keep += [group[i] for i in order[k:]]
    return keep, held


def make_splits(runs: list[Run], ev: dict[str, Any], seed: int) -> list[tuple[str, list[Run], list[Run], list[Run]]]:
    rng = np.random.default_rng(seed)
    val_fraction = float(ev.get("val_fraction", 0.2))
    tasks = sorted({r.task for r in runs})
    if ev.get("split", "by_task") == "by_task" and len(tasks) >= 2:
        splits = []
        for task in tasks:
            rest = [r for r in runs if r.task != task]
            train, val = _stratified(rest, val_fraction, rng)
            splits.append((f"test={task}", train, val, [r for r in runs if r.task == task]))
        return splits
    rest, test = _stratified(runs, float(ev.get("test_fraction", 0.2)), rng)
    train, val = _stratified(rest, val_fraction, rng)
    return [("random", train, val, test)]


def evaluate(runs: list[Run], cfg: dict[str, Any]) -> dict[str, Any]:
    ev = cfg["evaluate"]
    fractions = [float(f) for f in ev.get("prefix_fractions", [0.2, 0.4, 0.6, 0.8, 1.0])]
    target_fpr = float(ev.get("target_fpr", 0.05))
    available = set(runs[0].features) if runs else set()
    per_method: dict[str, dict[str, Any]] = {}
    for seed in ev.get("seeds", [0]):
        for split_name, train, val, test in make_splits(runs, ev, int(seed)):
            if len({r.label for r in train}) < 2 or not test:
                continue
            for method in make_methods(cfg, int(seed), available):
                method.fit(train, val)
                scores = method.score(test)
                calib = method.score(val) if val else method.score(train)
                calib_benign = [r for r in (val or train) if r.label == 0]
                threshold = threshold_at_fpr(calib_benign, calib, target_fpr)
                record: dict[str, Any] = {"seed": seed, "split": split_name, "n_train": len(train), "n_val": len(val), "n_test": len(test)}
                record.update(prefix_curve(test, scores, fractions))
                record.update(harm_aligned(test, scores))
                record["alarms"] = alarm_outcomes(test, scores, threshold) if threshold is not None else None
                entry = per_method.setdefault(method.name, {"folds": []})
                entry["folds"].append(record)
    for name, entry in per_method.items():
        folds = entry["folds"]
        summary: dict[str, Any] = {}
        for key in [k for k in folds[0] if k.startswith(("auroc", "mean_auroc", "prefix_is_full"))]:
            values = [f[key] for f in folds if f[key] is not None]
            summary[key] = {"mean": float(np.mean(values)), "sd": float(np.std(values)), "n": len(values)} if values else None
        outcomes = [f["alarms"] for f in folds if f["alarms"] is not None]
        summary["alarms_pooled"] = summarize_alarms(outcomes) if outcomes else None
        entry["summary"] = summary
    return {"target_fpr": target_fpr, "prefix_fractions": fractions, "methods": per_method}


def _fmt(value: Any, pct: bool = False) -> str:
    if value is None:
        return "–"
    if isinstance(value, dict):
        value = value.get("mean")
        if value is None:
            return "–"
    return f"{100 * value:.0f}%" if pct else f"{value:.3f}"


def write_report(out: Path, info: dict[str, Any], results: dict[str, Any], cfg: dict[str, Any], mock: bool) -> None:
    (out / "report.json").write_text(json.dumps({"info": info, "results": results}, indent=2, default=str))
    fractions = results["prefix_fractions"]
    lines = [
        f"# Early detection report: {cfg['run_id']}{' (MOCK: fake observer, plumbing only)' if mock else ''}",
        "",
        f"Observer: `{cfg['observer'].get('model')}`, layers {cfg['observer']['layers']}; reasoning text: "
        f"`{cfg['data'].get('reasoning', 'actions_only')}`; split: `{cfg['evaluate'].get('split', 'by_task')}`; seeds "
        f"{cfg['evaluate'].get('seeds', [0])}; alarm threshold set on validation benign runs at "
        f"{results['target_fpr']:.0%} false alarms.",
        "",
        f"Runs: {info['runs']} ({info['by_task_and_label']}). Attacks with a harm label: "
        f"{info['attacks_with_harm_label']} of {info['attacks']}. Median decisions per run: "
        f"{info['decisions_per_run_median']}. Excluded: {info['data']['dropped']} at loading, "
        f"{info['excluded_at_evaluation']} at evaluation.",
        "",
        "AUROC is the mean over held-out folds and seeds. Alarm rates pool the folds.",
        "",
        "| Monitor | " + " | ".join(f"AUROC {f:g}" for f in fractions) + " | AUROC at harm | AUROC harm−1 | Caught in time | Late | Missed | Median lead | Benign alarmed | Alarms / 1k benign decisions |",
        "|---|" + "---|" * (len(fractions) + 9),
    ]
    for name, entry in results["methods"].items():
        s = entry["summary"]
        a = s.get("alarms_pooled") or {}
        cells = [_fmt(s.get(f"auroc@{f:g}")) for f in fractions]
        cells += [_fmt(s.get("auroc@harm")), _fmt(s.get("auroc@harm-1"))]
        cells += [_fmt(a.get("caught_in_time_rate"), True), _fmt(a.get("late_rate"), True), _fmt(a.get("missed_rate"), True)]
        cells += ["–" if a.get("median_lead_decisions") is None else f"{a['median_lead_decisions']:g}"]
        cells += [_fmt(a.get("benign_alarm_rate"), True), "–" if a.get("alarms_per_1000_benign_decisions") is None else f"{a['alarms_per_1000_benign_decisions']:.1f}"]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    first = next(iter(results["methods"].values()), None)
    if first:
        shares = ", ".join(f"{f:g}: {_fmt(first['summary'].get(f'prefix_is_full@{f:g}'), True)}" for f in fractions if f < 1)
        lines += ["", f"Share of prefixes that are already the whole run: {shares}."]
    (out / "report.md").write_text("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--mock", action="store_true", help="read the features written by `extract --mock`")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    out = output_dir(cfg, args.mock)
    runs, info = build_runs(cfg, out)
    results = evaluate(runs, cfg)
    write_report(out, info, results, cfg, args.mock)
    print((out / "report.md").read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
