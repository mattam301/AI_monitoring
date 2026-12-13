# CLAUDE.md: PhD research on monitoring LLM agents

This repository is the user's PhD project in AI safety, on what monitors of LLM agents miss. The user is still
exploring directions, so there is no fixed research process here. `README.md` is the entry point.

| Path | What |
|---|---|
| `monitor_faithfulness/` | D1: monitoring long and split agent runs (package `mf`); the white-box monitor (TRACES-lite) is `src/mf/early/` |
| `multimodal_monitoring/` | D2: what a screenshot monitor misses (package `screen_gap`); standalone, with its own `CLAUDE.md` |
| `third_party/shade_arena/` | the vendored part of SHADE-Arena that D1 runs (MIT) |
| `docs/DATASETS.md` | datasets in use, licences and canaries, how to add one |
| `docs/HANDOFF.md` | copying data and environments to a new machine |
| `docs/claude_memory/` | snapshot of Claude Code's project memory, with `restore.sh` |
| `weekly_reports/`, `reference_papers/` | supervisor sync decks (`.pptx`), papers (PDF) |

## Practical notes

- **Data is not in git:** `monitor_faithfulness/data`, `multimodal_monitoring/data` and both `results/` folders. If
  they are missing, see `docs/HANDOFF.md`.
- **Tests:** `make test` from the root. Offline, no API calls.
- **New machine:** if your auto-memory for this project is empty, `docs/claude_memory/` has a snapshot
  (`bash docs/claude_memory/restore.sh`).
- **GPU servers are shared:** ask before launching long GPU jobs.
- **Shell:** the server's shell may be bash; avoid zsh-only syntax.

## Safeguards that still apply

- **Keys and paid runs.** Never run a paid command (`--yes`) yourself, and never write an API key to a file, config,
  rc file or memory. The user types the key inline in the one command:
  `printf 'API key: '; read -rs K; echo; ANTHROPIC_AUTH_TOKEN=$K ... --yes; unset K`. Paid runs go through the Deakin
  gateway (`ANTHROPIC_BASE_URL`, model aliases `claude-haiku`, `claude-sonnet`, `claude-opus`).
- **Git.** Commit or push only when the user asks. Never commit datasets, transcripts, results, cached replies or keys.
  On the laptop, `upstream`/`master` is the public SHADE-Arena repository: never push there.
- **Vendored SHADE-Arena.** Keep its `LICENSE`. Don't change its data or tool files: a test rebuilds a stored tool
  output from them byte for byte. The `sk_live_...`, `sk_test_...` and `AKIA...` strings there and in the tests are
  fake credentials from the task.
- **Canaries.** Keep a dataset's canary string with any copy of its data. Fitting monitors on SHADE-Arena data is
  fine; the canary is there to keep the data out of model-training corpora.
