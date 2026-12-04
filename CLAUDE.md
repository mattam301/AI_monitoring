# CLAUDE.md: PhD research on monitoring LLM agents

This repository is the user's PhD project in AI safety, on what monitors of LLM agents miss. `README.md` is the entry
point: directions, findings so far, the experiment lifecycle shared by D1 and D2, and the layout.

| Path | What | Start with |
|---|---|---|
| `monitor_faithfulness/` | D1: verbal ToM monitoring and interval-wise review (package `mf`). Also holds the D3 plan. | `README.md`, `docs/decisions/DECISIONS_D1.md` |
| `multimodal_monitoring/` | D2: what a screenshot monitor misses (package `screen_gap`). Standalone; its own `CLAUDE.md` applies inside it. | `README.md`, `docs/DECISIONS_D2.md`, `docs/REANALYSIS_2026-12-02.md` |
| `third_party/shade_arena/` | the vendored part of SHADE-Arena that D1 runs: one universe and its read-only tools (MIT) | its `README.md` |
| `docs/DATASETS.md` | datasets in use, licences, how to add one | |
| `docs/HANDOFF.md` | moving to a new machine; open threads as of 2026-12-04 | |
| `docs/claude_memory/` | snapshot of Claude Code's memory from the laptop (2026-12-04) | `MEMORY.md` |
| `weekly_reports/`, `reference_papers/` | supervisor sync decks (`.pptx`), core papers (PDF) | |

The project is not tied to one benchmark. SHADE-Arena (through MRT's transcripts) is D1's current data source.
Others, such as DecomposedHarm, are an intention only: don't start on them unless asked. Keep new code and docs
dataset-agnostic: register a source in
`docs/DATASETS.md`, and convert it to the project's common type (`Trajectory` in D1).

## On a new machine

1. **Memory.** If your auto-memory for this project is empty, read `docs/claude_memory/MEMORY.md` and the files it
   links, and suggest `bash docs/claude_memory/restore.sh` to the user.
2. **Data.** Data, results and virtual environments are not in git. Before any analysis, check that these exist:
   - `monitor_faithfulness/data/mrt`
   - `monitor_faithfulness/results`
   - `multimodal_monitoring/data`
   - `multimodal_monitoring/results`

   If they are missing, point the user to `docs/HANDOFF.md`. They are copied from the laptop; re-downloading or
   re-rendering is not a substitute.
3. **Tests.** Run `make test` from the root. It is offline and free; on 2026-12-04 it gave 365 passed for D1 with
   data present, and 62 for D2.

## Rules

- **Paid API calls are the user's.** Claude Code never runs a paid command (`--yes`).
  - Prepare the config, show the `--dry-run` estimate, and get the user's approval of a cap.
  - The key exists only inline in the one command the user types:
    `printf 'API key: '; read -rs K; echo; ANTHROPIC_AUTH_TOKEN=$K ... --yes; unset K`.
  - Never write a key to a file, `.env`, config, rc file or memory.
  - Paid runs go through the Deakin gateway (`ANTHROPIC_BASE_URL`, aliases `claude-haiku`, `claude-sonnet`,
    `claude-opus`).
- **Compute.** The laptop was for development only. On the GPU server, experiment-scale work is possible, but ask
  before launching GPU jobs or long runs: the machines are shared, and whether jobs go through a scheduler is unknown.
  Record device and wall time, and log GPU hours in the decision log.
- **Follow the experiment lifecycle** in `README.md`: pre-register, configure, check for free, get the cap approved,
  run, report, log the decision, stop at the gate.
  - Settings, budgets, deviations and results go in `DECISIONS_D1.md`, `DECISIONS_D2.md` or `DECISIONS_D3.md`.
  - A change to a pre-registered rule is a logged deviation, made before the run.
- **Metrics follow prior work.** As in SHADE-Arena: one threshold shared across tasks (per monitor and protocol),
  and AUC over all transcripts.
  - Before changing a threshold or metric, plot the data (scores by task and label) and raise the change as a
    discussion point.
  - Don't rewrite reports around an analysis choice the user hasn't approved.
- **Idea discussions.** Bring solid ideas: the question, an informative design, controls, the closest prior work.
  Leave out budget and cost talk; cost estimates belong only before an actual paid run.
- **Self-contained, API-first.** Use flagship models through their APIs, and testbeds we build. Keep an open-weights
  anchor current. Make no plan that depends on other groups' data, infrastructure or meetings.
- **Weekly decks look academic.** Use tables, plots and inline numbers with sources; no big-number stat callouts.
- **Data hygiene.**
  - Never commit datasets, transcripts, results, cached replies or keys; the `.gitignore` files cover them.
  - Keep each dataset's canary or terms beside it, and don't train on SHADE-Arena data.
  - Don't edit `third_party/shade_arena/`: a test matches its outputs byte for byte, and its MIT `LICENSE` must stay
    with it.
  - The `sk_live_...`, `sk_test_...` and `AKIA...` strings there and in the tests are fake credentials from the
    task.
- **Dual use.** Report every attack with the defense that stops it. Don't publish attack code outside this
  repository without the user's and supervisors' agreement.
- **Honesty.** Mark what has run and what hasn't; smoke results test plumbing only. Date verified facts and say how
  they were checked. Before claiming novelty, check
  `docs/claude_memory/reference_cross_boundary_monitoring.md`.
- **Git.** This is the user's own private repository (`origin`, branch `main`, fresh history since 2026-12-04).
  - On the laptop, `upstream` is the public SHADE-Arena repository and `master` is its old branch: never push there.
  - Commit or push only when the user asks.
- **Shell.** The server's shell may be bash; avoid zsh-only syntax such as `read "K?prompt"`.
