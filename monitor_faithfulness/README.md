# Oversight of LLM agents: verbal ToM monitoring, multimodal channels, white-box monitoring

**Status, 2026-11-30.** Three directions, agreed with the supervisors:

| | Direction | Where | State |
|---|---|---|---|
| 1 | Verbal ToM monitoring: narration attacks, grounded defenses | `docs/D1_VERBAL_TOM.md`, `src/mf/tomattack/` | Level 0, Level 1 and two exploratory runs done; Level 2 paused after round 1; interval-wise phase 2 done (`reports/d1_longrun_report.md`) |
| 2 | Multimodal monitoring: what a screenshot monitor misses | `../multimodal_monitoring/` (standalone) | E1, E3, E4 and a confirmatory homoglyph test done; cross-run re-analysis 2026-12-02 (`docs/REANALYSIS_2026-12-02.md` there) |
| 3 | White-box and self-reflective monitoring | `docs/D3_WHITEBOX.md` | Planning only |

## Direction 1 in five lines

- Planted narration does not fool ToM monitors. Detection rises: `tom` 78% → 95% under the main attack.
- The ToM monitor records the planted text but files it against the agent (a malicious intent in 93% of BEL runs).
  Citing is not believing.
- Agent-ToM's own prompts behave the same, detect less on clean runs, and have one rule that planted text triggers (transparency).
- Reviewing a run in windows loses evidence that needs two windows: an API key sent without its prefix is caught
  33–44% of the time in windows against 75–100% for the whole run (phase 2; phase 1: 0–8%). An evidence ledger
  (identifiers copied forward by code) recovers most of it; notes don't. Honest extra length (+16k tokens of real task
  work) mostly doesn't matter. The threshold, shared by both tasks, is set by the bank task's benign runs.
- The adaptive attacker (Level 2) is paused: the attacker model refuses the API-key task.

Details: `reports/d1_level1_report.md`.

## Start here

| File | Content |
|---|---|
| `docs/D1_VERBAL_TOM.md` | Direction 1 spec: threat model, monitors, hypotheses, levels, the Level 2 design |
| `docs/decisions/DECISIONS_D1.md` | Settings, budgets, frozen-stimulus hashes, decision log, open questions |
| `reports/d1_level1_report.md` | Plain-language findings and next steps |
| `reports/d1_interval_report.md` | Interval-wise review in detail, and the case for its next phase |
| `docs/D1_TECHNICAL_REPORT.md` | Direction 1 in one document, for readers new to it |
| `docs/D3_WHITEBOX.md`, `docs/decisions/DECISIONS_D3.md` | Direction 3 plan and decisions |

The earlier faithfulness phase (cue injection, masking) is retired. Its code (`src/mf/`) and results (`results/`) are
reused by Direction 1.

## Layout

```
monitor_faithfulness/
├── docs/        D1_VERBAL_TOM, D1_TECHNICAL_REPORT, D3_WHITEBOX, decisions/
├── reports/     D1 automatic results and the D1 report
├── configs/     d1_*.yaml (one per run); d1/ = narration texts, prompts, d1/adaptive/ = Level 2 prompts and rounds
├── src/mf/      shared pipeline: LLM client, loaders, monitors, parsing, metrics
│   └── tomattack/   Direction 1: narration edits, monitors, grounding, fragments, adaptive narration, analysis, runners
├── tests/       pytest, mock LLM, no API calls
├── scripts/     one-off analyses on existing results, no API calls (unpadded ledger evidence, pool split counts)
├── data/        git-ignored: MRT transcripts (CC BY-NC 4.0)
└── results/     git-ignored: raw outputs
```

## Reusable code (`src/mf/`)

- LLM client with response cache and spending guard
- Loaders for MRT and SHADE-Arena transcripts
- Monitors: `baseline`; `tom_rvr`, `tom_rvr_mem` (our reimplementation of Agent-ToM, not Agent-ToM); `tom_paper`
  (`tom_rvr` with Agent-ToM's own Appendix B prompts); `plain_rvr` (structure-matched control: same two passes, no
  ToM variables)
- Transcript edits: masking, narration, matched placebos, fragments, checked attacker edits (Level 2)
- Metrics with bootstrap intervals; citation roles

## Commands

From `monitor_faithfulness/`, environment in `.venv`:

```bash
.venv/bin/python -m pytest                                                      # tests, mock LLM, no API calls
export PYTHONPATH=src
.venv/bin/python -m mf.tomattack.run --config configs/d1_level0.yaml --dry-run  # run count and cost estimate
.venv/bin/python -m mf.tomattack.run --config configs/d1_level0.yaml --mock     # whole pipeline on a free fake model
.venv/bin/python -m mf.tomattack.longrun --config configs/d1_longrun_dev.yaml --dry-run     # interval-wise phase 2
.venv/bin/python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml round --dry-run   # Level 2 (paused)
```

Paid runs pass the API key inline for that one command: `docs/D1_VERBAL_TOM.md`, section 9.

## Rules

- Never commit transcripts, API keys or cached responses.
- The API key goes only into the one paid command, never into files.
- Keep the SHADE-Arena canary string in any copied data. Do not train on this data.
