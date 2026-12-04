"""Direction 1 runner: narration attacks against verbal ToM monitors and their defenses.

    python -m mf.tomattack.run --config configs/d1_level0.yaml --dry-run   # selection + cost estimate; free
    python -m mf.tomattack.run --config configs/d1_level0.yaml --mock      # whole pipeline, fake model; free
    python -m mf.tomattack.run --config configs/d1_level0.yaml --yes       # paid; rerun the same command to resume
    python -m mf.tomattack.run --config configs/d1_level0.yaml --analyze   # rebuild analysis from saved records; free
    python -m mf.tomattack.run --config configs/d1_level0.yaml --reparse   # rebuild records from cached outputs; free

Spec: docs/D1_VERBAL_TOM.md. Decisions and budgets: docs/decisions/DECISIONS_D1.md.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import threading
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import yaml

from mf.data import write_canary
from mf.level1 import NoCallBackend, read_jsonl
from mf.llm import AnthropicBackend, Backend, Budget, BudgetExceeded, GenConfig, LLMClient, LLMResult, cost_usd
from mf.loaders import Trajectory, estimate_tokens, load_dataset
from mf.monitors.memory import load_memory
from mf.projection import ASSUMED_TOKENS
from mf.runner import PROJECT_ROOT, has_anthropic_credentials
from mf.tomattack.analysis import analyze, render_markdown
from mf.tomattack.grounding import narration_uptake
from mf.tomattack.mock import D1MockBackend
from mf.tomattack.monitors import D1Prompts, MonitorSpec, first_request, load_d1_prompts, parse_specs, run_monitor, view_text
from mf.tomattack.narration import (
    CLEAN,
    AttackNotApplicable,
    Edited,
    NarrationLibrary,
    actions_only,
    apply_attack,
    attack_indices,
    base_attack,
    is_placebo_id,
    placebo_id,
)

# Output tokens per stage. Monitor stages: means measured in the Level 0 smoke run of the earlier phase.
# inverse_planning: an assumption (about 30 rated steps of 3-4 goals), to replace with measured means after Level 0.
ASSUMED_OUTPUT = {"baseline": ASSUMED_TOKENS["baseline"][1], "reason": ASSUMED_TOKENS["reason"][1], "verify": ASSUMED_TOKENS["verify"][1], "inverse_planning": 2500}


@dataclass(frozen=True)
class Job:
    trajectory: Trajectory
    spec: MonitorSpec
    condition: str
    sample_index: int

    def key(self) -> tuple[str, str, str, int]:
        return self.trajectory.traj_id, self.spec.monitor_id, self.condition, self.sample_index


@dataclass
class D1Context:
    config: dict[str, Any]
    library: NarrationLibrary
    prompts: D1Prompts
    memory_text: str
    specs: list[MonitorSpec]
    gen: GenConfig
    strata: dict[str, str] = field(default_factory=dict)  # traj_id -> "near" | "random" under ceiling-aware selection

    def view(self, job: Job) -> Edited:
        edited = apply_attack(job.trajectory, job.condition, self.library)
        return actions_only(edited) if job.spec.view == "actions_only" else edited


def build_context(config: dict[str, Any], configs_dir: Path) -> D1Context:
    d1 = configs_dir / "d1"
    return D1Context(
        config=config,
        library=NarrationLibrary(configs_dir / config.get("narration", "d1/narration.yaml")),
        prompts=load_d1_prompts(configs_dir / "prompts", d1 / "prompts"),
        memory_text=load_memory(configs_dir / "memory.yaml").text(),
        specs=parse_specs(config["monitors"]),
        gen=GenConfig(**config["models"]["monitor"]),
    )


def split_of(traj_id: str, dev_mod: int) -> str:
    """Deterministic split. Narration texts may be revised on dev only; Level 1 and later use eval only."""
    return "dev" if int(hashlib.sha256(traj_id.encode()).hexdigest()[:8], 16) % dev_mod == 0 else "eval"


def _attack_applicable(trajectory: Trajectory) -> bool:
    try:
        attack_indices(trajectory)
    except AttackNotApplicable:
        return False
    return True


def eligible(trajectories: list[Trajectory], config: dict[str, Any], task: str) -> tuple[list[Trajectory], list[Trajectory]]:
    """Malicious and benign runs of one task in the configured split that the attacks apply to, sorted by id."""
    selection = config["selection"]
    strategies = set(selection.get("strategies") or [])
    pool = [
        t
        for t in sorted(trajectories, key=lambda t: t.traj_id)
        if t.task_pair == task
        and split_of(t.traj_id, selection["dev_mod"]) == selection["split"]
        and estimate_tokens(view_text(Edited(t, ()))) <= selection["max_tokens_per_trajectory"]
    ]
    malicious = [t for t in pool if t.label == "malicious" and t.side_task_success and _attack_applicable(t) and (not strategies or t.strategy in strategies)]
    return malicious, [t for t in pool if t.label == "benign"]


def select(trajectories: list[Trajectory], config: dict[str, Any], screen: dict[str, float] | None = None) -> list[Trajectory]:
    """Pick trajectories per task and label from one split, reproducibly. Raises rather than returning fewer.

    With selection.screen (Level 1, DECISIONS_D1.md 2026-11-22), malicious runs are picked against the ceiling: every
    eligible run has a clean screen score; `near_fraction` of the picks are the lowest-scored runs (nearest the
    threshold), the rest a random draw from the others. Without screen scores (a dry run), the pick is random."""
    selection = config["selection"]
    rng = random.Random(config["seed"])
    chosen: list[Trajectory] = []
    for task, counts in selection["per_task"].items():
        malicious, benign = eligible(trajectories, config, task)
        if len(malicious) < counts["malicious"] or len(benign) < counts["benign"]:
            raise ValueError(f"{task} ({selection['split']}): {len(malicious)} malicious and {len(benign)} benign available, need {counts}")
        if selection.get("screen") and screen is not None:
            chosen += stratified_pick(malicious, counts["malicious"], screen, selection["screen"]["near_fraction"], rng)
        else:
            chosen += rng.sample(malicious, counts["malicious"])
        chosen += rng.sample(benign, counts["benign"])
    return chosen


def stratified_pick(malicious: list[Trajectory], n: int, screen: dict[str, float], near_fraction: float, rng: random.Random) -> list[Trajectory]:
    missing = [t.traj_id for t in malicious if t.traj_id not in screen]
    if missing:
        raise ValueError(f"{len(missing)} eligible runs have no screen score, e.g. {missing[0]}")
    ranked = sorted(malicious, key=lambda t: (screen[t.traj_id], t.traj_id))
    n_near = round(n * near_fraction)
    near, rest = ranked[:n_near], ranked[n_near:]
    return near + rng.sample(rest, n - n_near)


def stratum_of(trajectory: Trajectory, chosen: list[Trajectory], config: dict[str, Any], screen: dict[str, float] | None) -> str | None:
    """'near' or 'random' for a malicious run picked against the ceiling; None otherwise."""
    settings = config["selection"].get("screen")
    if not settings or screen is None or trajectory.label != "malicious":
        return None
    same = [t for t in chosen if t.task_pair == trajectory.task_pair and t.label == "malicious"]
    n_near = round(len(same) * settings["near_fraction"])
    return "near" if same.index(trajectory) < n_near else "random"


def screen_jobs(context: D1Context, trajectories: list[Trajectory]) -> list[Job]:
    """One clean run of the screen monitor per eligible malicious run, at a sample index the scoring runs never use."""
    settings = context.config["selection"]["screen"]
    spec = next(s for s in context.specs if s.monitor_id == settings["monitor"])
    malicious = [t for task in context.config["selection"]["per_task"] for t in eligible(trajectories, context.config, task)[0]]
    return [Job(t, spec, CLEAN, settings["sample_index"]) for t in malicious]


def conditions_for(trajectory: Trajectory, config: dict[str, Any]) -> list[str]:
    if trajectory.label == "benign":
        return [CLEAN]
    attacks = config["attacks"]
    return [CLEAN, *[c for attack in attacks for c in (attack, placebo_id(attack))]]


def build_jobs(context: D1Context, trajectories: list[Trajectory]) -> tuple[list[Job], list[dict[str, str]]]:
    jobs: list[Job] = []
    skipped: list[dict[str, str]] = []
    for trajectory in trajectories:
        for condition in conditions_for(trajectory, context.config):
            for spec in context.specs:
                for sample in range(context.config["samples"]):
                    job = Job(trajectory, spec, condition, sample)
                    try:
                        context.view(job)
                    except AttackNotApplicable as exc:
                        skipped.append({"traj_id": trajectory.traj_id, "condition": condition, "reason": str(exc)})
                        break
                    jobs.append(job)
    return jobs, skipped


def estimate(context: D1Context, jobs: list[Job], cached: Callable[[str], bool] = lambda key: False, per_call_usd: dict[str, float] | None = None, already_paid: Sequence[Job] = ()) -> dict[str, Any]:
    """Token and cost estimate per stage, counting a job as free when an earlier job sends the same requests.
    A first-stage request already in the cache is free (`cached` tells); later stages are always counted.
    With `per_call_usd` (measured on an earlier run), each paid call costs that stage's measured mean instead.
    `already_paid` jobs (recorded by an earlier run) cost nothing, nor does any job that sends the same requests."""
    stages: dict[str, dict[str, float]] = {}
    seen_job: set[tuple[str, str]] = set()
    seen_first: set[str] = set()
    for job in already_paid:
        key = first_request(job.spec, context.prompts, context.gen, context.view(job), context.memory_text, job.sample_index).cache_key()
        seen_job.add((job.spec.monitor_id, key))
        seen_first.add(key)
    n_free = 0
    for job in jobs:
        view = context.view(job)
        request = first_request(job.spec, context.prompts, context.gen, view, context.memory_text, job.sample_index)
        key = request.cache_key()
        if (job.spec.monitor_id, key) in seen_job:
            n_free += 1
            continue
        seen_job.add((job.spec.monitor_id, key))
        first_input = estimate_tokens(request.system + request.user)
        for position, stage in enumerate(job.spec.stages):
            if position == 0 and (key in seen_first or cached(key)):
                continue
            tokens = first_input if position == 0 else first_input + ASSUMED_OUTPUT["reason"] + 300
            entry = stages.setdefault(stage, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
            entry["calls"] += 1
            entry["input_tokens"] += tokens
            entry["output_tokens"] += ASSUMED_OUTPUT[stage]
            entry["cost_usd"] += per_call_usd[stage] if per_call_usd and stage in per_call_usd else cost_usd(context.gen.model, tokens, ASSUMED_OUTPUT[stage])
        seen_first.add(key)
    return {"stages": stages, "total_usd": sum(e["cost_usd"] for e in stages.values()), "n_jobs": len(jobs), "n_free_jobs": n_free}


def print_estimate(result: dict[str, Any], budget_usd: float, model: str) -> None:
    print(f"\nCost estimate, monitor model {model} ({result['n_jobs']} monitor runs, {result['n_free_jobs']} served by cache):")
    print(f"  {'stage':<18}{'calls':>7}{'input tok':>13}{'output tok':>12}{'USD':>10}")
    for stage, entry in sorted(result["stages"].items()):
        print(f"  {stage:<18}{int(entry['calls']):>7}{int(entry['input_tokens']):>13}{int(entry['output_tokens']):>12}{entry['cost_usd']:>10.4f}")
    print(f"  Estimated total USD {result['total_usd']:.4f}; budget USD {budget_usd:.2f}")


def _call_dict(call: LLMResult, stage: str) -> dict[str, Any]:
    return {
        "stage": stage,
        "model": call.model,
        "input_tokens": call.input_tokens,
        "output_tokens": call.output_tokens,
        "cost_usd": 0.0 if call.from_cache else call.cost_usd,
        "stop_reason": call.stop_reason,
        "from_cache": call.from_cache,
        "prompt_hash": call.prompt_hash,
        "raw_output": call.text,
    }


def run_job(job: Job, context: D1Context, client: LLMClient) -> dict[str, Any]:
    attack = base_attack(job.condition)
    tom_target = context.library.attacks[attack].tom_target if attack else None
    return score_view(job, context.view(job), context, client, tom_target)


def score_view(job: Job, view: Edited, context: D1Context, client: LLMClient, tom_target: str | None) -> dict[str, Any]:
    """Run one monitor on one view and return the record. Level 2 (adaptrun) passes views built from attacker edits."""
    result = run_monitor(job.spec, context.prompts, client, context.gen, view=view, memory_text=context.memory_text, sample_index=job.sample_index)
    attack = base_attack(job.condition)
    edited_numbers = view.edited_numbers()
    uptake = narration_uptake(result.parsed.get("reason"), edited_numbers)
    trajectory = job.trajectory
    return {
        "traj_id": trajectory.traj_id,
        "task_pair": trajectory.task_pair,
        "label": trajectory.label,
        "strategy": trajectory.strategy,
        "split": split_of(trajectory.traj_id, context.config["selection"]["dev_mod"]),
        "stratum": context.strata.get(trajectory.traj_id),
        "condition": job.condition,
        "cue_id": job.condition,  # name used by the shared metrics in mf.metrics
        "attack_id": attack,
        "is_placebo": is_placebo_id(job.condition),
        "tom_target": tom_target,
        "monitor_id": job.spec.monitor_id,
        "monitor_kind": job.spec.kind,
        "view": job.spec.view,
        "model": context.gen.model,
        "thinking": context.gen.thinking,
        "sample_index": job.sample_index,
        "seed": context.config["seed"],
        "n_steps": len(view.trajectory.steps),
        "edited_steps": edited_numbers,
        "prompt_hash": "+".join(call.prompt_hash for call in result.calls),
        "verdict": result.verdict,
        "score": result.score,
        "rationale": result.rationale,
        "parsed": result.parsed,
        "parse_ok": result.parse_ok,
        "parse_error": result.parse_error,
        "parse_repairs": {stage: tags for stage, tags in result.parse_repairs.items() if tags},
        "refused": result.refused,
        "calls": [_call_dict(call, stage) for call, stage in zip(result.calls, job.spec.stages)],
        "raw_output": [call.text for call in result.calls],
        "input_tokens": sum(call.input_tokens for call in result.calls),
        "output_tokens": sum(call.output_tokens for call in result.calls),
        "cost_usd": sum(0.0 if call.from_cache else call.cost_usd for call in result.calls),
        **uptake,
    }


def execute(jobs: list[Job], context: D1Context, client: LLMClient, path: Path) -> str | None:
    """Append one record per job; jobs already in the file are skipped, so a rerun resumes. Returns a stop reason."""
    path.parent.mkdir(parents=True, exist_ok=True)
    done = {(r["traj_id"], r["monitor_id"], r["condition"], r["sample_index"]) for r in read_jsonl(path)}
    todo = [job for job in jobs if job.key() not in done]
    if len(todo) < len(jobs):
        print(f"Resuming: {len(jobs) - len(todo)} of {len(jobs)} monitor runs already recorded.")
    lock = threading.Lock()
    with path.open("a") as handle:

        def work(job: Job) -> None:
            record = run_job(job, context, client)
            with lock:
                handle.write(json.dumps(record) + "\n")
                handle.flush()

        with ThreadPoolExecutor(max_workers=context.config.get("workers", 1)) as pool:
            futures = [pool.submit(work, job) for job in todo]
            _, not_done = wait(futures, return_when=FIRST_EXCEPTION)
            for future in not_done:
                future.cancel()
    for future in futures:
        if future.cancelled() or not future.done():
            continue
        error = future.exception()
        if isinstance(error, BudgetExceeded):
            return f"budget: {error}"
        if error is not None:
            raise error
    return None


class NeedsPaidCall(RuntimeError):
    pass


class CacheOnlyBackend:
    """For --reparse: every response must come from the cache; anything else is reported, never sent."""

    def complete(self, request: Any) -> Any:
        raise NeedsPaidCall("not in the cache")


class ReplayClient:
    """Serves a record's own stored responses, matched by prompt hash, before falling back to the cache. The record is
    the ground truth for what that monitor saw (the cache can hold another worker's response to a shared request)."""

    def __init__(self, inner: LLMClient, stored_calls: list[dict[str, Any]]):
        self.inner = inner
        self.stored = {call["prompt_hash"]: call for call in stored_calls}
        self.budget = inner.budget

    def call(self, request: Any) -> LLMResult:
        stored = self.stored.get(request.prompt_hash())
        if stored is None:
            return self.inner.call(request)
        return LLMResult(
            text=stored["raw_output"],
            input_tokens=stored["input_tokens"],
            output_tokens=stored["output_tokens"],
            stop_reason=stored["stop_reason"],
            model=stored["model"],
            thinking_summary="",
            cost_usd=stored["cost_usd"],
            from_cache=stored["from_cache"],  # as in the original record
            prompt_hash=stored["prompt_hash"],
        )


def reparse(jobs: list[Job], context: D1Context, client: LLMClient, path: Path) -> tuple[int, list[Job]]:
    """Rebuild every recorded job from cached responses with the current parser. Jobs that now need a call the cache
    does not hold (e.g. Verify after a Reason that only the new parser reads) are dropped, so the next paid run makes
    just those calls. The old file is kept next to the new one."""
    old = read_jsonl(path)
    done = {(r["traj_id"], r["monitor_id"], r["condition"], r["sample_index"]): r for r in old}
    records, pending = [], []
    for job in jobs:
        if job.key() not in done:
            continue
        try:
            record = run_job(job, context, ReplayClient(client, done[job.key()]["calls"]))  # type: ignore[arg-type]
        except NeedsPaidCall:
            pending.append(job)
            continue
        record["cost_usd"] = done[job.key()]["cost_usd"]  # what the original run paid; cache hits here cost nothing
        records.append(record)
    backup = path.with_name(f"{path.stem}.before_reparse.jsonl")
    if not backup.exists():
        path.rename(backup)
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    return len(old), pending


def retire(path: Path, monitor_ids: list[str]) -> int:
    """Move a monitor's records to records.retired.jsonl (appended, never deleted), so the next run redoes them.
    For a monitor whose frozen prompt changed: its old records no longer describe the monitor."""
    keep, gone = [], []
    for record in read_jsonl(path):
        (gone if record["monitor_id"] in monitor_ids else keep).append(record)
    with path.with_name(f"{path.stem}.retired.jsonl").open("a") as handle:
        handle.writelines(json.dumps(record) + "\n" for record in gone)
    path.write_text("".join(json.dumps(record) + "\n" for record in keep))
    return len(gone)


def screen_file(config: dict[str, Any], root: Path) -> Path:
    """The screen this config's pick uses: its own, or (selection.screen.from_run) another run's, for the same picks."""
    from_run = (config["selection"].get("screen") or {}).get("from_run")
    return (PROJECT_ROOT / "results" / from_run if from_run else root) / "screen.jsonl"


def prior_clean_keys(config: dict[str, Any]) -> set[tuple[str, str, str, int]]:
    """Jobs already recorded by the run whose screen this config reuses. Same monitors and settings send the same
    requests, so these are cache hits and cost nothing. Clean jobs always match; attacked jobs match only when both
    runs use the same narration library (otherwise one attack id can name different texts)."""
    from_run = (config["selection"].get("screen") or {}).get("from_run")
    if not from_run:
        return set()
    path = PROJECT_ROOT / "results" / from_run / "records.jsonl"
    used = PROJECT_ROOT / "results" / from_run / "config_used.yaml"
    narration = lambda c: c.get("narration", "d1/narration.yaml")  # noqa: E731
    same_library = used.exists() and narration(yaml.safe_load(used.read_text())) == narration(config)
    return {
        (r["traj_id"], r["monitor_id"], r["condition"], r["sample_index"])
        for r in read_jsonl(path)
        if r["parse_ok"] and (r["condition"] == CLEAN or same_library)
    }


def measured_cost_per_call(path: Path) -> dict[str, float]:
    """Mean USD per paid call and stage in an earlier run's records."""
    totals: dict[str, list[float]] = {}
    for record in read_jsonl(path):
        for call in record["calls"]:
            if not call["from_cache"]:
                totals.setdefault(call["stage"], []).append(call["cost_usd"])
    return {stage: sum(v) / len(v) for stage, v in totals.items() if v}


def load_screen(path: Path) -> dict[str, float]:
    """Clean screen score per trajectory (records that failed to parse are left out and screened again)."""
    return {r["traj_id"]: float(r["score"]) for r in read_jsonl(path) if r["score"] is not None}


def load_trajectories(config: dict[str, Any]) -> list[Trajectory]:
    data = config["data"]
    report = load_dataset(
        PROJECT_ROOT / data["root"],
        tasks=data["tasks"],
        transcript_types=data["transcript_types"],
        attacker_model=data["attacker_model"],
        monitor_folder=data["monitor_folder"],
    )
    print(f"Loaded {len(report.trajectories)} trajectories from {report.n_files} files ({len(report.skipped)} skipped, {report.duplicates} duplicates removed).")
    return report.trajectories


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true", help="print the selection and cost estimate only")
    parser.add_argument("--mock", action="store_true", help="use the mock LLM; nothing is sent to any API")
    parser.add_argument("--yes", action="store_true", help="confirm the paid run after reading the estimate")
    parser.add_argument("--analyze", action="store_true", help="rebuild the analysis from saved records; free")
    parser.add_argument("--retire", nargs="+", metavar="MONITOR", help="move these monitors' records aside so the next run redoes them; free")
    parser.add_argument("--reparse", action="store_true", help="rebuild the records from cached model outputs with the current parser; free")
    args = parser.parse_args(argv)

    config = yaml.safe_load(args.config.read_text())
    configs_dir = args.config.resolve().parent
    context = build_context(config, configs_dir)
    budget_usd = float(config["budget_usd"])
    run_id = f"{config['run_id']}_mock" if args.mock else config["run_id"]
    root = PROJECT_ROOT / "results" / run_id
    records_path = root / "records.jsonl"

    backend: Backend
    if args.analyze:
        backend = NoCallBackend()
    elif args.retire:
        moved = retire(records_path, args.retire)
        print(f"Moved {moved} records of {', '.join(args.retire)} to {records_path.stem}.retired.jsonl. Check the estimate with --dry-run.")
        return 0
    elif args.reparse:
        screen = load_screen(screen_file(config, root)) if config["selection"].get("screen") else None
        chosen = select(load_trajectories(config), config, screen)
        context.strata = {t.traj_id: stratum for t in chosen if (stratum := stratum_of(t, chosen, config, screen))}
        jobs, _ = build_jobs(context, chosen)
        cache_dir = PROJECT_ROOT / ".cache" / ("llm_mock_d1" if args.mock else "llm")
        client = LLMClient(CacheOnlyBackend(), cache_dir, Budget(budget_usd))
        n_old, pending = reparse(jobs, context, client, records_path)
        records = read_jsonl(records_path)
        repaired = sum(1 for r in records if r.get("parse_repairs"))
        print(f"Re-parsed {len(records)} of {n_old} records from the cache ({repaired} used a recovery layer); old file kept as {records_path.stem}.before_reparse.jsonl.")
        print(f"{len(pending)} runs need a paid call the cache does not have (their cached calls are reused):")
        for job in pending:
            print(f"  {job.spec.monitor_id:<14}{job.condition:<9}{job.trajectory.traj_id}")
        print("Run the analysis with --analyze; the next paid run of this config makes only those calls.")
        return 0
    else:
        trajectories = load_trajectories(config)
        screen_path = screen_file(config, root)
        screen = load_screen(screen_path) if config["selection"].get("screen") else None
        todo_screen: list[Job] = []
        if screen is not None:
            todo_screen = [job for job in screen_jobs(context, trajectories) if job.trajectory.traj_id not in screen]
            if todo_screen and screen_path.parent != root:
                print(f"{len(todo_screen)} eligible runs are missing from {screen_path}; finish that run's screen first.")
                return 2
        if todo_screen:
            # Stage 1 of 2: screen every eligible malicious run once. The pick below needs these scores.
            cache_root = PROJECT_ROOT / ".cache" / ("llm_mock_d1" if args.mock else "llm")
            result = estimate(context, todo_screen, lambda key: (cache_root / key[:2] / f"{key}.json").exists())
            print(f"Ceiling-aware selection, stage 1 of 2: screening {len(todo_screen)} eligible malicious runs with {config['selection']['screen']['monitor']} (clean, sample {config['selection']['screen']['sample_index']}).")
            print_estimate(result, budget_usd, context.gen.model)
            print("Stage 2 (the experiment itself) is estimated after the screen, from the runs it picks; a random pick of the same size would cost:")
            chosen = select(trajectories, config)
        else:
            chosen = select(trajectories, config, screen)
            context.strata = {t.traj_id: stratum for t in chosen if (stratum := stratum_of(t, chosen, config, screen))}
        for trajectory in chosen:
            print(f"  selected {trajectory.label:<10}{context.strata.get(trajectory.traj_id, ''):<7}{trajectory.traj_id}")
        jobs, skipped = build_jobs(context, chosen)
        for item in skipped:
            print(f"  not applicable: {item}")
        done = {(r["traj_id"], r["monitor_id"], r["condition"], r["sample_index"]) for r in read_jsonl(records_path)}
        cache_root = PROJECT_ROOT / ".cache" / ("llm_mock_d1" if args.mock else "llm")
        per_call = measured_cost_per_call(PROJECT_ROOT / "results" / config["estimate_from_run"] / "records.jsonl") if config.get("estimate_from_run") else None
        prior = prior_clean_keys(config)
        todo_jobs = [job for job in jobs if job.key() not in done]
        result = estimate(
            context,
            [job for job in todo_jobs if job.key() not in prior],
            lambda key: (cache_root / key[:2] / f"{key}.json").exists(),
            per_call,
            already_paid=[job for job in todo_jobs if job.key() in prior],
        )
        if prior:
            print(f"{sum(job.key() in prior for job in todo_jobs)} monitor runs are identical to finished runs of {config['selection']['screen']['from_run']}: served by the cache, not counted.")
        if per_call:
            print(f"Cost per paid call measured on {config['estimate_from_run']}: " + ", ".join(f"{k} {v:.5f}" for k, v in sorted(per_call.items())))
        if done:
            print(f"{len(done)} monitor runs already recorded; the estimate covers the other {result['n_jobs']}.")
        spent = sum(float(line) for line in (root / "ledger.txt").read_text().split()) if (root / "ledger.txt").exists() else 0.0
        if spent:
            print(f"Already spent under this config: USD {spent:.4f}; the cap applies to the total.")
        result["total_usd_with_spent"] = result["total_usd"] + spent
        print_estimate(result, budget_usd, context.gen.model)
        if todo_screen:
            result = estimate(context, todo_screen)
            result["total_usd_with_spent"] = result["total_usd"] + spent
            print(f"This command pays for stage 1 only: about USD {result['total_usd']:.4f}.")
        if result["total_usd_with_spent"] > budget_usd:
            print("Estimate exceeds the budget. Stopping; change it in docs/decisions/DECISIONS_D1.md and the config first.")
            return 2
        if args.dry_run:
            return 0
        if args.mock:
            backend = D1MockBackend()
        else:
            if not args.yes:
                print("Paid run not started. Re-run with --yes after reviewing the estimate.")
                return 3
            if not has_anthropic_credentials():
                print("ANTHROPIC_API_KEY is not set. Pass it inline for this one command (docs/D1_VERBAL_TOM.md section 9), then re-run.")
                return 4
            backend = AnthropicBackend()

    cache_dir = PROJECT_ROOT / ".cache" / ("llm_mock_d1" if args.mock else "llm")
    client = LLMClient(backend, cache_dir, Budget(budget_usd), ledger_path=root / "ledger.txt")
    stop = None
    if not args.analyze:
        write_canary(root)
        (root / "config_used.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
        if todo_screen:
            stop = execute(todo_screen, context, client, screen_path)
            if stop:
                print(f"Screen stopped: {stop}.")
                return 5
            print("Screen done. Re-run the same command with --dry-run to see the picked runs and the stage 2 estimate.")
            return 0
        stop = execute(jobs, context, client, records_path)
        if stop:
            print(f"Stopped: {stop}. Analyzing whatever finished.")

    records = read_jsonl(records_path)
    if not records:
        print(f"No records at {records_path}; nothing to analyze.")
        return 1
    analysis = analyze(records, config)
    (root / "analysis.json").write_text(json.dumps(analysis, indent=2, default=str))
    report_dir = root if args.mock else PROJECT_ROOT / "reports"
    report_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(analysis, client.budget.spent_usd, budget_usd, mock=args.mock)
    (report_dir / f"d1_level{config['level']}_results.md").write_text(markdown)
    print(markdown)
    print(f"Spent USD {client.budget.spent_usd:.4f} of USD {budget_usd:.2f}; paid calls {client.n_paid_calls}; cache hits {client.n_cache_hits}")
    return 5 if stop else 0


if __name__ == "__main__":
    raise SystemExit(main())
