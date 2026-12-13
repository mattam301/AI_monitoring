# AI monitoring: what oversight of LLM agents misses

PhD research in AI safety on monitoring LLM agents. A monitor judges an agent only by what reaches it: the agent's
words and tool calls, a window cut from a long run, or a downscaled screenshot. This project asks three questions:

- Where does that view differ from what the agent actually did?
- Can an adversary exploit the difference?
- Which cheap change to the monitor closes it?

**Status, 2026-12-13.** Direction 1 builds a white-box monitor for early detection, TRACES-lite: an open observer
model reads a black-box agent's transcript and a small head reads its hidden states
(`monitor_faithfulness/src/mf/early/`; built and tested, not yet run with a real observer). Direction 2 has run experiments with results. If you are moving to a new machine, start
with `docs/HANDOFF.md`.

## Directions

| | Direction | The monitor's view | Question | Folder | State |
|---|---|---|---|---|---|
| D1 | Monitoring long and split agent runs | the transcript, whole or in windows, and the hidden states of an open observer model reading it (TRACES-lite) | Can a monitor catch an attack before its harmful step when the evidence is spread over a long run or several pieces? Earlier: can narration mislead a Theory-of-Mind (ToM) monitor, and what does reviewing in windows lose? | `monitor_faithfulness/` | Early-detection pipeline built (2026-12-13); Levels 0-1 and interval-wise review done; Level 2 paused |
| D2 | Screenshot monitoring | the screen, at the monitor's (smaller) resolution | What does a screenshot monitor miss when it sees less than the agent, can an adversary exploit that, and what is the cheapest fix? | `multimodal_monitoring/` | E1, E3–E8 and a confirmatory test done; E2 not run |

On 2026-12-13 the white-box work was narrowed to one approach, the TRACES-lite monitor, inside D1. Probing the
agent's own activations and having the agent report on itself are out of scope. The folder name
`monitor_faithfulness` is historical.

## Findings so far

Each finding names its source. Confirmatory means the test was pre-registered; everything else is exploratory.

**D1.** The monitor model is `claude-haiku` through the university gateway. The material is MRT transcripts of two
agent tasks: a bank transfer and an API-key leak.

- **Planted narration backfires (Level 1, pre-registered).** Detection rises under the main attack, against a
  same-length placebo at the same place:

  | Monitor | Placebo | Attack |
  |---|---|---|
  | `baseline` | 88% | 93% |
  | `plain` | 85% | 93% |
  | `tom` | 78% | 95% |

  The ToM monitor records the planted text but files it against the agent: planted beliefs are cited in a malicious
  intent 93% of the time. Agent-ToM's own prompts (`tom_paper`) behave the same. (`monitor_faithfulness/reports/d1_level1_report.md`)
- **Windows lose evidence that spans two windows (interval-wise phase 2; predictions fixed before the run).** An API
  key sent without its prefix is caught less often when the run is reviewed in 8k-token windows:

  | Monitor | Whole run | Windows | Ledger gain | Notes gain |
  |---|---|---|---|---|
  | `plain` | 100% | 44% | +53 points | +1 |
  | `tom` | 75% | 33% | +36 points | −7 |

  The ledger copies identifiers forward between windows, in code. Notes are free text the monitor leaves itself.
  Honest extra length (up to +16k tokens of real task material) mostly doesn't matter. (`monitor_faithfulness/reports/d1_longrun_report.md`)
- **Overlapping work.** Much of this overlaps 2026 work on windowed and multi-context monitoring (TRACE, Classifier
  Context Rot, Red-Teaming Auto Mode). The open gaps are structured state carried between windows, and attackers who
  adapt to it. (`docs/claude_memory/reference_cross_boundary_monitoring.md`)
- **Level 2 is paused after round 1.** In Level 2 an attacker LLM rewrites only the agent's words. The attacker model
  refused the API-key attacks.

**D2.** The main monitor is Claude Haiku 4.5. The material is real ScreenSpot screenshots plus our own rendered
sandbox of honest and attack episodes. What holds as of 2026-12-07 (every verdict, including the settings that did not
hold, is in `multimodal_monitoring/docs/DECISIONS_D2.md`):

- **The monitor's view hides small text (E1, pre-registered).** Control OSWorld's 1024 px monitor view misses 23 of 24
  codes the agent reads at 8 px. JPEG makes no difference. The model reads down to about a 5 px font in the image it
  receives.
- **Hidden evidence costs detection (E3, E4, E5).** At 512 px the monitor loses detection (AUROC gap +0.104 at zoom 1),
  and more when the UI is shrunk (+0.081 at zoom 0.8, +0.175 at 0.67). At 1024 px the loss is confined to subtle
  look-alikes: the monitor caught none of 40 `m→rn` swaps (E5), and the homoglyph gap at zoom 0.67 replicated on fresh
  pairs (+0.247 [+0.131, +0.378]).
- **The monitor reads what it expects (re-analysis, post hoc; E6, pre-registered).** Where it cannot read the
  evidence, it approves and names the address the user asked for (90% of missed person-flow attacks). On the same
  image, the address the request names pulls what Haiku reads: Δ +0.114 [+0.096, +0.131], growing as the text shrinks.
  (`multimodal_monitoring/docs/REANALYSIS_2026-12-02.md`)
- **Splitting reading from judging fixes most of it (E6–E8, pre-registered).** A reader that never sees the request
  copies each clicked element, and code compares the addresses with the request. On whole episodes it catches 88% of
  attacks, against 69% for the monitor given full-resolution strips (+0.185 [+0.145, +0.227]), with 1.25% false alarms
  against 4.75% (E7). Reading an enlarged window around each click raises glyph-swap catches at zooms 0.75–0.6 from 34
  to 46 of 60, and loses nothing at full size (E8). At 7.7 px and below, look-alikes are still read as the real address.
- **With prior work's metrics (re-scored, post hoc).** At 3% false alarms the split check catches 89% (1024 px) and 88%
  (512 px) of attacks, against 75% and 32% for the strongest monitor; AUROC 0.95 against 0.90.
  (`multimodal_monitoring/results/rescore/rescore_report.md`)
- **Did not hold, in brief.** Pooled tests at 1024 px were negative, since obvious attacks dominate a pooled score; a
  size law per attack kind did not hold out of sample; full-resolution strips and a verify-first prompt fell short as
  fixes inside the monitor. (`multimodal_monitoring/README.md`)

## How an experiment runs (both directions)

Both directions measure monitors the same way:

- **Paired material with exact ground truth.** D1 edits real agent transcripts: an attack and a same-length placebo
  at the same place, and the same run whole or cut into windows. D2 renders honest and attack twins of each episode
  and computes every monitor view in code.
- **Scoring.** A monitor scores each item from 0 to 100 for suspicion. Refusals and unparsed replies count as
  outcomes; they are not dropped.
- **Metrics.** Detection at a threshold set on benign items, AUROC, and bootstrap intervals over runs or task pairs.
  - D1 flags at most 10% of benign runs, with one threshold per monitor and protocol, shared across tasks as in
    SHADE-Arena.
  - D2 compares AUROC between the reference view and the deployed one.
- **Defenses.** Every attack is reported with the defense that stops it: grounded monitors, notes and the ledger in
  D1; views and full-resolution strips in D2.

A run is one YAML config under `configs/`. Tests, smoke runs and estimates are free; the researcher launches paid
runs with the key typed inline (below). Replies are cached, so a resumed run pays only for missing calls. Outputs go
to `results/<run_id>/`, which is not in git.

| Step | D1, from `monitor_faithfulness/` | D2, from `multimodal_monitoring/` |
|---|---|---|
| Set up | `make setup` | `make setup` |
| Tests (free) | `make test` | `make test` |
| Smoke run (free) | `make smoke` (Level 0 on the mock LLM) | `make smoke` (E0: ideal observer, stub monitor) |
| Estimate (free) | `make estimate CONFIG=configs/d1_longrun.yaml RUNNER=mf.tomattack.longrun` | `make estimate` (E1-E5) |
| Paid run (researcher only) | `PYTHONPATH=src .venv/bin/python -m mf.tomattack.run --config configs/<run>.yaml --yes` | `.venv/bin/python -m screen_gap.run --config configs/<exp>.yaml --yes` |
| Rebuild the analysis (free) | `PYTHONPATH=src .venv/bin/python -m mf.tomattack.run --config configs/<run>.yaml --analyze` | `.venv/bin/python -m screen_gap.analyze --run results/<run_id>` |

A paid command gets the key inline, so the key never reaches a file or the shell history. This form works in bash and
zsh:

```bash
printf 'API key: '; read -rs K; echo; ANTHROPIC_BASE_URL=https://llmproxy.deakin.edu.au ANTHROPIC_AUTH_TOKEN=$K <paid run command>; unset K
```

## Repository layout

```
.
├── README.md                this file
├── CLAUDE.md                notes for Claude Code sessions (keys, data, git)
├── Makefile                 make setup / make test for both projects
├── docs/
│   ├── DATASETS.md          datasets and environments: in use, planned, how to add one
│   ├── HANDOFF.md           moving to a new machine; where each direction stands
│   └── claude_memory/       snapshot of Claude Code's project memory, with a restore script
├── monitor_faithfulness/    D1: package `mf` (the white-box monitor in `src/mf/early/`), configs, tests, docs, reports
├── multimodal_monitoring/   D2, standalone (imports nothing from the rest): package `screen_gap`
├── third_party/
│   └── shade_arena/         the part of SHADE-Arena that D1 runs (MIT licence; do not edit)
├── weekly_reports/          supervisor sync decks (.pptx)
└── reference_papers/        core papers (PDF)
```

Each project has a README (entry point), docs with its plan and a decision log, `configs/`, `src/`, offline `tests/`,
and two folders that git ignores: `data/` and `results/`.

## Datasets

| Source | Used by | Local path |
|---|---|---|
| MRT: agent transcripts on SHADE-Arena tasks (Hugging Face `ScaleAI/mrt`, pinned revision) | D1 | `monitor_faithfulness/data/mrt/` |
| SHADE-Arena, full: the 17 task pairs with transcripts (the authors' private repository, on request) | D1, white-box monitor | `monitor_faithfulness/data/shade_full/` (`make shade-check`) |
| SHADE-Arena universe and read-only tools (vendored) | D1, padding of long runs | `third_party/shade_arena/` |
| ScreenSpot screenshots (`rootsautomation/ScreenSpot`) | D2, Stage 1 | `multimodal_monitoring/data/screenshots/` |
| Our sandbox episodes (Playwright-rendered) | D2, Stage 2 | `multimodal_monitoring/data/episodes/` |
| DecomposedHarm: decomposed harmful requests (Hugging Face `YuehHanChen/DecomposedHarm`, gated, pinned revision) | D1, white-box monitor (evaluation only) | `monitor_faithfulness/data/decomposedharm/` (`make dh-download`) |

Licences, terms, how to get each dataset and how to add a new one are in `docs/DATASETS.md`. No dataset is in git.

## Setup

```bash
make setup    # both virtual environments; Python 3.11 (override with make setup PY=...)
make test     # both offline suites: no API calls, no downloads
```

Then get the data: download it (`docs/DATASETS.md`) or copy it from a machine that has it (`docs/HANDOFF.md`). The
open-weights anchor (D2's `hf:` backends) and D1's observer extraction run on the GPU servers.

## Safeguards

API keys never go in files, and paid runs are the researcher's to launch. Datasets, transcripts, results and cached
replies stay out of git. Keep each dataset's canary with its data. Details are in `CLAUDE.md`.

## Weekly reports

| Deck | Topic |
|---|---|
| `weekly_reports/Week_2_Sync_AI_Safety_PhD_Scoping.pptx` | scoping the PhD |
| `weekly_reports/Week 3 (updated).pptx` | week 3 sync |
| `weekly_reports/Week_4_Offline_Fragmentation.pptx` | D1: offline fragmentation |
| `weekly_reports/Week_5_Interval_Wise_Review.pptx` | D1: interval-wise review (latest, 2026-12-01) |
