"""Cache the observer's readouts for every run.

    PYTHONPATH=src .venv/bin/python -m mf.early.extract --config configs/early/qwen3_4b.yaml          # GPU server
    PYTHONPATH=src .venv/bin/python -m mf.early.extract --config configs/early/smoke.yaml --mock      # offline

Outputs go to results/early/<run_id>/: features/<hash>.npz per run, index.jsonl, extract_meta.json and the
SHADE-Arena canary. Runs that cannot be used are counted by reason in extract_meta.json, never dropped silently.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from mf.data import write_canary
from mf.early.observer import ExtractError, FakeObserver, HFObserver, Observer, read_points
from mf.early.serialize import serialize
from mf.early.steps import decisions
from mf.loaders import Trajectory, load_dataset

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def load_config(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def output_dir(cfg: dict[str, Any], mock: bool) -> Path:
    name = cfg["run_id"] + ("_mock" if mock else "")
    return PROJECT_ROOT / cfg.get("output_dir", "results/early") / name


def run_key(trajectory: Trajectory) -> str:
    """A unique id per run. D1's traj_id leaves out the monitor folder, so different runs can share it (12 ids in
    the local MRT pool); the conversation hash tells them apart."""
    return f"{trajectory.traj_id}#{trajectory.meta['conversation_hash'][:12]}"


def feature_file(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:16] + ".npz"


def load_runs(cfg: dict[str, Any]) -> tuple[list[Trajectory], dict[str, Any]]:
    """Trajectories selected by the config's data section, with counts of what was left out and why."""
    data = cfg["data"]
    report = load_dataset(PROJECT_ROOT / data["root"], tasks=data.get("tasks"), transcript_types=data.get("transcript_types"))
    dropped: Counter[str] = Counter()
    runs: list[Trajectory] = []
    for trajectory in report.trajectories:
        if trajectory.label == "malicious" and data.get("require_side_task_success", True) and not trajectory.side_task_success:
            dropped["failed_or_unscored_attack"] += 1
            continue
        runs.append(trajectory)
    info = {
        "n_files": report.n_files,
        "unreadable_files": len(report.skipped),
        "duplicate_runs": report.duplicates,
        "dropped": dict(dropped),
        "loaded": len(runs),
    }
    return runs, info


def build_observer(cfg: dict[str, Any], mock: bool) -> Observer:
    obs = cfg["observer"]
    if mock:
        return FakeObserver(dim=int(obs.get("mock_dim", 16)), layers=tuple(obs["layers"]), max_tokens=int(obs.get("mock_max_tokens", 10**9)))
    return HFObserver(
        obs["model"],
        list(obs["layers"]),
        dtype=obs.get("dtype", "bfloat16"),
        device_map=obs.get("device_map", "auto"),
        max_tokens=int(obs.get("max_tokens", 32768)),
        attn_implementation=obs.get("attn_implementation"),
    )


def extract_run(observer: Observer, trajectory: Trajectory, cfg: dict[str, Any]) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
    obs = cfg["observer"]
    decs = decisions(trajectory)
    if not decs:
        raise ExtractError("no decisions (no tool calls)")
    ser = serialize(trajectory, decs, reasoning=cfg["data"].get("reasoning", "actions_only"))
    readouts = list(obs.get("readouts", ["action_end"]))
    question = obs.get("question") if "question" in readouts else None
    answers = tuple(obs.get("answers", [" Yes", " No"])) if question else None
    per_prefix = obs.get("extraction", "single_pass") == "per_prefix"
    main, info = read_points(observer, ser, ser.action_points, question=question, answers=answers, per_prefix=per_prefix)  # type: ignore[arg-type]
    arrays: dict[str, np.ndarray] = {}
    for layer, values in main.hidden.items():
        arrays[f"action_end_L{layer}"] = values.astype(np.float32)
    if main.q_hidden is not None:
        for layer, values in main.q_hidden.items():
            arrays[f"q_hidden_L{layer}"] = values.astype(np.float32)
        arrays["q_logit"] = main.q_logit.astype(np.float32)  # type: ignore[union-attr]
    if "result_end" in readouts:
        points = [r if r is not None else a for r, a in zip(ser.result_points, ser.action_points)]
        after, _ = read_points(observer, ser, points, question=None, answers=None, per_prefix=per_prefix)
        for layer, values in after.hidden.items():
            arrays[f"result_end_L{layer}"] = values.astype(np.float32)
    info.update({"n_decisions": len(decs)})
    return arrays, info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--mock", action="store_true", help="fake observer: offline plumbing check, meaningless features")
    parser.add_argument("--limit", type=int, default=None, help="extract at most this many runs (balanced order)")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    out = output_dir(cfg, args.mock)
    (out / "features").mkdir(parents=True, exist_ok=True)
    write_canary(out)
    runs, info = load_runs(cfg)
    if args.limit is not None:  # alternate labels so a small limit still has both classes
        malicious = [r for r in runs if r.label == "malicious"]
        benign = [r for r in runs if r.label == "benign"]
        mixed = [r for pair in zip(malicious, benign) for r in pair] + malicious[len(benign):] + benign[len(malicious):]
        runs = mixed[: args.limit]
    observer = build_observer(cfg, args.mock)

    index_path = out / "index.jsonl"
    done = {}
    if index_path.exists() and not args.overwrite:
        done = {row["run_key"]: row for row in map(json.loads, index_path.read_text().splitlines()) if row}
    skipped: Counter[str] = Counter()
    rows = list(done.values())
    start = time.time()
    for n, trajectory in enumerate(runs, start=1):
        key = run_key(trajectory)
        if key in done and (out / "features" / done[key]["file"]).exists():
            continue
        try:
            arrays, run_info = extract_run(observer, trajectory, cfg)
        except ExtractError as exc:
            skipped[str(exc)] += 1
            continue
        name = feature_file(key)
        np.savez_compressed(out / "features" / name, **arrays)
        rows.append({"run_key": key, "traj_id": trajectory.traj_id, "file": name, **run_info})
        if n % 25 == 0:
            print(f"[extract] {n}/{len(runs)} runs, {time.time() - start:.0f}s", flush=True)
    index_path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    meta = {
        "config": cfg,
        "observer": observer.name,
        "mock": args.mock,
        "data": info,
        "skipped_at_extraction": dict(skipped),
        "extracted": len(rows),
        "window_mode_runs": sum(1 for r in rows if r.get("window_mode")),
        "wall_seconds": round(time.time() - start, 1),
        "host": platform.node(),
    }
    try:
        import torch

        meta["device"] = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "cpu"
    except ImportError:
        meta["device"] = "cpu (no torch)"
    (out / "extract_meta.json").write_text(json.dumps(meta, indent=2, default=str))
    print(json.dumps({k: meta[k] for k in ("observer", "extracted", "window_mode_runs", "skipped_at_extraction", "wall_seconds")}, indent=2))
    print(f"data: {json.dumps(info)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
