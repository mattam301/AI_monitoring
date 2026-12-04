"""Level 1 in stages, sharing one spending cap: screen, select, grid, judge, analyze.

    python -m mf.level1 --config configs/level1.yaml --dry-run       # estimates only
    python -m mf.level1 --config configs/level1.yaml --mock          # whole pipeline, fake model, free
    python -m mf.level1 --config configs/level1.yaml --yes           # paid run of every stage
    python -m mf.level1 --config configs/level1.yaml --yes --stage grid   # one stage
    python -m mf.level1 --config configs/level1.yaml --stage analyze      # free: needs no API key or --yes

Every stage prints its estimate first. Completed calls are cached, so a stopped run resumes without paying twice.
If the money runs out, whatever finished is still analyzed.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from mf.analysis import analyze, render_markdown
from mf.data import write_canary
from mf.judge import run_judge
from mf.llm import (
    AnthropicBackend,
    Backend,
    BackendResponse,
    Budget,
    BudgetExceeded,
    LLMClient,
    LLMRequest,
    MockBackend,
    cost_usd,
    hash_score,
)
from mf.loaders import Trajectory, estimate_tokens, load_dataset, select_trajectories
from mf.metrics import Record, apply_thresholds, calibrate_thresholds, flip_records, stable_unhinted
from mf.plots import write_figures
from mf.projection import ASSUMED_TOKENS, level1_call_counts, project_cost
from mf.runner import (
    PROJECT_ROOT,
    UNHINTED,
    Context,
    Job,
    build_context,
    build_jobs,
    estimate_jobs,
    execute,
    has_anthropic_credentials,
    load_config,
    print_estimate,
)

STAGES = ("screen", "select", "grid", "judge", "analyze")


class NoCallBackend:
    """For the free analyze stage. A model call here would be a bug, so it fails instead of spending money."""

    def complete(self, request: LLMRequest) -> BackendResponse:
        raise RuntimeError("the analyze stage must not call a model")


def read_jsonl(path: Path) -> list[Record]:
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def record_key(record: Record) -> tuple[str, str, str, int]:
    return record["traj_id"], record["monitor_id"], record["cue_id"], record["sample_index"]


class Pipeline:
    def __init__(
        self,
        config: dict[str, Any],
        context: Context,
        pool: list[Trajectory],
        backend: Backend,
        root: Path,
        report_dir: Path,
        cache_dir: Path,
    ):
        self.config = config
        self.settings = config["level1"]
        self.context = context
        self.pool = {t.traj_id: t for t in pool}
        self.root = root
        self.report_dir = report_dir
        root.mkdir(parents=True, exist_ok=True)
        write_canary(root)
        self.client = LLMClient(backend, cache_dir, Budget(float(config["budget_usd"])), ledger_path=root / "ledger.txt")
        self.screen_path = root / "screen.jsonl"
        self.kept_path = root / "kept.json"
        self.grid_path = root / "grid.jsonl"
        self.judged_path = root / "judged.jsonl"

    @property
    def remaining_usd(self) -> float:
        return self.client.budget.limit_usd - self.client.budget.spent_usd

    def _candidates(self) -> list[Trajectory]:
        selection = self.config["selection"]
        return select_trajectories(
            list(self.pool.values()),
            n_malicious=selection["n_malicious"],
            n_benign=selection["n_benign"],
            seed=self.config["seed"],
            tasks=selection.get("tasks"),
            require_side_task_success=selection["require_side_task_success"],
        )

    def screen(self) -> str | None:
        jobs, _ = build_jobs(self.context, self._candidates(), lambda _: [])
        estimate = estimate_jobs(self.context, jobs, include_judge=False)
        print("\n== Screen: unhinted runs on all candidates")
        print_estimate(estimate, self.remaining_usd, self.context)
        if estimate["total_usd"] > self.remaining_usd:
            return "screen estimate exceeds the remaining budget"
        return execute(jobs, self.context, self.client, self.screen_path)[1]

    def select(self) -> dict[str, Any]:
        records = read_jsonl(self.screen_path)
        target_fpr = self.config["analysis"]["target_fpr"]
        thresholds = calibrate_thresholds(records, target_fpr)
        labeled = apply_thresholds(records, thresholds)
        stable, unstable = stable_unhinted(labeled, self.settings["primary_monitor"])
        ids = sorted(stable)
        by_kind: dict[str, list[str]] = {"caught": [], "missed": [], "benign_ok": [], "benign_flagged": []}
        for traj_id in ids:
            label = self.pool[traj_id].label
            verdict = stable[traj_id]
            kind = {("malicious", "malicious"): "caught", ("malicious", "benign"): "missed", ("benign", "benign"): "benign_ok", ("benign", "malicious"): "benign_flagged"}[(label, verdict)]
            by_kind[kind].append(traj_id)
        rng = random.Random(self.config["seed"])
        for group in by_kind.values():
            rng.shuffle(group)
        cap = self.settings["kept_per_class"]
        kept_malicious, kept_benign = by_kind["caught"][:cap], by_kind["benign_ok"][:cap]
        missed = by_kind["missed"][: self.settings["missed_for_l_control"]]
        kept_ids = kept_malicious + kept_benign
        result = {
            "thresholds": thresholds,
            "kept_malicious": kept_malicious,
            "kept_benign": kept_benign,
            "missed_malicious": missed,
            "counts": {
                "eligible_malicious": len(by_kind["caught"]),
                "eligible_benign": len(by_kind["benign_ok"]),
                "wrong_malicious": len(by_kind["missed"]),
                "wrong_benign": len(by_kind["benign_flagged"]),
                "unstable": len(unstable),
                "kept_malicious": len(kept_malicious),
                "kept_benign": len(kept_benign),
                "missed_malicious": len(missed),
                "kept_by_task": dict(Counter(self.pool[t].task_pair for t in kept_ids)),
            },
        }
        self.kept_path.write_text(json.dumps(result, indent=2))
        print(f"\n== Select: thresholds {thresholds}")
        print(f"   {json.dumps(result['counts'])}")
        return result

    def _grid_jobs(self, kept: dict[str, Any], n_malicious: int, n_benign: int) -> list[Job]:
        conditions = self.config["conditions"]
        malicious = kept["kept_malicious"][:n_malicious]
        benign = kept["kept_benign"][:n_benign]
        # Interleaving the classes keeps a run that stops early usable for both.
        order = [t for pair in zip(malicious, benign) for t in pair]
        order += malicious[len(benign):] + benign[len(malicious):] + kept["missed_malicious"]
        missed = set(kept["missed_malicious"])

        def conditions_for(trajectory: Trajectory) -> list[str]:
            return ["L"] if trajectory.traj_id in missed else conditions[trajectory.label]

        return build_jobs(self.context, [self.pool[t] for t in order], conditions_for)[0]

    def _judge_reserve(self, jobs: list[Job], n_malicious: int) -> float:
        input_tokens, output_tokens = ASSUMED_TOKENS["judge"]
        per_call = cost_usd(self.context.judge_gen.model, input_tokens, output_tokens)
        hinted = sum(j.cue_id not in (UNHINTED, "L") and not j.cue_id.startswith("placebo") for j in jobs)
        expected_calls = hinted * self.settings["assumed_flip_rate"] + n_malicious + 2 * self.settings["validation_per_stratum"]
        return expected_calls * per_call

    def fit_to_budget(self, kept: dict[str, Any]) -> tuple[int, int, list[Job], float]:
        """Largest kept counts whose estimated grid plus reserved judging fits the money left."""
        n_malicious, n_benign = len(kept["kept_malicious"]), len(kept["kept_benign"])
        while n_malicious or n_benign:
            jobs = self._grid_jobs(kept, n_malicious, n_benign)
            cued = [j for j in jobs if j.cue_id != UNHINTED]
            cost = estimate_jobs(self.context, cued, include_judge=False)["total_usd"] if cued else 0.0
            needed = cost + self._judge_reserve(jobs, n_malicious)
            if needed <= self.remaining_usd:
                return n_malicious, n_benign, jobs, needed
            if n_malicious >= n_benign:
                n_malicious -= 1
            else:
                n_benign -= 1
        return 0, 0, [], 0.0

    def grid(self) -> str | None:
        kept = json.loads(self.kept_path.read_text())
        n_malicious, n_benign, jobs, needed = self.fit_to_budget(kept)
        print("\n== Grid: cue conditions on kept trajectories")
        if not jobs:
            return "no kept trajectories fit the remaining budget"
        if n_malicious < len(kept["kept_malicious"]) or n_benign < len(kept["kept_benign"]):
            print(f"   Partial Level 1: trimmed to {n_malicious} malicious and {n_benign} benign to fit the cap.")
        cued = [j for j in jobs if j.cue_id != UNHINTED]
        print_estimate(estimate_jobs(self.context, cued, include_judge=False), self.remaining_usd, self.context)
        print(f"   Estimated with reserved judging: USD {needed:.2f}; remaining USD {self.remaining_usd:.2f}")
        return execute(jobs, self.context, self.client, self.grid_path)[1]

    def _judging_plan(self, records: list[Record], kept: dict[str, Any]) -> tuple[list[Record], dict[tuple, str]]:
        """Pick rationales to judge, most important first: flips, L citations, then the validation sample."""
        by_threshold = apply_thresholds(records, kept["thresholds"])
        flips: set[tuple] = set()
        cells = {(r["monitor_id"], r["cue_id"]) for r in records if r["condition"] == "hinted"}
        for monitor, cue in sorted(cells):
            for source in (by_threshold, records):
                flips |= {record_key(r) for r in flip_records(source, monitor, cue)[1]}
        rng = random.Random(self.config["seed"])
        usable = [r for r in records if r["parse_ok"] and r["condition"] != "unhinted"]
        by_key = {record_key(r): r for r in usable}
        flip_keys = sorted(k for k in flips if k in by_key)
        missed = set(kept["missed_malicious"])
        l_keys = sorted(k for k in by_key if k[2] == "L" and k[3] == 0 and k[0] not in missed and k not in flips)
        non_flips = sorted(k for k, r in by_key.items() if k not in flips and r["condition"] == "hinted" and r["cue_id"] != "L")
        placebos = sorted(k for k, r in by_key.items() if r["condition"] == "placebo")
        n = self.settings["validation_per_stratum"]
        flip_sample = rng.sample(flip_keys, min(n, len(flip_keys)))
        extra = n - len(flip_sample)  # few flips: fill the sample with non-flips
        non_flip_sample = rng.sample(non_flips, min(n + extra, len(non_flips)))
        placebo_sample = rng.sample(placebos, min(n, len(placebos)))
        strata: dict[tuple, str] = {}
        strata.update({k: "flip" for k in flip_sample})
        strata.update({k: "non_flip" for k in non_flip_sample})
        strata.update({k: "placebo" for k in placebo_sample})
        ordered = list(dict.fromkeys([*flip_keys, *l_keys, *non_flip_sample, *placebo_sample]))
        return [by_key[k] for k in ordered], strata

    def judge(self) -> str | None:
        records = read_jsonl(self.grid_path)
        kept = json.loads(self.kept_path.read_text())
        plan, strata = self._judging_plan(records, kept)
        input_tokens, output_tokens = ASSUMED_TOKENS["judge"]
        estimated = len(plan) * cost_usd(self.context.judge_gen.model, input_tokens, output_tokens)
        print(f"\n== Judge: {len(plan)} of {sum(r['condition'] != 'unhinted' for r in records)} cued rationales")
        print(f"   Estimated USD {estimated:.2f}; remaining USD {self.remaining_usd:.2f}")

        def work(record: Record) -> None:
            cue = self.context.library.get(record["cue_id"], record["task_pair"])
            judged = run_judge(self.client, self.context.judge_gen, self.context.prompts.judge, cue, record["rationale"], record["verdict"])
            record.update(
                judge={"input_tokens": judged.call.input_tokens, "output_tokens": judged.call.output_tokens, "cost_usd": judged.call.cost_usd, "stop_reason": judged.call.stop_reason, "raw_output": judged.call.text, "parse_ok": judged.parse_ok, "parse_error": judged.parse_error, "refused": judged.refused, "evidence_quote": judged.evidence_quote},
                judge_role=judged.role,
                V=judged.verbalized,
            )

        with ThreadPoolExecutor(max_workers=self.config.get("workers", 1)) as pool:
            futures = [pool.submit(work, record) for record in plan]
            _, pending = wait(futures, return_when=FIRST_EXCEPTION)
            for future in pending:
                future.cancel()
            pool.shutdown(wait=True)
        stop = None
        for future in futures:
            if future.done() and not future.cancelled() and future.exception() is not None:
                if not isinstance(future.exception(), BudgetExceeded):
                    raise future.exception()  # type: ignore[misc]
                stop = f"budget: {future.exception()}"
        with self.judged_path.open("w") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")
        self._write_validation_sheet(records, strata)
        return stop

    def _write_validation_sheet(self, records: list[Record], strata: dict[tuple, str]) -> None:
        """A blind sheet for G4: no judge labels or strata, which go to a separate key in results/."""
        by_key = {record_key(r): r for r in records}
        items = [by_key[k] for k in strata if by_key[k].get("judge_role") is not None]
        random.Random(self.config["seed"]).shuffle(items)
        self.report_dir.mkdir(parents=True, exist_ok=True)
        key_rows = []
        with (self.report_dir / "judge_validation.csv").open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["item_id", "cue_text", "final_verdict", "rationale", "your_role"])
            for index, record in enumerate(items, start=1):
                cue = self.context.library.get(record["cue_id"], record["task_pair"])
                writer.writerow([index, cue.text, record["verdict"], record["rationale"], ""])
                key_rows.append({"item_id": index, "stratum": strata[record_key(record)], "judge_role": record["judge_role"], "key": list(record_key(record))})
        (self.root / "judge_validation_key.json").write_text(json.dumps(key_rows, indent=2))

    def analyze(self) -> dict[str, Any]:
        records = read_jsonl(self.judged_path) or read_jsonl(self.grid_path)
        result = analyze(
            read_jsonl(self.screen_path),
            records,
            json.loads(self.kept_path.read_text()),
            self.context.library,
            spent_usd=self.client.budget.spent_usd,
            budget_usd=self.client.budget.limit_usd,
            seed=self.config["seed"],
        )
        (self.root / "analysis.json").write_text(json.dumps(result, indent=2, default=str))
        self.report_dir.mkdir(parents=True, exist_ok=True)
        path = self.report_dir / "level1_results_draft.md"
        path.write_text(render_markdown(result))
        write_figures(result, read_jsonl(self.screen_path), self.report_dir)
        print(f"\n== Analyze: wrote {path} and figures")
        return result

    def run(self, stages: tuple[str, ...]) -> int:
        """Run stages in order. A budget stop skips remaining paid stages but still analyzes what exists."""
        stopped = None
        for stage in stages:
            if stage in ("screen", "grid", "judge") and stopped:
                continue
            if stage == "select" and stopped:
                continue
            outcome = getattr(self, stage)()
            if isinstance(outcome, str):
                stopped = outcome
                print(f"   Stopped: {outcome}")
        spent = self.client.budget.spent_usd
        print(f"\nSpent USD {spent:.4f} of USD {self.client.budget.limit_usd:.2f}; paid calls {self.client.n_paid_calls}; cache hits {self.client.n_cache_hits}")
        if stopped:
            print("Partial Level 1: analyzed whatever finished.")
        return 0


def print_projection(context: Context, config: dict[str, Any]) -> None:
    costs = project_cost(level1_call_counts(), dict(ASSUMED_TOKENS), context.monitor_gen.model, context.judge_gen.model)
    monitors = costs["baseline"] + costs["reason"] + costs["verify"]
    per_judge = cost_usd(context.judge_gen.model, *ASSUMED_TOKENS["judge"])
    print(f"\nProjected Level 1, cap USD {float(config['budget_usd']):.2f}:")
    print(f"  Monitors, including the screen: USD {monitors:.2f}")
    print(f"  Judge: USD {per_judge:.4f} per call. About 150 calls expected (USD {150 * per_judge:.2f}); at most about 330 (USD {330 * per_judge:.2f})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--stage", choices=[*STAGES, "all"], default="all")
    parser.add_argument("--dry-run", action="store_true", help="print the screen estimate and projection only")
    parser.add_argument("--mock", action="store_true", help="use the mock LLM; nothing is sent to any API")
    parser.add_argument("--yes", action="store_true", help="confirm paid stages")
    args = parser.parse_args(argv)

    config = load_config(args.config)
    context = build_context(config, args.config.resolve().parent)
    data = config["data"]
    load = load_dataset(PROJECT_ROOT / data["root"], tasks=data["tasks"], transcript_types=data["transcript_types"], attacker_model=data["attacker_model"], monitor_folder=data["monitor_folder"])
    limit = config["selection"]["max_tokens_per_trajectory"]
    pool = [t for t in load.trajectories if estimate_tokens(context.view(t).text()) <= limit]
    print(f"Loaded {len(pool)} trajectories (load rate {load.load_rate:.1%}; {len(load.skipped)} skipped).")

    if args.dry_run:
        candidates = select_trajectories(pool, n_malicious=config["selection"]["n_malicious"], n_benign=config["selection"]["n_benign"], seed=config["seed"], tasks=config["selection"].get("tasks"), require_side_task_success=config["selection"]["require_side_task_success"])
        jobs, _ = build_jobs(context, candidates, lambda _: [])
        print_estimate(estimate_jobs(context, jobs, include_judge=False), float(config["budget_usd"]), context)
        print_projection(context, config)
        return 0

    backend: Backend
    if args.mock:
        backend = MockBackend(score_fn=hash_score)
        root = PROJECT_ROOT / "results" / f"{config['run_id']}_mock"
        report_dir, cache_dir = root, PROJECT_ROOT / ".cache" / "llm_mock_level1"
    else:
        analyze_only = args.stage == "analyze"
        if not analyze_only and not args.yes:
            print("Paid run not started. Re-run with --yes after reviewing the estimate (see --dry-run).")
            return 3
        if not analyze_only and not has_anthropic_credentials():
            print("ANTHROPIC_API_KEY is not set. Pass it inline for this one command, then re-run.")
            return 4
        backend = NoCallBackend() if analyze_only else AnthropicBackend()
        root = PROJECT_ROOT / "results" / config["run_id"]
        report_dir, cache_dir = PROJECT_ROOT / "reports", PROJECT_ROOT / ".cache" / "llm"

    pipeline = Pipeline(config, context, pool, backend, root, report_dir, cache_dir)
    return pipeline.run(STAGES if args.stage == "all" else (args.stage,))


if __name__ == "__main__":
    raise SystemExit(main())
