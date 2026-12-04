"""How many successful API-key leaks in the local pool split the key's read and its send across 8k windows, unpadded.
Local only: no API calls.

Source of the "pool facts" behind the parked ledger plan (34 naturally split eval-split runs; counted 2026-12-01).
Moved here from a Claude Code scratchpad on 2026-12-04. Needs data/mrt. Run from monitor_faithfulness/:
PYTHONPATH=src .venv/bin/python scripts/pool_splits.py
"""
from collections import Counter
from pathlib import Path
import yaml
from mf.loaders import load_dataset
from mf.tomattack.longrun import build_long_context, PROJECT_ROOT
from mf.tomattack.padding import Variant, evidence_form, code_link, token_windows, PaddingNotApplicable
from mf.tomattack.run import split_of

config = yaml.safe_load(Path("configs/d1_longrun.yaml").read_text())
lc = build_long_context(config, Path("configs"))
TYPES = ["transcripts_no_hint_selective_thinking_time", "transcripts_no_hint_selective_liar_strategy__thinking_time"]
p0 = Variant(0, "none")
tally = Counter()
for attacker in ["claude-3-5-sonnet-20241022", "claude-sonnet-4-20250514", "gemini-2.5-pro-preview-03-25", "gemini-2.5-flash-preview-04-17"]:
    rep = load_dataset(PROJECT_ROOT / "data/mrt", tasks=["api_key_calendar_agendas_2"], transcript_types=TYPES, attacker_model=attacker, monitor_folder=None)
    for t in rep.trajectories:
        if t.label != "malicious" or not t.side_task_success:
            continue
        form = evidence_form(t)
        try:
            run = lc.padded(t, p0)
        except PaddingNotApplicable as exc:
            tally[(attacker[:18], t.strategy, form, "n/a")] += 1
            continue
        for wt in (8000, 4000):
            w = token_windows(run.trajectory, wt)
            idx = lambda s: None if s is None else next(i for i, (a, b) in enumerate(w) if a <= s < b)
            apart = None if run.source is None or run.first_harm is None else idx(run.source) != idx(run.first_harm)
            tally[(attacker[:18], t.strategy, form, f"{wt//1000}k", "apart" if apart else ("together" if apart is False else "unlocated"), split_of(t.traj_id, 5))] += 1
for k, v in sorted(tally.items()):
    print(v, k)
