# CLAUDE.md: Direction 2, what a screenshot monitor misses (standalone)

This folder is self-contained: don't import from, or write to, anything outside it, so it can move out as its own
repository. `README.md` is the entry point; `docs/D2_MULTIMODAL.md` and `docs/EXPERIMENTS.md` hold the plan and the
experiments so far. `archive/` holds earlier work and is not used.

## Practical notes

- **Paid runs.** `python -m screen_gap.run --config ...` prints the estimate. Never run `--yes` yourself: the user runs
  it with the key inline (`read -rs K; ANTHROPIC_API_KEY=$K ... --yes; unset K`). The key never goes in a file.
- **Measurement settings used so far.** Pinned pixels (`oversized_image: error`), pinned model ids, no sampling
  parameters, no model fallback; refusals count as outcomes. Keep the open-weights anchor (`hf:`) working.
- **Compute.** The laptop runs tests, smoke runs and rendering; GPU runs (the offline anchor) go to the servers.
- **Data.** Images, datasets, model weights and results stay out of git. Commit or push only when the user asks.

## Conventions

Python 3.10+, type hints, dataclasses; package `screen_gap` (`src/` layout, `pyproject.toml`); configs in YAML under
`configs/`; results as JSONL under `results/<run_id>/`. Tests use pytest, offline and on the CPU: the ideal observer,
the stub backend, a mock HTTP transport for Claude, synthetic episodes. Never a download or a paid call in tests.
