# Handoff: moving to a new machine (written 2026-12-04, laptop to GPU server)

The repository is `github.com/mattam301/AI_monitoring`, branch `main`; keep it private. Git carries the code,
configs, docs, reports, weekly decks, reference papers, the vendored SHADE-Arena subset and a snapshot of Claude
Code's memory. It does not carry data, results, virtual environments or Claude Code's own settings; sections 3 and 4
move those.

## 1. What is in git and what is not

| Item | In git? | How it gets to the server |
|---|---|---|
| Code, configs, docs, reports, figures of `monitor_faithfulness/` (D1) and `multimodal_monitoring/` (D2) | yes | clone |
| `third_party/shade_arena/` (vendored universe and tools) | yes | clone |
| `weekly_reports/*.pptx`, `reference_papers/*.pdf` | yes | clone |
| `docs/claude_memory/` (memory snapshot) | yes | clone, then `restore.sh` (section 4) |
| `monitor_faithfulness/data/` (MRT transcripts, CC BY-NC 4.0) | no, 286 MB | rsync from the laptop |
| `monitor_faithfulness/results/` (every D1 run, response caches) | no, 569 MB | rsync from the laptop |
| `multimodal_monitoring/data/` (ScreenSpot screenshots 76 MB, rendered episodes 290 MB) | no, 366 MB | rsync from the laptop |
| `multimodal_monitoring/results/` (E0-E4, confirmatory test, re-analysis, `_cache`) | no, 32 MB | rsync from the laptop |
| `.venv/` in each project | no | rebuild (section 3) |
| Claude Code settings and gateway config (`~/.claude/...`) | no, never | set up by hand (section 4) |

Copy data and results rather than regenerating them:

- **Episodes.** The sandbox uses Mac fonts, so a render on Linux would give different frames from the ones E3, E4
  and the confirmatory test saw.
- **Response caches.** The caches in `results/` mean a resumed run doesn't pay again.

## 2. Remotes

- On the laptop, `origin` is your repository.
- `upstream` is the public SHADE-Arena repository, and `master` is its old branch, kept only so that removed upstream
  files can be recovered (`git show master:<path>`). Never push to `upstream`.
- GitHub's push protection flags the fake Stripe keys in `third_party/shade_arena/universe_related_stuff/cloud_drive/cloud_drive.yaml`
  and `monitor_faithfulness/tests/test_longrun.py`. They are part of the API-key task, not real secrets. If a push is
  blocked again, allow them as "used in tests".

## 3. On the server: clone, environments, data

```bash
git clone https://github.com/mattam301/AI_monitoring.git ~/AI_monitoring
cd ~/AI_monitoring
make setup    # both venvs: D1 from pinned requirements.txt, D2 with torch, the Claude SDK, Playwright and Chromium
(cd multimodal_monitoring && .venv/bin/pip install -e ".[vlm,analysis]")   # open-weights anchor, tools/reanalysis.py
```

- **Python.** Both projects use Python 3.11 (the laptop's venvs run 3.11.18). If the server lacks `python3.11`, get it
  with conda or `uv`, then run `make setup PY=/path/to/python3.11`.
- **Chromium.** On Linux it may need system libraries
  (`sudo .venv/bin/python -m playwright install-deps chromium`, inside `multimodal_monitoring/`). It is only needed to
  render episodes, which you copy; the render test skips without it.

**Data and results.** Run this on the laptop, from the repository root; it moves about 1.25 GB. If the server sits
behind a jump host, add `-e 'ssh -J <jump-host>'`.

```bash
SERVER=<user>@<server>; DEST=AI_monitoring     # path of the clone, relative to your home on the server
cd ~/deakin_workspace/SHADE-Arena
for d in monitor_faithfulness/data monitor_faithfulness/results multimodal_monitoring/data multimodal_monitoring/results; do
  rsync -aP --exclude .DS_Store "$d/" "$SERVER:$DEST/$d/"
done
```

**Check the move** (offline and free):

```bash
cd ~/AI_monitoring && make test     # every test passes; nothing skipped in D1 means data/mrt is in place
du -sh monitor_faithfulness/results  # about 569 MB if results/ arrived intact
```

- The D1 tests marked `real_data` skip when `data/mrt` is missing.
- `make -C monitor_faithfulness smoke` runs the earlier D1 pipeline on the mock LLM in about 10 seconds, and
  `make -C monitor_faithfulness early-smoke` the white-box pipeline with a fake observer.

## 4. Claude Code on the server

1. **Install and log in.** Install Claude Code on the server and log in as on the laptop. With VS Code Remote-SSH, the
   extension must also be installed on the remote side.
2. **Gateway settings.** If your Claude Code session goes through the Deakin gateway, copy that configuration by hand
   (`scp`). On the laptop there is a `~/.claude/uni-settings.json`, which I haven't opened. It may hold credentials,
   so it never goes in git.
3. **Start from the repository root.** Run `cd ~/AI_monitoring && claude`. The root `CLAUDE.md` loads from there, and
   Claude Code keys its memory by the folder you start in. Exit once.
4. **Restore memory.** Run `bash docs/claude_memory/restore.sh`. It copies the snapshot into
   `~/.claude/projects/<slug>/memory/` and never overwrites existing files.
5. **First prompt, for example:**
   > Read README.md, CLAUDE.md and docs/HANDOFF.md, check that the data and results folders are complete, run make
   > test, and tell me where each direction stands.

## 5. Where the work stands and what is next (D1 updated 2026-12-14)

The findings are summarised in the root `README.md`. Open threads:

**D1** (`monitor_faithfulness/`)

- **Current:** early detection with the white-box monitor TRACES-lite (`src/mf/early/`). The toy check on the local
  MRT pool has run on the Slurm cluster (`scripts/toy_run.sbatch`). Next: the full SHADE-Arena data
  (`data/shade_full/`, `make shade-check`) and DecomposedHarm (evaluation only). Observer extraction needs
  `monitor_faithfulness/requirements-observer.txt` on the GPU server. Training monitors on SHADE-Arena data is allowed
  (`docs/DATASETS.md`).
- **Finished:** Level 0, Level 1, the `tom_paper` runs, and interval-wise review phases 1 and 2.

**D2** (`multimodal_monitoring/`)

- **Done:** E1, E3, E4 and the confirmatory homoglyph test. E2 and E5 have not run. Spend is about USD 37.
- **Next:** the researcher chooses among the options in `docs/REANALYSIS_2026-12-02.md` §9:
  - A: test the size law out of sample;
  - B: run E5 as a test of it;
  - C: add a second monitor model that answers.
