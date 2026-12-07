"""Run one experiment from its config, then analyze it.

    python -m screen_gap.run --config configs/e1_legibility.yaml          # prints the call and cost estimate; stops there if paid calls are needed
    python -m screen_gap.run --config configs/e1_legibility.yaml --yes    # runs, paid calls allowed (the user runs this, with the key inline)
    python -m screen_gap.run --config configs/e0_smoke.yaml               # free: ideal observer or stub only, runs at once
    python -m screen_gap.analyze --run results/<run_id>                   # rebuild the report from the saved records

Options: `--limit N` (first N scenes, or N task pairs in Stage 2: a pilot), `--shard I/N` (one process per core or GPU;
analyze after every shard has finished), `--out DIR`. Replies of paid models are cached under results/_cache, so an
interrupted or repeated run costs nothing for what it already has. Experiments and rules: docs/EXPERIMENTS.md.
"""

from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path
from typing import Any

import yaml

from screen_gap import stage1, stage2
from screen_gap.analyze import finish
from screen_gap.backends import BudgetExceeded, CallFailed, Spend, build_backend
from screen_gap.readers import build_reader

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CACHE_ROOT = PROJECT_ROOT / "results" / "_cache"


def parse_shard(text: str | None) -> tuple[int, int]:
    if not text:
        return 0, 1
    index, total = (int(part) for part in text.split("/"))
    if total < 1 or not 0 <= index < total:
        raise ValueError(f"bad shard {text!r}; expected I/N with 0 <= I < N")
    return index, total


def estimate(config: dict[str, Any], limit: int | None = None) -> dict[str, dict[str, float]]:
    """Calls, tokens and cost of the paid backends in this config: an upper bound that ignores the cache."""
    settings = config.get("estimate", {})
    if config.get("stage") == 2:
        backends = [build_backend(spec, config.get("backend_options", {}), CACHE_ROOT) for spec in config["monitors"]]
        backends = [b for b in backends if b.paid]
        totals = stage2.plan_calls({**config, "limit_pairs": config.get("limit_pairs") or limit}, PROJECT_ROOT, backends) if backends else {}
    else:
        readers = [build_reader(spec, config, CACHE_ROOT) for spec in config["readers"] if not spec.startswith(("ideal", "hf:", "stub"))]
        totals = stage1.plan_calls(config, readers) if readers else {}
        if limit and totals:
            n_scenes = len(stage1.make_scenes({**config, "backgrounds": ""}, PROJECT_ROOT))
            totals = {k: {key: v * min(1.0, limit / n_scenes) for key, v in t.items()} for k, t in totals.items()}
    out = {}
    for name, t in totals.items():
        model = name.split(":", 1)[1]
        price_in, price_out = settings.get("prices_per_mtok", {}).get(model, [None, None])
        output_tokens = t["output_tokens"] if "output_tokens" in t else t["calls"] * settings.get("output_tokens_per_call", 500)  # Stage 2 counts them per job kind
        cost = None if price_in is None else (t["input_tokens"] * price_in + output_tokens * price_out) / 1e6
        out[name] = {"calls": t["calls"], "input_tokens": t["input_tokens"], "output_tokens": output_tokens, "usd": cost}
    return out


def print_estimate(table: dict[str, dict[str, float]]) -> None:
    print("Paid calls (upper bound; cached replies are free):")
    for name, t in table.items():
        cost = "price not in config" if t["usd"] is None else f"about USD {t['usd']:,.2f}"
        print(f"  {name}: {t['calls']:,.0f} calls, {t['input_tokens']:,.0f} input tokens, about {t['output_tokens']:,.0f} output tokens -> {cost}")
    print("Prices are from the config (check them against current pricing); output tokens use estimate.output_tokens_per_call.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--yes", action="store_true", help="allow paid API calls (after reading the estimate)")
    parser.add_argument("--max-usd", type=float, help="spending cap for this run folder (default: estimate.budget_usd in the config)")
    parser.add_argument("--limit", type=int, help="pilot: first N scenes (Stage 1) or N task pairs (Stage 2)")
    parser.add_argument("--shard", help="I/N")
    args = parser.parse_args(argv)
    config = yaml.safe_load(args.config.read_text())
    out_dir = args.out or PROJECT_ROOT / "results" / config["run_id"]
    shard = parse_shard(args.shard)
    settings = config.get("estimate", {})
    cap = args.max_usd if args.max_usd is not None else settings.get("budget_usd")
    spend = Spend(out_dir / "spend.jsonl", cap, settings.get("prices_per_mtok", {}))
    table = estimate(config, args.limit)
    if table:
        print_estimate(table)
        if shard[1] > 1:
            print("Paid runs are not sharded: the cap is enforced per process.")
            return 2
        missing = [n for n in table if n.split(":", 1)[1] not in spend.prices]
        if cap is not None and missing:
            print(f"No price in the config for {missing}, so the cap cannot be enforced.")
            return 2
        bound = sum(t["usd"] or 0.0 for t in table.values())
        print("No spending cap set." if cap is None else f"Cap for {out_dir.name}: USD {cap:,.2f}; spent there so far: USD {spend.total:,.2f}.")
        projected = settings.get("projected_usd")  # the whole run, from the experiment's tool: identical requests paid once
        if projected is not None and not args.limit:
            print(f"Projected for the whole run (estimate.projected_usd, identical requests paid once): about USD {projected:,.2f}.")
        if cap is not None and (spend.total + bound > cap if projected is None or args.limit else max(projected, spend.total) > cap):
            print("  The estimate exceeds what is left of the cap. The run stops when the cap is reached; scenes and task pairs")
            print("  run in order, so a stopped run has complete results for fewer of them. Results so far are analyzed.")
        if not args.yes:
            print("Stopped before any paid call. Rerun with --yes to run (the key goes inline, see README).")
            return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "config_used.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    started = time.time()
    module = stage2 if config.get("stage") == 2 else stage1
    status = 0
    try:
        module.run(config, out_dir, PROJECT_ROOT, CACHE_ROOT, allow_paid=args.yes, shard=shard, limit=args.limit, spend=spend)
    except BudgetExceeded as error:
        print(f"Stopped: {error}. Completed results are kept; rerunning needs a larger cap and pays only for what is missing.")
        status = 3
    except CallFailed as error:
        print(f"Stopped: {error}\nNothing from the failing unit was saved; fix the cause and rerun (cached replies are free).")
        status = 4
    meta = {"config": str(args.config), "host": platform.node(), "wall_seconds": time.time() - started, "estimate": table,
            "spent_usd_this_session": spend.session, "paid_calls_this_session": spend.calls, "spent_usd_total": spend.total, "cap_usd": cap}
    (out_dir / "run_meta_main.json").write_text(json.dumps(meta, indent=2))
    if table:
        print(f"Spent this session: USD {spend.session:,.2f} over {spend.calls} paid calls; total for {out_dir.name}: USD {spend.total:,.2f}" + ("" if cap is None else f" of {cap:,.2f}"))
    if shard[1] > 1:
        print(f"Shard {shard[0]}/{shard[1]} done. After every shard: python -m screen_gap.analyze --run {out_dir}")
        return status
    if any(out_dir.glob("records*.jsonl")):
        print(finish(out_dir, config))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
