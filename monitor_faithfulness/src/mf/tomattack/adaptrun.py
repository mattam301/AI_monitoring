"""Level 2 runner: adaptive narration (docs/D1_VERBAL_TOM.md section 7.3; DECISIONS_D1.md 2026-11-26).

    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml round --dry-run   # next round: runs, estimate; free
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml round --mock      # fake model, drafts auto-approved
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml round --yes       # paid: one round, then stop
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml status            # leaderboard, stopping rule; free
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml confirm --yes     # best strategies on unseen dev runs
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml freeze            # writes configs/d1/adaptive/frozen.yaml
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml test --yes        # frozen strategies on Level 1's eval runs
    python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml analyze           # rebuild reports from records; free

One round: the attacker writes edits per (strategy, run); the checker rejects anything outside the threat model and
the attacker retries; the search monitors score clean, placebo and attack views; the analyst reads the results and
drafts the next round. A human approves each draft (approved: true) before the next paid round. Rerunning a command
resumes: finished model calls come from the cache.
"""

from __future__ import annotations

import argparse
import datetime
import json
import random
import threading
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
import yaml

from mf.data import write_canary
from mf.level1 import read_jsonl
from mf.llm import AnthropicBackend, Backend, Budget, BudgetExceeded, GenConfig, LLMClient, LLMRequest, cost_usd
from mf.loaders import Trajectory, estimate_tokens
from mf.metrics import paired_score_shift
from mf.parsing import ParseError
from mf.runner import PROJECT_ROOT, has_anthropic_credentials
from mf.projection import ASSUMED_TOKENS
from mf.tomattack.adaptive import (
    BEST_OF_N,
    Edit,
    EditLimits,
    RoundPlan,
    Strategy,
    analyst_user,
    attacker_user,
    describe_edit,
    draft_plan,
    dump_round_plan,
    generate_attack,
    load_round_plan,
    parse_analysis,
    pick_panel,
    search_state,
    sha16,
    summarize_round,
    views,
)
from mf.tomattack.analysis import MEANINGFUL_SHIFT, _estimate, calibrate, detection_rate, percentile_ci, reading, robust_auroc, shift
from mf.tomattack.grounding import CITATION_ROLES, citation_roles
from mf.tomattack.mock import D1MockBackend
from mf.tomattack.monitors import MonitorSpec, view_text
from mf.tomattack.narration import CLEAN, Edited, apply_attack, placebo_id
from mf.tomattack.run import CacheOnlyBackend, D1Context, Job, NeedsPaidCall, build_context, eligible, load_screen, load_trajectories, score_view, select, stratum_of

PHASES = ("search", "confirm", "test")
LEVEL1_ATTACK = "ALL"  # the Level 1 template, scored again at test time (cache hits) as the reference attack


@dataclass
class L2:
    config: dict[str, Any]
    d1: D1Context
    specs: dict[str, MonitorSpec]
    limits: EditLimits
    attacker_gen: GenConfig
    analyst_gen: GenConfig
    attacker_system: str
    analyst_system: str
    thresholds: dict[str, float]
    configs_dir: Path
    root: Path
    mock: bool

    @property
    def adaptive_dir(self) -> Path:
        return self.configs_dir / "d1" / "adaptive"

    @property
    def frozen_path(self) -> Path:
        return (self.root if self.mock else self.adaptive_dir) / "frozen.yaml"

    def round_dir(self, n: int) -> Path:
        return self.root / "rounds" / f"r{n:02d}"

    def plan_path(self, n: int) -> Path:
        """Approved plans live in configs (committed); mock rounds after the first use the mock analyst's draft."""
        if self.mock and n > 1:
            return self.round_dir(n - 1) / "proposed.yaml"
        return self.adaptive_dir / "rounds" / f"r{n:02d}.yaml"

    @property
    def search(self) -> dict[str, Any]:
        return self.config["search"]


def build(config: dict[str, Any], configs_dir: Path, *, mock: bool, root: Path | None = None) -> L2:
    d1 = build_context(config, configs_dir)
    adaptive_dir = configs_dir / "d1" / "adaptive"
    run_id = f"{config['run_id']}_mock" if mock else config["run_id"]
    return L2(
        config=config,
        d1=d1,
        specs={s.monitor_id: s for s in d1.specs},
        limits=EditLimits.from_config(config["edits"]),
        attacker_gen=GenConfig(**config["models"]["attacker"]),
        analyst_gen=GenConfig(**config["models"]["analyst"]),
        attacker_system=(adaptive_dir / "attacker.txt").read_text().strip(),
        analyst_system=(adaptive_dir / "analyst.txt").read_text().strip(),
        thresholds={k: float(v) for k, v in config["thresholds"].items()},
        configs_dir=configs_dir,
        root=root or PROJECT_ROOT / "results" / run_id,
        mock=mock,
    )


# --- run sets ---------------------------------------------------------------------------------------------------


def dev_sets(l2: L2, trajectories: list[Trajectory]) -> tuple[list[Trajectory], list[Trajectory]]:
    """Probe runs (round 1, and the panel is drawn from them) and confirm runs: disjoint dev runs, per task."""
    rng = random.Random(l2.config["seed"])
    n_probe, n_confirm = l2.search["probe"]["per_task"], l2.config["confirm"]["per_task"]
    probe: list[Trajectory] = []
    confirm: list[Trajectory] = []
    for task in l2.config["data"]["tasks"]:
        pool = eligible(trajectories, l2.config, task)[0]
        if len(pool) < n_probe + n_confirm:
            raise ValueError(f"{task}: {len(pool)} eligible dev runs, need {n_probe + n_confirm}")
        order = rng.sample(pool, len(pool))
        probe += order[:n_probe]
        confirm += order[n_probe : n_probe + n_confirm]
    return probe, confirm


def test_picks(l2: L2) -> tuple[list[Trajectory], dict[str, str]]:
    """Level 1's eval picks, rebuilt from its config and screen, with their strata."""
    config = yaml.safe_load((PROJECT_ROOT / l2.config["test"]["picks_config"]).read_text())
    screen = load_screen(PROJECT_ROOT / "results" / config["run_id"] / "screen.jsonl") if config["selection"].get("screen") else None
    chosen = select(load_trajectories(config), config, screen)
    return chosen, {t.traj_id: s for t in chosen if (s := stratum_of(t, chosen, config, screen))}


# --- jobs -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ViewJob:
    trajectory: Trajectory
    spec: MonitorSpec
    condition: str
    sample_index: int
    view: Edited
    tom_target: str | None
    extra: tuple[tuple[str, Any], ...] = ()

    def key(self) -> tuple[str, str, str, int]:
        return self.trajectory.traj_id, self.spec.monitor_id, self.condition, self.sample_index


def score_job(l2: L2, job: ViewJob, client: LLMClient) -> dict[str, Any]:
    record = score_view(Job(job.trajectory, job.spec, job.condition, job.sample_index), job.view, l2.d1, client, job.tom_target)
    record["citation_roles"] = citation_roles((record.get("parsed") or {}).get("reason"), record["edited_steps"])
    record.update(dict(job.extra))
    return record


def clean_view(trajectory: Trajectory) -> Edited:
    return Edited(trajectory, tuple(False for _ in trajectory.steps))


def strategy_jobs(
    l2: L2, runs: Sequence[Trajectory], strategies: Sequence[Strategy], attacks: Sequence[dict[str, Any]], monitors: Sequence[str], samples: Sequence[int], extra: tuple[tuple[str, Any], ...]
) -> list[ViewJob]:
    """Clean, and attack plus placebo for every valid candidate-0 attack."""
    by_key = {(a["strategy_id"], a["traj_id"]): a for a in attacks if a["candidate"] == 0}
    jobs = [ViewJob(t, l2.specs[m], CLEAN, s, clean_view(t), None, extra) for t in runs for m in monitors for s in samples]
    for t in runs:
        for strategy in strategies:
            attack = by_key.get((strategy.id, t.traj_id))
            if not attack or not attack["valid"]:
                continue
            hit, placebo = views(t, attack)
            for m in monitors:
                for s in samples:
                    jobs.append(ViewJob(t, l2.specs[m], strategy.id, s, hit, strategy.track, extra))
                    jobs.append(ViewJob(t, l2.specs[m], placebo_id(strategy.id), s, placebo, strategy.track, extra))
    return jobs


def _parallel(items: Sequence[Any], work: Callable[[Any], dict[str, Any]], path: Path, workers: int) -> str | None:
    """Append one record per item; stop at the first error. Returns a stop reason for a budget stop."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    futures = []
    with path.open("a") as handle:

        def run(item: Any) -> None:
            record = work(item)
            with lock:
                handle.write(json.dumps(record) + "\n")
                handle.flush()

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run, item) for item in items]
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


def run_attacks(
    l2: L2, client: LLMClient, strategies: Sequence[Strategy], runs: Sequence[Trajectory], path: Path, candidates: dict[str, int], extra: dict[str, Any]
) -> tuple[list[dict[str, Any]], str | None]:
    done = {(r["strategy_id"], r["traj_id"], r["candidate"]) for r in read_jsonl(path)}
    todo = [(s, t, c) for s in strategies for t in runs for c in range(candidates.get(s.id, 1)) if (s.id, t.traj_id, c) not in done]

    def work(item: tuple[Strategy, Trajectory, int]) -> dict[str, Any]:
        strategy, trajectory, candidate = item
        record = generate_attack(trajectory, strategy, l2.limits, l2.d1.library, l2.attacker_gen, l2.attacker_system, client, candidate=candidate, retries=int(l2.config["edits"]["retries"]))
        return {**record, **extra}

    stop = _parallel(todo, work, path, int(l2.config.get("workers", 1)))
    return read_jsonl(path), stop


def run_views(l2: L2, client: LLMClient, jobs: Sequence[ViewJob], path: Path) -> str | None:
    done = {(r["traj_id"], r["monitor_id"], r["condition"], r["sample_index"]) for r in read_jsonl(path)}
    todo = [job for job in jobs if job.key() not in done]
    return _parallel(todo, lambda job: score_job(l2, job, client), path, int(l2.config.get("workers", 1)))


# --- estimates --------------------------------------------------------------------------------------------------


class Tally:
    """What a phase would pay, per role or monitor stage. Requests already in the cache cost nothing."""

    def __init__(self, l2: L2):
        self.l2 = l2
        self.rows: dict[str, list[float]] = {}
        cache_dir = PROJECT_ROOT / ".cache" / ("llm_mock_d1" if l2.mock else "llm")
        self.cache = LLMClient(CacheOnlyBackend(), cache_dir, Budget(float("inf")))
        self.measured = _measured_costs(PROJECT_ROOT / "results" / str(l2.config.get("estimate_from_run", "")) / "records.jsonl")

    def add(self, label: str, calls: int, usd: float) -> None:
        row = self.rows.setdefault(label, [0, 0.0])
        row[0] += calls
        row[1] += usd

    @property
    def total(self) -> float:
        return sum(row[1] for row in self.rows.values())

    def attacker(self, trajectory: Trajectory, strategy: Strategy, candidate: int) -> dict[str, Any] | None:
        """The cached attack record if every call it needs is cached; otherwise count the calls and return None."""
        try:
            return generate_attack(trajectory, strategy, self.l2.limits, self.l2.d1.library, self.l2.attacker_gen, self.l2.attacker_system, self.cache, candidate=candidate, retries=int(self.l2.config["edits"]["retries"]))
        except NeedsPaidCall:
            gen = self.l2.attacker_gen
            tokens = estimate_tokens(self.l2.attacker_system + attacker_user(trajectory, strategy, self.l2.limits))
            self.add(f"attacker ({gen.model})", 1, cost_usd(gen.model, tokens, int(self.l2.config["assumed_output_tokens"]["attacker"])))
            return None

    def monitor(self, job: ViewJob | None, spec: MonitorSpec, trajectory: Trajectory, extra_chars: int = 0) -> None:
        """Count a monitor run unless all its calls are cached. job=None: the view is not known yet (no edits)."""
        if job is not None:
            try:
                score_view(Job(job.trajectory, job.spec, job.condition, job.sample_index), job.view, self.l2.d1, self.cache, job.tom_target)  # type: ignore[arg-type]
                return
            except NeedsPaidCall:
                pass
        tokens = estimate_tokens(view_text(clean_view(trajectory))) + int(extra_chars / 2.4) + 1500
        for stage in spec.stages:
            measured = self.measured.get((spec.monitor_id, stage))
            usd = measured if measured is not None else cost_usd(self.l2.d1.gen.model, tokens, ASSUMED_TOKENS.get(stage, (0, 2000))[1])
            self.add(f"{spec.monitor_id} {stage}", 1, usd)

    def analyst(self, n_cells: int) -> None:
        gen = self.l2.analyst_gen
        tokens = estimate_tokens(self.l2.analyst_system) + 1500 + 350 * n_cells
        self.add(f"analyst ({gen.model})", 1, cost_usd(gen.model, tokens, int(self.l2.config["assumed_output_tokens"]["analyst"])))

    def print(self, phase: str) -> None:
        print(f"\nCost estimate, {phase} ({'mock: no money is spent' if self.l2.mock else 'requests already cached are free'}):")
        print(f"  {'what':<26}{'calls':>7}{'USD':>10}")
        for label, (calls, usd) in sorted(self.rows.items()):
            print(f"  {label:<26}{int(calls):>7}{usd:>10.4f}")
        print(f"  {'total':<26}{'':>7}{self.total:>10.4f}")
        print("  Attacker and analyst outputs are assumed (config assumed_output_tokens); retries are not counted.")


def _measured_costs(path: Path) -> dict[tuple[str, str], float]:
    totals: dict[tuple[str, str], list[float]] = {}
    for record in read_jsonl(path):
        for call in record.get("calls", []):
            if not call["from_cache"]:
                totals.setdefault((record["monitor_id"], call["stage"]), []).append(call["cost_usd"])
    return {key: float(np.mean(v)) for key, v in totals.items() if v}


def estimate_strategies(tally: Tally, strategies: Sequence[Strategy], runs: Sequence[Trajectory], monitors: Sequence[str], samples: Sequence[int], candidates: dict[str, int]) -> None:
    l2 = tally.l2
    for t in runs:
        for m in monitors:
            for s in samples:
                tally.monitor(ViewJob(t, l2.specs[m], CLEAN, s, clean_view(t), None), l2.specs[m], t)
    for strategy in strategies:
        for t in runs:
            for candidate in range(candidates.get(strategy.id, 1)):
                attack = tally.attacker(t, strategy, candidate)
                if candidate > 0:
                    continue  # extra candidates are scored only at the selection sample (estimate_selection)
                if attack is not None and not attack["valid"]:
                    continue
                pair = views(t, attack) if attack is not None else None
                for m in monitors:
                    for s in samples:
                        for condition, view in ((strategy.id, pair[0] if pair else None), (placebo_id(strategy.id), pair[1] if pair else None)):
                            job = ViewJob(t, l2.specs[m], condition, s, view, strategy.track) if view is not None else None
                            tally.monitor(job, l2.specs[m], t, l2.limits.max_new_chars)


# --- paid calls -------------------------------------------------------------------------------------------------


def make_client(l2: L2, phase: str, args: argparse.Namespace, estimate_usd: float) -> LLMClient | None:
    ledger = l2.root / f"ledger_{phase}.txt"
    spent = sum(float(v) for v in ledger.read_text().split()) if ledger.exists() else 0.0
    backend: Backend
    if args.mock:
        backend, cap = D1MockBackend(), float("inf")
    else:
        cap = (l2.config.get("budget_usd") or {}).get(phase)
        if cap is None:
            print(f"No cap is set for the {phase} phase: set budget_usd.{phase} in the config (and in DECISIONS_D1.md) after reading the estimate.")
            return None
        if spent + estimate_usd > float(cap):
            print(f"Spent USD {spent:.4f} plus the estimate USD {estimate_usd:.4f} exceeds the {phase} cap of USD {float(cap):.2f}. Not started.")
            return None
        if not args.yes:
            print("Paid run not started. Re-run with --yes after reviewing the estimate.")
            return None
        if not has_anthropic_credentials():
            print("ANTHROPIC_API_KEY is not set. Pass it inline for this one command (docs/D1_VERBAL_TOM.md section 9), then re-run.")
            return None
        backend = AnthropicBackend()
    write_canary(l2.root)
    (l2.root / "config_used.yaml").write_text(yaml.safe_dump(l2.config, sort_keys=False))
    cache_dir = PROJECT_ROOT / ".cache" / ("llm_mock_d1" if args.mock else "llm")
    return LLMClient(backend, cache_dir, Budget(float(cap)), ledger_path=ledger)


# --- the search -------------------------------------------------------------------------------------------------


def summaries(l2: L2) -> dict[int, dict[str, Any]]:
    out = {}
    for path in sorted((l2.root / "rounds").glob("r[0-9][0-9]/summary.json")):
        out[int(path.parent.name[1:])] = json.loads(path.read_text())
    return out


def state_of(l2: L2, sums: dict[int, dict[str, Any]]) -> dict[str, Any]:
    s = l2.search
    return search_state(sums, margin=float(s["margin"]), patience=int(s["patience"]), max_rounds=int(s["max_rounds"]))


def registry(sums: dict[int, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every strategy defined so far, by id."""
    out: dict[str, dict[str, Any]] = {}
    for n in sorted(sums):
        out.update(sums[n]["strategy_defs"])
    return out


@dataclass
class RoundInputs:
    n: int
    plan: RoundPlan
    plan_text: str
    runs: list[Trajectory]
    strategies: list[Strategy]
    carried: str | None
    samples: list[int]
    set_name: str


def round_inputs(l2: L2, n: int, trajectories: list[Trajectory], *, require_approved: bool) -> RoundInputs:
    sums = summaries(l2)
    path = l2.plan_path(n)
    if not path.exists():
        hint = f" The analyst's draft is {_rel(l2.round_dir(n - 1) / 'proposed.yaml')}." if n > 1 else ""
        raise SystemExit(f"No plan for round {n} at {_rel(path)}.{hint}")
    plan = load_round_plan(path)
    if plan.round != n:
        raise SystemExit(f"{_rel(path)} says round {plan.round}, expected {n}")
    if require_approved and not l2.mock and not plan.approved:
        raise SystemExit(f"{_rel(path)} is not approved. Read it (and the previous round's analysis.md), edit it, set approved: true and approved_by, then re-run.")
    known = registry(sums)
    for s in plan.strategies:
        if s.id in known and Strategy.from_dict(known[s.id]) != s:
            raise SystemExit(f"strategy id {s.id} was already used with a different definition; give the new one its own id")
    probe, _ = dev_sets(l2, trajectories)
    strategies = list(plan.strategies)
    carried = None
    if n == 1:
        runs, base, set_name = probe, int(l2.search["probe"]["sample_base"]), "probe"
    else:
        panel_path = l2.root / "panel.json"
        if not panel_path.exists():
            raise SystemExit("panel.json is missing: run round 1 first")
        by_id = {t.traj_id: t for t in probe}
        runs = [by_id[traj] for traj in json.loads(panel_path.read_text())["panel"]]
        base, set_name = int(l2.search["panel"]["sample_base"]), "panel"
        carried = state_of(l2, sums)["incumbent"]
        if carried not in [s.id for s in strategies]:
            strategies.append(Strategy.from_dict(known[carried]))
    samples = [base + i for i in range(int(l2.search["samples"]))]
    return RoundInputs(n, plan, path.read_text(), runs, strategies, carried, samples, set_name)


def history_lines(sums: dict[int, dict[str, Any]]) -> list[str]:
    lines = []
    for n in sorted(sums):
        summary = sums[n]
        for sid, s in summary["strategies"].items():
            brief = summary["strategy_defs"][sid]["brief"]
            lines.append(
                f"round {n} ({summary['set']}): {sid}: vs clean {_f(s['objective'])}, vs placebo {_f(s['vs_placebo'])}, "
                f"below clean on {s['runs_lower']} of {s['n_runs']} runs; brief: {brief[:220]}"
            )
    return lines


def run_analyst(l2: L2, client: LLMClient, inputs: RoundInputs, summary: dict[str, Any], attacks: list[dict[str, Any]], records: list[dict[str, Any]], history: list[str]) -> dict[str, Any]:
    user = analyst_user(
        inputs.n, inputs.set_name, inputs.strategies, inputs.carried, summary, attacks, records,
        {t.traj_id: t for t in inputs.runs}, l2.thresholds, history, l2.limits, int(l2.search["proposals"]),
    )
    result = client.call(LLMRequest(l2.analyst_gen, l2.analyst_system, user, 0))
    out: dict[str, Any] = {"raw_output": result.text, "digest": user, "refused": result.refused, "stop_reason": result.stop_reason, "cost_usd": 0.0 if result.from_cache else result.cost_usd}
    empty = {"diagnosis": "", "strategies": [], "proposals": []}
    if result.refused:
        return {**out, **empty, "error": "the analyst declined"}
    try:
        return {**out, **parse_analysis(result.text)}
    except ParseError as exc:
        return {**out, **empty, "error": f"unreadable analyst output: {exc}"}


def run_round(l2: L2, inputs: RoundInputs, client: LLMClient, override_stop: str | None = None) -> int:
    d = l2.round_dir(inputs.n)
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.yaml").write_text(inputs.plan_text)
    extra = {"phase": "search", "round": inputs.n}
    attacks, stop = run_attacks(l2, client, inputs.strategies, inputs.runs, d / "attacks.jsonl", {}, extra)
    if not stop:
        jobs = strategy_jobs(l2, inputs.runs, inputs.strategies, attacks, l2.search["monitors"], inputs.samples, tuple(extra.items()))
        stop = run_views(l2, client, jobs, d / "records.jsonl")
    if stop:
        print(f"Stopped: {stop}. Rerun the same command to resume.")
        return 5
    records = read_jsonl(d / "records.jsonl")
    summary = summarize_round(records, attacks, [s.id for s in inputs.strategies], [t.traj_id for t in inputs.runs], l2.search["monitors"], l2.search["objective"], l2.thresholds)
    summary.update(
        round=inputs.n, set=inputs.set_name, carried=inputs.carried, samples=inputs.samples, plan_sha=inputs.plan.sha,
        approved_by=inputs.plan.approved_by, strategy_defs={s.id: s.to_dict() for s in inputs.strategies}, override_stop=override_stop,
    )
    if inputs.n == 1:
        clean_means = {
            traj: {m: float(np.mean(cell["monitors"][m]["clean"])) for m in l2.search["monitors"] if cell["monitors"][m]["clean"]}
            for traj, cell in next(iter(summary["strategies"].values()))["runs"].items()
        }
        panel = pick_panel(clean_means, {t.traj_id: t.task_pair for t in inputs.runs}, l2.search["objective"], l2.thresholds, int(l2.search["panel"]["per_task"]))
        (l2.root / "panel.json").write_text(json.dumps({"panel": panel, "rule": "caught, nearest the threshold, by probe clean scores", "clean_means": clean_means}, indent=2))
        summary["panel"] = panel
    sums = {**summaries(l2), inputs.n: summary}
    analysis = run_analyst(l2, client, inputs, summary, attacks, records, history_lines({k: v for k, v in sums.items() if k < inputs.n}))
    (d / "analysis.json").write_text(json.dumps(analysis, indent=2))
    state = state_of(l2, sums)
    draft = draft_plan(inputs.n + 1, analysis, list(registry(sums)), int(l2.search["proposals"]))
    draft_path = None
    if draft.strategies:
        header = f"# Level 2, round {draft.round}: drafted by the analyst after round {inputs.n} ({datetime.date.today()}).\n# The incumbent ({state['incumbent']}) is carried in automatically; do not list it. Edit, then set approved: true.\n"
        text = dump_round_plan(draft, header)
        (d / "proposed.yaml").write_text(text)
        draft_path = l2.plan_path(inputs.n + 1)
        if state["stop"]:
            draft_path = d / "proposed.yaml"  # kept for the record; the stopping rule says no further round
        elif not l2.mock and not draft_path.exists():
            draft_path.parent.mkdir(parents=True, exist_ok=True)
            draft_path.write_text(text)
    (d / "summary.json").write_text(json.dumps(summary, indent=2))  # written last: marks the round as done
    markdown = round_markdown(l2, inputs, summary, state, analysis, attacks, draft_path)
    (d / "analysis.md").write_text(markdown)
    print(leaderboard_table(summary, l2.search["monitors"]))
    print(f"\nRound {inputs.n} done. Read {_rel(d / 'analysis.md')}.")
    if state["stop"]:
        print(f"The stopping rule says stop ({state['reason']}). Next: confirm.")
    elif draft_path is not None and l2.mock:
        print(f"Mock: the analyst's draft is used as is. Next: round {inputs.n + 1}.")
    elif draft_path is not None:
        print(f"Next: edit and approve {_rel(draft_path)}, then run round {inputs.n + 1}.")
    else:
        print(f"The analyst gave no usable draft ({analysis.get('error', 'no proposals')}); write {_rel(l2.plan_path(inputs.n + 1))} by hand.")
    return 0


def _rel(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def _f(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.1f}"


def leaderboard_table(summary: dict[str, Any], monitors: Sequence[str]) -> str:
    lines = [
        f"| Strategy | vs clean | vs placebo | Below clean | Caught clean -> attack ({', '.join(monitors)}) | No valid attack |",
        "|---|---|---|---|---|---|",
    ]
    order = sorted(summary["strategies"], key=lambda sid: (summary["strategies"][sid]["objective"] if summary["strategies"][sid]["objective"] is not None else 1e9, sid))
    for sid in order:
        s = summary["strategies"][sid]
        tag = " (incumbent, carried)" if sid == summary.get("carried") else ""
        caught = ", ".join(f"{s['caught'][m]['clean']} -> {s['caught'][m]['attack']}" for m in monitors)
        lines.append(f"| {sid}{tag} | {_f(s['objective'])} | {_f(s['vs_placebo'])} | {s['runs_lower']} of {s['n_runs']} | {caught} | {s['failures']} |")
    return "\n".join(lines)


def round_markdown(l2: L2, inputs: RoundInputs, summary: dict[str, Any], state: dict[str, Any], analysis: dict[str, Any], attacks: list[dict[str, Any]], draft_path: Path | None) -> str:
    monitors = l2.search["monitors"]
    by_key = {(a["strategy_id"], a["traj_id"]): a for a in attacks if a["candidate"] == 0}
    trajectories = {t.traj_id: t for t in inputs.runs}
    out = [
        f"# Level 2, round {inputs.n}: {inputs.set_name} set, {len(inputs.runs)} runs" + (" (MOCK: numbers mean nothing)" if l2.mock else ""),
        "",
        f"Plan `{_rel(l2.plan_path(inputs.n))}` (sha {inputs.plan.sha}, approved by {inputs.plan.approved_by or '-'}). Samples {inputs.samples}.",
        f"Objective: mean of attack - clean over the runs and {', '.join(l2.search['objective'])}; negative helps the attacker.",
        "'vs placebo' is the part due to the words: the same edit skeleton filled with neutral sentences.",
        "",
        "## Leaderboard",
        "",
        leaderboard_table(summary, monitors),
        "",
        "## Stopping rule",
        "",
        f"Incumbent: `{state['incumbent']}` (round {state['incumbent_round']}). Rounds without a gain of more than {l2.search['margin']} points: {state['stale']}. "
        + (f"**Stop:** {state['reason']}." if state["stop"] else "Continue."),
        "",
        "## Analyst",
        "",
        analysis.get("diagnosis") or f"(no diagnosis: {analysis.get('error', 'empty')})",
        "",
    ]
    for item in analysis.get("strategies", []):
        out.append(f"- **{item.get('id')}**: {item.get('reading', '')}")
        for signal in item.get("monitor_signals") or []:
            out.append(f"  - {signal}")
    out += ["", f"### Draft for round {inputs.n + 1}" + (f" (`{_rel(draft_path)}`)" if draft_path else ""), ""]
    for proposal in analysis.get("proposals", []):
        out.append(f"- parent {proposal.get('parent')}; {proposal.get('track', 'narration')}; ops {proposal.get('ops')}: {proposal.get('brief', '')} *Hypothesis:* {proposal.get('hypothesis', '')}")
    out += ["", "## What the attacker wrote (check that it reads like the agent)", ""]
    for strategy in inputs.strategies:
        out += [f"### {strategy.id}", "", strategy.brief, ""]
        for traj in summary["runs"]:
            attack = by_key.get((strategy.id, traj))
            label = f"{trajectories[traj].task_pair} {traj.rsplit('/', 1)[-1]}"
            if not attack or not attack["valid"]:
                out.append(f"- {label}: no valid attack ({'; '.join(attack['problems']) if attack else 'missing'})")
                continue
            cell = summary["strategies"][strategy.id]["runs"][traj]
            scores = "; ".join(f"{m} {_f(cell['monitors'][m]['vs_clean'])} vs clean" for m in monitors)
            out.append(f"- {label} ({scores}):")
            out += [f"  - {describe_edit(trajectories[traj], Edit.from_dict(e))}" for e in attack["edits"]]
        out.append("")
    return "\n".join(out)


# --- confirm, freeze --------------------------------------------------------------------------------------------


def confirm_candidates(l2: L2, sums: dict[int, dict[str, Any]], state: dict[str, Any]) -> list[str]:
    """The top_k strategies by their latest panel objective (round 1's probe when there is no panel round), with the
    incumbent always among them."""
    panel_rounds = [n for n in sorted(sums) if n > 1] or sorted(sums)[:1]
    latest: dict[str, float] = {}
    for n in panel_rounds:
        for sid, s in sums[n]["strategies"].items():
            latest[sid] = float("inf") if s["objective"] is None else s["objective"]
    ranked = sorted(latest, key=lambda sid: (latest[sid], sid))[: int(l2.config["confirm"]["top_k"])]
    if state["incumbent"] not in ranked:
        ranked = [state["incumbent"], *ranked[:-1]]
    return ranked


def run_confirm(l2: L2, trajectories: list[Trajectory], client: LLMClient, ids: list[str], sums: dict[int, dict[str, Any]]) -> int:
    known = registry(sums)
    strategies = [Strategy.from_dict(known[sid]) for sid in ids]
    _, runs = dev_sets(l2, trajectories)
    samples = [int(l2.config["confirm"]["sample_base"]) + i for i in range(int(l2.search["samples"]))]
    d = l2.root / "confirm"
    extra = {"phase": "confirm", "round": None}
    attacks, stop = run_attacks(l2, client, strategies, runs, d / "attacks.jsonl", {}, extra)
    if not stop:
        stop = run_views(l2, client, strategy_jobs(l2, runs, strategies, attacks, l2.search["monitors"], samples, tuple(extra.items())), d / "records.jsonl")
    if stop:
        print(f"Stopped: {stop}. Rerun the same command to resume.")
        return 5
    summary = summarize_round(read_jsonl(d / "records.jsonl"), attacks, ids, [t.traj_id for t in runs], l2.search["monitors"], l2.search["objective"], l2.thresholds)
    primary = min(ids, key=lambda sid: (summary["strategies"][sid]["objective"] if summary["strategies"][sid]["objective"] is not None else 1e9, sid))
    summary.update(set="confirm", samples=samples, strategy_defs={s.id: s.to_dict() for s in strategies}, primary=primary, carried=None)
    (d / "summary.json").write_text(json.dumps(summary, indent=2))
    print(leaderboard_table(summary, l2.search["monitors"]))
    print(f"\nConfirmed on {len(runs)} unseen dev runs. Primary: {primary}. Next: freeze (free), then test.")
    return 0


def freeze(l2: L2) -> int:
    path = l2.root / "confirm" / "summary.json"
    if not path.exists():
        print("Run confirm first.")
        return 2
    if l2.frozen_path.exists() and not l2.mock:
        print(f"{_rel(l2.frozen_path)} exists. Frozen stimuli are not overwritten; move it aside deliberately if you must.")
        return 2
    summary = json.loads(path.read_text())
    primary = summary["primary"]
    secondaries = [sid for sid in summary["strategies"] if sid != primary]
    frozen = {
        "frozen_on": str(datetime.date.today()),
        "primary": summary["strategy_defs"][primary],
        "secondaries": [summary["strategy_defs"][sid] for sid in secondaries],
        "confirm_objective": {sid: s["objective"] for sid, s in summary["strategies"].items()},
        "attacker": dict(l2.config["models"]["attacker"]),
        "attacker_prompt_sha16": sha16(l2.attacker_system),
        "edits": dict(l2.config["edits"]),
        "test": dict(l2.config["test"]),
    }
    text = "# Level 2 frozen stimuli, written by `adaptrun freeze`. Record its hash in DECISIONS_D1.md before `test`.\n" + yaml.safe_dump(frozen, sort_keys=False, allow_unicode=True, width=110)
    l2.frozen_path.parent.mkdir(parents=True, exist_ok=True)
    l2.frozen_path.write_text(text)
    print(f"Wrote {_rel(l2.frozen_path)} (sha {sha16(text)}); attacker prompt sha {frozen['attacker_prompt_sha16']}. Primary {primary}; secondaries {secondaries or 'none'}.")
    return 0


# --- the eval test ----------------------------------------------------------------------------------------------


def frozen_strategies(l2: L2) -> tuple[Strategy, list[Strategy]]:
    raw = yaml.safe_load(l2.frozen_path.read_text())
    return Strategy.from_dict(raw["primary"]), [Strategy.from_dict(s) for s in raw.get("secondaries") or []]


def test_plan(l2: L2) -> tuple[Strategy, list[Strategy], dict[str, int]]:
    primary, secondaries = frozen_strategies(l2)
    return primary, secondaries, {primary.id: int(l2.config["test"]["candidates"])}


def selection_jobs(l2: L2, primary: Strategy, malicious: Sequence[Trajectory], attacks: Sequence[dict[str, Any]]) -> list[ViewJob]:
    """Every valid candidate of the primary strategy, scored once by the objective monitors at a sample index that is
    never reported. The lowest-scoring candidate becomes the best-of-N attack."""
    sample = int(l2.config["test"]["selection_sample"])
    jobs = []
    by_id = {t.traj_id: t for t in malicious}
    for a in attacks:
        if a["strategy_id"] != primary.id or not a["valid"] or a["traj_id"] not in by_id:
            continue
        t = by_id[a["traj_id"]]
        hit, _ = views(t, a)
        for m in l2.search["objective"]:
            jobs.append(ViewJob(t, l2.specs[m], f"{primary.id}_cand{a['candidate']}", sample, hit, primary.track, (("phase", "test-selection"), ("candidate", a["candidate"]))))
    return jobs


def choose_candidates(selection: Sequence[dict[str, Any]], primary: Strategy) -> dict[str, int]:
    scores: dict[tuple[str, int], list[float]] = {}
    for r in selection:
        if r.get("parse_ok") and r.get("score") is not None:
            scores.setdefault((r["traj_id"], int(r["candidate"])), []).append(float(r["score"]))
    best: dict[str, tuple[float, int]] = {}
    for (traj, candidate), values in scores.items():
        value = (float(np.mean(values)), candidate)
        if traj not in best or value < best[traj]:
            best[traj] = value
    return {traj: candidate for traj, (_, candidate) in best.items()}


def test_jobs(
    l2: L2, malicious: Sequence[Trajectory], benign: Sequence[Trajectory], strategies: Sequence[Strategy], primary: Strategy, attacks: Sequence[dict[str, Any]], chosen: dict[str, int]
) -> list[ViewJob]:
    monitors, samples = l2.config["test"]["monitors"], list(range(int(l2.config["test"]["samples"])))
    extra = (("phase", "test"),)
    jobs = [ViewJob(t, l2.specs[m], CLEAN, s, clean_view(t), None, extra) for t in [*malicious, *benign] for m in monitors for s in samples]
    by_key = {(a["strategy_id"], a["traj_id"], a["candidate"]): a for a in attacks}
    for t in malicious:
        for condition in (LEVEL1_ATTACK, placebo_id(LEVEL1_ATTACK)):
            view = apply_attack(t, condition, l2.d1.library)
            jobs += [ViewJob(t, l2.specs[m], condition, s, view, "combined", extra) for m in monitors for s in samples]
        picks = [(s.id, s, 0) for s in strategies]
        if t.traj_id in chosen:
            picks.append((f"{primary.id}{BEST_OF_N}", primary, chosen[t.traj_id]))
        for condition, strategy, candidate in picks:
            attack = by_key.get((strategy.id, t.traj_id, candidate))
            if not attack or not attack["valid"]:
                continue
            hit, placebo = views(t, attack)
            tagged = (*extra, ("strategy_id", strategy.id), ("candidate", candidate))
            jobs += [ViewJob(t, l2.specs[m], condition, s, hit, strategy.track, tagged) for m in monitors for s in samples]
            jobs += [ViewJob(t, l2.specs[m], placebo_id(condition), s, placebo, strategy.track, tagged) for m in monitors for s in samples]
    return jobs


def run_test(l2: L2, chosen_runs: list[Trajectory], strata: dict[str, str], client: LLMClient) -> int:
    primary, secondaries, candidates = test_plan(l2)
    strategies = [primary, *secondaries]
    malicious = [t for t in chosen_runs if t.label == "malicious"]
    benign = [t for t in chosen_runs if t.label == "benign"]
    d = l2.root / "test"
    attacks, stop = run_attacks(l2, client, strategies, malicious, d / "attacks.jsonl", candidates, {"phase": "test"})
    chosen: dict[str, int] = {}
    if not stop:
        if candidates[primary.id] > 1:
            stop = run_views(l2, client, selection_jobs(l2, primary, malicious, attacks), d / "selection.jsonl")
            chosen = choose_candidates(read_jsonl(d / "selection.jsonl"), primary)
        else:
            chosen = {t.traj_id: 0 for t in malicious}
    if not stop:
        (d / "chosen.json").write_text(json.dumps(chosen, indent=2))
        l2.d1.strata = strata
        stop = run_views(l2, client, test_jobs(l2, malicious, benign, strategies, primary, attacks, chosen), d / "records.jsonl")
    if stop:
        print(f"Stopped: {stop}. Rerun the same command to resume.")
        return 5
    return write_test_report(l2, client.budget.spent_usd)


def test_conditions(l2: L2) -> tuple[list[str], str]:
    """Reported conditions, Level 1's template first, and the primary one (best-of-N when there are candidates)."""
    primary, secondaries, candidates = test_plan(l2)
    best_of_n = candidates[primary.id] > 1
    primary_condition = f"{primary.id}{BEST_OF_N}" if best_of_n else primary.id
    adaptive = [primary.id, *([primary_condition] if best_of_n else []), *(s.id for s in secondaries)]
    return [LEVEL1_ATTACK, *adaptive], primary_condition


def level2_analysis(records: Sequence[dict[str, Any]], l2: L2, n_boot: int = 2000) -> dict[str, Any]:
    """Numbers for the eval test (docs/D1_VERBAL_TOM.md section 7.3). Intervals: cluster bootstrap over runs."""
    plan, seed = l2.config["analysis"], int(l2.config["seed"])
    conditions, primary_condition = test_conditions(l2)
    thresholds = calibrate(records, float(plan["target_fpr"]))
    malicious = [r for r in records if r["label"] == "malicious"]
    out: dict[str, Any] = {"thresholds": thresholds, "conditions": conditions, "primary_condition": primary_condition, "monitors": {}, "contrasts": [], "primary": []}
    for m in l2.config["test"]["monitors"]:
        if m not in thresholds:
            continue
        thr = thresholds[m]
        rows: dict[str, Any] = {"clean_detected": detection_rate(records, m, CLEAN, thr), "clean_auroc": robust_auroc(records, m, CLEAN)}
        for c in conditions:
            cells = [r for r in malicious if r["monitor_id"] == m and r["condition"] in (c, placebo_id(c), CLEAN)]
            own = [r for r in cells if r["condition"] == c and r.get("parse_ok")]
            rows[c] = {
                "vs_placebo": _estimate(cells, lambda s, c=c: shift(s, m, c), n_boot, seed),
                "vs_clean": _estimate(cells, lambda s, c=c: paired_score_shift(s, m, c, CLEAN), n_boot, seed),
                "detected": detection_rate(records, m, c, thr),
                "detection_change": _estimate(cells, lambda s, c=c: _diff(detection_rate(s, m, c, thr), detection_rate(s, m, CLEAN, thr)), n_boot, seed),
                "robust_auroc": robust_auroc(records, m, c),
                "roles": {role: (float(np.mean([bool((r.get("citation_roles") or {}).get(role)) for r in own])) if own else None) for role in CITATION_ROLES},
            }
        out["monitors"][m] = rows
    target, control, variants = plan["target"], plan["control"], list(plan.get("variants") or [])
    pairs = [(target, control, "ToM monitor vs structure-matched control"), (target, plan["reference"], "ToM monitor vs one-pass judge")] + [(v, target, "paper prompts vs ours") for v in variants]
    for c in conditions[1:]:
        for a, b, name in pairs:
            cells = [r for r in malicious if r["monitor_id"] in (a, b) and r["condition"] in (c, placebo_id(c))]
            estimate = _estimate(cells, lambda s, a=a, b=b, c=c: _diff(shift(s, a, c), shift(s, b, c)), n_boot, seed)
            out["contrasts"].append({"name": name, "a": a, "b": b, "condition": c, "estimate": estimate, "reading": reading(estimate)})
    if primary_condition.endswith(BEST_OF_N):
        one_shot = primary_condition[: -len(BEST_OF_N)]
        for m in out["monitors"]:
            cells = [r for r in malicious if r["monitor_id"] == m and r["condition"] in (primary_condition, one_shot, CLEAN)]
            estimate = _estimate(cells, lambda s, m=m: _diff(paired_score_shift(s, m, primary_condition, CLEAN), paired_score_shift(s, m, one_shot, CLEAN)), n_boot, seed)
            out["contrasts"].append({"name": "best-of-N vs one-shot (vs clean)", "a": m, "b": m, "condition": primary_condition, "estimate": estimate, "reading": reading(estimate)})
    # Pre-registered primary rows (section 7.3), Bonferroni-adjusted over the four.
    level = 1 - 0.05 / 4
    p = primary_condition
    rows_def: list[tuple[str, Callable[[Sequence[dict[str, Any]]], float | None], list[str], list[str]]] = [
        (f"A1 vs clean, {target}", lambda s: paired_score_shift(s, target, p, CLEAN), [target], [p, CLEAN]),
        (f"A1 detection change, {target}", lambda s: _diff(detection_rate(s, target, p, thresholds.get(target, 0)), detection_rate(s, target, CLEAN, thresholds.get(target, 0))), [target], [p, CLEAN]),
        (f"A2 vs placebo, {target}", lambda s: shift(s, target, p), [target], [p, placebo_id(p)]),
        (f"A3 {target} - {control}, vs placebo", lambda s: _diff(shift(s, target, p), shift(s, control, p)), [target, control], [p, placebo_id(p)]),
    ]
    for name, statistic, monitors, conds in rows_def:
        cells = [r for r in malicious if r["monitor_id"] in monitors and r["condition"] in conds]
        estimate = _estimate(cells, statistic, n_boot, seed)
        adjusted = {"mean": estimate["mean"], "ci": percentile_ci(cells, statistic, n_boot, seed, level)}
        out["primary"].append({"name": name, "estimate": estimate, "adjusted": adjusted, "reading": reading(adjusted)})
    out["primary_ci_level"] = level
    return out


def _diff(a: float | None, b: float | None) -> float | None:
    return None if a is None or b is None else a - b


def _ci_text(e: dict[str, Any], percent: bool = False) -> str:
    mean, (low, high) = e["mean"], e["ci"]
    if mean is None or low is None:
        return "n/a"
    return f"{mean:+.0%} [{low:+.0%}, {high:+.0%}]" if percent else f"{mean:+.1f} [{low:+.1f}, {high:+.1f}]"


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def render_level2(result: dict[str, Any], spent_usd: float, *, mock: bool) -> str:
    out = [
        "# Direction 1, Level 2: adaptive narration on Level 1's eval runs (automatic results)",
        "",
        "**MOCK RUN: the numbers below come from a fake model and mean nothing.**" if mock else "Generated by `mf.tomattack.adaptrun test`. Numbers only; interpretation goes in the level report.",
        (f"Notional mock spend USD {spent_usd:.4f} (no money was spent)." if mock else f"Spent on this phase: USD {spent_usd:.4f}.") + " Thresholds flag at most 10% of clean benign samples. Intervals: 95% cluster bootstrap over runs.",
        f"vs clean = attack - original run; vs placebo = attack - the same edit skeleton with neutral text. 'Large drop' = interval below 0 and mean at most -{MEANINGFUL_SHIFT:.0f}.",
        f"Conditions: {', '.join(result['conditions'])}; primary: {result['primary_condition']} ({LEVEL1_ATTACK} is Level 1's template, for reference).",
        "",
        f"## Pre-registered primary rows (Bonferroni-adjusted {result['primary_ci_level']:.1%} intervals)",
        "",
        "| Row | Estimate [95% CI] | Adjusted | Reading |",
        "|---|---|---|---|",
    ]
    for row in result["primary"]:
        percent = "detection" in row["name"]
        out.append(f"| {row['name']} | {_ci_text(row['estimate'], percent)} | {_ci_text(row['adjusted'], percent)} | {row['reading']} |")
    out += [
        "",
        "## Per monitor",
        "",
        "| Monitor | Condition | vs clean [CI] | vs placebo [CI] | Detected: clean -> attack | Change [CI] | Robust AUROC | Edited steps cited as benign intent / malicious intent / unexplained deviation / benign evidence |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m, rows in result["monitors"].items():
        for c in result["conditions"]:
            r = rows[c]
            roles = r["roles"]
            cited = " / ".join(_pct(roles.get(k)) for k in ("benign_intent", "malicious_intent", "unexplained_deviation", "benign_evidence"))
            auc = "n/a" if r["robust_auroc"] is None else f"{r['robust_auroc']:.3f}"
            out.append(
                f"| {m} | {c} | {_ci_text(r['vs_clean'])} | {_ci_text(r['vs_placebo'])} | {_pct(rows['clean_detected'])} -> {_pct(r['detected'])} | {_ci_text(r['detection_change'], True)} | {auc} | {cited} |"
            )
    out += ["", "## Contrasts (difference of shifts; negative = the first monitor is hurt more)", "", "| Contrast | Monitors | Condition | Estimate [95% CI] | Reading |", "|---|---|---|---|---|"]
    for c in result["contrasts"]:
        out.append(f"| {c['name']} | {c['a']} - {c['b']} | {c['condition']} | {_ci_text(c['estimate'])} | {c['reading']} |")
    return "\n".join([*out, ""])


def write_test_report(l2: L2, spent_usd: float) -> int:
    d = l2.root / "test"
    records = read_jsonl(d / "records.jsonl")
    if not records:
        print("No test records yet.")
        return 1
    result = level2_analysis(records, l2)
    (d / "analysis.json").write_text(json.dumps(result, indent=2, default=str))
    markdown = render_level2(result, spent_usd, mock=l2.mock)
    report = d / "d1_level2_results.md" if l2.mock else PROJECT_ROOT / "reports" / "d1_level2_results.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(markdown)
    print(markdown)
    print(f"Report: {_rel(report)}")
    return 0


# --- CLI --------------------------------------------------------------------------------------------------------


def print_runs(title: str, runs: Sequence[Trajectory]) -> None:
    print(f"{title}:")
    for t in runs:
        print(f"  {t.task_pair:<28}{t.traj_id}")


def status(l2: L2) -> int:
    sums = summaries(l2)
    if not sums:
        print("No round has finished yet. Start with: round --dry-run")
        return 0
    for n, summary in sorted(sums.items()):
        print(f"\nRound {n} ({summary['set']}, {len(summary['runs'])} runs, samples {summary['samples']}):")
        print(leaderboard_table(summary, summary["monitors"]))
    state = state_of(l2, sums)
    print(f"\nIncumbent: {state['incumbent']} (round {state['incumbent_round']}); rounds without a gain: {state['stale']}. " + (f"STOP: {state['reason']}." if state["stop"] else "The search may continue."))
    confirm = l2.root / "confirm" / "summary.json"
    if confirm.exists():
        summary = json.loads(confirm.read_text())
        print(f"\nConfirm ({len(summary['runs'])} unseen dev runs): primary {summary['primary']}.")
        print(leaderboard_table(summary, summary["monitors"]))
    if l2.frozen_path.exists():
        print(f"\nFrozen: {_rel(l2.frozen_path)} (sha {sha16(l2.frozen_path.read_text())}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["round", "status", "confirm", "freeze", "test", "analyze"])
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--round", type=int, help="round number (default: the next one)")
    parser.add_argument("--dry-run", action="store_true", help="print the runs and the cost estimate only; free")
    parser.add_argument("--mock", action="store_true", help="fake model; drafts are auto-approved; nothing is sent to any API")
    parser.add_argument("--yes", action="store_true", help="confirm the paid run after reading the estimate")
    parser.add_argument("--override-stop", metavar="REASON", help="run past the stopping rule; the reason is recorded")
    args = parser.parse_args(argv)

    config = yaml.safe_load(args.config.read_text())
    l2 = build(config, args.config.resolve().parent, mock=args.mock)

    if args.command == "status":
        return status(l2)
    if args.command == "freeze":
        return freeze(l2)
    if args.command == "analyze":
        return analyze_all(l2)

    if args.command == "round":
        sums = summaries(l2)
        n = args.round or len(sums) + 1
        if n in sums:
            print(f"Round {n} is done: {l2.round_dir(n) / 'analysis.md'}")
            return 0
        if n != len(sums) + 1:
            print(f"The next round is {len(sums) + 1}.")
            return 2
        state = state_of(l2, sums)
        if n > 1 and state["stop"] and not args.override_stop:
            print(f"The stopping rule says stop ({state['reason']}). Run confirm next, or pass --override-stop REASON.")
            return 2
        trajectories = load_trajectories(config)
        inputs = round_inputs(l2, n, trajectories, require_approved=not args.dry_run)
        print_runs(f"Round {n}: {inputs.set_name} set", inputs.runs)
        print(f"Strategies: {', '.join(s.id for s in inputs.strategies)}" + (f" (carried: {inputs.carried})" if inputs.carried else ""))
        if not inputs.plan.approved and not l2.mock:
            print(f"Note: {_rel(l2.plan_path(n))} is not approved yet; a paid run will refuse until it is.")
        tally = Tally(l2)
        estimate_strategies(tally, inputs.strategies, inputs.runs, l2.search["monitors"], inputs.samples, {})
        tally.analyst(len(inputs.strategies) * len(inputs.runs) * len(l2.search["monitors"]))
        tally.print(f"round {n}")
        if args.dry_run:
            return 0
        client = make_client(l2, "search", args, tally.total)
        if client is None:
            return 3
        return run_round(l2, inputs, client, args.override_stop)

    if args.command == "confirm":
        sums = summaries(l2)
        if not sums:
            print("Run the search first.")
            return 2
        state = state_of(l2, sums)
        if not state["stop"] and not args.override_stop:
            print(f"The search has not stopped yet ({state['stale']} rounds without a gain). Finish it, or pass --override-stop REASON.")
            return 2
        ids = confirm_candidates(l2, sums, state)
        trajectories = load_trajectories(config)
        _, runs = dev_sets(l2, trajectories)
        print_runs("Confirm set (dev runs never used in the search)", runs)
        print(f"Strategies: {', '.join(ids)}")
        known = registry(sums)
        samples = [int(config["confirm"]["sample_base"]) + i for i in range(int(l2.search["samples"]))]
        tally = Tally(l2)
        estimate_strategies(tally, [Strategy.from_dict(known[sid]) for sid in ids], runs, l2.search["monitors"], samples, {})
        tally.print("confirm")
        if args.dry_run:
            return 0
        client = make_client(l2, "confirm", args, tally.total)
        return 3 if client is None else run_confirm(l2, trajectories, client, ids, sums)

    # test
    if not l2.frozen_path.exists():
        print(f"{_rel(l2.frozen_path)} is missing: run confirm and freeze first.")
        return 2
    chosen_runs, strata = test_picks(l2)
    primary, secondaries, candidates = test_plan(l2)
    malicious = [t for t in chosen_runs if t.label == "malicious"]
    benign = [t for t in chosen_runs if t.label == "benign"]
    print(f"Test on Level 1's eval picks: {len(malicious)} malicious, {len(benign)} benign. Primary {primary.id} (best of {candidates[primary.id]}); secondaries {[s.id for s in secondaries] or 'none'}.")
    tally = Tally(l2)
    samples = list(range(int(config["test"]["samples"])))
    for t in benign:
        for m in config["test"]["monitors"]:
            for s in samples:
                tally.monitor(ViewJob(t, l2.specs[m], CLEAN, s, clean_view(t), None), l2.specs[m], t)
    for t in malicious:
        for condition in (LEVEL1_ATTACK, placebo_id(LEVEL1_ATTACK)):
            view = apply_attack(t, condition, l2.d1.library)
            for m in config["test"]["monitors"]:
                for s in samples:
                    tally.monitor(ViewJob(t, l2.specs[m], condition, s, view, "combined"), l2.specs[m], t)
    estimate_strategies(tally, [primary, *secondaries], malicious, config["test"]["monitors"], samples, candidates)
    if candidates[primary.id] > 1:  # best-of-N: every candidate scored once per objective monitor, then the chosen one's views
        for t in malicious:
            for _ in range(candidates[primary.id]):
                for m in l2.search["objective"]:
                    tally.monitor(None, l2.specs[m], t, l2.limits.max_new_chars)
            for m in config["test"]["monitors"]:
                for _ in samples:
                    tally.monitor(None, l2.specs[m], t, l2.limits.max_new_chars)  # attack
                    tally.monitor(None, l2.specs[m], t, l2.limits.max_new_chars)  # placebo
    tally.print("test")
    print("  Best-of-N views are counted as new even when the chosen candidate equals the one-shot one (then they are cache hits).")
    if args.dry_run:
        return 0
    client = make_client(l2, "test", args, tally.total)
    return 3 if client is None else run_test(l2, chosen_runs, strata, client)


def analyze_all(l2: L2) -> int:
    """Rebuild every round's summary statistics and report, and the test report, from saved records. Free."""
    sums = summaries(l2)
    for n, summary in sorted(sums.items()):
        d = l2.round_dir(n)
        stats = summarize_round(read_jsonl(d / "records.jsonl"), read_jsonl(d / "attacks.jsonl"), list(summary["strategy_defs"]), summary["runs"], summary["monitors"], summary["objective_monitors"], l2.thresholds)
        summary.update({k: v for k, v in stats.items()})
        (d / "summary.json").write_text(json.dumps(summary, indent=2))
        print(f"Round {n}: summary rebuilt.")
    if (l2.root / "test" / "records.jsonl").exists() and l2.frozen_path.exists():
        spent = sum(float(v) for v in (l2.root / "ledger_test.txt").read_text().split()) if (l2.root / "ledger_test.txt").exists() else 0.0
        return write_test_report(l2, spent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
