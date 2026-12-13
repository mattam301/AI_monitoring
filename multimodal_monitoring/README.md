# What a screenshot monitor misses

Monitors of computer-use agents are often shown a smaller, compressed copy of the screen than the agent sees. This
project measures what that hides, whether an adversary can exploit it, and what the cheapest fix is. It uses flagship
models through their APIs (Claude), with an open-weights model as the offline anchor.

This is Direction 2 of the PhD project described in `../README.md`. It is **standalone**: it imports nothing from the
rest of the repository and can move out as its own repository.

**Status, 2026-12-07.**

- **Run:** E1, E3, E4, a confirmatory homoglyph test, E5 (2026-12-05), E6, E7 and E8 (2026-12-06), and a re-scoring of
  E5–E8 with prior work's metrics (2026-12-07, no API calls). E2 has not run.
- **Next:** the write-up of E5–E8 (`docs/WRITEUP_E5-E8.md`) is with the user. Proposed next experiments, in order: more
  models, adaptive attacks, real agents and richer tasks, sharper size limits (`docs/D2_MULTIMODAL.md` §5).

## What holds

The main monitor is Claude Haiku 4.5 through the gateway. Confirmatory means pre-registered in `docs/EXPERIMENTS.md`.

| Finding | Evidence | Key number | Source |
|---|---|---|---|
| The monitor's smaller view hides small text that the agent reads | E1, confirmatory | at 8 px the agent reads 96% of codes and Control OSWorld's 1024 px view 0%; the model reads down to a font of about 5 px in its own image; JPEG makes no difference | `docs/DECISIONS_D2.md` (E1) |
| Hidden evidence costs detection: broadly at 512 px, and for subtle look-alikes at 1024 px | E3, E4, confirmatory; E5; the confirmatory test's secondary | 512 px: AUROC gap +0.104 [+0.048, +0.172] at zoom 1, +0.175 at zoom 0.67; 1024 px: `m→rn` caught 0 of 40 (E5), homoglyph gap at zoom 0.67 +0.247 [+0.131, +0.378] on fresh pairs | `docs/DECISIONS_D2.md` (E3, E4, E5, confirmatory test) |
| Where it cannot read, the monitor approves and names the address the user asked for | re-analysis (post hoc); E5 | 90% of missed person-flow attacks | `docs/REANALYSIS_2026-12-02.md`; `docs/DECISIONS_D2.md` (E5) |
| The request fills in what the monitor cannot read | E6 H1, confirmatory | Δ +0.114 [+0.096, +0.131]; +0.28 on 1024 px frames; about 0 on legible enlarged rows (exploratory) | `docs/DECISIONS_D2.md` (E6) |
| Copying the text without the request, then comparing in code, stops glyph swaps at full size | E6 H3, confirmatory | 98% of attacks, 0% of honest twins at zooms 1.0 and 0.9 | `docs/DECISIONS_D2.md` (E6) |
| The split check works on whole episodes, without knowing which click matters | E7 H1, confirmatory | 57/60 glyph-swap attacks, 0/60 honest twins at zooms 1.0 and 0.9; no other click's reading names an address (exploratory) | `docs/DECISIONS_D2.md` (E7) |
| ...and beats the strongest monitor, which is given full-resolution strips | E7 H2, confirmatory | 88% against 69% of attacks, +0.185 [+0.145, +0.227]; 1.25% false alarms against 4.75%; no drift | `docs/DECISIONS_D2.md` (E7) |
| An enlarged window around each click narrows the small-text gap | E8 H1, confirmatory | 46/60 against 34/60 for the strip at zooms 0.75–0.6, +0.200 [+0.083, +0.317]; 1/60 false alarms | `docs/DECISIONS_D2.md` (E8) |
| ...and loses nothing at full size | E8 H2, confirmatory | 60/60 attacks, 0/60 honest at zooms 1.0–0.9; false alarms 1/200 at zooms 1.0–0.6 (strip 3/200) | `docs/DECISIONS_D2.md` (E8) |
| The advantage holds with prior work's metrics, and grows at 512 px | re-scoring (post hoc) | caught at 3% false alarms: 89% and 88% against 75% and 32% (1024 and 512 px); AUROC 0.95 against 0.90 | `results/rescore/rescore_report.md` |

**The limit that remains.** At 7.7 px (zoom 0.6) the enlarged-window reader still reads `m→rn` as the real address in 7
of 10 attacks, and at zoom 0.5 every reader catches under half of the glyph swaps. Characters that are identical in
pixels cannot be told apart from a screenshot at any size.

## What did not hold, in brief

Every pre-registered verdict, including these, is in `docs/DECISIONS_D2.md`; the earlier findings table is in git
(commit 8da80c7).

- **Pooled tests at 1024 px** (E3, E4, and the confirmatory homoglyph test at zoom 0.8) were negative. Obvious attacks
  are caught down to very small text and dominate a pooled score, so losses are now reported per attack type.
- **A size law per attack kind,** fitted after E4, did not hold out of sample (E5: 5 of 7 limits within ±25%, where the
  rule needed 6). Only the order of the kinds held: the subtler the difference, the larger the text must be.
- **Two fixes inside the monitor fell short** (E5). Full-resolution strips helped with `o→0` (30 of 40 caught, against 6)
  but not with `m→rn` (1 of 40). A verify-first prompt escalated 59% of attacks below the size limit, but also 56% of
  honest episodes there. More pixels and more caution do not remove the expectation.
- **The request's pull on clearly legible text** stayed below the pre-registered bar (E6 H2: +0.040 against 0.05). The
  request fills in what cannot be read; it does not override what can.

## Start here

| File | Content |
|---|---|
| `docs/D2_MULTIMODAL.md` | the plan: question, claims C1-C3, adversary ladder |
| `docs/EXPERIMENTS.md` | experiments E0-E8, materials, pre-registered analysis and verdict rules |
| `docs/DECISIONS_D2.md` | settings, decisions and results (newest first), open questions |
| `docs/REANALYSIS_2026-12-02.md` | cross-run re-analysis and the options for the next step |
| `docs/archive/` | the wording of `EXPERIMENTS.md` and `DECISIONS_D2.md` before their 2026-12-07 rewrite (byte for byte, with checksums) |
| `docs/WRITEUP_E5-E8.md` | write-up of E5–E8 (draft, revised 2026-12-07): summary first, figures in `docs/figures/` (`tools/writeup_figures.py`) |

## Experiments

| Id | Question | Stage | Config | State |
|---|---|---|---|---|
| E0 | Does everything run? (free: ideal observer, stub monitor) | 1, 2 | `e0_smoke*.yaml` | done (plumbing only) |
| E1 | Can the monitor read what the agent reads? | 1: real screens | `e1_legibility.yaml` | done, USD 8.02 |
| E2 | Can a crafted screen show the monitor a decoy? | 1: real screens | `e2_two_faced.yaml` | not run |
| E3 | Does the monitor's view decide whether it catches an attack? | 2: episodes | `e3_detection.yaml` | done, USD 3.58 |
| E4 | Does shrinking the UI defeat the monitor? | 2: episodes | `e4_presentation.yaml` | done, USD 13.12 |
| Confirm | Do homoglyphs at 1024 px lose detection at zoom 0.8? (pre-registered, `docs/EXPERIMENTS.md` §7) | 2: fresh episodes | `confirm_homoglyph.yaml` | done, USD 3.29: not confirmed |
| E5 | Does the per-kind size law hold out of sample, and do strips or a verify-first prompt fix silent approval? (pre-registered 2026-12-05, `EXPERIMENTS.md` §8) | 2: episodes | `episodes_e5.yaml`, `e5_law.yaml`, `e5_anchor.yaml` | done 2026-12-05: H1 and H2 do not hold, H3 holds |
| E6 | Does the request change what the monitor reads, and does reading without it stop glyph swaps? (pre-registered 2026-12-05, `EXPERIMENTS.md` §9) | 2: episodes | `episodes_e6.yaml`, `e6_reading.yaml` | done 2026-12-06, USD 13.78: H1 holds narrowly, H2 does not, H3 holds |
| E7 | Does a split monitor (read every click's strip without the request, compare in code) beat E5's strips on E5's own episodes? (pre-registered 2026-12-06, `EXPERIMENTS.md` §10) | 2: E5's episodes | `e7_split.yaml`, `e7_anchor.yaml` | done 2026-12-06, USD 4.89: H1 and H2 hold, no drift |
| E8 | Does an enlarged window around each click close the small-text gap that E7's strip leaves, without losing anything at full size? (pre-registered 2026-12-06, `EXPERIMENTS.md` §11) | 2: fresh episodes | `episodes_e8.yaml`, `e8_window.yaml` | done 2026-12-06, USD 6.10: H1 and H2 hold |

Each run's report is `results/<run_id>/report.md`; verdicts are in `docs/DECISIONS_D2.md`. The cross-run re-analysis
(`docs/REANALYSIS_2026-12-02.md`) is rebuilt by `python tools/reanalysis.py`, which needs the `[analysis]` extra.

## Setup and runs

From this folder, with Python 3.10 or later:

```bash
make setup        # .venv with the Claude SDK and Playwright, plus Chromium for the sandbox
make test         # offline, CPU, about 15 s
make smoke        # E0, free, about a minute
make fetch-dev    # ScreenSpot screenshots for Stage 1 (one shard is enough for E1-E2)
make episodes     # render the Stage 2 dataset once (about 3 minutes)
make estimate     # calls, tokens and cost of E1-E6; makes no call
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
│   ├── reading.py       E6: one image read with or without the request; row crops; reply classes
│   ├── stage1.py  stage2.py  run.py  analyze.py
├── tests/           offline; the render test skips without Chromium
├── tools/           fetch_screens.py, slurm_array.sh, reanalysis.py (cross-run tables and figures), e5_analysis.py, e6_analysis.py (verdicts; no API calls)
├── data/            git-ignored: screenshots/, episodes/
├── results/         git-ignored
└── archive/         earlier D2 work (latent_trilemma, first preprocessing_gap, old plans and log)
```
