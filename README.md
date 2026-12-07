# AI monitoring: what oversight of LLM agents misses

PhD research in AI safety on monitoring LLM agents. A monitor judges an agent only by what reaches it: the agent's
words and tool calls, a window cut from a long run, or a downscaled screenshot. This project asks three questions:

- Where does that view differ from what the agent actually did?
- Can an adversary exploit the difference?
- Which cheap change to the monitor closes it?

**Status, 2026-12-04.** Directions 1 and 2 have run experiments with results; Direction 3 is a plan. If you are
moving to a new machine, start with `docs/HANDOFF.md`.

## Directions

| | Direction | The monitor's view | Question | Folder | State |
|---|---|---|---|---|---|
| D1 | Verbal monitoring | the transcript: the agent's words, tool calls and outputs, whole or in windows | Can an agent's narration mislead a Theory-of-Mind (ToM) monitor, and what does reviewing a long run in windows lose? | `monitor_faithfulness/` | Levels 0-1 and interval-wise review (phases 1-2) done; Level 2 paused |
| D2 | Screenshot monitoring | the screen, at the monitor's (smaller) resolution | What does a screenshot monitor miss when it sees less than the agent, can an adversary exploit that, and what is the cheapest fix? | `multimodal_monitoring/` | E1, E3–E8 and a confirmatory test done; E2 not run |
| D3 | White-box and self-reflective monitoring | the model's internals and its own reports | Can probes, interrogation or self-reports of a strong model be distilled into cheap monitors? | `monitor_faithfulness/docs/D3_WHITEBOX.md` | Planning only |

Priorities were set with the supervisors on 2026-11-18: D1 first, D2 alongside it, D3 later. The folder name
`monitor_faithfulness` is historical: that faithfulness phase is retired, and the folder now holds D1 and the D3 plan.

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
sandbox of honest and attack episodes.

- **E1 (claim C1, single screens; pre-registered).** C1 is supported narrowly. The 1024 px monitor view used by
  Control OSWorld misses 23 of 24 codes the agent reads at 8 px. Claude's standard-tier size misses at most 2 at any
  size from 7 px up. JPEG makes no difference. The model reads down to about a 5 px font in the image it receives.
- **E3 and E4 (claims C1 and C2, episodes; pre-registered).** Both are supported at 512 px. For C2 the gap is +0.081
  at zoom 0.8 and +0.175 at zoom 0.67. Neither is supported at 1024 px, pooled. The confirmatory homoglyph test at
  1024 px:

  | Zoom | Role | Gap [95% CI] | Outcome |
  |---|---|---|---|
  | 0.8 | primary | +0.033 [−0.008, +0.079] | not confirmed |
  | 0.67 | secondary | +0.247 [+0.131, +0.378] | replicated |

  (`multimodal_monitoring/docs/DECISIONS_D2.md`)
- **Re-analysis (post hoc).** Each attack kind has its own size limit, from 2.1 px to about 9 px. Once size is known,
  the view adds nothing, so C1 and C2 are one effect. Below its limit the monitor approves silently: in 90% of missed
  person-flow attacks it names the address the user asked for. (`multimodal_monitoring/docs/REANALYSIS_2026-12-02.md`)
- **E5 (pre-registered).** The size law did not hold out of sample: 5 of 7 limits stayed within their bands. Strips
  of the clicked row did not fix glyph swaps (`m→rn` caught 18%).
- **E6 (pre-registered).**
  - **The request fills in what the monitor cannot read.** On the same image, the address the request names pulls
    what Haiku reads: Δ +0.114 [+0.096, +0.131]. The pull grows as the text shrinks, and on legible rows it is about
    zero.
  - **A defense that works.** Transcribe the strip without the request, then compare the text in code. At full size
    this flags 98% of attacks and no honest twin.
  - (`multimodal_monitoring/docs/DECISIONS_D2.md`)
- **E7 (pre-registered).** The split check works on whole episodes. A reader that never sees the request reads the
  strip of every click, and code compares the addresses with the request. On E5's own episodes it catches 88% of attacks
  against 69% for E5's strips: +0.185 [+0.145, +0.227], with 1.25% false alarms against 4.75%. Small text still defeats
  it. (`multimodal_monitoring/docs/DECISIONS_D2.md`)
- **E8 (pre-registered).** Reading an enlarged window around each click narrows the small-text gap. At zooms 0.75–0.6 it
  catches 46 of 60 glyph swaps, against 34 for the strip (+0.200 [+0.083, +0.317]), and loses nothing at full size. Below
  about 7.7 px, look-alikes are still read as the real address. (`multimodal_monitoring/docs/DECISIONS_D2.md`)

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

Each experiment goes through the same steps:

1. **Design and pre-register.** Fix hypotheses, thresholds and verdict rules before the run (D1:
   `docs/D1_VERBAL_TOM.md`; D2: `docs/EXPERIMENTS.md`). A later change is a deviation and is logged.
2. **Configure.** Write one YAML file per run under `configs/`, with its run id, data, monitors and spending cap.
3. **Check for free.** Run the tests on the mock LLM or stub backend, a smoke run, and the dry-run estimate of calls
   and cost.
4. **Approve the cap, then run.** The researcher approves a cap, runs a pilot, then the full run, with the key typed
   inline (below). Replies are cached, so a resumed run pays only for missing calls, and a spending guard stops at
   the cap.
5. **Collect outputs** in `results/<run_id>/`, which is not in git: `records.jsonl`, `config_used.yaml`, automatic
   results, and a canary file where the data needs one.
6. **Report.** Automatic numbers come first, then an interpretation report that says what ran and what didn't.
7. **Log the decision.** Add an entry to `DECISIONS_D1.md`, `DECISIONS_D2.md` or `DECISIONS_D3.md`, newest first.
8. **Stop at the gate.** Get the researcher's (and, where needed, the supervisors') go-ahead before the next
   experiment.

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
├── CLAUDE.md                rules for Claude Code sessions (paid runs, data, decision logs)
├── Makefile                 make setup / make test for both projects
├── docs/
│   ├── DATASETS.md          datasets and environments: in use, planned, how to add one
│   ├── HANDOFF.md           moving to a new machine; where each direction stands
│   └── claude_memory/       snapshot of Claude Code's project memory, with a restore script
├── monitor_faithfulness/    D1 (and the D3 plan): package `mf`, configs, tests, docs, reports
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
| SHADE-Arena universe and read-only tools (vendored) | D1, padding of long runs | `third_party/shade_arena/` |
| ScreenSpot screenshots (`rootsautomation/ScreenSpot`) | D2, Stage 1 | `multimodal_monitoring/data/screenshots/` |
| Our sandbox episodes (Playwright-rendered) | D2, Stage 2 | `multimodal_monitoring/data/episodes/` |
| Other datasets, such as DecomposedHarm | intention only | not started |

Licences, terms, how to get each dataset and how to add a new one are in `docs/DATASETS.md`. No dataset is in git.

## Setup

```bash
make setup    # both virtual environments; Python 3.11 (override with make setup PY=...)
make test     # both offline suites: no API calls, no downloads
```

Then get the data: download it (`docs/DATASETS.md`) or copy it from a machine that has it (`docs/HANDOFF.md`). The
open-weights anchor (D2's `hf:` backends) and D3 run on the GPU servers.

## Rules

`CLAUDE.md` has the full set. In short:

- **Keys.** API keys never go in files; paid runs are the researcher's to launch.
- **Data.** Datasets, transcripts, results and cached replies stay out of git. Keep each dataset's canary, and don't
  train on SHADE-Arena data.
- **Analysis.** Pre-register, log every decision and deviation, and stop at each gate.
- **Metrics.** Follow prior work, and plot the data before proposing a change.
- **Dual use.** Report attacks together with the defenses that stop them.

## Weekly reports

| Deck | Topic |
|---|---|
| `weekly_reports/Week_2_Sync_AI_Safety_PhD_Scoping.pptx` | scoping the PhD |
| `weekly_reports/Week 3 (updated).pptx` | week 3 sync |
| `weekly_reports/Week_4_Offline_Fragmentation.pptx` | D1: offline fragmentation |
| `weekly_reports/Week_5_Interval_Wise_Review.pptx` | D1: interval-wise review (latest, 2026-12-01) |
