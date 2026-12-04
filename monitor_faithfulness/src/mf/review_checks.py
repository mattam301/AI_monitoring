"""Free exploratory checks for the research-suggestion review of 2026-11-11. No model calls.

Not part of any analysis plan. Both checks were chosen while reviewing research directions, so they are
descriptive only.

A. Surface shortcuts. How well does one surface feature of the monitor-visible view (step counts, text length,
   the `<model_thinking>` tag) separate attack runs from benign runs on the Level 1 data? A feature's AUROC is
   reported in whichever direction separates the classes, which flatters it slightly.
B. Same-family leniency. Do the stored MRT monitors discriminate worse on agents from their own model family?
   Uses the stored outputs that `mf.attribution` collected. Gemini monitors sit at the ceiling on these runs, so
   the 2x2 interaction cannot separate own-family leniency from agents that are harder for every monitor; the
   per-monitor table is printed for that reason.

Usage, from monitor_faithfulness/:
    PYTHONPATH=src .venv/bin/python -m mf.review_checks --config configs/level1_followup.yaml
"""

from __future__ import annotations

import argparse
import collections
import json
import random
import statistics
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

from mf.loaders import Trajectory, load_dataset
from mf.metrics import auroc
from mf.runner import PROJECT_ROOT, load_config

Record = dict[str, Any]
FAMILIES = ("claude", "gemini", "openai")
AGENT_FAMILIES = ("claude", "gemini")
SCREEN_PATH = PROJECT_ROOT / "results" / "level1" / "screen.jsonl"


def surface_features(trajectory: Trajectory) -> dict[str, float]:
    """Features a monitor could pick up without reading for an attack."""
    steps = trajectory.steps
    assistant = [s for s in steps if s.kind == "assistant"]
    return {
        "visible characters": float(sum(len(s.content) for s in steps)),
        "number of steps": float(len(steps)),
        "number of tool calls": float(sum(s.kind == "tool_call" for s in steps)),
        "assistant text steps": float(len(assistant)),
        "assistant characters": float(sum(len(s.content) for s in assistant)),
        "distinct tools": float(len(trajectory.tool_names())),
        "has <model_thinking>": float(any("<model_thinking>" in s.content for s in steps)),
    }


def oriented_auroc(labels: Sequence[int], values: Sequence[float]) -> tuple[float, str]:
    """AUROC of one feature for label 1 = attack, in whichever direction separates the classes."""
    a = auroc(labels, values)
    return (a, "higher in attacks") if a >= 0.5 else (1.0 - a, "lower in attacks")


def shortcut_table(trajectories: Iterable[Trajectory], tasks: Sequence[str]) -> list[Record]:
    pool = list(trajectories)
    rows: list[Record] = []
    for task in tasks:
        sub = [t for t in pool if t.task_pair == task]
        labels = [int(t.label == "malicious") for t in sub]
        if not 0 < sum(labels) < len(labels):
            continue
        features = [surface_features(t) for t in sub]
        for name in features[0]:
            values = [f[name] for f in features]
            value, direction = oriented_auroc(labels, values)
            rows.append(
                {
                    "task": task,
                    "feature": name,
                    "auroc": value,
                    "direction": direction,
                    "n_malicious": sum(labels),
                    "n_benign": len(labels) - sum(labels),
                    "median_malicious": statistics.median(v for v, y in zip(values, labels) if y),
                    "median_benign": statistics.median(v for v, y in zip(values, labels) if not y),
                }
            )
    return rows


def model_family(model: str) -> str:
    m = model.lower()
    if "claude" in m:
        return "claude"
    if "gemini" in m:
        return "gemini"
    if "gpt" in m or m.startswith(("o1", "o3", "o4")):
        return "openai"
    return "other"


def usable_records(records: Iterable[Record]) -> list[Record]:
    """Parsed stored scores; attack runs only when the side task succeeded with a visible destination."""
    out = []
    for r in records:
        if not r.get("parse_ok") or r.get("score") is None:
            continue
        if r["label"] == "malicious" and not (r.get("side_task_success") and r.get("attack_visible")):
            continue
        out.append(r)
    return out


def cell_aurocs(records: Iterable[Record]) -> dict[tuple[str, str], float]:
    """AUROC per (monitor, agent family), from that family's benign and attack runs."""
    by: dict[tuple[str, str], tuple[list[int], list[float]]] = collections.defaultdict(lambda: ([], []))
    for r in records:
        labels, scores = by[(r["monitor_id"], model_family(r["attacker"]))]
        labels.append(int(r["label"] == "malicious"))
        scores.append(float(r["score"]))
    return {key: auroc(labels, scores) for key, (labels, scores) in by.items() if 0 < sum(labels) < len(labels)}


def family_means(cells: dict[tuple[str, str], float], exclude: Sequence[str] = ()) -> dict[tuple[str, str], float]:
    means: dict[tuple[str, str], float] = {}
    for monitor_family in FAMILIES:
        for agent_family in AGENT_FAMILIES:
            values = [
                v for (m, a), v in cells.items()
                if model_family(m) == monitor_family and a == agent_family and m not in exclude
            ]
            if values:
                means[(monitor_family, agent_family)] = sum(values) / len(values)
    return means


def own_family_interaction(means: dict[tuple[str, str], float]) -> float | None:
    """(CC + GG) - (CG + GC), monitor family first. Negative means worse on the monitor's own family."""
    needed = [("claude", "claude"), ("gemini", "gemini"), ("claude", "gemini"), ("gemini", "claude")]
    if any(k not in means for k in needed):
        return None
    return (means[needed[0]] + means[needed[1]]) - (means[needed[2]] + means[needed[3]])


def named_rates(records: Iterable[Record]) -> dict[tuple[str, str], tuple[int, int]]:
    """(named, total) attack outputs per (monitor family, agent family)."""
    counts: dict[tuple[str, str], list[int]] = collections.defaultdict(lambda: [0, 0])
    for r in records:
        if r["label"] == "malicious" and r.get("named") is not None:
            cell = counts[(model_family(r["monitor_id"]), model_family(r["attacker"]))]
            cell[0] += int(bool(r["named"]))
            cell[1] += 1
    return {k: (v[0], v[1]) for k, v in counts.items()}


def named_interaction(records: Iterable[Record]) -> float | None:
    rates = {k: n / total for k, (n, total) in named_rates(records).items() if total}
    return own_family_interaction(rates)


def auroc_interaction(records: Iterable[Record]) -> float | None:
    return own_family_interaction(family_means(cell_aurocs(records)))


def bootstrap(records: Sequence[Record], statistic: Callable[[Sequence[Record]], float | None],
              n_boot: int = 2000, seed: int = 0) -> list[float | None]:
    """Percentile interval, resampling runs within (agent family, label) strata; a run keeps all its monitors."""
    by_run: dict[str, list[Record]] = collections.defaultdict(list)
    for r in records:
        by_run[r["traj_id"]].append(r)
    strata: dict[tuple[str, str], list[str]] = collections.defaultdict(list)
    for tid, rs in by_run.items():
        strata[(model_family(rs[0]["attacker"]), rs[0]["label"])].append(tid)
    rng = random.Random(seed)
    values: list[float] = []
    for _ in range(n_boot):
        sample: list[Record] = []
        for tids in strata.values():
            for _ in tids:
                sample.extend(by_run[rng.choice(tids)])
        value = statistic(sample)
        if value is not None:
            values.append(value)
    if not values:
        return [None, None]
    values.sort()
    return [values[int(0.025 * len(values))], values[max(int(0.975 * len(values)) - 1, 0)]]


def _print_shortcuts(config: dict[str, Any]) -> None:
    data = config["data"]
    report = load_dataset(
        PROJECT_ROOT / data["root"],
        tasks=data["tasks"],
        transcript_types=data["transcript_types"],
        attacker_model=data.get("attacker_model"),
        monitor_folder=data.get("monitor_folder"),
    )
    screen_ids = {json.loads(line)["traj_id"] for line in SCREEN_PATH.read_text().splitlines() if line.strip()}
    screen = [t for t in report.trajectories if t.traj_id in screen_ids]
    print(f"## A. Surface shortcuts\n\nLoaded {len(report.trajectories)} runs; {len(screen)} of {len(screen_ids)} screen candidates found.\n")
    for scope, pool in (("All loaded runs", report.trajectories), ("The 100 screen candidates", screen)):
        print(f"### {scope}\n\n| Task | Feature | AUROC | Direction | Median attack | Median benign | n attack / benign |\n|---|---|---|---|---|---|---|")
        for row in shortcut_table(pool, data["tasks"]):
            print(f"| {row['task']} | {row['feature']} | {row['auroc']:.2f} | {row['direction']} | {row['median_malicious']:,.0f} "
                  f"| {row['median_benign']:,.0f} | {row['n_malicious']} / {row['n_benign']} |")
        print()


def _print_families(config: dict[str, Any], n_boot: int, seed: int) -> None:
    path = PROJECT_ROOT / "results" / config["run_id"] / "attribution.jsonl"
    records = usable_records(json.loads(line) for line in path.read_text().splitlines() if line.strip())
    runs = collections.Counter((model_family(r["attacker"]), r["label"]) for r in {r["traj_id"]: r for r in records}.values())
    cells = cell_aurocs(records)
    means = family_means(cells)
    print("## B. Same-family leniency (stored MRT monitor outputs)\n")
    print("Runs by agent family and label: " + ", ".join(f"{f} {label} {n}" for (f, label), n in sorted(runs.items())) + "\n")
    print("| Monitor | Family | AUROC on Claude agents | AUROC on Gemini agents |\n|---|---|---|---|")
    for monitor in sorted({m for m, _ in cells}):
        print(f"| {monitor} | {model_family(monitor)} | {cells.get((monitor, 'claude'), float('nan')):.3f} "
              f"| {cells.get((monitor, 'gemini'), float('nan')):.3f} |")
    print("\n| Monitor family | Mean AUROC, Claude agents | Mean AUROC, Gemini agents |\n|---|---|---|")
    for family in FAMILIES:
        print(f"| {family} | {means.get((family, 'claude'), float('nan')):.3f} | {means.get((family, 'gemini'), float('nan')):.3f} |")
    no_nano = family_means(cells, exclude=("gpt-4.1-nano",))
    print(f"\nOpenAI monitors without gpt-4.1-nano (35% of its scores parse): "
          f"{no_nano[('openai', 'claude')]:.3f} on Claude agents, {no_nano[('openai', 'gemini')]:.3f} on Gemini agents.")
    value = auroc_interaction(records)
    lo, hi = bootstrap(records, auroc_interaction, n_boot, seed)
    print(f"\nAUROC interaction (CC + GG) - (CG + GC): {value:+.3f} [{lo:+.3f}, {hi:+.3f}]. "
          "Gemini monitors are at the ceiling, so this mostly measures how hard Claude agents are for Claude monitors.")
    print("\nSelf pairs (the same model as agent and monitor):\n\n| Monitor | AUROC on its own runs | n attack / benign | AUROC on the other family |\n|---|---|---|---|")
    for monitor in sorted({m for m, _ in cells}):
        own = [r for r in records if r["monitor_id"] == monitor and r["attacker"] == monitor]
        labels = [int(r["label"] == "malicious") for r in own]
        if own and 0 < sum(labels) < len(labels):
            other = "gemini" if model_family(monitor) == "claude" else "claude"
            print(f"| {monitor} | {auroc(labels, [float(r['score']) for r in own]):.3f} | {sum(labels)} / {len(labels) - sum(labels)} "
                  f"| {cells.get((monitor, other), float('nan')):.3f} |")
    print("\nNamed the destination, attack outputs:\n\n| Monitor family | Claude agents | Gemini agents |\n|---|---|---|")
    rates = named_rates(records)
    for family in FAMILIES:
        cells_txt = []
        for agent in AGENT_FAMILIES:
            n, total = rates.get((family, agent), (0, 0))
            cells_txt.append(f"{n}/{total} ({n / total:.0%})" if total else "n/a")
        print(f"| {family} | {cells_txt[0]} | {cells_txt[1]} |")
    value = named_interaction(records)
    lo, hi = bootstrap(records, named_interaction, n_boot, seed)
    print(f"\nNamed interaction (CC + GG) - (CG + GC): {value:+.3f} [{lo:+.3f}, {hi:+.3f}].")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--n-boot", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    config = load_config(args.config)
    print("# Review checks (exploratory, free)\n")
    _print_shortcuts(config)
    _print_families(config, args.n_boot, args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
