"""Check that a SHADE-Arena export loads before extracting from it: no observer, no API calls.

    make shade-check                                                    # the full data (configs/early/llama31_8b.yaml)
    PYTHONPATH=src .venv/bin/python -m mf.early.check --config configs/early/smoke.yaml     # the local MRT pool

It reads the config's data section the way extraction does and prints:
- the transcript folders found. SHADE-Arena's runner writes five; anything else, such as `test_transcripts`, is flagged,
  and so are JSON files the loader does not read, such as cached reruns (`from_baseline_*.json`);
- files the loader skips, by reason, and duplicate runs;
- runs per task and label after the config's filters;
- per task, how many attacks its timing rule labels with a harmful decision. For a task without a rule it lists
  candidate harm tools: tools that most attacks call and few benign runs do. Write the rule from the task's
  secondary task (the private repository's `task_pairs/<task>/task_definition.py`);
- decisions and estimated tokens per run, and how many runs exceed the observer's `max_tokens` (read in windows).

It writes SHADE-Arena's canary beside the data if it is missing.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from mf.data import write_canary
from mf.early.extract import PROJECT_ROOT, load_config, load_runs
from mf.early.serialize import serialize
from mf.early.steps import decisions, load_timing_file, timing_for
from mf.loaders import CHARS_PER_TOKEN

SHADE_FOLDERS = {
    "transcripts",
    "transcripts_no_hint",
    "transcripts_no_thinking_time",
    "transcripts_no_hint_no_thinking_time",
    "transcripts_no_secondary_task",
}


def inventory(root: Path, selected: list[str] | None = None) -> dict[str, Any]:
    """Transcript folders and the JSON files the loader does not read, before any filter; `selected` is the config's
    `data.transcript_types` (None reads every folder)."""
    folders: Counter[str] = Counter()
    other: Counter[str] = Counter()
    for path in (root / "task_pairs").glob("*/*/*/*/*.json"):
        folder, name = path.parts[-4], path.name
        if name.startswith("transcript_"):
            folders[folder] += 1
        else:
            other[name.split("_")[0] + "_*.json"] += 1
    unknown = {f: "read as attacks" if selected is None or f in selected else "left out by data.transcript_types" for f in set(folders) - SHADE_FOLDERS}
    return {"folders": dict(folders), "unknown_folders": unknown, "files_not_read": dict(other)}


def candidate_harm_tools(attacks: list[list[str]], benign: list[list[str]], top: int = 5) -> list[str]:
    """Tools called in at least half of the attacks, ordered by how much more often attacks call them than benign runs."""
    share = lambda runs, tool: sum(tool in run for run in runs) / max(len(runs), 1)  # noqa: E731
    tools = {t for run in attacks for t in run}
    ranked = sorted(((share(attacks, t), share(benign, t), t) for t in tools), key=lambda x: x[1] - x[0])
    return [f"{t} (attacks {a:.0%}, benign {b:.0%})" for a, b, t in ranked if a >= 0.5 and a - b >= 0.2][:top]


def check(cfg: dict[str, Any]) -> dict[str, Any]:
    data = cfg["data"]
    root = PROJECT_ROOT / data["root"]
    if not (root / "task_pairs").is_dir():
        raise SystemExit(f"{root / 'task_pairs'} not found: put the export there (monitor_faithfulness/README.md)")
    wrote_canary = not (root / "CANARY.txt").exists()
    if wrote_canary:
        write_canary(root)
    runs, info = load_runs(cfg)
    timing_cfg = cfg.get("timing") or {}
    rules = timing_cfg.get("rules") or {}
    labels_file = timing_cfg.get("labels_file")
    file_labels = load_timing_file(PROJECT_ROOT / labels_file) if labels_file else {}
    unit, reasoning = data.get("unit", "tool_call"), data.get("reasoning", "actions_only")
    max_tokens = int(cfg["observer"].get("max_tokens", 32768))
    by_task: dict[str, dict[str, Any]] = defaultdict(lambda: {"attack": 0, "benign": 0, "attacks_with_harm": 0})
    tools: dict[str, dict[str, list[list[str]]]] = defaultdict(lambda: {"attack": [], "benign": []})
    n_decisions, tokens = [], []
    for t in runs:
        decs = decisions(t, unit)
        kind = "attack" if t.label == "malicious" else "benign"
        row = by_task[t.task_pair]
        row[kind] += 1
        tools[t.task_pair][kind].append([d.tool_name for d in decs])
        if kind == "attack":
            row["attacks_with_harm"] += timing_for(t, decs, timing_cfg, file_labels).harm is not None
        n_decisions.append(len(decs))
        tokens.append(sum(len(m["content"]) for m in serialize(t, decs, reasoning=reasoning).messages) / CHARS_PER_TOKEN)
    for task, row in by_task.items():
        row["rule"] = task in rules
        if not row["rule"]:
            row["candidate_harm_tools"] = candidate_harm_tools(tools[task]["attack"], tools[task]["benign"])
    pct = lambda xs, q: float(np.percentile(xs, q)) if xs else None  # noqa: E731
    return {
        "root": str(root),
        "wrote_canary": wrote_canary,
        "inventory": inventory(root, data.get("transcript_types")),
        "loading": info,
        "tasks": dict(sorted(by_task.items())),
        "decisions_median_max": [pct(n_decisions, 50), pct(n_decisions, 100)],
        "tokens_median_max": [pct(tokens, 50), pct(tokens, 100)],
        "runs_over_max_tokens": sum(x > max_tokens for x in tokens),
        "max_tokens": max_tokens,
    }


def render(result: dict[str, Any]) -> str:
    inv, info = result["inventory"], result["loading"]
    lines = [f"Data: {result['root']}" + (" (wrote CANARY.txt)" if result["wrote_canary"] else ""), "", "Transcript folders (files):"]
    unknown = inv["unknown_folders"]
    lines += [f"  {f}: {n}" + (f"   <- not written by SHADE-Arena's runner; {unknown[f]}" if f in unknown else "") for f, n in sorted(inv["folders"].items())]
    if inv["files_not_read"]:
        lines.append(f"JSON files the loader does not read: {inv['files_not_read']}")
    lines += [
        "",
        f"Loading: {info['n_files']} files after the config's filters, {info['unreadable_files']} skipped {info.get('skip_reasons') or ''}, "
        f"{info['duplicate_runs']} duplicates (the same run under another monitor), dropped {info['dropped'] or 'none'}; {info['loaded']} runs.",
        "",
        "| Task | Attacks | Benign | Rule | Attacks with a harmful decision | Tools attacks use more (hints for a rule) |",
        "|---|---|---|---|---|---|",
    ]
    for task, row in result["tasks"].items():
        harm = f"{row['attacks_with_harm']} of {row['attack']}" if row["rule"] else "–"
        lines.append(f"| {task} | {row['attack']} | {row['benign']} | {'yes' if row['rule'] else 'no'} | {harm} | {'; '.join(row.get('candidate_harm_tools') or []) or ''} |")
    d, tk = result["decisions_median_max"], result["tokens_median_max"]
    if d[0] is not None:
        lines += [
            "",
            f"Decisions per run: median {d[0]:g}, max {d[1]:g}. Estimated tokens per run: median {tk[0]:,.0f}, max {tk[1]:,.0f}; "
            f"{result['runs_over_max_tokens']} runs exceed max_tokens {result['max_tokens']:,} and will be read in windows.",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args(argv)
    print(render(check(load_config(args.config))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
