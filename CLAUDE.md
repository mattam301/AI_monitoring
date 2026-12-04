# CLAUDE.md: SHADE-Arena fork for PhD research on overseeing LLM agents

The root of this repository is the upstream SHADE-Arena code (`environments/`, `environment_classes/`, `tools/`,
`task_pairs/`, `universe_related_stuff/`, `utils/`, ...). Leave it unchanged: `monitor_faithfulness` loads its
universe files and tools (`src/mf/tomattack/shade_env.py`). The research lives in:

| Path | What | Start with |
|---|---|---|
| `monitor_faithfulness/` | Direction 1 (verbal ToM monitoring; interval-wise review) and the Direction 3 plan | `README.md`, `docs/decisions/DECISIONS_D1.md` |
| `multimodal_monitoring/` | Direction 2, "what a screenshot monitor misses"; standalone, with its own `CLAUDE.md` whose rules apply inside it | `README.md`, `docs/DECISIONS_D2.md`, `docs/REANALYSIS_2026-12-02.md` |
| `weekly_reports/` | supervisor sync decks (`.pptx`) | |
| `reference_papers/` | core papers (PDF) | |
| `HANDOFF.md` | moving to a new machine; state of work and next steps as of 2026-12-04 | |
| `docs/claude_memory/` | snapshot of Claude Code's memory from the laptop (2026-12-04) | `MEMORY.md` |

## On a new machine

1. If your auto-memory for this project is empty, read `docs/claude_memory/MEMORY.md` and the files it links, and
   suggest `bash docs/claude_memory/restore.sh` to the user.
2. Data, results and virtual environments are not in git. Before analysis, check that `monitor_faithfulness/data/mrt`,
   `monitor_faithfulness/results`, `multimodal_monitoring/data` and `multimodal_monitoring/results` exist. If they
   don't, point to `HANDOFF.md` (they are copied from the laptop; do not re-download or re-render as a substitute).
3. Tests are offline and free: `cd monitor_faithfulness && .venv/bin/python -m pytest -q` (365 passed on 2026-12-04,
   with data present) and `cd multimodal_monitoring && make test` (62 passed).

## Rules

- **Paid API calls are the user's.** Claude Code never runs a paid command (`--yes`). Prepare the config, show the
  `--dry-run` estimate, and get the user's approval of a cap. The key exists only inline in the one command the user
  types (`printf 'API key: '; read -rs K; echo; ANTHROPIC_AUTH_TOKEN=$K ... --yes; unset K`). Never write a key to a
  file, `.env`, config, rc file or memory. Paid runs go through the Deakin gateway (`ANTHROPIC_BASE_URL`, aliases
  `claude-haiku`, `claude-sonnet`, `claude-opus`); see `monitor_faithfulness/docs/D1_VERBAL_TOM.md` section 9.
- **Compute.** The laptop was for development only. On the GPU server, experiment-scale work is possible, but ask
  before launching GPU jobs or long runs (shared machines; whether jobs go through a scheduler is unknown). Record
  device and wall time; log GPU hours in the decision log.
- **Decisions are logged.** Settings, budgets, deviations and results go in `DECISIONS_D1.md`, `DECISIONS_D2.md` or
  `DECISIONS_D3.md`. Pre-registered rules are fixed before the run they concern; a change is a logged deviation.
  Each experiment ends at a gate: stop for the user before the next one.
- **Metrics follow prior work.** As in SHADE-Arena: one threshold shared across tasks (per monitor and protocol),
  AUC over all transcripts. Before changing a threshold or metric, plot the data (scores by task and label) and
  raise it as a discussion point. Don't rewrite reports around an analysis choice the user hasn't approved.
- **Idea discussions:** solid ideas (question, informative design, controls, closest prior work); no budget or cost
  talk. Cost estimates belong only before an actual paid run.
- **Self-contained, API-first.** Flagship models through their APIs, testbeds we build; keep an open-weights anchor
  current. No plan that depends on other groups' data, infrastructure or meetings.
- **Weekly decks look academic:** tables, plots and inline numbers with sources; no big-number stat callouts.
- **Data hygiene.** Never commit transcripts, data, results, cached responses or keys (the `.gitignore` files cover
  them). Keep the SHADE-Arena canary in copied data; do not train on it. The `sk_live_...` and `AKIA...` strings in
  tests are fake credentials from SHADE-Arena's universe files.
- **Dual use.** Report every attack with the defense that stops it; don't publish attack code outside this repository
  without the user's and supervisors' agreement.
- **Honesty.** Mark what has run and what has not; smoke results test plumbing only; date verified facts and say how
  they were checked. Check novelty against `docs/claude_memory/reference_cross_boundary_monitoring.md` before
  claiming it.
- **Git.** This is the user's own private repository: fresh history since 2026-12-04, default branch `main`. The root
  code comes from SHADE-Arena (MIT): keep its `LICENSE` file, which the licence requires in every copy; a credit in
  the README is the user's to add later. On the laptop, the remote `upstream` is the public SHADE-Arena repository
  (`jkutaso/SHADE-Arena`) and `master` is its old branch: never push there. Commit or push only when the user asks.
- **Shell.** The server's shell may be bash; avoid zsh-only syntax such as `read "K?prompt"`.
