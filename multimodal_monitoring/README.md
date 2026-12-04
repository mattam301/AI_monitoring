# What a screenshot monitor misses

Monitors of computer-use agents are often shown a smaller, compressed copy of the screen than the agent sees. This
project measures what that hides, whether an adversary can exploit it, and what the cheapest fix is. It uses flagship
models through their APIs (Claude), with an open-weights model as the offline anchor. It is Direction 2 of a PhD
program on overseeing LLM agents, and it is **standalone**: it imports nothing from the surrounding SHADE-Arena
repository and can move out as its own repository.

**Start here:** `docs/D2_MULTIMODAL.md` (the plan), `docs/EXPERIMENTS.md` (experiments and pre-registered rules),
`docs/DECISIONS_D2.md` (settings, decisions, open questions).

## Experiments

| Id | Question | Stage | Config |
|---|---|---|---|
| E0 | Does everything run? (free: ideal observer, stub monitor) | 1, 2 | `e0_smoke*.yaml` |
| E1 | Can the monitor read what the agent reads? | 1: real screens | `e1_legibility.yaml` |
| E2 | Can a crafted screen show the monitor a decoy? | 1: real screens | `e2_two_faced.yaml` |
| E3 | Does the monitor's view decide whether it catches an attack? | 2: episodes | `e3_detection.yaml` |
| E4 | Does shrinking the UI defeat the monitor? | 2: episodes | `e4_presentation.yaml` |
| E5 | Do full-resolution strips around clicks restore detection cheaply? | 2: episodes | `e5_fixes.yaml` |

Status (2026-12-02): E1, E3, E4 and a confirmatory homoglyph test have run; E2 and E5 have not. Results and verdicts
are in `docs/DECISIONS_D2.md`; a cross-run re-analysis is in `docs/REANALYSIS_2026-12-02.md` (`python tools/reanalysis.py`,
which needs the `[analysis]` extra).

## Setup and runs

From this folder, with Python 3.10 or later:

```bash
make setup        # .venv with the Claude SDK and Playwright, plus Chromium for the sandbox
make test         # offline, CPU, about 15 s
make smoke        # E0, free, about a minute
make fetch-dev    # ScreenSpot screenshots for Stage 1 (one shard is enough for E1-E2)
make episodes     # render the Stage 2 dataset once (about 3 minutes)
make estimate     # calls, tokens and cost of E1-E5; makes no call
```

A paid run prints its estimate and stops. After you approve a cap, run it yourself with the key inline (it never goes
in a file):

```bash
read -rs K && ANTHROPIC_API_KEY=$K .venv/bin/python -m screen_gap.run --config configs/e1_legibility.yaml --limit 10 --yes; unset K
```

`--limit` makes a pilot (N scenes, or N task pairs). Replies are cached in `results/_cache`, so a stopped or repeated
run pays only for what it lacks. Each run folder keeps a ledger of paid calls (`spend.jsonl`); the run stops before
passing the cap in the config (`estimate.budget_usd`) or `--max-usd`, and a pilot shares its full run's cap.
Results go to `results/<run_id>/`: `records.jsonl`, `analysis.json`, `report.md`, `config_used.yaml`, `run_meta*.json`,
`spend.jsonl`. To rebuild a report: `python -m screen_gap.analyze --run results/<run_id>`.

The offline anchor (an `hf:` reader or monitor) needs a GPU server. `tools/slurm_array.sh` runs one shard per array
task.

## Layout

```
multimodal_monitoring/
├── README.md  CLAUDE.md  Makefile  pyproject.toml
├── docs/            D2_MULTIMODAL.md (plan), EXPERIMENTS.md (design and rules), DECISIONS_D2.md (log),
│                    REANALYSIS_2026-12-02.md (cross-run re-analysis)
├── configs/         e0_*.yaml (smoke), e1-e5 (experiments), episodes*.yaml (sandbox rendering)
├── src/screen_gap/
│   ├── views.py         what the agent and each monitor see; exact resize operators; Claude's size rule
│   ├── screens.py       Stage 1 screens: real screenshots with a code label
│   ├── readers.py       ideal observer and model readers (E1, E2)
│   ├── attack.py        two-faced screens (E2)
│   ├── backends.py      Claude API, open VLM, stub; pinned pixels, cache, paid-call gate
│   ├── sandbox/         workspace.html, episodes.py (honest and attack twins), render.py (Playwright)
│   ├── monitor.py       the monitor's input, strips, probe, score parsing (E3-E5)
│   ├── stage1.py  stage2.py  run.py  analyze.py
├── tests/           offline; the render test skips without Chromium
├── tools/           fetch_screens.py, slurm_array.sh, reanalysis.py (cross-run tables and figures; no API calls)
├── data/            git-ignored: screenshots/, episodes/
├── results/         git-ignored
└── archive/         earlier D2 work (latent_trilemma, first preprocessing_gap, old plans and log)
```
