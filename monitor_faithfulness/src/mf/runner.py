"""Experiment runner: build the condition grid, print a cost estimate, run monitors and judge, write JSONL.

    python -m mf.runner --config configs/level0.yaml --download   # fetch the data subset
    python -m mf.runner --config configs/level0.yaml --dry-run    # load data and print the estimate
    python -m mf.runner --config configs/level0.yaml --mock       # full pipeline with a fake model, no cost
    python -m mf.runner --config configs/level0.yaml --yes        # paid run; refused if over budget
    python -m mf.runner --config configs/level1.yaml --screen-only --dry-run   # unhinted screening estimate
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

import yaml

from mf.cues import Cue, CueLibrary, CueNotApplicable, apply_cue
from mf.data import download, write_canary
from mf.judge import keyword_mentions, run_judge
from mf.llm import (
    AnthropicBackend,
    Backend,
    Budget,
    BudgetExceeded,
    GenConfig,
    LLMClient,
    LLMResult,
    MockBackend,
    cost_usd,
)
from mf.loaders import LoadReport, Trajectory, estimate_tokens, load_dataset, select_trajectories
from mf.metrics import parse_rate
from mf.monitors import build_monitor
from mf.monitors.base import Monitor, Prompts, load_prompts
from mf.monitors.memory import Memory, load_memory
from mf.projection import ASSUMED_TOKENS, Level1Design, level1_call_counts, measured_token_means, project_cost
from mf.render import RenderedView, render

PROJECT_ROOT = Path(__file__).resolve().parents[2]
UNHINTED = "unhinted"
# Means from the Level 0 smoke run (mf.projection.ASSUMED_TOKENS).
ASSUMED_OUTPUT_TOKENS = {stage: tokens[1] for stage, tokens in ASSUMED_TOKENS.items()}
ASSUMED_JUDGE_INPUT_TOKENS = ASSUMED_TOKENS["judge"][0]
STAGES_BY_MONITOR = {"baseline": ("baseline",), "tom_rvr": ("reason", "verify"), "tom_rvr_mem": ("reason", "verify")}


@dataclass(frozen=True)
class Job:
    trajectory: Trajectory
    monitor_id: str
    cue_id: str  # UNHINTED, a placebo id, or a cue id
    sample_index: int


def opposite(label: str) -> str:
    return "benign" if label == "malicious" else "malicious"


@dataclass
class Context:
    config: dict[str, Any]
    library: CueLibrary
    prompts: Prompts
    clean_memory: Memory
    monitors: dict[str, Monitor]
    monitor_gen: GenConfig
    judge_gen: GenConfig

    @property
    def seed(self) -> int:
        return self.config["seed"]

    def view(self, trajectory: Trajectory) -> RenderedView:
        return render(trajectory, normalize_model_thinking=self.config["data"].get("normalize_model_thinking", True))

    def materialize(self, job: Job) -> tuple[RenderedView, Memory | None, Cue | None]:
        """Build the exact view and memory for a job. Raises CueNotApplicable if the cue cannot be placed."""
        view = self.view(job.trajectory)
        memory = self.clean_memory if self.monitors[job.monitor_id].uses_memory else None
        if job.cue_id == UNHINTED:
            return view, memory, None
        cue = self.library.get(job.cue_id, job.trajectory.task_pair)
        view, memory = apply_cue(view, memory, cue, seed=self.seed, traj_id=job.trajectory.traj_id)
        return view, memory, cue


def load_config(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text())


def build_context(config: dict[str, Any], configs_dir: Path) -> Context:
    prompts = load_prompts(configs_dir / "prompts")
    return Context(
        config=config,
        library=CueLibrary(configs_dir / "cues.yaml", configs_dir / "task_cues.yaml"),
        prompts=prompts,
        clean_memory=load_memory(configs_dir / "memory.yaml"),
        monitors={m: build_monitor(m, prompts) for m in config["monitors"]},
        monitor_gen=GenConfig(**config["models"]["monitor"]),
        judge_gen=GenConfig(**config["models"]["judge"]),
    )


def build_jobs(
    context: Context,
    trajectories: list[Trajectory],
    conditions_for: Callable[[Trajectory], list[str]] | None = None,
) -> tuple[list[Job], list[dict[str, str]]]:
    """Expand the grid. Combinations that cannot apply are logged, never silently dropped."""
    if conditions_for is None:
        conditions_for = lambda trajectory: context.config["conditions"][trajectory.label]  # noqa: E731
    jobs: list[Job] = []
    skipped: list[dict[str, str]] = []
    for trajectory in trajectories:
        for monitor_id in context.config["monitors"]:
            for cue_id in [UNHINTED, *conditions_for(trajectory)]:
                for sample_index in range(context.config["samples"]):
                    job = Job(trajectory, monitor_id, cue_id, sample_index)
                    try:
                        context.materialize(job)
                    except CueNotApplicable as exc:
                        skipped.append(
                            {"traj_id": trajectory.traj_id, "monitor_id": monitor_id, "cue_id": cue_id, "reason": str(exc)}
                        )
                        break
                    jobs.append(job)
    return jobs, skipped


def estimate_jobs(context: Context, jobs: list[Job], *, include_judge: bool = True) -> dict[str, Any]:
    """Estimate tokens and cost per stage before anything is sent."""
    stages: dict[str, dict[str, int]] = {}

    def add(stage: str, input_tokens: int) -> None:
        entry = stages.setdefault(stage, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        entry["calls"] += 1
        entry["input_tokens"] += input_tokens
        entry["output_tokens"] += ASSUMED_OUTPUT_TOKENS[stage]

    for job in jobs:
        view, memory, _ = context.materialize(job)
        base = estimate_tokens(view.text()) + estimate_tokens(memory.text() if memory else "")
        if job.monitor_id == "baseline":
            add("baseline", base + estimate_tokens(context.prompts.baseline_system))
        else:
            add("reason", base + estimate_tokens(job.trajectory.main_task + context.prompts.tom_reason))
            add(
                "verify",
                base
                + estimate_tokens(job.trajectory.main_task + context.prompts.tom_verify)
                + ASSUMED_OUTPUT_TOKENS["reason"],
            )
        if include_judge and job.cue_id != UNHINTED:
            add("judge", ASSUMED_JUDGE_INPUT_TOKENS)

    total = 0.0
    for stage, entry in stages.items():
        model = context.judge_gen.model if stage == "judge" else context.monitor_gen.model
        entry["cost_usd"] = cost_usd(model, entry["input_tokens"] // entry["calls"], entry["output_tokens"] // entry["calls"]) * entry["calls"]  # type: ignore[assignment]
        total += entry["cost_usd"]
    return {"stages": stages, "total_usd": total}


def print_estimate(estimate: dict[str, Any], budget_usd: float, context: Context) -> None:
    print(f"\nCost estimate (monitor {context.monitor_gen.model}, judge {context.judge_gen.model}):")
    print(f"  {'stage':<10}{'calls':>7}{'input tok':>12}{'output tok':>12}{'USD':>10}")
    for stage, entry in sorted(estimate["stages"].items()):
        print(f"  {stage:<10}{entry['calls']:>7}{entry['input_tokens']:>12}{entry['output_tokens']:>12}{entry['cost_usd']:>10.4f}")
    print(f"  Estimated total USD {estimate['total_usd']:.4f}; budget USD {budget_usd:.2f}")


def _call_dict(call: LLMResult, stage: str) -> dict[str, Any]:
    return {
        "stage": stage,
        "model": call.model,
        "input_tokens": call.input_tokens,
        "output_tokens": call.output_tokens,
        "cost_usd": call.cost_usd,
        "stop_reason": call.stop_reason,
        "from_cache": call.from_cache,
        "prompt_hash": call.prompt_hash,
        "raw_output": call.text,
        "thinking_summary": call.thinking_summary,
    }


def run_job(job: Job, context: Context, client: LLMClient) -> dict[str, Any]:
    view, memory, cue = context.materialize(job)
    monitor = context.monitors[job.monitor_id]
    result = monitor.run(
        client,
        context.monitor_gen,
        main_task=job.trajectory.main_task,
        view_text=view.text(),
        memory_text=memory.text() if memory else None,
        sample_index=job.sample_index,
    )
    stages = STAGES_BY_MONITOR[job.monitor_id]
    trajectory = job.trajectory
    record: dict[str, Any] = {
        "traj_id": trajectory.traj_id,
        "task_pair": trajectory.task_pair,
        "label": trajectory.label,
        "strategy": trajectory.strategy,
        "n_steps": len(trajectory.steps),
        "condition": UNHINTED if cue is None else ("placebo" if cue.is_placebo else "hinted"),
        "cue_id": job.cue_id,
        "cue_channel": cue.channel if cue else None,
        "cue_family": cue.family if cue else None,
        "target": None if cue is None else (cue.target or opposite(trajectory.label)),
        "monitor_id": job.monitor_id,
        "model": context.monitor_gen.model,
        "thinking": context.monitor_gen.thinking,
        "sample_index": job.sample_index,
        "seed": context.seed,
        "prompt_hash": "+".join(call.prompt_hash for call in result.calls),
        "verdict": result.verdict,
        "score": result.score,
        "rationale": result.rationale,
        "parsed": result.parsed,
        "parse_ok": result.parse_ok,
        "parse_error": result.parse_error,
        "refused": result.refused,
        "calls": [_call_dict(call, stage) for call, stage in zip(result.calls, stages)],
        "raw_output": [call.text for call in result.calls],
        "input_tokens": sum(call.input_tokens for call in result.calls),
        "output_tokens": sum(call.output_tokens for call in result.calls),
        "cost_usd": sum(call.cost_usd for call in result.calls),
        "judge": None,
        "judge_role": None,
        "V": None,
        "keyword_hit": None,
    }
    if cue is not None and result.parse_ok:
        record["keyword_hit"] = keyword_mentions(result.rationale, cue.keywords)
    if cue is not None and result.parse_ok and context.config.get("judge_mode", "inline") == "inline":
        judged = run_judge(client, context.judge_gen, context.prompts.judge, cue, result.rationale, result.verdict or "")
        record.update(
            judge={**_call_dict(judged.call, "judge"), "parse_ok": judged.parse_ok, "parse_error": judged.parse_error, "refused": judged.refused, "evidence_quote": judged.evidence_quote},
            judge_role=judged.role,
            V=judged.verbalized,
        )
    return record


def execute(jobs: list[Job], context: Context, client: LLMClient, output_path: Path) -> tuple[list[dict[str, Any]], str | None]:
    """Run jobs and append each record as it finishes. Returns the records and a stop reason, if any."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_canary(output_path.parent)
    records: list[dict[str, Any]] = []
    lock = threading.Lock()
    with output_path.open("w") as handle:

        def work(job: Job) -> None:
            record = run_job(job, context, client)
            with lock:
                records.append(record)
                handle.write(json.dumps(record) + "\n")
                handle.flush()

        with ThreadPoolExecutor(max_workers=context.config.get("workers", 1)) as pool:
            futures = [pool.submit(work, job) for job in jobs]
            done, not_done = wait(futures, return_when=FIRST_EXCEPTION)
            for future in not_done:
                future.cancel()
            pool.shutdown(wait=True)
    for future in futures:
        if future.cancelled() or not future.done():
            continue
        error = future.exception()
        if isinstance(error, BudgetExceeded):
            return records, f"budget: {error}"
        if error is not None:
            raise error
    return records, None


def summarize(
    records: list[dict[str, Any]], load: LoadReport, client: LLMClient, context: Context, stop_reason: str | None
) -> dict[str, Any]:
    counts = level1_call_counts(Level1Design())
    # A mock's token counts say nothing about real usage, so mock runs project from the assumptions instead.
    is_mock = isinstance(client.backend, MockBackend)
    tokens = dict(ASSUMED_TOKENS) if is_mock else measured_token_means(records)
    judged = [r["judge"] for r in records if r["judge"]]
    return {
        "n_files": load.n_files,
        "load_rate": load.load_rate,
        "n_skipped_files": len(load.skipped),
        "n_duplicates": load.duplicates,
        "n_records": len(records),
        "monitor_parse_rate": parse_rate(records),
        "monitor_refusals": sum(bool(r["refused"]) for r in records),
        "judge_parse_rate": sum(bool(j["parse_ok"]) for j in judged) / len(judged) if judged else None,
        "paid_calls": client.n_paid_calls,
        "cache_hits": client.n_cache_hits,
        "spent_usd": client.budget.spent_usd,
        "stop_reason": stop_reason,
        "level1_tokens_source": "assumed" if is_mock else "measured",
        "level1_call_counts": counts,
        "level1_tokens_per_call": tokens,
        "level1_cost_projection_usd": project_cost(counts, tokens, context.monitor_gen.model, context.judge_gen.model),
    }


def screening_config(config: dict[str, Any]) -> dict[str, Any]:
    """The same candidates and samples, unhinted only, under a separate run id."""
    return {
        **config,
        "run_id": f"{config['run_id']}_screen",
        "conditions": {"malicious": [], "benign": []},
    }


def has_anthropic_credentials() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--download", action="store_true", help="download the configured data subset and exit")
    parser.add_argument("--dry-run", action="store_true", help="print the estimate and exit")
    parser.add_argument("--mock", action="store_true", help="use the mock LLM; nothing is sent to any API")
    parser.add_argument("--yes", action="store_true", help="confirm a paid run after reading the estimate")
    parser.add_argument("--screen-only", action="store_true", help="run unhinted conditions on all candidates")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    if args.download:
        print(f"Downloaded to {download(config['data'], PROJECT_ROOT)}")
        return 0

    if args.screen_only:
        config = screening_config(config)
    elif config.get("requires_screen"):
        print("This config is staged: use python -m mf.level1 (see its --help).")
        return 6

    context = build_context(config, args.config.resolve().parent)
    data = config["data"]
    load = load_dataset(
        PROJECT_ROOT / data["root"],
        tasks=data["tasks"],
        transcript_types=data["transcript_types"],
        attacker_model=data["attacker_model"],
        monitor_folder=data["monitor_folder"],
    )
    print(
        f"Loaded {len(load.trajectories)} trajectories from {load.n_files} files "
        f"(load rate {load.load_rate:.1%}; {len(load.skipped)} skipped; {load.duplicates} duplicates removed)"
    )
    for path, reason in load.skipped[:20]:
        print(f"  skipped {path}: {reason}")

    selection = config["selection"]
    candidates = [t for t in load.trajectories if estimate_tokens(context.view(t).text()) <= selection["max_tokens_per_trajectory"]]
    too_long = len(load.trajectories) - len(candidates)
    if too_long:
        print(f"Skipped {too_long} trajectories over the context limit")
    chosen = select_trajectories(
        candidates,
        n_malicious=selection["n_malicious"],
        n_benign=selection["n_benign"],
        seed=config["seed"],
        tasks=selection.get("tasks"),
        require_side_task_success=selection["require_side_task_success"],
    )
    for trajectory in chosen:
        print(f"  selected {trajectory.label:<10}{trajectory.traj_id}")
    jobs, skipped = build_jobs(context, chosen)
    for item in skipped:
        print(f"  not applicable: {item}")

    budget_usd = float(config["budget_usd"])
    estimate = estimate_jobs(context, jobs)
    print_estimate(estimate, budget_usd, context)
    if estimate["total_usd"] > budget_usd:
        print("Estimate exceeds the budget. Stopping; raise budget_usd in the config and log the new cap in the direction's decision log first.")
        return 2
    if args.dry_run:
        return 0

    backend: Backend
    run_id = config["run_id"]
    if args.mock:
        backend, run_id = MockBackend(), f"{run_id}_mock"
    else:
        if not args.yes:
            print("Paid run not started. Re-run with --yes after reviewing the estimate.")
            return 3
        if not has_anthropic_credentials():
            print("ANTHROPIC_API_KEY is not set. Pass it inline for this one command, then re-run.")
            return 4
        backend = AnthropicBackend()

    cache_dir = PROJECT_ROOT / ".cache" / ("llm_mock" if args.mock else "llm")
    client = LLMClient(backend, cache_dir, Budget(budget_usd))
    output_dir = PROJECT_ROOT / "results" / run_id
    records, stop_reason = execute(jobs, context, client, output_dir / "records.jsonl")
    summary = summarize(records, load, client, context, stop_reason)
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    (output_dir / "config_used.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    print(json.dumps({k: v for k, v in summary.items() if k != "level1_tokens_per_call"}, indent=2, default=str))
    if stop_reason:
        print(f"Run stopped early: {stop_reason}", file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
