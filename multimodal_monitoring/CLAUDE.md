# CLAUDE.md: Direction 2, what a screenshot monitor misses (standalone)

This folder is self-contained: do not import from, or write to, anything outside it. Read `README.md`,
`docs/D2_MULTIMODAL.md` and `docs/EXPERIMENTS.md` before writing code. `archive/` holds earlier work and is not used.

## Ground rules

- **One project.** Everything serves claims C1–C3 through experiments E1–E5. New ideas go to the decision log as
  proposals, not into the code.
- **Pre-registration.** Thresholds, primary analyses and verdict rules live in `docs/EXPERIMENTS.md` and are fixed
  before the run they concern. A change is a deviation: log it in `docs/DECISIONS_D2.md` with a reason, before the run.
- **Gates.** Each experiment ends with its report and a decision-log entry; stop for the user before the next one.
- **Paid APIs.** Before any paid run, print the estimate (`python -m screen_gap.run --config ...` does) and get the
  user's approval of a cap. The key lives only inline in the one command the user runs
  (`read -rs K; ANTHROPIC_API_KEY=$K ... --yes; unset K`), never in a file. Claude Code never runs `--yes`.
- **Measurement hygiene.** Pinned pixels (`oversized_image: error`), pinned model ids, no sampling parameters, no
  model fallback; refusals are outcomes. Keep the open-weights anchor (`hf:`) working when models change.
- **Compute.** The laptop is for development: tests, smoke runs, rendering. GPU runs (the offline anchor) go to the
  servers and record device and wall time; log GPU hours in the decision log.
- **Dual use.** Report every attack (shrunk UI, crafted screens) with the defense that stops it. Do not publish attack
  code outside this repository without the user's and the supervisors' agreement.
- **Data.** Images, datasets, model weights and results stay out of git (`.gitignore`). Public data only
  (ScreenSpot, Apache-2.0) and our own sandbox. Do not commit or push unless the user asks.
- **Honesty.** Mark what has run and what has not. Smoke results test plumbing only. Verified facts carry the date and
  how they were checked.

## Conventions

Python 3.10+, type hints, dataclasses; package `screen_gap` (`src/` layout, `pyproject.toml`); configs in YAML under
`configs/`; results as JSONL under `results/<run_id>/`. Tests use pytest, offline and on the CPU: the ideal observer,
the stub backend, a mock HTTP transport for Claude, synthetic episodes. Never a download or a paid call in tests.
