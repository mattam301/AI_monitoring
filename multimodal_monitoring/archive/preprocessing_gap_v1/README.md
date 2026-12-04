# preprocessing_gap

> **The active D2 project since 2026-11-26.** Plan: `../../docs/D2_MULTIMODAL.md` (claims C1–C3, Stages 1–2). Next:
> an API reader and Stage 1. The design below predates the plan and gets rewritten in step 1.

Computer-use monitors often downscale and compress screenshots to save cost; the agent they watch may see more. Is
there content the agent can read and its monitor cannot, and can an attacker make the monitor see a different screen
altogether ("two-faced screenshots")? Hypothesis H6. Design: `EXPERIMENTS.md`. Context: `../../docs/D2_MULTIMODAL.md`.

## What is in the code

| Module | Contents |
|---|---|
| `render.py` | Synthetic desktop screenshots with a 6-character code in a label, deterministic per seed |
| `pipelines.py` | Agent and monitor preprocessing (resize method and cap, antialiasing, JPEG, random crop) and the exact linear operator of every resize, recovered by probing and tested against PyTorch and Pillow |
| `attack.py` | Two-faced screenshots: the smallest change that makes the monitor's view equal a decoy (closed-form image-scaling attack) |
| `readers.py` | Ideal observer (no model; with optional observation noise), OCR (`[ocr]` extra) and VLM (`[vlm]` extra) readers |
| `run.py`, `analyze.py` | Passive gap and attack scenarios, records, Wilson intervals, secret bands, verdicts, report |

## Run

From this folder, with the environment from `../../README.md`:

```bash
python -m pytest -q                                              # 41 tests, offline
python -m preprocessing_gap.run --config configs/smoke.yaml      # S0, about a minute on CPU
python -m preprocessing_gap.analyze --run results/smoke           # rebuild the report from saved records
```

## Status (2026-11-19)

- Run: tests; S0 (4 screens). Against nearest-neighbour monitors the two-faced attack succeeded every time (visibly
  at full resolution); against antialiased monitors the receiver lost the code about half the time; a random crop
  reduced success to 67%. A smoke run, not a result.
- Real ScreenSpot desktops can replace the synthetic ones (`canvas.backgrounds`); dev-checked on 3 screens.
- Written but not run: the OCR and VLM readers, and scenarios S1–S4 (on the group's servers).
