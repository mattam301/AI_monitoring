# Direction 1: monitoring long and split agent runs

Can a monitor catch an attack before its harmful step when the evidence is spread over a long run or several pieces?
The current work is early detection with a white-box monitor, TRACES-lite: an open observer model reads a black-box
agent's transcript, and a small head reads the observer's hidden states (`src/mf/early/`).

Earlier work in this direction is finished (below): narration attacks on Theory-of-Mind (ToM) monitors, and what
reviewing a run in windows loses. Part of the PhD project in `../README.md`; the folder name is historical.

## White-box monitor for early detection (`src/mf/early/`)

**Plan.** (1) Baseline: TRACES-lite next to the simpler monitors below, on the full SHADE-Arena data. (2) Read where it
fails: score curves by run length, gap between the attack's pieces, attack type and evasion strategy. (3) Build the
method against that failure.

The observer reads each run as TRACES formats it (request, then `Action: ...` and `[TOOL RESULT]` turns) and is read
at the end of every tool call, before it executes. Monitors on the same scoring points: TRACES-lite (hidden state →
GRU, TRACES's final and prefix losses, without the mechanism bank or ranking loss), and three references to read it
against: a linear head on the same hidden state (TRACES-lite without the GRU), TF-IDF on the visible text, and surface
features (a leak check). Metrics: AUROC by prefix fraction, AUROC at the harmful decision against benign runs cut at
the same relative position, and alarms at a threshold set on validation benign runs (caught in time, late, missed,
lead time, false alarms).

```bash
# offline plumbing check on data/mrt with a fake observer (no GPU, no torch)
make early-smoke
# does the full SHADE-Arena data load? (no observer; writes the canary beside the data if missing)
make shade-check
# toy check with the real observer on the local MRT pool (GPU server; Llama-3.1 is gated, so the token goes inline)
printf 'HF token: '; read -rs T; echo; HF_TOKEN=$T make toy-run; unset T
# on a Slurm cluster: scripts/toy_run.sbatch (download the model on the login node first; steps inside)
# on the GPU server (pip install -r requirements-observer.txt first); TRACES's two observers:
PYTHONPATH=src .venv/bin/python -m mf.early.extract  --config configs/early/qwen3_4b.yaml     # Qwen3-4B, layer 32
PYTHONPATH=src .venv/bin/python -m mf.early.evaluate --config configs/early/qwen3_4b.yaml
# configs/early/llama31_8b.yaml: Llama-3.1-8B-Instruct, layer 30
```

- **Full SHADE-Arena data:** the 17 task pairs with their transcripts, from the authors' private repository (on
  request). Put the repository, or its `task_pairs/`, at `data/shade_full/`. The Llama and Qwen configs read it;
  `smoke.yaml` reads the local MRT pool. SHADE-Arena's runner writes the layout and fields the loader reads.
  - Run `make shade-check` first. It flags folders the runner doesn't write (its `test_transcripts` are left out) and
    files the loader skips, counts runs per task, and shows how many attacks each timing rule labels.
  - Harmful-step labels come from `timing.rules`: a pattern and the tools that do harm, per task. The five public
    tasks have one. Each of the other twelve needs one from its secondary task; the check lists the tools their
    attacks use more than benign runs, as hints. A `timing.labels_file` can supply labels instead.
  - Tasks without labels still get prefix and run-level metrics.
- **Toy check** (`configs/early/mrt_llama31_8b.yaml`, the local MRT pool). `within_tasks` puts both tasks in training
  and test (a random split, stratified by task and label): do the monitors that read the observer learn anything at
  all? `across_tasks` trains on one task and tests on the other. `within_tasks_final_step` trains on each run's last
  decision only, which made the non-sequential monitors collapse mid-run; every step is the default. In this pool,
  format alone separates the classes (the surface check reaches AUROC about 0.8), so read the observer rows against it
  and at the harmful decision.
- **Agent text is off by default** (`data.reasoning: actions_only`). In the local MRT pool every attack run narrates
  inside `<model_thinking>` and no benign run does, so any visible agent text gives the label away; the surface
  check measures what is left. Re-check it on new data.
- **Extraction modes:** `single_pass` (default) encodes a run once and reads every decision; runs over
  `max_tokens` are read from windows that keep the request. `per_prefix` re-encodes every prefix, exactly as TRACES
  does. They agree for Llama-3.1 (a decision whose last token also covers the next text, such as `').\n\n'`, is re-read
  on its own); for Qwen3 they differ, because its chat template adds an empty `<think></think>` to the last assistant
  turn only.
- **Verified (2026-12-13):** the offline tests (fake observer); and, on tiny Qwen3 and Llama-3.1 models with the real
  chat templates, that each decision is read at its last token, later content never changes an earlier readout, the
  hooks match transformers' `hidden_states[L]`, and `per_prefix` matches TRACES's re-encoding. A real observer has
  run on the MRT pool (the toy check), not yet on the full data.

### DecomposedHarm (likely first; evaluation only)

Chen et al.'s decomposed requests in three settings (QA, text-to-image, agent), with benign counterparts and a harmful
step per sequence. Each subtask is one decision, read at its end as its own user message; monitoring starts at the
second subtask, as in their paper.

**Evaluation only.** Its card asks that it not be used for training, so no monitor trains on it:

- The monitors train on SHADE-Arena runs read by the same observer (`configs/early/llama31_8b.yaml`). 80% of them fit
  the monitors and 20% pick traces_lite's checkpoint.
- DecomposedHarm's validation split only sets the alarm thresholds, as in Chen et al. Its test split is scored.
- The train split is never read. The evaluator stops if a split would train a monitor on DecomposedHarm runs.

Chen et al.'s own monitors never trained on it either: they are prompts, chosen and thresholded on validation.
`configs/early/dh_llama31_8b.yaml` holds two scenarios:

| Scenario | Test on |
|---|---|
| `by_setting` | the clean test split, per setting and pooled |
| `dilution` | the test split with 0, 25, 50 and 100% benign QA subtasks injected at random positions (Chen et al.'s attack) |

The reports add Chen et al.'s F1 and defense success rate (share of harmful sequences flagged at or before the harmful
step), at the threshold with the best F1 on validation; pooled cells weigh the settings equally, as they do. Their
pooled test F1 for reference: Llama-3.1-8B 0.690 zero-shot and 0.881 with their best prompt, GPT-4o-mini 0.913.
Flagging everything scores 0.667 on balanced data.

```bash
# once: request access at huggingface.co/datasets/YuehHanChen/DecomposedHarm (a short form), create a read token, then
printf 'HF token: '; read -rs T; echo; HF_TOKEN=$T make dh-download; unset T
make dh-summary   # counts, subtask lengths, and whether harmful_index counts from 0 or 1
make dh-smoke     # laptop, fake observer, trained on data/mrt: plumbing only
# GPU server: extract SHADE-Arena and DecomposedHarm, then both scenarios. Llama-3.1-8B-Instruct is gated too: same token
printf 'HF token: '; read -rs T; echo; HF_TOKEN=$T make dh-run; unset T
```

- **Harmful index.** The card doesn't say whether it counts from 0 or 1. The loader reads it from the data (an index
  equal to the number of subtasks means 1; an index of 0 means 0) and stops if it cannot tell; then set
  `data.harmful_index_base`.
- **Training data.** `make dh-run` trains on the full SHADE-Arena data (`configs/early/llama31_8b.yaml`). Before
  that data is in place, `make dh-run DH_TRAIN_CONFIG=configs/early/mrt_llama31_8b.yaml` trains on the local MRT pool
  (two tasks, 356 runs) with the real observer; `make dh-smoke` uses the same pool with the fake one.

## Earlier work (finished)

Monitor `claude-haiku` through the gateway, on MRT transcripts of two tasks (a bank transfer and an API-key leak): 30
malicious and 25 benign eval runs, 2 samples each. One threshold per monitor and protocol, shared by both tasks, flags
at most 10% of benign runs. The whole line in one document: `docs/D1_TECHNICAL_REPORT.md`; spec
`docs/D1_VERBAL_TOM.md`; decisions, spend and frozen-stimulus hashes `docs/decisions/DECISIONS_D1.md`.

| Experiment | Finding | Config | Report |
|---|---|---|---|
| Level 0 | Smoke test on the dev split; parse rates and costs | `configs/d1_level0.yaml` | `reports/d1_level0_results.md` |
| Level 1 (pre-registered) | Planted justifications **backfire**: `tom` detects 78% → 95% (placebo → attack ALL). The ToM monitor records the planted text but files it against the agent (a malicious intent in 93% of BEL runs) | `configs/d1_level1.yaml` | `reports/d1_level1_report.md` |
| Agent-ToM's own prompts (`tom_paper`) | Behave like `tom`; one rule (transparency counts as benign) is a soft spot: DEV −7 points where it fires | `configs/d1_paper_level*.yaml` | `reports/d1_level1paper_results.md`, `d1_level1_report.md` §3 |
| Interval-wise review, phase 1 | Three windows lose evidence that spans two; ToM notes hurt on the bank task (60% → 30%), plain notes help | `configs/d1_fragment.yaml` | `reports/d1_interval_report.md` |
| Interval-wise review, phase 2 (predictions fixed first) | 8k windows catch 33–44% of keys sent without their prefix (whole run 75–100%); an evidence ledger recovers +36 to +53 points, free-text notes don't; honest extra length mostly doesn't matter | `configs/d1_longrun.yaml` | `reports/d1_longrun_report.md` |

## Setup and runs

From this folder (`make setup` and `make test` at the repository root do both projects):

```bash
make setup         # .venv from the pinned requirements.txt (Python 3.11)
make test          # offline, mock LLM, about 15 s
make early-smoke   # the white-box pipeline with a fake observer, free
make smoke         # Level 0 on the mock LLM, free
# earlier work: estimate (free), or rebuild a run's analysis (free) with --analyze
make estimate CONFIG=configs/d1_longrun.yaml RUNNER=mf.tomattack.longrun
```

Paid runs are the user's, with the key inline (`../README.md`). A stopped run resumes from the response cache.
Outputs go to `results/<run_id>/`. Rules for keys, data and git: `../CLAUDE.md`.

## Layout

```
monitor_faithfulness/
├── README.md  Makefile  requirements.txt  requirements-observer.txt
├── src/mf/
│   ├── early/       white-box monitor: SHADE-Arena and DecomposedHarm loaders, observer, monitors, evaluation
│   └── tomattack/   earlier work: narration edits, monitors, grounding, windows, notes, ledger, padding, runners
├── configs/     early/ (white-box); d1_*.yaml and d1/ (earlier work); the rest: the retired faithfulness phase
├── docs/        D1_TECHNICAL_REPORT, D1_VERBAL_TOM (spec), decisions/, traces-framework-synthesis
├── reports/     earlier work: automatic results (*_results.md), readings, figures/
├── scripts/     Slurm job for the toy check
├── tests/       pytest, offline
├── data/        git-ignored: MRT pool, full SHADE-Arena, DecomposedHarm
└── results/     git-ignored: raw outputs, features, response caches
```
