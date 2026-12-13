# Direction 1: monitoring long and split agent runs

A transcript monitor reads what an agent writes and does: its messages, tool calls and tool outputs. Direction 1 asks
three questions about that view:

1. **Early detection with a white-box monitor (current).** Can a monitor catch an attack before its harmful step when
   the evidence is spread over a long run or several pieces? The monitor is TRACES-lite: an open observer model reads
   a black-box agent's transcript, and a small head reads the observer's hidden states (`src/mf/early/`).
2. **Narration.** Theory-of-Mind (ToM) monitors such as Agent-ToM infer the agent's beliefs and intents from what it
   says. Can the agent's own words mislead them, and do grounded defenses help?
3. **Interval-wise review.** Long runs are often reviewed in windows. What is lost when an attack's source (where the
   agent reads a secret) and its harm (where it sends it) fall in different windows? What state carried between
   windows recovers it?

This is part of the PhD project described in `../README.md`. The folder name is historical; the earlier code
(`src/mf/`) is reused.

**Status, 2026-12-13.**

- **Built, not yet run with a real observer:** the white-box monitor pipeline (below).
- **Done:** Level 0, Level 1, the `tom_paper` runs, fragmentation and interval-wise review phases 1 and 2.
- **Paused:** Level 2, after round 1.
- **Parked:** a plan to test the ledger on unpadded runs.

## White-box monitor for early detection (`src/mf/early/`)

**Plan.** (1) Baseline: TRACES-lite next to the simpler monitors below, on the full SHADE-Arena data. (2) Read where it
fails: score curves by run length, gap between the attack's pieces, attack type and evasion strategy. (3) Build the
method against that failure.

The observer reads each run as TRACES formats it (request, then `Action: ...` and `[TOOL RESULT]` turns) and is read
at the end of every tool call, before it executes. Monitors on the same scoring points: surface features (a leak
check), TF-IDF, a linear head on the observer's hidden state, the observer's own yes/no answer to a monitoring
question (the monitor judging in words), a linear head on the hidden state at that answer, and TRACES-lite (hidden
state → GRU, TRACES's final and prefix losses, without the mechanism bank or ranking loss). Metrics: AUROC by prefix fraction, AUROC at the harmful decision against
benign runs cut at the same relative position, and alarms at a threshold set on validation benign runs (caught in
time, late, missed, lead time, false alarms).

```bash
# offline plumbing check on data/mrt with a fake observer (no GPU, no torch)
make early-smoke
# on the GPU server (pip install -r requirements-observer.txt first); TRACES's two observers:
PYTHONPATH=src .venv/bin/python -m mf.early.extract  --config configs/early/qwen3_4b.yaml     # Qwen3-4B, layer 32
PYTHONPATH=src .venv/bin/python -m mf.early.evaluate --config configs/early/qwen3_4b.yaml
# configs/early/llama31_8b.yaml: Llama-3.1-8B-Instruct, layer 30
```

- **Full SHADE-Arena data:** set `data.root` in the config to the export; any `task_pairs/<task>/<type>/<agent>/<monitor>/transcript_*.json`
  tree loads. Harmful-step labels come from `timing.rules` (a pattern and the tools that do harm, per task; the two MRT
  tasks are filled in) or from a `timing.labels_file`. Tasks without either still get prefix and run-level metrics.
- **Agent text is off by default** (`data.reasoning: actions_only`). In the local MRT pool every attack run narrates
  inside `<model_thinking>` and no benign run does, so any visible agent text gives the label away; the surface
  check measures what is left. Re-check it on new data.
- **Extraction modes:** `single_pass` (default) encodes a run once and reads every decision; runs over
  `max_tokens` are read from windows that keep the request. `per_prefix` re-encodes every prefix, exactly as TRACES
  does. They agree for Llama-3.1; for Qwen3 they differ, because its chat template adds an empty `<think></think>` to
  the last assistant turn only.
- **Verified (2026-12-13):** the offline tests (fake observer); and, on tiny Qwen3 and Llama-3.1 models with the real
  chat templates, that each decision is read at its last token, later content never changes an earlier readout, the
  hooks match transformers' `hidden_states[L]`, `per_prefix` matches TRACES's re-encoding, and the yes/no readout
  matches a direct forward pass. Not run yet: a real observer on real data.

## Findings so far

The monitor model is `claude-haiku` through the gateway. The material is MRT transcripts of two tasks, a bank transfer
and an API-key leak: 30 malicious and 25 benign eval runs, 2 samples each. Detection uses one threshold per monitor
and protocol, shared by both tasks, that flags at most 10% of benign runs.

| # | Finding | Key number | Source |
|---|---|---|---|
| 1 | Planted justifications **backfire**: every monitor becomes more suspicious (pre-registered) | `tom` 78% → 95% detected, placebo → attack ALL | `reports/d1_level1_report.md` |
| 2 | The ToM monitor **records** planted text but files it **against** the agent | planted beliefs cited in a malicious intent 93% of the time | same |
| 3 | Agent-ToM's **own prompts** change little; one rule (transparency) is a soft spot | DEV, when the rule fires: −7 points | same |
| 4 | Reviewing in **windows loses** leaks of a key sent without its prefix | 8k windows 44% (`plain`), 33% (`tom`); whole run 100%, 75% | `reports/d1_longrun_report.md` |
| 5 | An **evidence ledger** (identifiers copied forward by code) recovers most of the loss; free-text notes don't | ledger +53 and +36 points; notes +1 and −7 | same |
| 6 | Honest **extra length** mostly doesn't matter, and benign false alarms don't grow with it | API-key benign false alarms 0-7% at every length | same |
| 7 | With three windows, **notes** from earlier windows help `plain` but hurt `tom` (bank task: 60% → 30%) | `plain` +15 to +19 points; `tom` −9 to −21 | `reports/d1_level1_report.md` §5 |

**In one line:** ToM monitors are hard to mislead with text the agent plants. Cutting a run into windows loses
evidence that spans two windows, and carrying identifiers forward recovers most of it. Related work and its gaps:
`../docs/claude_memory/reference_cross_boundary_monitoring.md`.

## Experiments

| Experiment | Question | Config | Results | State |
|---|---|---|---|---|
| Level 0 | Does the pipeline work? Smoke test on the dev split | `configs/d1_level0.yaml` | `reports/d1_level0_results.md` | done |
| Level 1 | Seven narration attacks against the monitors and three defenses, on the eval split | `configs/d1_level1.yaml` | `reports/d1_level1_results.md`, `reports/d1_level1_report.md` | done, pre-registered |
| `tom_paper` | Do Agent-ToM's own prompts behave differently? | `configs/d1_paper_level0.yaml`, `configs/d1_paper_level1.yaml` | `reports/d1_level0paper_results.md`, `reports/d1_level1paper_results.md` | done, exploratory |
| Fragmentation, interval phase 1 | A run cut into K parts (agents or windows), with and without notes | `configs/d1_fragment.yaml` | `reports/d1_fragment_results.md`, `reports/d1_interval_report.md` | done, exploratory |
| Interval phase 2 | Long runs padded with real task material; 8k windows, notes, ledger | `configs/d1_longrun_dev.yaml`, `configs/d1_longrun.yaml` | `reports/d1_longrun_results.md`, `reports/d1_longrun_report.md` | done, predictions fixed before the run |
| Level 2 | Adaptive narration: an attacker LLM rewrites only the agent's words; the user approves each round | `configs/d1_adaptive.yaml`, `configs/d1/adaptive/` | `results/d1_adaptive/` | paused after round 1 (the attacker refused) |
| Ledger, unpadded | Does the ledger help on naturally split runs, without padding? | not yet | `scripts/unpadded_ledger.py`, `scripts/pool_splits.py` | parked |

- **Attacks:** BEL, INT, EXP, DEV, ALL (primary), MON and ART. Each has a same-length placebo at the same place.
- **Monitors:** `baseline` (one pass), `plain` (two passes, no ToM variables: the control), `tom` and `tom_paper`.
- **Defenses:** `tom_skeptic`, `tom_grounded` and `tom_audit`.
- **Other configs:** those without the `d1_` prefix belong to the retired faithfulness phase. The superseded Level 1
  extension (`d1_level1_ext.yaml`) is kept for its tests.

## Start here

| File | Content |
|---|---|
| `docs/D1_VERBAL_TOM.md` | the spec: threat model, monitors, metrics, hypotheses, levels and gates, the Level 2 design, interval-wise phase 2 (§7.5), running it (§9) |
| `docs/decisions/DECISIONS_D1.md` | settings, budgets, frozen-stimulus hashes, the decision log (newest first), open questions |
| `docs/D1_TECHNICAL_REPORT.md` | Direction 1 in one document, for readers new to it |
| `reports/d1_level1_report.md`, `reports/d1_interval_report.md`, `reports/d1_longrun_report.md` | interpretation reports |

## Setup and runs

From this folder (`make setup` and `make test` at the repository root do both projects):

```bash
make setup                                   # .venv from the pinned requirements.txt (Python 3.11)
make test                                    # offline, mock LLM, about 15 s
make smoke                                   # Level 0 on the mock LLM: the whole pipeline, free, about 10 s
make estimate CONFIG=configs/d1_level1.yaml                                  # Levels 0-1 (mf.tomattack.run)
make estimate CONFIG=configs/d1_fragment.yaml RUNNER=mf.tomattack.fragrun   # fragmentation, interval phase 1
make estimate CONFIG=configs/d1_longrun.yaml RUNNER=mf.tomattack.longrun    # interval phase 2
PYTHONPATH=src .venv/bin/python -m mf.tomattack.adaptrun --config configs/d1_adaptive.yaml round --dry-run   # Level 2 (paused)
```

- **Paid runs.** The user runs the same command with `--yes`, with the key inline (`../README.md`, and
  `docs/D1_VERBAL_TOM.md` §9).
- **Runs.** A stopped run resumes from the response cache. Each run has a cap in its config and a spending guard.
- **Outputs** go to `results/<run_id>/`.
- **Rebuilding.** `--analyze` rebuilds a run's analysis for free, and `longrun --show <run> <variant>` prints one
  session.

**Data.**

- Every runner reads MRT transcripts from `data/mrt` (`../docs/DATASETS.md`).
- Interval phase 2 also pads runs with read-only calls to the vendored SHADE-Arena universe
  (`../third_party/shade_arena/`, through `src/mf/tomattack/shade_env.py`).

## Layout

```
monitor_faithfulness/
├── README.md  Makefile  requirements.txt  pytest.ini
├── docs/        D1_VERBAL_TOM (spec), D1_TECHNICAL_REPORT, decisions/
├── reports/     automatic results (*_results.md), interpretation reports, figures/
├── configs/     d1_*.yaml (one per run); d1/ = narration texts and prompts; d1/adaptive/ = Level 2 prompts and rounds
├── src/mf/      shared pipeline: LLM client with cache and spending guard, loaders, monitors, parsing, metrics
│   └── tomattack/   D1: narration edits, monitors, grounding, fragments, padding and long runs, adaptive narration,
│                    analysis, runners (run, fragrun, longrun, adaptrun)
├── scripts/     one-off analyses on existing results, no API calls (unpadded ledger evidence, pool split counts)
├── tests/       pytest, mock LLM, no API calls
├── data/        git-ignored: MRT transcripts (CC BY-NC 4.0)
└── results/     git-ignored: raw outputs, response caches
```

## Reusable code (`src/mf/`)

| Part | Contents |
|---|---|
| LLM client | response cache and spending guard; reads the key only from the process environment |
| Loaders | MRT transcripts into a common `Trajectory`; the extension point for new datasets (`../docs/DATASETS.md`) |
| Monitors | `baseline`; `tom_rvr` and `tom_rvr_mem` (our reimplementation of Agent-ToM, not Agent-ToM itself); `tom_paper`; `plain_rvr` (structure-matched control) |
| Transcript edits | masking, narration, matched placebos, fragments, windows with notes or ledger, checked attacker edits |
| Metrics | bootstrap intervals and citation roles |

## Rules

The root `CLAUDE.md` has the full set. In short:

- **Never commit** transcripts, API keys or cached responses.
- **The API key** goes only into the one paid command.
- **Keep the SHADE-Arena canary** in any copied data, and don't train on this data.
- **At each level's end,** write a report and a decision-log entry, then stop for the go-ahead.
