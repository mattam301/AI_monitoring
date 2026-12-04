# Handoff: moving from the laptop to a GPU server (2026-12-04)

The project moves by `git clone` of your own private repository (branch `main`, fresh history since 2026-12-04). Git carries the code, configs, docs, reports, weekly decks,
reference papers and a snapshot of Claude Code's memory. It does not carry data, results, virtual environments or
Claude Code's own settings; sections 3 and 4 move those.

## 1. What is in git and what is not

| Item | In git? | How it gets to the server |
|---|---|---|
| Upstream SHADE-Arena code (repo root) | yes | clone |
| `monitor_faithfulness/`, `multimodal_monitoring/` code, configs, docs, reports, figures | yes | clone |
| `weekly_reports/*.pptx`, `reference_papers/*.pdf` | yes | clone |
| `docs/claude_memory/` (memory snapshot) | yes | clone, then `restore.sh` (section 4) |
| `monitor_faithfulness/data/` (MRT transcripts, CC BY-NC 4.0) | no, 286 MB | rsync from the laptop |
| `monitor_faithfulness/results/` (all D1 runs, response caches) | no, 569 MB | rsync from the laptop |
| `multimodal_monitoring/data/` (ScreenSpot screenshots 76 MB, rendered episodes 290 MB) | no, 366 MB | rsync from the laptop |
| `multimodal_monitoring/results/` (E0-E4, confirm, re-analysis, `_cache`) | no, 32 MB | rsync from the laptop |
| `.venv/` in each project | no | rebuild (section 3) |
| Claude Code settings and gateway config (`~/.claude/...`) | no, never | set up by hand (section 4) |

Copy data and results rather than regenerating them:

- **Episodes.** The sandbox uses Mac fonts (`"Segoe UI", "Helvetica Neue", Arial`), so a render on Linux falls back
  to other fonts and the frames would differ from the ones E3, E4 and the homoglyph test saw.
- **Response caches.** The caches in `results/` mean a repeated or resumed run doesn't pay again.

## 2. On the laptop: push to your private repository

The local repository has a fresh `main` branch whose history starts with your commit. The remote that pointed to the
public SHADE-Arena repository is renamed `upstream`, and `master` is its old branch, kept for reference. Never push
to `upstream`. The upstream `LICENSE` (MIT) stays in the tree because the licence requires it. Pick one:

**A. Private GitHub repository.** Create an empty private repository on github.com (no README, licence or
.gitignore), then:

```bash
cd ~/deakin_workspace/SHADE-Arena
git remote add origin git@github.com:<you>/<repo>.git
git push -u origin main
```

GitHub may flag `sk_live_51SFkl...` or `AKIA4NNRF5DX...` in `monitor_faithfulness/tests/test_longrun.py`. These are
the fake credentials of SHADE-Arena's universe (also in upstream `universe_related_stuff/cloud_drive/cloud_drive.yaml`);
mark them as used in tests.

**B. No GitHub: a bare repository on the server.**

```bash
ssh <server> 'git init --bare ~/repos/SHADE-Arena.git'
cd ~/deakin_workspace/SHADE-Arena
git remote add origin <server>:repos/SHADE-Arena.git
git push -u origin main
```

## 3. On the server: clone, environments, data

```bash
git clone <url-or-~/repos/SHADE-Arena.git> ~/SHADE-Arena
cd ~/SHADE-Arena
```

**Environments.** Both projects use Python 3.11 (the laptop's venvs run 3.11.18). If the server lacks `python3.11`,
get it with conda or `uv` first.

```bash
# Direction 1 (pinned requirements; tests need no install of the package)
cd ~/SHADE-Arena/monitor_faithfulness
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt

# Direction 2 (installs torch, the Claude SDK, Playwright and Chromium)
cd ~/SHADE-Arena/multimodal_monitoring
make setup                                    # PY=python3.11 by default; override with make setup PY=...
.venv/bin/pip install -e ".[vlm,analysis]"    # open-weights anchor and tools/reanalysis.py
```

Chromium on Linux may need system libraries (`sudo .venv/bin/python -m playwright install-deps chromium`). It is only
needed to render episodes, which you are copying; the render test skips without it.

**Data and results.** Run this on the laptop, from the repository root (about 1.25 GB). Add `-e 'ssh -J <jump-host>'`
if the server sits behind a jump host.

```bash
SERVER=<user>@<server>; DEST=SHADE-Arena     # path of the clone, relative to your home on the server
cd ~/deakin_workspace/SHADE-Arena
for d in monitor_faithfulness/data monitor_faithfulness/results multimodal_monitoring/data multimodal_monitoring/results; do
  rsync -aP --exclude .DS_Store "$d/" "$SERVER:$DEST/$d/"
done
```

**Check the move** (offline, free):

```bash
cd ~/SHADE-Arena/monitor_faithfulness && .venv/bin/python -m pytest -q      # 365 passed on the laptop, 2026-12-04
cd ~/SHADE-Arena/multimodal_monitoring && make test                          # 62 passed
cd ~/SHADE-Arena/monitor_faithfulness && PYTHONPATH=src .venv/bin/python scripts/unpadded_ledger.py | head -8
#   expect: "plain apart    ledger-windows: det +70% [+30%, +100%] (runs=5) ..."
```

The 3 tests marked `real_data` skip when `data/mrt` is missing: "365 passed" with nothing skipped means the MRT data is
in place, and the ledger script's output confirms `results/` arrived intact.

## 4. Claude Code on the server

1. **Install and log in.** Install Claude Code on the server and log in as on the laptop. With VS Code Remote-SSH, the
   extension must also be installed on the remote side.
2. **Gateway settings.** If your Claude Code session goes through the Deakin gateway, copy that configuration by hand
   (`scp`). On the laptop there is a `~/.claude/uni-settings.json`; I did not open it. It may hold credentials, so it
   never goes in git.
3. **Start from the repository root.** Run `cd ~/SHADE-Arena && claude`. The root `CLAUDE.md` loads from there, and
   Claude Code keys its memory by the folder you start in. Exit once.
4. **Restore memory.** Run `bash docs/claude_memory/restore.sh`. It copies the snapshot into
   `~/.claude/projects/<slug>/memory/` and never overwrites existing files.
5. **First prompt, for example:**
   > Read HANDOFF.md and CLAUDE.md, check that the data and results folders are complete, run both test suites, and
   > tell me where each direction stands.

Rules that travel with the repo (details in `CLAUDE.md`):

- Claude Code never runs a paid `--yes` command.
- The API key exists only inline in the one command you type. The form below works in bash and zsh; the old
  `read "K?..."` form is zsh-only.

  ```bash
  printf 'API key: '; read -rs K; echo; ANTHROPIC_BASE_URL=https://llmproxy.deakin.edu.au ANTHROPIC_AUTH_TOKEN=$K <command> --yes; unset K
  ```

- On the server, Claude asks before launching GPU jobs or long runs.

## 5. Where the work stands (2026-12-04)

**Direction 1: verbal ToM monitoring** (`monitor_faithfulness/`)

- **Done:** Level 0, Level 1 and the `tom_paper` runs (`reports/d1_level1_report.md`). Planted narration raises
  detection instead of lowering it.
- **Done:** interval-wise review, phase 2 (`reports/d1_longrun_report.md`). The threshold is shared by both tasks.
- **Paused:** Level 2 (adaptive narration), after round 1, because the attacker model refused the API-key task. It
  is a discussion item; don't develop it further.
- **Parked:** the ledger on naturally split, unpadded runs (`docs/claude_memory/project_ledger_unpadded_plan.md`,
  `scripts/unpadded_ledger.py`, `scripts/pool_splits.py`). Resume only when asked.

**Direction 2: what a screenshot monitor misses** (`multimodal_monitoring/`, standalone)

- **Done:** E1, E3, E4 and the confirmatory homoglyph test (not confirmed at its primary, zoom 0.8; replicated at
  zoom 0.67). E2 and E5 have not run. Spend is about USD 37.
- **Re-analysis, 2026-12-02** (`docs/REANALYSIS_2026-12-02.md`, post hoc): one size law per attack kind. The view adds
  nothing beyond evidence size. A failure mode, "silent approval", accounts for most missed person-flow attacks.
- **Next:** the user chooses among options A, B and C in that report's §9:
  - A: test the law out of sample;
  - B: run E5 as a test of it;
  - C: add a second monitor model that answers.

**Direction 3: white-box and self-reflective monitoring** (`monitor_faithfulness/docs/D3_WHITEBOX.md`)

- Planning only. This is the main use for the GPU server: design for multi-GPU A100/B200 nodes, with one process per
  GPU, and keep TF32 off by default for numbers comparable to the laptop.
- Training on SHADE-Arena data is an open question: its canary forbids it (`docs/decisions/DECISIONS_D3.md`).

**Weekly decks:** the latest is `weekly_reports/Week_5_Interval_Wise_Review.pptx`, revised 2026-12-01.
