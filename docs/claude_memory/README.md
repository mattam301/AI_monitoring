# Claude Code memory snapshot (refreshed 2026-12-13)

Claude Code's auto-memory lives outside the repository (`~/.claude/projects/<slug>/memory/`), so it does not travel
with `git clone`. These files are a copy of it as of 2026-12-13.

- `MEMORY.md` is the index; each other file holds one fact (user preferences = `feedback_*`, project state =
  `project_*`, literature = `reference_*`).
- `bash docs/claude_memory/restore.sh` copies them into the auto-memory folder for the current clone, without
  overwriting anything already there.
- The live copy is the auto-memory folder; to refresh this snapshot, copy that folder back here.

The safeguards that matter (keys, data, git) are also in the root `CLAUDE.md`.
